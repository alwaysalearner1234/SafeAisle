"""Pipeline orchestration: cameras -> detection -> tracking -> Re-ID handoff
-> anomaly rules -> incidents -> dashboard.

Each camera runs in its own thread. Every frame follows the same order:

    read -> detect -> track -> BLUR FACES -> rules/Re-ID -> render -> stream

Nothing is streamed, snapshotted or clipped before the blur step.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from cv_pipeline.anomaly_rules import (RULE_LABELS, Journey, RuleEngine, RuleEvent, ZoneMap,
                                       risk_score)
from cv_pipeline.detector_tracker import Track, build_detector, build_tracker
from cv_pipeline.generate_sample_videos import generate_all
from cv_pipeline.privacy import PRIVACY_MANIFEST, BlurredMediaStore, FaceBlurrer
from cv_pipeline.reid_handoff import HandoffHub, build_embedder
from cv_pipeline.video_io import FrameSource

from .models import (ActiveIncident, Breadcrumb, CameraInfo, EmbeddingMeta, HandoffEvent,
                     Position, SystemStatus, ZoneSpec, iso)
from .state import Broadcaster, IncidentStore

log = logging.getLogger("safeaisle.engine")

STATUS_COLORS = {
    "ACTIVE_TRACKING": (0, 176, 245),
    "ESCALATED": (54, 56, 240),
    "RESOLVED": (140, 200, 90),
    "FALSE_ALARM": (168, 170, 174),
}
NEUTRAL_TRACK = (206, 208, 210)
FONT = cv2.FONT_HERSHEY_SIMPLEX


def hex_to_bgr(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) != 6:
        return 200, 200, 200
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return b, g, r


@dataclass
class ClipCapture:
    incident_id: str
    name: str
    kind: str
    frames: list[bytes] = field(default_factory=list)
    target: int = 75
    fps: int = 15


@dataclass
class CameraRuntime:
    cfg: dict
    source: Optional[FrameSource] = None
    detector: object = None
    tracker: object = None
    detector_name: str = "motion"
    tracker_name: str = "iou-tracker"
    status: str = "idle"
    mode: str = "demo"
    fps: float = 0.0
    inference_ms: float = 0.0
    jpeg: Optional[bytes] = None
    jpeg_ts: float = 0.0
    buffer: deque = field(default_factory=lambda: deque(maxlen=64))
    captures: list[ClipCapture] = field(default_factory=list)
    last_tracks: list[dict] = field(default_factory=list)
    error: str = ""
    frame_shape: tuple[int, int] = (540, 960)
    last_frame_mono: float = 0.0
    cond: threading.Condition = field(default_factory=threading.Condition)
    thread: Optional[threading.Thread] = None

    @property
    def camera_id(self) -> str:
        return self.cfg["id"]

    def publish_frame(self, jpeg: bytes) -> None:
        with self.cond:
            self.jpeg = jpeg
            self.jpeg_ts = time.time()
            self.cond.notify_all()

    def wait_frame(self, last_ts: float, timeout: float = 1.0) -> tuple[Optional[bytes], float]:
        with self.cond:
            if self.jpeg_ts == last_ts:
                self.cond.wait(timeout)
            return self.jpeg, self.jpeg_ts


class SafeAisleEngine:
    def __init__(self, config_path: str, clips_dir: str, store: IncidentStore,
                 broadcaster: Broadcaster, root_dir: Optional[str] = None):
        self.root_dir = root_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.config_path = config_path
        with open(config_path, "r", encoding="utf-8") as fh:
            self.config = json.load(fh)
        self.zones = ZoneMap(self.config)
        th = self.zones.thresholds
        self.thresholds = th
        self.store = store
        self.bus = broadcaster

        self.clip_seconds = float(th.get("clip_seconds", 5))
        self.pre_roll = float(th.get("clip_pre_roll_seconds", 3))
        self.stream_fps = float(th.get("stream_fps", 12))
        self.incident_ttl = float(th.get("incident_ttl_seconds", 1800))
        self.embedding_ttl = float(th.get("embedding_ttl_seconds", 1800))
        self.clip_fps = 15
        self.match_confirm_frames = int(th.get("reid_confirm_frames", 3))

        self.blurrer = FaceBlurrer()
        self.media = BlurredMediaStore(clips_dir, fps=self.clip_fps)
        self.embedder, self.embedder_name = build_embedder()
        self.hub = HandoffHub(
            self.zones.topology,
            similarity_threshold=float(th.get("reid_similarity", 0.78)),
            min_gap=float(th.get("handoff_min_seconds", 3)),
            max_gap=float(th.get("handoff_max_seconds", 15)),
            ttl=self.embedding_ttl,
        )
        self.rules = RuleEngine(self.zones)

        self.cameras: dict[str, CameraRuntime] = {}
        self._local_journeys: dict[tuple[str, int], Journey] = {}
        self._incident_journeys: dict[str, Journey] = {}
        self._bindings: dict[tuple[str, int], str] = {}
        self._emb_cache: dict[tuple[str, int], tuple[float, np.ndarray]] = {}
        self._match_votes: dict[tuple[str, int], tuple[str, int, float]] = {}
        self._last_lock: dict[str, float] = {}
        self._lock = threading.RLock()
        self._video_lock = threading.Lock()

        self.running = False
        self.mode = "idle"
        self.epoch = 0.0
        self.started_at = 0.0
        self._stop = threading.Event()
        self._ticker_thread: Optional[threading.Thread] = None
        self._tracks_snapshot: list[dict] = []
        self._last_housekeeping = 0.0
        self._last_status_push = 0.0
        self.events_total = 0

        for cam in self.config.get("cameras", []):
            self.cameras[cam["id"]] = CameraRuntime(cfg=cam, mode="demo")

    # ------------------------------------------------------------------ paths
    @staticmethod
    def _is_stream_url(path: str) -> bool:
        return path.lower().startswith(("rtsp://", "rtsps://", "http://", "https://", "rtmp://"))

    def _resolve(self, path: str) -> str:
        if self._is_stream_url(path) or os.path.isabs(path):
            return path
        return os.path.join(self.root_dir, path)

    def ensure_demo_videos(self) -> list[str]:
        with self._video_lock:
            return generate_all(os.path.join(self.root_dir, "videos"), force=False)

    def demo_videos_present(self) -> bool:
        return all(os.path.exists(self._resolve(c["video"])) for c in self.config.get("cameras", [])
                   if c.get("video"))

    # ------------------------------------------------------------------ lifecycle
    def start_demo(self) -> dict:
        if self.running:
            return {"status": "already_running", "detail": "Demo mode is already running"}
        self.ensure_demo_videos()
        self._stop.clear()
        with self._lock:
            self._local_journeys.clear()
            self._incident_journeys.clear()
            self._bindings.clear()
            self._emb_cache.clear()
            self._match_votes.clear()
            self._last_lock.clear()
            for cam_id, cfg in self.zones.cameras.items():
                source = cfg.get("video", "")
                if not source:
                    continue
                rt = self.cameras.get(cam_id) or CameraRuntime(cfg=cfg, mode="demo")
                if self._is_stream_url(source):
                    rt.mode = "live"
                    if rt.source is None:
                        rt.source = FrameSource(source, loop=False, target_fps=15)
                    rt.status = "connecting"
                    self.cameras[cam_id] = rt
                    continue
                rt.mode = "demo"
                rt.source = FrameSource(self._resolve(source), loop=True, target_fps=15)
                detector = os.environ.get("SAFEAISLE_DEMO_DETECTOR") or cfg.get("detector", "motion")
                rt.detector, rt.detector_name = build_detector(detector)
                rt.tracker, rt.tracker_name = build_tracker(
                    min_hits=int(self.thresholds.get("track_min_hits", 4)),
                    max_age=int(self.thresholds.get("track_max_age", 12)),
                    frame_rate=15,
                    prefer=os.environ.get("SAFEAISLE_DEMO_TRACKER") or cfg.get("tracker", "auto"),
                )
                rt.status = "starting"
                rt.error = ""
                rt.buffer.clear()
                rt.captures.clear()
                self.cameras[cam_id] = rt
        # the shared demo clock starts only once every source is open, so all
        # three cameras begin at frame 0 together
        for rt in self.cameras.values():
            if rt.mode == "demo" and rt.source is not None:
                rt.source.reopen()
        self.epoch = time.monotonic()
        self.started_at = time.time()
        self.running = True
        self.mode = "demo"
        for cam_id in list(self.cameras):
            self._spawn_camera(cam_id)
        self._ensure_ticker()
        self.bus.publish("system", self.status().model_dump())
        return {"status": "started", "detail": "Demo videos are running across 3 cameras"}

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        for rt in self.cameras.values():
            if rt.thread and rt.thread.is_alive():
                rt.thread.join(timeout=3)
            rt.thread = None
            if rt.source:
                rt.source.release()
                rt.source = None
            rt.status = "idle"
        if self._ticker_thread and self._ticker_thread.is_alive():
            self._ticker_thread.join(timeout=2)
        self._ticker_thread = None
        self.mode = "idle"

    def reset(self) -> dict:
        self.stop()
        with self._lock:
            self._local_journeys.clear()
            self._incident_journeys.clear()
            self._bindings.clear()
            self._emb_cache.clear()
            self._match_votes.clear()
            self._last_lock.clear()
            self.hub = HandoffHub(
                self.zones.topology,
                similarity_threshold=self.hub.similarity_threshold,
                min_gap=self.hub.min_gap,
                max_gap=self.hub.max_gap,
                ttl=self.embedding_ttl,
            )
            self.blurrer = FaceBlurrer()
            for rt in self.cameras.values():
                rt.buffer.clear()
                rt.captures.clear()
                rt.last_tracks = []
                rt.fps = 0.0
                rt.status = "idle"
                rt.jpeg = None
                rt.jpeg_ts = 0.0
        self.store.clear()
        self._clear_clips()
        self.mode = "idle"
        self.epoch = 0.0
        self.started_at = 0.0
        self.bus.publish("reset", {"stats": self.store.stats().model_dump()})
        self.bus.publish("system", self.status().model_dump())
        return {"status": "reset", "detail": "State, incidents, clips and Re-ID vectors cleared"}

    def _clear_clips(self) -> None:
        clips_dir = self.media.clips_dir
        for name in os.listdir(clips_dir):
            path = os.path.join(clips_dir, name)
            try:
                if os.path.isfile(path):
                    os.remove(path)
                elif os.path.isdir(path):
                    shutil.rmtree(path)
            except OSError:
                log.warning("could not remove clip artifact %s", path)

    def _ensure_ticker(self) -> None:
        if self._ticker_thread and self._ticker_thread.is_alive():
            return
        self._ticker_thread = threading.Thread(target=self._ticker, name="safeaisle-ticker",
                                               daemon=True)
        self._ticker_thread.start()

    def _spawn_camera(self, cam_id: str) -> None:
        rt = self.cameras[cam_id]
        if rt.thread and rt.thread.is_alive():
            return
        rt.thread = threading.Thread(target=self._camera_loop, args=(cam_id,),
                                     name=f"safeaisle-{cam_id}", daemon=True)
        rt.thread.start()

    # ------------------------------------------------------------------ production mode
    def add_rtsp_camera(self, camera_id: str, rtsp_url: str, name: str = "",
                        location: str = "", zones: Optional[list[dict]] = None) -> dict:
        if camera_id in self.cameras:
            raise ValueError(f"camera {camera_id} already exists")
        index = len(self.cameras)
        node_x = 120 + (index % 5) * 190
        node_y = 520 - (index // 5) * 120
        cfg = {
            "id": camera_id,
            "name": name or f"RTSP {camera_id}",
            "location": location or "Live stream",
            "video": rtsp_url,
            "detector": "auto",
            "node": {"x": float(min(node_x, 940)), "y": float(max(node_y, 60))},
            "map_area": {"x": float(min(node_x - 40, 900)), "y": float(max(node_y - 90, 40)),
                         "w": 180.0, "h": 130.0},
            "zones": zones or [],
        }
        self.config.setdefault("cameras", []).append(cfg)
        self.zones.cameras[camera_id] = cfg
        self.zones._polys[camera_id] = [
            (z, np.array(z["polygon"], dtype=np.float32)) for z in cfg["zones"]
        ]
        # ad-hoc cameras are meshed with every existing camera; edit zones.json
        # for a real adjacency graph
        neighbours = [cid for cid in self.cameras]
        self.zones.topology[camera_id] = neighbours
        for cid in neighbours:
            self.zones.topology.setdefault(cid, [])
            if camera_id not in self.zones.topology[cid]:
                self.zones.topology[cid].append(camera_id)
        self.hub.topology = {k: list(v) for k, v in self.zones.topology.items()}

        rt = CameraRuntime(cfg=cfg, mode="live")
        rt.source = FrameSource(rtsp_url, loop=False, target_fps=15)
        if rt.source.cap is None:
            raise ValueError(f"could not open stream {rtsp_url}")
        rt.detector, rt.detector_name = build_detector("auto")
        rt.tracker, rt.tracker_name = build_tracker(frame_rate=15)
        rt.status = "connecting"
        self.cameras[camera_id] = rt
        self._stop.clear()
        self._ensure_ticker()
        self._spawn_camera(camera_id)
        self.bus.publish("system", self.status().model_dump())
        return {"status": "added", "camera": camera_id, "detector": rt.detector_name}

    def remove_camera(self, camera_id: str) -> bool:
        rt = self.cameras.get(camera_id)
        if rt is None or rt.mode == "demo":
            return False
        rt.status = "stopped"
        if rt.source:
            rt.source.release()
        self.cameras.pop(camera_id, None)
        self.zones.cameras.pop(camera_id, None)
        self.zones._polys.pop(camera_id, None)
        for neighbours in self.zones.topology.values():
            if camera_id in neighbours:
                neighbours.remove(camera_id)
        self.zones.topology.pop(camera_id, None)
        self.bus.publish("system", self.status().model_dump())
        return True

    # ------------------------------------------------------------------ camera loop
    def _camera_loop(self, cam_id: str) -> None:
        rt = self.cameras[cam_id]
        log.info("camera %s loop started (%s)", cam_id, rt.detector_name)
        while not self._stop.is_set():
            if not (self.running or rt.mode == "live"):
                time.sleep(0.08)
                continue
            frame = self._next_frame(rt)
            if frame is None:
                if rt.source is not None and getattr(rt.source, "ahead", False):
                    time.sleep(0.004)
                    continue
                rt.status = "reconnecting"
                time.sleep(0.4)
                if rt.source and not rt.source.is_live:
                    rt.source.reopen()
                continue
            started = time.perf_counter()
            try:
                self._process_frame(rt, frame)
                elapsed = time.perf_counter() - started
                mono = time.monotonic()
                delta = mono - rt.last_frame_mono if rt.last_frame_mono else 0.0
                rt.last_frame_mono = mono
                if delta > 1e-3:
                    inst_fps = 1.0 / delta
                    rt.fps = inst_fps if rt.fps == 0 else rt.fps * 0.9 + inst_fps * 0.1
                rt.inference_ms = elapsed * 1000.0
                rt.status = "live"
            except Exception as exc:  # noqa: BLE001 - keep the camera alive
                log.exception("camera %s failed: %s", cam_id, exc)
                rt.status = "error"
                rt.error = str(exc)
                time.sleep(0.4)
        log.info("camera %s loop stopped", cam_id)

    def _next_frame(self, rt: CameraRuntime) -> Optional[np.ndarray]:
        if rt.source is None:
            return None
        if rt.mode == "demo" and rt.source.frame_count > 0 and rt.source.duration > 0:
            elapsed = time.monotonic() - self.epoch
            target = int((elapsed % rt.source.duration) * rt.source.fps)
            return rt.source.read_index(target)
        return rt.source.read(pace=True)

    def _process_frame(self, rt: CameraRuntime, frame: np.ndarray) -> None:
        cam_id = rt.camera_id
        rt.frame_shape = frame.shape[:2]
        detections = rt.detector.detect(frame)
        tracks: list[Track] = rt.tracker.update(detections, frame)

        # privacy first: faces are destroyed before anything else touches the frame
        self.blurrer.blur(frame, [t.bbox for t in tracks])

        now = time.time()
        pings: list[dict] = []
        for track in tracks:
            ping = self._process_track(cam_id, track, frame, now)
            if ping:
                pings.append(ping)
        rt.last_tracks = pings

        overlay = self._render(rt, frame, tracks, pings)
        ok, encoded = cv2.imencode(".jpg", overlay, [cv2.IMWRITE_JPEG_QUALITY, 76])
        if ok:
            jpeg = encoded.tobytes()
            rt.publish_frame(jpeg)
            rt.buffer.append(jpeg)
            self._feed_captures(rt, jpeg)

    # ------------------------------------------------------------------ per track logic
    def _process_track(self, cam_id: str, track: Track, frame: np.ndarray, now: float) -> dict:
        h, w = frame.shape[:2]
        foot = track.foot
        zone = self.zones.zone_at(cam_id, foot, (h, w))
        nx = float(min(max(foot[0] / w, 0.0), 1.0))
        ny = float(min(max(foot[1] / h, 0.0), 1.0))
        key = (cam_id, track.track_id)

        incident: Optional[ActiveIncident] = None
        incident_id = self._bindings.get(key)
        if incident_id:
            incident = self.store.get(incident_id)

        if incident is not None and not incident.is_open:
            return self._ping(cam_id, track, incident, nx, ny, zone)
        # a track that is coasting (no detection for a moment) must not move the
        # incident position or add breadcrumbs - another camera owns it now
        if incident is not None and (now - track.last_seen_ts) > 0.35:
            return self._ping(cam_id, track, incident, nx, ny, zone)

        vector = self._embedding(cam_id, track, frame, now,
                                 max_age=0.3 if incident is None else 1.2)

        if incident is None:
            match = self.hub.match(cam_id, vector, now)
            candidate = self.store.get(match.incident_id) if match is not None else None
            if candidate is not None and candidate.is_open:
                # require a few consecutive confirmations: one bad crop must
                # never re-identify an innocent shopper as a suspect
                previous = self._match_votes.get(key)
                votes = previous[1] + 1 if previous and previous[0] == match.incident_id else 1
                self._match_votes[key] = (match.incident_id, votes, match.similarity)
                if votes >= self.match_confirm_frames:
                    incident = candidate
                    self._match_votes.pop(key, None)
                    self._bind_incident(cam_id, track, incident, match, zone, now, nx, ny, vector)
            else:
                self._match_votes.pop(key, None)

        if incident is not None:
            journey = self._incident_journeys.setdefault(
                incident.incident_id, Journey(created_ts=incident.created_at))
            self._update_incident_position(incident, cam_id, track, zone, nx, ny, now)
        else:
            journey = self._local_journeys.get(key)
            if journey is None:
                journey = Journey(created_ts=track.first_seen_ts)
                self._local_journeys[key] = journey

        events = self.rules.evaluate(journey, cam_id, zone, now,
                                     track_age_seconds=max(0.0, now - track.first_seen_ts))
        if events:
            if incident is None:
                incident = self._create_incident(cam_id, track, zone, events[0], journey, frame,
                                                 now, nx, ny, vector)
            for event in events:
                if incident is None or not incident.is_open:
                    break
                self._apply_event(incident, journey, event, cam_id, track, zone, frame, now, nx, ny)
        elif incident is not None:
            self._maybe_refresh(incident, journey, cam_id, zone, nx, ny, now)

        return self._ping(cam_id, track, incident, nx, ny, zone)

    def _ping(self, cam_id: str, track: Track, incident: Optional[ActiveIncident],
              nx: float, ny: float, zone: Optional[dict]) -> dict:
        return {
            "camera_id": cam_id,
            "track_id": track.track_id,
            "incident_id": incident.incident_id if incident else None,
            "status": incident.status if incident else None,
            "x": round(nx, 4),
            "y": round(ny, 4),
            "zone_id": zone["id"] if zone else None,
            "conf": round(float(track.conf), 2),
        }

    def _embedding(self, cam_id: str, track: Track, frame: np.ndarray, now: float,
                   max_age: float = 1.2) -> np.ndarray:
        key = (cam_id, track.track_id)
        cached = self._emb_cache.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]
        vector = self.embedder.embed(frame, track.bbox)
        if vector is None:
            if cached:
                return cached[1]
            return np.zeros(self.embedder.dim, dtype=np.float32)
        self._emb_cache[key] = (now, vector)
        return vector

    # ------------------------------------------------------------------ incidents
    def _create_incident(self, cam_id: str, track: Track, zone: Optional[dict], event: RuleEvent,
                         journey: Journey, frame: np.ndarray, now: float, nx: float, ny: float,
                         vector: np.ndarray) -> ActiveIncident:
        cam_cfg = self.zones.camera(cam_id) or {"name": cam_id}
        incident_id, global_id = self.store.next_id()
        fingerprint = self.hub.fingerprint(vector)
        breadcrumb = Breadcrumb(
            camera_id=cam_id, camera_name=cam_cfg.get("name", cam_id),
            zone_id=zone["id"] if zone else None, zone_label=zone["label"] if zone else None,
            x=nx, y=ny, ts=now, iso=iso(now), kind="created",
        )
        incident = ActiveIncident(
            incident_id=incident_id,
            global_id=global_id,
            status="ACTIVE_TRACKING",
            trigger_type=event.rule,
            triggers=[event.rule],
            camera_id=cam_id,
            camera_name=cam_cfg.get("name", cam_id),
            zone_id=zone["id"] if zone else None,
            zone_label=zone["label"] if zone else None,
            created_at=now,
            created_iso=iso(now),
            updated_at=now,
            risk_score=risk_score(journey, 1, False, event.dwell_seconds),
            confidence=event.confidence,
            detail=event.detail,
            breadcrumb_trail=[breadcrumb],
            local_tracks={cam_id: track.track_id},
            embedding=EmbeddingMeta(
                dim=int(vector.shape[0]), fingerprint=fingerprint, backend=self.embedder_name,
                created_at=now, expires_at=now + self.embedding_ttl,
            ),
            journey=journey.as_dict(),
            last_position=Position(camera_id=cam_id, x=nx, y=ny),
            dwell_seconds=round(event.dwell_seconds, 1),
        )
        self.store.add(incident)
        self._incident_journeys[incident_id] = journey
        self._bindings[(cam_id, track.track_id)] = incident_id
        self._local_journeys.pop((cam_id, track.track_id), None)

        self._publish_lock(incident, cam_id, vector, now)
        snapshot_name = incident_id
        incident.snapshot_url = self._save_snapshot(frame, cam_id, track, event.rule, snapshot_name)
        rt = self.cameras.get(cam_id)
        if rt is not None:
            self._start_capture(rt, incident_id, incident_id, "created")
        self.events_total += 1
        self.bus.publish("incident_created", {
            "incident": incident.model_dump(),
            "stats": self.store.stats().model_dump(),
            "rule_label": RULE_LABELS.get(event.rule, event.rule),
        })
        log.info("incident %s created on %s (%s)", incident_id, cam_id, event.rule)
        return incident

    def _apply_event(self, incident: ActiveIncident, journey: Journey, event: RuleEvent,
                     cam_id: str, track: Track, zone: Optional[dict], frame: np.ndarray,
                     now: float, nx: float, ny: float) -> None:
        if event.rule not in incident.triggers:
            incident.triggers.append(event.rule)
        incident.journey = journey.as_dict()
        incident.dwell_seconds = round(max(incident.dwell_seconds, event.dwell_seconds), 1)
        incident.confidence = round(max(incident.confidence, event.confidence), 2)
        if event.kind != "escalate" or incident.status != "ACTIVE_TRACKING":
            incident.risk_score = max(incident.risk_score,
                                      risk_score(journey, len(incident.triggers), False,
                                                 event.dwell_seconds))
            self.store.touch(incident)
            return

        # --- escalation -------------------------------------------------
        incident.status = "ESCALATED"
        incident.escalated_at = now
        incident.escalation_reason = event.detail
        incident.camera_id = cam_id
        incident.camera_name = (self.zones.camera(cam_id) or {}).get("name", cam_id)
        incident.zone_id = zone["id"] if zone else incident.zone_id
        incident.zone_label = zone["label"] if zone else incident.zone_label
        incident.risk_score = risk_score(journey, len(incident.triggers), True, event.dwell_seconds)
        incident.escalation_snapshot_url = self._save_snapshot(
            frame, cam_id, track, event.rule, f"{incident.incident_id}_escalated")
        rt = self.cameras.get(cam_id)
        if rt is not None:
            self._start_capture(rt, incident.incident_id, f"{incident.incident_id}_escalated",
                                "escalated")
        self.store.touch(incident)
        self.events_total += 1
        self.bus.publish("incident_escalated", {
            "incident": incident.model_dump(),
            "stats": self.store.stats().model_dump(),
            "reason": event.detail,
        })
        log.info("incident %s ESCALATED on %s (%s)", incident.incident_id, cam_id, event.rule)

    def _maybe_refresh(self, incident: ActiveIncident, journey: Journey, cam_id: str,
                       zone: Optional[dict], nx: float, ny: float, now: float) -> None:
        """Keep breadcrumbs/position fresh without spamming the socket."""
        trail = incident.breadcrumb_trail
        last = trail[-1] if trail else None
        since = (now - last.ts) if last else 1e9
        zone_changed = bool(last) and (last.zone_id != (zone["id"] if zone else None)
                                       or last.camera_id != cam_id)
        if zone_changed and since < 1.2:
            return
        if not zone_changed and since < 2.5:
            return
        cam_cfg = self.zones.camera(cam_id) or {"name": cam_id}
        trail.append(Breadcrumb(
            camera_id=cam_id, camera_name=cam_cfg.get("name", cam_id),
            zone_id=zone["id"] if zone else None, zone_label=zone["label"] if zone else None,
            x=nx, y=ny, ts=now, iso=iso(now), kind="zone_change" if zone_changed else "track",
        ))
        del trail[:-30]
        incident.zone_id = zone["id"] if zone else incident.zone_id
        incident.zone_label = zone["label"] if zone else incident.zone_label
        incident.last_position = Position(camera_id=cam_id, x=nx, y=ny)
        incident.journey = journey.as_dict()
        self.store.touch(incident)
        self.bus.publish("incident_updated", {"incident": incident.model_dump(),
                                              "stats": self.store.stats().model_dump()})

    def _update_incident_position(self, incident: ActiveIncident, cam_id: str, track: Track,
                                  zone: Optional[dict], nx: float, ny: float, now: float) -> None:
        incident.last_position = Position(camera_id=cam_id, x=nx, y=ny)
        incident.local_tracks[cam_id] = track.track_id
        incident.camera_name = (self.zones.camera(cam_id) or {}).get("name", incident.camera_name)
        if zone and incident.zone_id != zone["id"]:
            incident.zone_id = zone["id"]
            incident.zone_label = zone["label"]
        incident.camera_id = cam_id
        incident.updated_at = now

    def _bind_incident(self, cam_id: str, track: Track, incident: ActiveIncident,
                       match, zone: Optional[dict], now: float, nx: float, ny: float,
                       vector: np.ndarray) -> None:
        key = (cam_id, track.track_id)
        self._bindings[key] = incident.incident_id
        local = self._local_journeys.pop(key, None)
        journey = self._incident_journeys.setdefault(
            incident.incident_id, Journey(created_ts=incident.created_at))
        if local is not None:
            journey.merge(local)
        incident.local_tracks[cam_id] = track.track_id
        cam_cfg = self.zones.camera(cam_id) or {"name": cam_id}
        incident.handoff_events.append(HandoffEvent(
            from_camera=match.source_camera, to_camera=cam_id,
            similarity=round(match.similarity, 3),
            latency_seconds=round(match.latency_seconds, 1),
            hop=match.hop + 1, ts=now, iso=iso(now),
        ))
        incident.breadcrumb_trail.append(Breadcrumb(
            camera_id=cam_id, camera_name=cam_cfg.get("name", cam_id),
            zone_id=zone["id"] if zone else None, zone_label=zone["label"] if zone else None,
            x=nx, y=ny, ts=now, iso=iso(now), kind="handoff",
            similarity=round(match.similarity, 3),
        ))
        del incident.breadcrumb_trail[:-30]
        incident.camera_id = cam_id
        incident.camera_name = cam_cfg.get("name", cam_id)
        incident.journey = journey.as_dict()
        self.store.touch(incident)
        # the receiving camera re-broadcasts a fresh vector to its own neighbours
        self._publish_lock(incident, cam_id, vector, now, hop=match.hop + 1)
        self.bus.publish("handoff", {
            "incident_id": incident.incident_id,
            "from_camera": match.source_camera,
            "to_camera": cam_id,
            "similarity": round(match.similarity, 3),
            "latency_seconds": round(match.latency_seconds, 1),
            "hop": match.hop + 1,
            "incident": incident.model_dump(),
            "stats": self.store.stats().model_dump(),
        })
        log.info("handoff %s: %s -> %s sim=%.3f (%.1fs)", incident.incident_id,
                 match.source_camera, cam_id, match.similarity, match.latency_seconds)

    def _publish_lock(self, incident: ActiveIncident, cam_id: str, vector: np.ndarray,
                      now: float, hop: int = 1) -> None:
        if vector is None or not np.any(vector):
            return
        targets = self.hub.publish(incident.incident_id, cam_id, vector, hop=hop, now=now)
        self._last_lock[incident.incident_id] = now
        if targets:
            self.bus.publish("reid_broadcast", {
                "incident_id": incident.incident_id,
                "camera_id": cam_id,
                "targets": targets,
                "fingerprint": self.hub.fingerprint(vector),
                "dim": int(vector.shape[0]),
                "backend": self.embedder_name,
            })

    # ------------------------------------------------------------------ media
    def _save_snapshot(self, frame: np.ndarray, cam_id: str, track: Track, rule: str,
                       name: str) -> Optional[str]:
        view = frame.copy()
        h, w = view.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in track.bbox]
        cv2.rectangle(view, (x1, y1), (x2, y2), STATUS_COLORS["ESCALATED"], 2, cv2.LINE_AA)
        cam_cfg = self.zones.camera(cam_id) or {"name": cam_id}
        banner = f"{cam_cfg.get('name', cam_id)}  |  {RULE_LABELS.get(rule, rule)}"
        cv2.rectangle(view, (0, 0), (w, 30), (20, 22, 26), -1)
        cv2.putText(view, banner, (10, 21), FONT, 0.5, (240, 240, 240), 1, cv2.LINE_AA)
        return self.media.save_snapshot(view, name)

    def _start_capture(self, rt: CameraRuntime, incident_id: str, name: str, kind: str) -> None:
        fps = self.clip_fps
        pre_roll = int(self.pre_roll * fps)
        frames = list(rt.buffer)[-pre_roll:] if pre_roll else []
        capture = ClipCapture(incident_id=incident_id, name=name, kind=kind, frames=frames,
                              target=int(self.clip_seconds * fps), fps=fps)
        rt.captures.append(capture)

    def _feed_captures(self, rt: CameraRuntime, jpeg: bytes) -> None:
        finished: list[ClipCapture] = []
        for capture in rt.captures:
            capture.frames.append(jpeg)
            if len(capture.frames) >= capture.target:
                finished.append(capture)
        for capture in finished:
            rt.captures.remove(capture)
            threading.Thread(target=self._write_clip, args=(capture,), daemon=True).start()

    def _write_clip(self, capture: ClipCapture) -> None:
        frames = []
        for jpeg in capture.frames:
            frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if frame is not None:
                frames.append(frame)
        url = self.media.save_clip(frames, capture.name, fps=capture.fps)
        incident = self.store.get(capture.incident_id)
        if incident is None:
            return
        if capture.kind == "created":
            incident.clip_url = url
            incident.clip_status = "ready" if url else "unavailable"
        else:
            incident.escalation_clip_url = url
        self.store.touch(incident)
        self.bus.publish("incident_updated", {"incident": incident.model_dump(),
                                              "stats": self.store.stats().model_dump(),
                                              "clip": {"kind": capture.kind, "url": url}})

    # ------------------------------------------------------------------ rendering
    def _render(self, rt: CameraRuntime, frame: np.ndarray, tracks: list[Track],
                pings: list[dict]) -> np.ndarray:
        view = frame
        h, w = view.shape[:2]
        cam_cfg = rt.cfg
        by_track = {p["track_id"]: p for p in pings}

        # zones
        overlay = view.copy()
        for zone in cam_cfg.get("zones", []):
            poly = np.array([[int(x * w), int(y * h)] for x, y in zone["polygon"]], dtype=np.int32)
            color = hex_to_bgr(zone.get("color", "#94a3b8"))
            cv2.fillPoly(overlay, [poly], color)
            cv2.polylines(view, [poly], True, color, 2, cv2.LINE_AA)
            top = poly[np.argmin(poly[:, 1])]
            label = zone["label"].upper()
            (tw, th), _ = cv2.getTextSize(label, FONT, 0.4, 1)
            cv2.rectangle(view, (int(top[0]), int(top[1]) - th - 6),
                          (int(top[0]) + tw + 8, int(top[1]) + 2), (18, 20, 24), -1)
            cv2.putText(view, label, (int(top[0]) + 4, int(top[1]) - 3), FONT, 0.4, color, 1,
                        cv2.LINE_AA)
        cv2.addWeighted(overlay, 0.10, view, 0.90, 0, view)

        # breadcrumb trails for bound incidents
        for ping in pings:
            if not ping.get("incident_id"):
                continue
            incident = self.store.get(ping["incident_id"])
            if incident is None:
                continue
            points = [(b.x, b.y) for b in incident.breadcrumb_trail if b.camera_id == rt.camera_id]
            for i in range(1, len(points)):
                alpha = 0.25 + 0.6 * (i / max(len(points), 1))
                color = STATUS_COLORS.get(incident.status, NEUTRAL_TRACK)
                cv2.line(view, (int(points[i - 1][0] * w), int(points[i - 1][1] * h)),
                         (int(points[i][0] * w), int(points[i][1] * h)),
                         tuple(int(c * alpha) for c in color), 2, cv2.LINE_AA)

        # tracks
        for track in tracks:
            ping = by_track.get(track.track_id)
            status = ping["status"] if ping and ping["status"] else None
            color = STATUS_COLORS.get(status, NEUTRAL_TRACK)
            x1, y1, x2, y2 = [int(v) for v in track.bbox]
            cv2.rectangle(view, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)
            label = f"T{track.track_id} {track.conf:.2f}"
            if ping and ping.get("incident_id"):
                label = f"{ping['incident_id']}  T{track.track_id}"
            (tw, th), _ = cv2.getTextSize(label, FONT, 0.42, 1)
            cv2.rectangle(view, (x1, max(0, y1 - th - 8)), (x1 + tw + 10, y1), color, -1)
            cv2.putText(view, label, (x1 + 5, max(12, y1 - 5)), FONT, 0.42, (16, 18, 22), 1,
                        cv2.LINE_AA)
            # head blur marker
            hx1 = int(x1 + (x2 - x1) * 0.18)
            hx2 = int(x2 - (x2 - x1) * 0.18)
            hy1 = y1
            hy2 = int(y1 + (y2 - y1) * 0.26)
            cv2.rectangle(view, (hx1, hy1), (hx2, hy2), (40, 200, 120), 1, cv2.LINE_AA)

        escalated = any(p.get("status") == "ESCALATED" for p in pings)
        if escalated:
            pulse = 0.45 + 0.55 * abs(np.sin(time.time() * 3.0))
            cv2.rectangle(view, (0, 0), (w - 1, h - 1),
                          tuple(int(c * pulse) for c in STATUS_COLORS["ESCALATED"]), 6)

        # HUD
        cv2.rectangle(view, (0, 0), (w, 30), (18, 20, 24), -1)
        cv2.putText(view, f"{cam_cfg['id']}  {cam_cfg['name']}", (10, 20), FONT, 0.46,
                    (238, 238, 238), 1, cv2.LINE_AA)
        mode = "DEMO" if rt.mode == "demo" else "LIVE"
        info = f"{mode} | {rt.fps:4.1f} fps | {rt.detector_name}/{rt.tracker_name} | tracks {len(tracks)}"
        (iw, _), _ = cv2.getTextSize(info, FONT, 0.4, 1)
        cv2.putText(view, info, (w - iw - 10, 20), FONT, 0.4, (150, 200, 230), 1, cv2.LINE_AA)
        stamp = time.strftime("%H:%M:%S")
        (sw, _), _ = cv2.getTextSize(stamp, FONT, 0.4, 1)
        cv2.putText(view, stamp, (w - sw - 10, h - 10), FONT, 0.4, (200, 204, 208), 1, cv2.LINE_AA)
        privacy = "FACES BLURRED - NO FACIAL RECOGNITION"
        cv2.putText(view, privacy, (10, h - 10), FONT, 0.4, (120, 220, 160), 1, cv2.LINE_AA)
        return view

    # ------------------------------------------------------------------ ticker
    def _ticker(self) -> None:
        while not self._stop.is_set():
            time.sleep(0.35)
            now = time.time()
            tracks: list[dict] = []
            for rt in self.cameras.values():
                tracks.extend(rt.last_tracks)
            self._tracks_snapshot = tracks
            if self.bus.clients:
                self.bus.publish("track_update", {
                    "tracks": tracks,
                    "stats": self.store.stats().model_dump(),
                    "demo_running": self.running and self.mode == "demo",
                    "mode": self.mode,
                })
            if now - self._last_housekeeping > 2.0:
                self._last_housekeeping = now
                self._housekeeping(now)
            if now - self._last_status_push > 5.0:
                self._last_status_push = now
                if self.bus.clients:
                    self.bus.publish("system", self.status().model_dump())

    def _housekeeping(self, now: float) -> None:
        self.hub.purge(now)
        expired = self.store.purge_expired(now)
        for incident in expired:
            self.hub.revoke(incident.incident_id)
            self.bus.publish("incident_expired", {
                "incident_id": incident.incident_id,
                "stats": self.store.stats().model_dump(),
            })
            log.info("incident %s expired (TTL)", incident.incident_id)

        # keep the Re-ID window alive while the subject is still visible
        for incident in self.store.open_incidents():
            if now - self._last_lock.get(incident.incident_id, 0.0) < 2.5:
                continue
            ping = next((p for p in self._tracks_snapshot
                         if p.get("incident_id") == incident.incident_id), None)
            if not ping:
                continue
            cached = self._emb_cache.get((ping["camera_id"], ping["track_id"]))
            if cached and now - cached[0] < 10:
                hop = incident.handoff_events[-1].hop if incident.handoff_events else 1
                self._publish_lock(incident, ping["camera_id"], cached[1], now, hop=hop)

        stale = [k for k, (ts, _) in self._emb_cache.items() if now - ts > 15]
        for k in stale:
            self._emb_cache.pop(k, None)
        stale_local = [k for k in self._local_journeys if now - self._local_journeys[k].created_ts > 120]
        for k in stale_local:
            self._local_journeys.pop(k, None)
        open_ids = {i.incident_id for i in self.store.open_incidents()}
        for key, incident_id in list(self._bindings.items()):
            if incident_id not in open_ids and self.store.get(incident_id) is None:
                self._bindings.pop(key, None)

    # ------------------------------------------------------------------ review
    def review_incident(self, incident_id: str, action: str, reviewer: str = "Store Manager"):
        incident = self.store.review(incident_id, action, reviewer)  # type: ignore[arg-type]
        if incident is None:
            return None
        purged = self.hub.revoke(incident_id)
        if incident.embedding is not None:
            incident.embedding.status = "purged"
            incident.embedding.purged_at = time.time()
            incident.embedding.purged_reason = (
                "incident resolved by staff" if action == "CONFIRM_THREAT"
                else "incident dismissed as false alarm")
        self.events_total += 1
        self.bus.publish("incident_reviewed", {
            "incident": incident.model_dump(),
            "stats": self.store.stats().model_dump(),
            "embeddings_purged": purged,
        })
        log.info("incident %s reviewed: %s by %s", incident_id, action, reviewer)
        return incident

    # ------------------------------------------------------------------ read models
    def camera_infos(self) -> list[CameraInfo]:
        infos: list[CameraInfo] = []
        for cam_id, rt in self.cameras.items():
            cfg = rt.cfg
            infos.append(CameraInfo(
                id=cam_id,
                name=cfg.get("name", cam_id),
                location=cfg.get("location", ""),
                status=rt.status,
                mode=rt.mode,
                source=cfg.get("video", ""),
                detector=rt.detector_name,
                tracker=rt.tracker_name,
                fps=round(rt.fps, 1),
                inference_ms=round(rt.inference_ms, 1),
                node=cfg.get("node", {"x": 0, "y": 0}),
                map_area=cfg.get("map_area", {"x": 0, "y": 0, "w": 100, "h": 100}),
                zones=[ZoneSpec(**z) for z in cfg.get("zones", [])],
                tracks=len(rt.last_tracks),
            ))
        return infos

    def status(self) -> SystemStatus:
        return SystemStatus(
            demo_running=self.running and self.mode == "demo",
            mode=self.mode,
            store=self.zones.store.get("name", ""),
            uptime_seconds=round(time.time() - self.started_at, 1) if self.started_at else 0.0,
            cameras=self.camera_infos(),
            stats=self.store.stats(),
            reid=self.hub.stats(),
            privacy=self.blurrer.stats(),
            thresholds=self.thresholds,
            topology=self.zones.topology,
        )

    def config_payload(self) -> dict:
        return {
            "store": self.zones.store,
            "thresholds": self.thresholds,
            "topology": self.zones.topology,
            "cameras": [self.cameras[c].cfg for c in self.cameras],
            "privacy": PRIVACY_MANIFEST,
            "reid": {"embedder": self.embedder_name, "dim": self.embedder.dim,
                     **self.hub.stats()},
            "rules": [
                {"id": "LOITERING", "label": RULE_LABELS["LOITERING"],
                 "detail": f"dwell > {self.thresholds.get('loiter_seconds', 8)}s in high-value aisle"},
                {"id": "BYPASS_CHECKOUT", "label": RULE_LABELS["BYPASS_CHECKOUT"],
                 "detail": "merchandise reaches an exit gate without crossing checkout"},
                {"id": "UNAUTHORIZED_ZONE", "label": RULE_LABELS["UNAUTHORIZED_ZONE"],
                 "detail": "person enters a staff-only zone"},
            ],
        }

    def frame_for_stream(self, camera_id: str, last_ts: float, timeout: float = 1.0):
        rt = self.cameras.get(camera_id)
        if rt is None:
            return None, last_ts
        return rt.wait_frame(last_ts, timeout)
