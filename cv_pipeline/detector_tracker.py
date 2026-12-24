"""Local person detection + tracking for a single camera.

Primary stack
    YOLOv8 (ultralytics) -> ByteTrack (boxmot)
Fallback stack (always available, keeps Demo Mode plug-and-play)
    Static-background person detector -> IoU/velocity tracker

Both stacks expose the same interface, so the rest of the pipeline is
unaware of which one is running.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Optional, Sequence

import cv2
import numpy as np

log = logging.getLogger("safeaisle.detect")

PERSON_CLASS = 0


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float = 0.5
    cls: int = PERSON_CLASS

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return self.x1, self.y1, self.x2, self.y2

    @property
    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)

    def as_array(self) -> np.ndarray:
        return np.array([self.x1, self.y1, self.x2, self.y2, self.conf, self.cls], dtype=np.float32)


@dataclass
class Track:
    track_id: int
    bbox: tuple[float, float, float, float]
    conf: float
    hits: int = 1
    age: int = 0
    confirmed: bool = False
    first_seen_ts: float = field(default_factory=time.time)
    last_seen_ts: float = field(default_factory=time.time)
    velocity: tuple[float, float] = (0.0, 0.0)

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return (x1 + x2) / 2.0, (y1 + y2) / 2.0

    @property
    def foot(self) -> tuple[float, float]:
        """Ground-contact point - used for zone membership tests."""
        x1, _, x2, y2 = self.bbox
        return (x1 + x2) / 2.0, y2

    @property
    def height(self) -> float:
        return max(1.0, self.bbox[3] - self.bbox[1])


# ---------------------------------------------------------------------------
# detectors
# ---------------------------------------------------------------------------
class MotionDetector:
    """Static-background person detector for fixed retail cameras.

    The background model is refreshed only on pixels that are *not* currently
    foreground. A shopper who stops walking therefore stays foreground for as
    long as they remain in the aisle, which is exactly what LOITERING needs.
    """

    def __init__(self, diff_threshold: int = 22, alpha: float = 0.002,
                 min_area_ratio: float = 0.0035, max_area_ratio: float = 0.55,
                 warmup_frames: int = 1):
        self.diff_threshold = diff_threshold
        self.alpha = alpha
        self.min_area_ratio = min_area_ratio
        self.max_area_ratio = max_area_ratio
        self.warmup_frames = warmup_frames
        self._bg: Optional[np.ndarray] = None
        self._seen = 0
        self.last_mask: Optional[np.ndarray] = None

    def detect(self, frame: np.ndarray) -> list[Detection]:
        # Colour (per-channel) background difference: a saturated jacket must be
        # detected even when its luminance matches the shelf behind it.
        frame = cv2.GaussianBlur(frame, (3, 3), 0)
        h, w = frame.shape[:2]
        if self._bg is None or self._bg.shape != frame.shape:
            self._bg = frame.astype(np.float32)
            self._seen = 0
            return []
        self._seen += 1
        if self._seen <= self.warmup_frames:
            cv2.accumulateWeighted(frame, self._bg, 0.5)
            return []

        diff = np.max(cv2.absdiff(frame, cv2.convertScaleAbs(self._bg)), axis=2)
        _, mask = cv2.threshold(diff, self.diff_threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        mask = cv2.dilate(mask, np.ones((9, 9), np.uint8), iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8), iterations=2)
        self.last_mask = mask

        background_pixels = cv2.bitwise_not(mask)
        cv2.accumulateWeighted(frame, self._bg, self.alpha, mask=background_pixels)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        frame_area = float(w * h)
        boxes: list[tuple[float, float, float, float, float]] = []
        for c in contours:
            area = cv2.contourArea(c)
            if area < self.min_area_ratio * frame_area or area > self.max_area_ratio * frame_area:
                continue
            x, y, bw, bh = cv2.boundingRect(c)
            if bh < 0.08 * h or bw < 0.012 * w:
                continue
            aspect = bw / float(bh)
            if aspect < 0.12 or aspect > 1.8:
                continue
            roi = mask[y:y + bh, x:x + bw]
            fill = float(np.count_nonzero(roi)) / float(max(bw * bh, 1))
            conf = float(min(0.96, 0.45 + 0.55 * fill))
            boxes.append((float(x), float(y), float(x + bw), float(y + bh), conf))

        return [Detection(b[0], b[1], b[2], b[3], b[4]) for b in _merge_boxes(boxes)]


def _merge_boxes(boxes: Sequence[tuple[float, float, float, float, float]]):
    """Merge contour fragments that belong to the same person."""
    merged = list(boxes)
    changed = True
    while changed and len(merged) > 1:
        changed = False
        out: list[tuple[float, float, float, float, float]] = []
        while merged:
            cur = merged.pop()
            for i, other in enumerate(merged):
                if _should_merge(cur, other):
                    merged.pop(i)
                    cur = (min(cur[0], other[0]), min(cur[1], other[1]),
                           max(cur[2], other[2]), max(cur[3], other[3]),
                           max(cur[4], other[4]))
                    changed = True
                    break
            out.append(cur)
        merged = out
    return merged


def _should_merge(a, b) -> bool:
    ax1, ay1, ax2, ay2 = a[:4]
    bx1, by1, bx2, by2 = b[:4]
    inter_w = min(ax2, bx2) - max(ax1, bx1)
    inter_h = min(ay2, by2) - max(ay1, by1)
    if inter_w > 0 and inter_h > 0:
        inter = inter_w * inter_h
        small = min((ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1))
        union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
        if inter / max(small, 1.0) > 0.25 or inter / max(union, 1.0) > 0.15:
            return True
    # stacked fragments of one person (torso above legs, arms beside torso)
    overlap_x = min(ax2, bx2) - max(ax1, bx1)
    overlap_y = min(ay2, by2) - max(ay1, by1)
    max_h = max(ay2 - ay1, by2 - by1)
    max_w = max(ax2 - ax1, bx2 - bx1)
    if overlap_x > 0.45 * min(ax2 - ax1, bx2 - bx1):
        gap = max(ay1, by1) - min(ay2, by2)
        if gap <= 0.32 * max_h:
            return True
    if overlap_y > 0.45 * min(ay2 - ay1, by2 - by1):
        gap = max(ax1, bx1) - min(ax2, bx2)
        if gap <= 0.22 * max_w:
            return True
    return False


class YoloDetector:
    """YOLOv8 person detector (ultralytics). Requires `ultralytics` + weights."""

    name = "yolov8"

    def __init__(self, weights: str = "yolov8n.pt", conf: float = 0.35, imgsz: int = 640):
        from ultralytics import YOLO  # imported lazily: heavy optional dependency

        self.model = YOLO(weights)
        self.conf = conf
        self.imgsz = imgsz

    def detect(self, frame: np.ndarray) -> list[Detection]:
        result = self.model.predict(frame, conf=self.conf, classes=[PERSON_CLASS],
                                    imgsz=self.imgsz, verbose=False)[0]
        boxes = result.boxes
        if boxes is None or len(boxes) == 0:
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        return [Detection(float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(c))
                for b, c in zip(xyxy, confs)]


def build_detector(mode: str = "auto", weights: str = "yolov8n.pt"):
    """Create the best available detector. Returns (detector, backend_name)."""
    mode = (mode or "auto").lower()
    if mode in ("yolo", "yolov8", "auto"):
        try:
            det = YoloDetector(weights=weights)
            log.info("detector: YOLOv8 (%s)", weights)
            return det, "yolov8"
        except Exception as exc:  # noqa: BLE001 - optional dependency / offline weights
            if mode != "auto":
                log.warning("YOLOv8 unavailable (%s); using background-subtraction detector", exc)
            else:
                log.info("detector: background-subtraction fallback (%s)", type(exc).__name__)
    return MotionDetector(), "motion"


# ---------------------------------------------------------------------------
# trackers
# ---------------------------------------------------------------------------
def iou(a, b) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    inter_w = min(ax2, bx2) - max(ax1, bx1)
    inter_h = min(ay2, by2) - max(ay1, by1)
    if inter_w <= 0 or inter_h <= 0:
        return 0.0
    inter = inter_w * inter_h
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / union if union > 0 else 0.0


class IouTracker:
    """ByteTrack-style two-stage IoU tracker (no external dependency)."""

    name = "iou-tracker"

    def __init__(self, min_hits: int = 4, max_age: int = 12, iou_threshold: float = 0.2,
                 smooth: float = 0.55):
        self.min_hits = min_hits
        self.max_age = max_age
        self.iou_threshold = iou_threshold
        self.smooth = smooth
        self._tracks: dict[int, Track] = {}
        self._next_id = 1

    def update(self, detections: list[Detection], frame: Optional[np.ndarray] = None) -> list[Track]:
        now = time.time()
        for tr in self._tracks.values():
            vx, vy = tr.velocity
            x1, y1, x2, y2 = tr.bbox
            tr.bbox = (x1 + vx, y1 + vy, x2 + vx, y2 + vy)
            tr.age += 1

        # stage 1: confident detections, stage 2: the rest
        order = sorted(range(len(detections)), key=lambda i: -detections[i].conf)
        unmatched_dets = set(order)
        for stage in (0.5, 0.0):
            pool = [i for i in sorted(unmatched_dets) if detections[i].conf >= stage]
            if not pool:
                continue
            pairs = []
            for tid, tr in self._tracks.items():
                for di in pool:
                    score = iou(tr.bbox, detections[di].bbox)
                    if score >= self.iou_threshold:
                        pairs.append((score, tid, di))
            pairs.sort(reverse=True)
            used_tracks: set[int] = set()
            for score, tid, di in pairs:
                if tid in used_tracks or di not in unmatched_dets:
                    continue
                self._apply(self._tracks[tid], detections[di], now)
                used_tracks.add(tid)
                unmatched_dets.discard(di)

        for di in sorted(unmatched_dets):
            det = detections[di]
            tr = Track(track_id=self._next_id, bbox=det.bbox, conf=det.conf,
                       first_seen_ts=now, last_seen_ts=now)
            self._next_id += 1
            self._tracks[tr.track_id] = tr

        dead = [tid for tid, tr in self._tracks.items() if tr.age > self.max_age]
        for tid in dead:
            del self._tracks[tid]

        active = []
        for tr in self._tracks.values():
            tr.confirmed = tr.hits >= self.min_hits and tr.age <= self.max_age
            if tr.confirmed:
                active.append(tr)
        return active

    def _apply(self, tr: Track, det: Detection, now: float) -> None:
        cx_old, cy_old = tr.center
        k = self.smooth
        x1, y1, x2, y2 = tr.bbox
        nx1 = x1 * (1 - k) + det.x1 * k
        ny1 = y1 * (1 - k) + det.y1 * k
        nx2 = x2 * (1 - k) + det.x2 * k
        ny2 = y2 * (1 - k) + det.y2 * k
        tr.bbox = (nx1, ny1, nx2, ny2)
        cx_new, cy_new = tr.center
        vx, vy = tr.velocity
        tr.velocity = (0.6 * vx + 0.4 * (cx_new - cx_old), 0.6 * vy + 0.4 * (cy_new - cy_old))
        tr.conf = det.conf
        tr.hits += 1
        tr.age = 0
        tr.last_seen_ts = now

    def reset(self) -> None:
        self._tracks.clear()


class BoxMOTTracker:
    """ByteTrack via the `boxmot` package (optional dependency)."""

    name = "bytetrack"

    def __init__(self, min_hits: int = 4, max_age: int = 12, frame_rate: int = 15):
        from boxmot import ByteTrack  # optional dependency

        options = dict(track_thresh=0.3, match_thresh=0.8, max_age=max_age, min_hits=min_hits)
        try:  # boxmot >= 12: settings live in a config object
            from boxmot.trackers.bytetrack.config import ByteTrackConfig

            self._tracker = ByteTrack(ByteTrackConfig(**options))
        except ImportError:  # older boxmot: keyword arguments
            self._tracker = ByteTrack(track_thresh=0.3, track_buffer=max_age * 2,
                                      match_thresh=0.8, frame_rate=frame_rate)
        self._ids: dict[int, Track] = {}
        self._first: dict[int, float] = {}

    def update(self, detections: list[Detection], frame: Optional[np.ndarray] = None) -> list[Track]:
        dets = np.array([d.as_array() for d in detections], dtype=np.float32)
        if dets.size == 0:
            dets = np.zeros((0, 6), dtype=np.float32)
        out = self._tracker.update(dets, frame)
        now = time.time()
        tracks: list[Track] = []
        if out is None:
            return tracks
        for row in np.asarray(out):
            if len(row) < 5:
                continue
            x1, y1, x2, y2, tid = row[:5]
            conf = float(row[5]) if len(row) > 5 else 0.5
            tid = int(tid)
            tr = self._ids.get(tid)
            if tr is None:
                tr = Track(track_id=tid, bbox=(x1, y1, x2, y2), conf=conf,
                           first_seen_ts=now, last_seen_ts=now)
                self._ids[tid] = tr
            else:
                tr.bbox = (float(x1), float(y1), float(x2), float(y2))
                tr.conf = conf
                tr.hits += 1
                tr.last_seen_ts = now
            tr.confirmed = tr.hits >= self._min_hits
            if tr.confirmed:
                tracks.append(tr)
        return tracks

    def reset(self) -> None:
        self._ids.clear()


def build_tracker(min_hits: int = 4, max_age: int = 12, frame_rate: int = 15, prefer: str = "auto"):
    """Prefer ByteTrack (boxmot) when installed, else the built-in tracker."""
    if (prefer or "auto").lower() in ("iou", "builtin", "fallback"):
        return IouTracker(min_hits=min_hits, max_age=max_age), "iou-tracker"
    try:
        tracker = BoxMOTTracker(min_hits=min_hits, max_age=max_age, frame_rate=frame_rate)
        tracker._min_hits = min_hits
        log.info("tracker: boxmot ByteTrack")
        return tracker, "bytetrack"
    except Exception as exc:  # noqa: BLE001
        log.info("tracker: built-in IoU tracker (%s)", type(exc).__name__)
        return IouTracker(min_hits=min_hits, max_age=max_age), "iou-tracker"
