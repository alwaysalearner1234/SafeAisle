"""Zone-based anomaly rules.

Three rules, evaluated per tracked person on every frame:

LOITERING          dwell time inside a `high_value_aisle` zone > threshold (8 s demo)
BYPASS_CHECKOUT    the person picked something up (shelf / high-value zone) and
                   reaches an `exit` gate without ever intersecting `checkout`
UNAUTHORIZED_ZONE  the person enters a `staff_only` zone

Rules never accuse anybody: they only raise a *suspicion* (ACTIVE_TRACKING) or an
*escalation* that a human must review in the dashboard.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

LOITERING = "LOITERING"
BYPASS_CHECKOUT = "BYPASS_CHECKOUT"
UNAUTHORIZED_ZONE = "UNAUTHORIZED_ZONE"

RULE_LABELS = {
    LOITERING: "Loitering in high-value aisle",
    BYPASS_CHECKOUT: "Checkout bypass",
    UNAUTHORIZED_ZONE: "Unauthorized zone entry",
}


@dataclass
class RuleEvent:
    rule: str
    kind: str  # "suspicion" | "escalate"
    zone_id: str
    zone_label: str
    zone_type: str
    detail: str
    dwell_seconds: float = 0.0
    confidence: float = 0.7

    def as_dict(self) -> dict:
        return {
            "rule": self.rule,
            "label": RULE_LABELS.get(self.rule, self.rule),
            "kind": self.kind,
            "zone_id": self.zone_id,
            "zone_label": self.zone_label,
            "zone_type": self.zone_type,
            "detail": self.detail,
            "dwell_seconds": round(self.dwell_seconds, 1),
            "confidence": self.confidence,
        }


@dataclass
class Journey:
    """What we know about one person across all cameras."""

    created_ts: float
    picked_item: bool = False
    visited_checkout: bool = False
    reached_exit: bool = False
    zones_seen: dict[str, float] = field(default_factory=dict)
    dwell: dict[str, float] = field(default_factory=dict)
    current: dict[str, Optional[str]] = field(default_factory=dict)
    fired: set[str] = field(default_factory=set)
    last_ts: dict[str, float] = field(default_factory=dict)
    cameras: list[str] = field(default_factory=list)

    def observe(self, camera_id: str, zone: Optional[dict], ts: float) -> float:
        previous_ts = self.last_ts.get(camera_id)
        dt = 0.0 if previous_ts is None else max(0.0, min(ts - previous_ts, 1.5))
        self.last_ts[camera_id] = ts
        if camera_id not in self.cameras:
            self.cameras.append(camera_id)
        key = f"{camera_id}:{zone['id']}" if zone else None
        previous = self.current.get(camera_id)
        if previous != key:
            if key:
                self.dwell[key] = 0.0
            self.current[camera_id] = key
        if zone:
            self.dwell[key] = self.dwell.get(key, 0.0) + dt
            self.zones_seen[key] = self.zones_seen.get(key, 0.0) + dt
            ztype = zone.get("type")
            if ztype in ("shelf", "high_value_aisle"):
                self.picked_item = True
            elif ztype == "checkout":
                self.visited_checkout = True
            elif ztype == "exit":
                self.reached_exit = True
        return dt

    def merge(self, other: "Journey") -> None:
        self.picked_item = self.picked_item or other.picked_item
        self.visited_checkout = self.visited_checkout or other.visited_checkout
        self.reached_exit = self.reached_exit or other.reached_exit
        self.fired |= other.fired
        for k, v in other.dwell.items():
            self.dwell[k] = max(self.dwell.get(k, 0.0), v)
        for k, v in other.zones_seen.items():
            self.zones_seen[k] = max(self.zones_seen.get(k, 0.0), v)
        for cam in other.cameras:
            if cam not in self.cameras:
                self.cameras.append(cam)
        self.last_ts.update(other.last_ts)

    def dwell_in(self, camera_id: str, zone_id: str) -> float:
        return self.dwell.get(f"{camera_id}:{zone_id}", 0.0)

    def as_dict(self) -> dict:
        return {
            "picked_item": self.picked_item,
            "visited_checkout": self.visited_checkout,
            "reached_exit": self.reached_exit,
            "cameras": list(self.cameras),
            "dwell": {k: round(v, 1) for k, v in self.dwell.items() if v > 0},
            "fired": sorted(self.fired),
        }


class ZoneMap:
    """Loads `zones.json` and answers zone-membership questions."""

    def __init__(self, config: dict):
        self.raw = config
        self.store = config.get("store", {})
        self.thresholds = config.get("thresholds", {})
        self.topology = config.get("topology", {})
        self.cameras: dict[str, dict] = {c["id"]: c for c in config.get("cameras", [])}
        self._polys: dict[str, list[tuple[dict, np.ndarray]]] = {}
        for cam_id, cam in self.cameras.items():
            self._polys[cam_id] = [
                (zone, np.array(zone["polygon"], dtype=np.float32)) for zone in cam.get("zones", [])
            ]

    # -- lookups -----------------------------------------------------------
    def camera_ids(self) -> list[str]:
        return list(self.cameras)

    def camera(self, camera_id: str) -> Optional[dict]:
        return self.cameras.get(camera_id)

    def neighbours(self, camera_id: str) -> list[str]:
        return list(self.topology.get(camera_id, []))

    def zones(self, camera_id: str) -> list[dict]:
        cam = self.cameras.get(camera_id)
        return list(cam.get("zones", [])) if cam else []

    def zone_by_id(self, camera_id: str, zone_id: str) -> Optional[dict]:
        for zone in self.zones(camera_id):
            if zone["id"] == zone_id:
                return zone
        return None

    def zone_at(self, camera_id: str, point_px: tuple[float, float],
                shape: tuple[int, int]) -> Optional[dict]:
        """Zone containing a normalised point (ground-contact point of a person)."""
        h, w = shape[:2]
        x = float(point_px[0]) / max(w, 1)
        y = float(point_px[1]) / max(h, 1)
        best = None
        for zone, poly in self._polys.get(camera_id, []):
            if cv2.pointPolygonTest(poly, (x, y), False) >= 0:
                if best is None or _polygon_area(poly) < _polygon_area(best[1]):
                    best = (zone, poly)
        return best[0] if best else None

    def thresholds_for(self, camera_id: str) -> dict:
        return self.thresholds


def _polygon_area(poly: np.ndarray) -> float:
    x = poly[:, 0]
    y = poly[:, 1]
    return abs(float(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2.0)


class RuleEngine:
    """Stateless rule evaluation over a Journey."""

    def __init__(self, zones: ZoneMap):
        self.zones = zones
        self.loiter_seconds = float(zones.thresholds.get("loiter_seconds", 8))
        self.loiter_min_track = float(zones.thresholds.get("loiter_min_track_seconds", 1.5))

    def evaluate(self, journey: Journey, camera_id: str, zone: Optional[dict], ts: float,
                 track_age_seconds: float = 0.0) -> list[RuleEvent]:
        events: list[RuleEvent] = []
        if zone is None:
            journey.observe(camera_id, None, ts)
            return events

        journey.observe(camera_id, zone, ts)
        ztype = zone.get("type")
        key = f"{camera_id}:{zone['id']}"
        dwell = journey.dwell.get(key, 0.0)

        if ztype == "high_value_aisle" and LOITERING not in journey.fired:
            if dwell >= self.loiter_seconds and track_age_seconds >= self.loiter_min_track:
                journey.fired.add(LOITERING)
                events.append(RuleEvent(
                    rule=LOITERING, kind="suspicion", zone_id=zone["id"],
                    zone_label=zone["label"], zone_type=ztype,
                    detail=(f"Person lingered {dwell:.1f}s in {zone['label']} "
                            f"(threshold {self.loiter_seconds:.0f}s)"),
                    dwell_seconds=dwell,
                    confidence=min(0.95, 0.6 + dwell / (self.loiter_seconds * 4)),
                ))

        if ztype == "staff_only" and UNAUTHORIZED_ZONE not in journey.fired:
            journey.fired.add(UNAUTHORIZED_ZONE)
            events.append(RuleEvent(
                rule=UNAUTHORIZED_ZONE, kind="escalate", zone_id=zone["id"],
                zone_label=zone["label"], zone_type=ztype,
                detail=f"Person entered restricted zone '{zone['label']}'",
                dwell_seconds=dwell, confidence=0.9,
            ))

        if (ztype == "transit" and journey.picked_item and not journey.visited_checkout
                and BYPASS_CHECKOUT not in journey.fired):
            journey.fired.add(BYPASS_CHECKOUT)
            events.append(RuleEvent(
                rule=BYPASS_CHECKOUT, kind="suspicion", zone_id=zone["id"],
                zone_label=zone["label"], zone_type=ztype,
                detail="Person carrying merchandise moving away from the checkout lanes",
                dwell_seconds=dwell, confidence=0.65,
            ))

        if ztype == "exit" and journey.picked_item and not journey.visited_checkout:
            events.append(RuleEvent(
                rule=BYPASS_CHECKOUT, kind="escalate", zone_id=zone["id"],
                zone_label=zone["label"], zone_type=ztype,
                detail="Reached the exit gate without crossing any checkout lane",
                dwell_seconds=dwell, confidence=0.93,
            ))
        return events


def risk_score(journey: Journey, trigger_count: int, escalated: bool, dwell_seconds: float) -> int:
    """Simple, explainable 0-100 risk score for the queue ordering."""
    score = 22.0
    score += min(30.0, dwell_seconds * 1.5)
    score += 14.0 * max(0, trigger_count - 1)
    if journey.visited_checkout:
        score -= 25.0
    if journey.reached_exit and not journey.visited_checkout and journey.picked_item:
        score += 30.0
    if escalated:
        score += 15.0
    return int(max(0, min(99, round(score))))


def bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
