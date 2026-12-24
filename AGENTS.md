# AGENTS.md — SafeAisle working notes

Retail loss-prevention demo: FastAPI + OpenCV pipeline + React dashboard. Read `README.md` first for
the product view; this file is the operator/agent cheat sheet.

## Run / build / test

```bash
./start.sh                                   # venv + deps + videos + UI build + API on :12000
python -m uvicorn backend.main:app --port 12000 --reload
cd frontend && npm run dev                   # UI on :12001, proxies /api + /ws to :12000
python -m tests.smoke_test [--e2e]           # 32 fast checks (+ ~20 s engine run)
python -m cv_pipeline.generate_sample_videos --force   # rebuild demo clips
docker compose up --build                    # INSTALL_FULL_STACK=1 for YOLOv8 + boxmot
```

## Architecture in one paragraph

`SafeAisleEngine` (backend/engine.py) runs one worker thread per camera. Each thread reads a
wall-clock-aligned frame (`video_io.FrameSource`), runs `detector_tracker.build_detector` +
`build_tracker`, **blurs faces immediately** (`privacy.FaceBlurrer`), draws overlays, evaluates
`anomaly_rules.RuleEngine` against the camera's zone map, and pushes processed frames into a small
buffer served by `/api/stream/{cam}`. Suspicions create an `ActiveIncident` in `state.IncidentStore`;
`reid_handoff.HandoffHub` broadcasts the 512-d vector to adjacent cameras only, matches within 3-15 s
above 0.78 cosine, and the match appends a breadcrumb + `handoff_events` entry. Escalation rewrites the
incident, records evidence, and broadcasts over `/ws/alerts`.

## Invariants — do not break

- No face recognition anywhere; `FaceBlurrer` must run before overlays/encoding/snapshot/clip writes.
- Embeddings live only in `HandoffHub` RAM: 30 min TTL + `revoke()` on review. Only a 12-char
  fingerprint may leave the process.
- Incidents only close through `POST /api/incidents/{id}/review` (human-in-the-loop).
- Demo timing depends on one shared clock: `start_demo` opens all sources, *then* sets `self.epoch`,
  then spawns threads. Frame reads are index-exact (`read_index`) so all three cameras stay in sync.

## Gotchas

- Demo cameras are pinned to `motion` + `iou` in `zones.json`; production cameras use `auto`
  (YOLOv8 + ByteTrack when installed). Override with `SAFEAISLE_DEMO_DETECTOR` / `SAFEAISLE_DEMO_TRACKER`.
- boxmot >= 12 takes a `ByteTrackConfig` object, not kwargs (`BoxMOTTracker.__init__` handles both).
- YOLOv8n ≈ 0.5 s/frame on this CPU: never enable it for the demo without GPU.
- Clips need ffmpeg: `imageio-ffmpeg` ships a static binary, `VideoWriter` falls back to mp4v.
- `POST /api/demo/reset` stops every camera thread (including live ones) and wipes `backend/clips`.
- Track IDs churn if the detector drops a person for >`track_max_age` frames; dwell timers reset with
  them, so keep `track_max_age` generous for sparse detectors.
