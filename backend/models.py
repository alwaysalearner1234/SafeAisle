"""Pydantic models shared by the API, the WebSocket feed and the engine."""

from __future__ import annotations

import time
from typing import Literal, Optional

from pydantic import BaseModel, Field

IncidentStatus = Literal["ACTIVE_TRACKING", "ESCALATED", "RESOLVED", "FALSE_ALARM"]
ReviewAction = Literal["CONFIRM_THREAT", "FALSE_ALARM"]


def iso(ts: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts if ts else time.time()))


class Position(BaseModel):
    camera_id: str
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)


class Breadcrumb(BaseModel):
    camera_id: str
    camera_name: str
    zone_id: Optional[str] = None
    zone_label: Optional[str] = None
    x: float
    y: float
    ts: float
    iso: str
    kind: str = "track"
    similarity: Optional[float] = None


class HandoffEvent(BaseModel):
    from_camera: str
    to_camera: str
    similarity: float
    latency_seconds: float
    hop: int
    ts: float
    iso: str


class EmbeddingMeta(BaseModel):
    """Metadata about the ephemeral Re-ID vector - never the vector itself."""

    dim: int = 512
    fingerprint: str
    backend: str
    created_at: float
    expires_at: float
    status: Literal["active", "purged"] = "active"
    purged_at: Optional[float] = None
    purged_reason: Optional[str] = None


class Review(BaseModel):
    action: ReviewAction
    reviewer: str
    ts: float
    iso: str


class ActiveIncident(BaseModel):
    incident_id: str
    global_id: str
    status: IncidentStatus = "ACTIVE_TRACKING"
    trigger_type: str
    triggers: list[str] = Field(default_factory=list)
    camera_id: str
    camera_name: str
    zone_id: Optional[str] = None
    zone_label: Optional[str] = None
    created_at: float
    created_iso: str
    updated_at: float
    escalated_at: Optional[float] = None
    resolved_at: Optional[float] = None
    risk_score: int = 40
    confidence: float = 0.7
    detail: str = ""
    escalation_reason: Optional[str] = None
    breadcrumb_trail: list[Breadcrumb] = Field(default_factory=list)
    handoff_events: list[HandoffEvent] = Field(default_factory=list)
    snapshot_url: Optional[str] = None
    clip_url: Optional[str] = None
    escalation_snapshot_url: Optional[str] = None
    escalation_clip_url: Optional[str] = None
    local_tracks: dict[str, int] = Field(default_factory=dict)
    embedding: Optional[EmbeddingMeta] = None
    journey: dict = Field(default_factory=dict)
    review: Optional[Review] = None
    last_position: Optional[Position] = None
    dwell_seconds: float = 0.0
    clip_status: str = "capturing"

    @property
    def is_open(self) -> bool:
        return self.status in ("ACTIVE_TRACKING", "ESCALATED")


class ReviewRequest(BaseModel):
    action: ReviewAction
    reviewer: str = "Store Manager"


class ZoneSpec(BaseModel):
    id: str
    label: str
    type: str
    color: str
    polygon: list[list[float]]


class CameraNode(BaseModel):
    x: float
    y: float


class MapArea(BaseModel):
    x: float
    y: float
    w: float
    h: float


class CameraInfo(BaseModel):
    id: str
    name: str
    location: str
    status: str = "idle"
    mode: str = "demo"
    source: str = ""
    detector: str = "motion"
    tracker: str = "iou-tracker"
    fps: float = 0.0
    inference_ms: float = 0.0
    node: CameraNode
    map_area: MapArea
    zones: list[ZoneSpec] = Field(default_factory=list)
    tracks: int = 0


class IncidentStats(BaseModel):
    active: int = 0
    escalated: int = 0
    resolved: int = 0
    false_alarm: int = 0
    total: int = 0
    confirmed_threats: int = 0


class TrackPing(BaseModel):
    camera_id: str
    track_id: int
    incident_id: Optional[str] = None
    status: Optional[str] = None
    x: float
    y: float
    zone_id: Optional[str] = None


class SystemStatus(BaseModel):
    demo_running: bool = False
    mode: str = "idle"
    store: str = ""
    uptime_seconds: float = 0.0
    cameras: list[CameraInfo] = Field(default_factory=list)
    stats: IncidentStats = Field(default_factory=IncidentStats)
    reid: dict = Field(default_factory=dict)
    privacy: dict = Field(default_factory=dict)
    thresholds: dict = Field(default_factory=dict)
    topology: dict[str, list[str]] = Field(default_factory=dict)


class DemoStartResponse(BaseModel):
    status: str
    detail: str
    started_at: float
    cameras: list[str] = Field(default_factory=list)


class CameraCreate(BaseModel):
    id: str
    name: str = ""
    location: str = ""
    rtsp_url: str
    zones: Optional[list[ZoneSpec]] = None


class Event(BaseModel):
    """Envelope for every WebSocket message."""

    type: str
    ts: float = Field(default_factory=time.time)
    payload: dict = Field(default_factory=dict)
