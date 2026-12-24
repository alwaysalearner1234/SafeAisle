"""SafeAisle smoke tests - fast checks of the pipeline invariants.

Run with:  python -m tests.smoke_test            (fast, ~5 s)
           python -m tests.smoke_test --e2e      (also runs 22 s of the demo engine)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cv_pipeline.anomaly_rules import (BYPASS_CHECKOUT, LOITERING, UNAUTHORIZED_ZONE, Journey,
                                       RuleEngine, ZoneMap, risk_score)
from cv_pipeline.privacy import BlurredMediaStore, FaceBlurrer
from cv_pipeline.reid_handoff import AppearanceEmbedder, HandoffHub, VectorIndex
from cv_pipeline.video_io import VideoWriter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZONES = os.path.join(ROOT, "cv_pipeline", "zones.json")

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def load_zones() -> ZoneMap:
    with open(ZONES, encoding="utf-8") as fh:
        return ZoneMap(json.load(fh))


# ---------------------------------------------------------------------------
def test_zones() -> None:
    zones = load_zones()
    zone = zones.zone_at("CAM_01", (480, 470), (540, 960))
    check("zone lookup: aisle centre", zone is not None and zone["id"] == "high_value_aisle",
          str(zone and zone["id"]))
    zone = zones.zone_at("CAM_01", (100, 60), (540, 960))
    check("zone lookup: staff door", zone is not None and zone["type"] == "staff_only")
    check("zone lookup: empty area", zones.zone_at("CAM_02", (480, 20), (540, 960)) is None)
    check("topology: CAM_02 neighbours", set(zones.neighbours("CAM_02")) == {"CAM_01", "CAM_03"})


def test_rules() -> None:
    zones = load_zones()
    engine = RuleEngine(zones)
    aisle = zones.zone_by_id("CAM_01", "high_value_aisle")
    staff = zones.zone_by_id("CAM_01", "staff_only_zone")
    transit = zones.zone_by_id("CAM_02", "corridor")
    checkout = zones.zone_by_id("CAM_02", "checkout_zone")
    exit_zone = zones.zone_by_id("CAM_02", "exit_gate")

    journey = Journey(created_ts=0.0)
    fired = []
    t = 0.0
    for _ in range(int(12 * 15)):
        t += 1 / 15
        fired += [e for e in engine.evaluate(journey, "CAM_01", aisle, t, track_age_seconds=5.0)
                  if e.rule == LOITERING]
    check("rule: loitering fires once after 8 s", len(fired) == 1 and fired[0].kind == "suspicion",
          f"{len(fired)} events")

    journey = Journey(created_ts=0.0)
    events = engine.evaluate(journey, "CAM_01", staff, 1.0)
    check("rule: staff zone escalates",
          any(e.rule == UNAUTHORIZED_ZONE and e.kind == "escalate" for e in events))

    journey = Journey(created_ts=0.0)
    engine.evaluate(journey, "CAM_01", aisle, 1.0)
    susp = engine.evaluate(journey, "CAM_02", transit, 2.0)
    esc = engine.evaluate(journey, "CAM_02", exit_zone, 3.0)
    check("rule: bypass suspicion on transit",
          any(e.rule == BYPASS_CHECKOUT and e.kind == "suspicion" for e in susp))
    check("rule: bypass escalates at exit gate",
          any(e.rule == BYPASS_CHECKOUT and e.kind == "escalate" for e in esc))

    journey = Journey(created_ts=0.0)
    engine.evaluate(journey, "CAM_01", aisle, 1.0)
    engine.evaluate(journey, "CAM_02", checkout, 2.0)
    esc = engine.evaluate(journey, "CAM_02", exit_zone, 3.0)
    check("rule: paying shopper is not escalated", not any(e.kind == "escalate" for e in esc))
    check("risk: escalations outrank suspicion",
          risk_score(journey, 2, True, 10) > risk_score(journey, 1, False, 0))


def _person_crop(color: tuple[int, int, int], noise: int = 6) -> np.ndarray:
    frame = np.full((240, 120, 3), 120, np.uint8)
    cv2.rectangle(frame, (10, 20), (110, 140), color, -1)
    cv2.rectangle(frame, (20, 150), (100, 230), (90, 70, 50), -1)
    rng = np.random.default_rng(0)
    return np.clip(frame.astype(np.int16) + rng.integers(-noise, noise, frame.shape), 0, 255).astype(np.uint8)


def test_reid() -> None:
    emb = AppearanceEmbedder()
    red_a = emb.embed(_person_crop((46, 44, 196)), (10, 10, 110, 235))
    red_b = emb.embed(_person_crop((40, 40, 190), noise=10), (10, 10, 110, 235))
    blue = emb.embed(_person_crop((186, 108, 44)), (10, 10, 110, 235))
    check("reid: 512-d vectors", red_a is not None and red_a.shape == (512,))
    check("reid: same clothing is close", float(red_a @ red_b) > 0.78, f"{float(red_a @ red_b):.3f}")
    check("reid: different clothing is far", float(red_a @ blue) < 0.6, f"{float(red_a @ blue):.3f}")
    check("reid: edge-clipped crop rejected", emb.embed(_person_crop((46, 44, 196)), (0, 10, 110, 235)) is None)

    index = VectorIndex()
    index.add("a", red_a)
    index.add("b", blue)
    hits = index.search(red_b, k=2)
    check("index: ranks the right vector first", bool(hits) and hits[0][0] == "a", str(hits[:1]))

    hub = HandoffHub({"CAM_01": ["CAM_02"], "CAM_02": ["CAM_01", "CAM_03"], "CAM_03": ["CAM_02"]},
                     similarity_threshold=0.78, min_gap=3.0, max_gap=15.0)
    now = time.time()
    targets = hub.publish("INC-T1", "CAM_01", red_a, now=now)
    check("hub: broadcast goes to adjacent camera only", targets == ["CAM_02"], str(targets))
    match = hub.match("CAM_02", red_b, now=now + 6)
    check("hub: neighbour matches inside the window", match is not None and match.incident_id == "INC-T1")
    check("hub: too early is rejected", hub.match("CAM_02", red_b, now=now + 1.0) is None)
    check("hub: too late is rejected", hub.match("CAM_02", red_b, now=now + 16.0) is None)
    check("hub: non-adjacent camera cannot match", hub.match("CAM_03", red_b, now=now + 6) is None)
    check("hub: wrong person is rejected", hub.match("CAM_02", blue, now=now + 6) is None)
    check("hub: revoke purges the vector",
          hub.revoke("INC-T1") == 1 and hub.match("CAM_02", red_b, now=now + 6) is None)


def test_state() -> None:
    from backend.models import ActiveIncident, iso
    from backend.state import IncidentStore

    store = IncidentStore(ttl_seconds=2.0)
    inc_id, gid = store.next_id()
    now = time.time()
    store.add(ActiveIncident(
        incident_id=inc_id, global_id=gid, trigger_type=LOITERING, camera_id="CAM_01",
        camera_name="Aisle 7", created_at=now - 3, created_iso=iso(now - 3), updated_at=now - 3,
    ))
    stats = store.stats()
    check("store: active counter", stats.active == 1 and stats.total == 1, str(stats.model_dump()))
    expired = store.purge_expired(now)
    check("store: TTL purge removes old incidents",
          len(expired) == 1 and store.stats().total == 0)

    inc_id, gid = store.next_id()
    store.add(ActiveIncident(
        incident_id=inc_id, global_id=gid, trigger_type=LOITERING, camera_id="CAM_01",
        camera_name="Aisle 7", created_at=now, created_iso=iso(now), updated_at=now,
    ))
    reviewed = store.review(inc_id, "FALSE_ALARM", "Test Manager")
    check("store: review closes the incident",
          reviewed is not None and reviewed.status == "FALSE_ALARM"
          and reviewed.review is not None and reviewed.review.action == "FALSE_ALARM")


def test_privacy() -> None:
    frame = np.full((360, 480, 3), 90, np.uint8)
    cv2.circle(frame, (240, 110), 46, (168, 190, 226), -1)
    # facial detail, so "destroyed" is measurable on real pixel content
    cv2.circle(frame, (222, 104), 6, (40, 36, 34), -1)
    cv2.circle(frame, (258, 104), 6, (40, 36, 34), -1)
    cv2.line(frame, (226, 132), (254, 132), (70, 60, 90), 4)
    cv2.line(frame, (240, 112), (240, 126), (140, 160, 200), 3)
    cv2.rectangle(frame, (150, 150), (330, 330), (46, 44, 196), -1)
    before = frame[70:150, 200:280].copy()
    blurrer = FaceBlurrer()
    blurrer.blur(frame, [(150, 60, 330, 330)])
    after = frame[70:150, 200:280]
    delta = float(np.abs(before.astype(int) - after.astype(int)).mean())
    check("privacy: head region is destroyed", delta > 12, f"delta={delta:.1f}")
    check("privacy: head box redacted even without a face hit",
          blurrer.stats()["head_boxes_redacted"] == 1)

    with tempfile.TemporaryDirectory() as tmp:
        media = BlurredMediaStore(tmp, fps=15)
        snap = media.save_snapshot(frame, "INC-TEST")
        clip = media.save_clip([frame.copy() for _ in range(10)], "INC-TEST", fps=15)
        check("privacy: snapshot written",
              snap.endswith(".jpg") and os.path.exists(os.path.join(tmp, "INC-TEST.jpg")))
        check("privacy: clip written",
              clip is not None and os.path.exists(os.path.join(tmp, "INC-TEST.mp4")))
        capture = cv2.VideoCapture(os.path.join(tmp, "INC-TEST.mp4"))
        ok, _ = capture.read()
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        capture.release()
        check("privacy: clip is a readable video", ok and frames >= 10, f"{frames} frames")
        with open(os.path.join(tmp, "INC-TEST.json"), encoding="utf-8") as fh:
            sidecar = fh.read()
        check("privacy: sidecar records the blur step", "faces_blurred" in sidecar)


def test_writer() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "out.mp4")
        writer = VideoWriter(path, fps=15)
        for i in range(20):
            writer.write(np.full((240, 320, 3), i * 8, np.uint8))
        writer.close()
        capture = cv2.VideoCapture(path)
        ok, frame = capture.read()
        capture.release()
        check("video: writer produces a playable file",
              ok and frame is not None and os.path.getsize(path) > 1000, writer.codec)


def test_e2e(seconds: float = 22.0) -> None:
    from backend.engine import SafeAisleEngine
    from backend.state import Broadcaster, IncidentStore

    class Quiet(Broadcaster):
        def publish(self, *args, **kwargs):
            pass

    store = IncidentStore()
    engine = SafeAisleEngine(ZONES, os.path.join(ROOT, "backend", "clips"), store, Quiet(),
                             root_dir=ROOT)
    engine.start_demo()
    deadline = time.time() + seconds
    while time.time() < deadline and not any(i.status == "ESCALATED" for i in store.all()):
        time.sleep(0.5)
    # the evidence writer needs a few seconds of post-roll before the clip lands
    clip_deadline = time.time() + 12
    while time.time() < clip_deadline and not any(i.clip_url for i in store.all()):
        time.sleep(0.5)
    incidents = store.all()
    engine.stop()
    escalated = [i for i in incidents if i.status == "ESCALATED"]
    check("e2e: demo produced incidents", len(incidents) >= 1, f"{len(incidents)} incidents")
    check("e2e: staff-zone entry escalated",
          any(i.trigger_type == UNAUTHORIZED_ZONE for i in escalated))
    check("e2e: evidence clip attached", any(i.clip_url for i in incidents))
    check("e2e: embeddings carry a TTL",
          all(i.embedding is None or i.embedding.expires_at > i.embedding.created_at
              for i in incidents))


def main() -> int:
    print("SafeAisle smoke tests\n" + "-" * 60)
    for test in (test_zones, test_rules, test_reid, test_state, test_privacy, test_writer):
        test()
    if "--e2e" in sys.argv:
        print("-" * 60)
        test_e2e()
    print("-" * 60)
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("failed:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
