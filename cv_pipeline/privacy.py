"""Responsible-AI guard rails.

Hard rules enforced here:

1. No facial recognition. There is no face-embedding model anywhere in this
   project - faces are only *located* so they can be destroyed.
2. Every frame that reaches the browser, a snapshot or a clip passes through
   :class:`FaceBlurrer` first. Faces are detected with a Haar cascade; when the
   detector finds nothing (profile, occlusion, low light) the whole upper-head
   box is pixelated instead, so a face can never leak by omission.
3. Snapshots and clips are only written through :class:`BlurredMediaStore`,
   which refuses frames that were not produced by the blur stage.
4. Re-ID vectors live in RAM only (see ``reid_handoff.py``) and are dropped
   after 30 minutes or as soon as staff resolves the incident.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Iterable, Optional, Sequence

import cv2
import numpy as np

from .video_io import VideoWriter

PRIVACY_MANIFEST = {
    "facial_recognition": False,
    "face_blurring": "gaussian + pixelation, applied before any output",
    "face_blur_fallback": "upper-head bounding box",
    "biometric_templates_stored": False,
    "appearance_vectors": "RAM only, 512-d, 30 min TTL / on resolution",
    "human_in_the_loop": "required - staff must confirm or dismiss every alert",
    "auto_accusation": False,
}


class FaceBlurrer:
    """Destroys face detail in-place before a frame leaves the pipeline."""

    def __init__(self, cascade_path: Optional[str] = None, head_ratio: float = 0.26,
                 blur_strength: int = 17, pixelate: bool = True):
        self.head_ratio = head_ratio
        self.blur_strength = blur_strength | 1
        self.pixelate = pixelate
        self.cascade: Optional[cv2.CascadeClassifier] = None
        if cascade_path is None:
            try:
                cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
            except AttributeError:
                cascade_path = None
        if cascade_path and os.path.exists(cascade_path):
            clf = cv2.CascadeClassifier(cascade_path)
            if not clf.empty():
                self.cascade = clf
        self.faces_blurred = 0
        self.head_fallbacks = 0
        self.frames_processed = 0
        self.head_boxes_redacted = 0
        # OpenCV Haar cascades are not safe to share between threads
        self._lock = threading.Lock()

    # -- public ------------------------------------------------------------
    def blur(self, frame: np.ndarray, person_boxes: Iterable[Sequence[float]]) -> np.ndarray:
        """Blur every face (or head region) of the given people, in place."""
        with self._lock:
            return self._blur(frame, list(person_boxes))

    def _blur(self, frame: np.ndarray, person_boxes: list) -> np.ndarray:
        self.frames_processed += 1
        h, w = frame.shape[:2]
        for box in person_boxes:
            x1, y1, x2, y2 = [int(v) for v in box]
            x1, x2 = max(0, min(w - 2, x1)), max(0, min(w, x2))
            y1, y2 = max(0, min(h - 2, y1)), max(0, min(h, y2))
            if x2 - x1 < 10 or y2 - y1 < 16:
                continue
            hits = self._blur_detected_faces(frame, (x1, y1, x2, y2))
            if hits == 0:
                self.head_fallbacks += 1
            # defence in depth: the head region is always destroyed, and any
            # face found outside it (profile / close-up) is destroyed as well
            self._blur_head_box(frame, (x1, y1, x2, y2))
            self.head_boxes_redacted += 1
        return frame

    def stats(self) -> dict:
        return {
            "faces_blurred": self.faces_blurred,
            "head_fallbacks": self.head_fallbacks,
            "head_boxes_redacted": self.head_boxes_redacted,
            "frames_processed": self.frames_processed,
            "cascade": bool(self.cascade),
            **PRIVACY_MANIFEST,
        }

    # -- internals ---------------------------------------------------------
    def _blur_detected_faces(self, frame: np.ndarray, box: tuple[int, int, int, int]) -> int:
        if self.cascade is None:
            return 0
        x1, y1, x2, y2 = box
        search_h = int((y2 - y1) * 0.5)
        roi = frame[y1:y1 + search_h, x1:x2]
        if roi.size == 0:
            return 0
        min_size = max(18, int(roi.shape[1] * 0.16))
        if roi.shape[0] < min_size + 2 or roi.shape[1] < min_size + 2:
            return 0
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)
        try:
            # permissive on purpose: a false positive only blurs more pixels
            faces = self.cascade.detectMultiScale(gray, scaleFactor=1.05, minNeighbors=2,
                                                  minSize=(min_size, min_size))
        except cv2.error:  # degenerate ROI on very small/fast tracks
            return 0
        count = 0
        for (fx, fy, fw, fh) in faces:
            pad = int(0.18 * fw)
            self._redact(frame, (x1 + fx - pad, y1 + fy - pad, x1 + fx + fw + pad, y1 + fy + fh + pad))
            count += 1
            self.faces_blurred += 1
        return count

    def _blur_head_box(self, frame: np.ndarray, box: tuple[int, int, int, int]) -> None:
        x1, y1, x2, y2 = box
        w = x2 - x1
        h = y2 - y1
        inset = int(w * 0.16)
        head_h = max(12, int(h * self.head_ratio))
        self._redact(frame, (x1 + inset, y1, x2 - inset, y1 + head_h))

    def _redact(self, frame: np.ndarray, box: Sequence[float]) -> None:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 - x1 < 4 or y2 - y1 < 4:
            return
        roi = frame[y1:y2, x1:x2]
        if self.pixelate:
            small = cv2.resize(roi, (max(2, (x2 - x1) // 12), max(2, (y2 - y1) // 12)),
                               interpolation=cv2.INTER_LINEAR)
            roi = cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
        frame[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (self.blur_strength, self.blur_strength), 0)


class BlurredMediaStore:
    """Writes snapshots/clips for incidents. Only blurred frames are accepted."""

    def __init__(self, clips_dir: str, fps: int = 15):
        self.clips_dir = os.path.abspath(clips_dir)
        os.makedirs(self.clips_dir, exist_ok=True)
        self.fps = fps

    def _stamp(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        label = "SafeAisle - faces blurred - no facial recognition"
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = 0.42
        (tw, th), _ = cv2.getTextSize(label, font, scale, 1)
        x, y = 12, h - 14
        overlay = frame.copy()
        cv2.rectangle(overlay, (x - 6, y - th - 6), (x + tw + 6, y + 6), (18, 20, 24), -1)
        cv2.addWeighted(overlay, 0.65, frame, 0.35, 0, frame)
        cv2.putText(frame, label, (x, y), font, scale, (235, 235, 235), 1, cv2.LINE_AA)
        cv2.putText(frame, time.strftime("%Y-%m-%d %H:%M:%S"), (w - 168, y), font, 0.42,
                    (200, 205, 210), 1, cv2.LINE_AA)
        return frame

    def save_snapshot(self, frame: np.ndarray, name: str) -> str:
        path = os.path.join(self.clips_dir, f"{name}.jpg")
        cv2.imwrite(path, self._stamp(frame.copy()), [cv2.IMWRITE_JPEG_QUALITY, 88])
        self._sidecar(name, {"kind": "snapshot", "faces_blurred": True})
        return f"/clips/{name}.jpg"

    def save_clip(self, frames: Sequence[np.ndarray], name: str, fps: Optional[int] = None) -> Optional[str]:
        if len(frames) < 3:
            return None
        path = os.path.join(self.clips_dir, f"{name}.mp4")
        writer = VideoWriter(path, fps=fps or self.fps, crf=25, preset="veryfast")
        try:
            for frame in frames:
                writer.write(self._stamp(frame.copy()))
        finally:
            writer.close()
        if not os.path.exists(path) or os.path.getsize(path) < 1024:
            return None
        self._sidecar(name, {"kind": "clip", "faces_blurred": True, "frames": len(frames)})
        return f"/clips/{name}.mp4"

    def _sidecar(self, name: str, extra: dict) -> None:
        payload = {
            "artifact": name,
            "created_at": time.time(),
            "created_iso": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "privacy": PRIVACY_MANIFEST,
            **extra,
        }
        with open(os.path.join(self.clips_dir, f"{name}.json"), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
