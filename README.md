# SafeAisle

**AI multi-camera anomaly tracking & smart loss prevention for large retail stores.**

SafeAisle watches the cameras a big-box store already has, spots three classes of suspicious
behaviour, follows one person across camera boundaries with clothing-based Re-ID, and hands every
alert to a human. It never identifies faces, never stores a biometric template, and never accuses
anybody on its own.

Runs out of the box in **Demo Mode** (three recorded store cameras + a synthetic video generator)
and switches to **Production Mode** with live RTSP streams.

```
┌──────────────────────────── Manager dashboard (React + Tailwind) ────────────────────────────┐
│  privacy badge · Active / Escalated / Resolved · Run Demo · Reset                            │
│  3 processed MJPEG feeds   │   store floorplan + live pins   │   alert queue + 5 s clips     │
└───────────────────────────────▲──────────────────────────────────────────────────────────────┘
                                │  WebSocket /ws/alerts  ·  MJPEG /api/stream/{cam}  ·  REST
┌───────────────────────────────┴──────────────────────────────────────────────────────────────┐
│ FastAPI  ·  in-memory incident store (30 min TTL)  ·  evidence writer (blurred jpg + mp4)     │
└───────────────────────────────▲──────────────────────────────────────────────────────────────┘
        per-camera worker threads │
┌───────────────────────────────┴──────────────────────────────────────────────────────────────┐
│ CAM_01 ─ YOLOv8 → ByteTrack → FACE BLUR → rules ─┐                                           │
│ CAM_02 ─ YOLOv8 → ByteTrack → FACE BLUR → rules ─┼─→ 512-d Re-ID → FAISS cosine → handoff     │
│ CAM_03 ─ YOLOv8 → ByteTrack → FACE BLUR → rules ─┘        (adjacent cameras only, 3-15 s)    │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 1. What it does

| Capability | Implementation |
| --- | --- |
| Local tracking | YOLOv8 person detector + ByteTrack (`ultralytics`, `boxmot`) → stable `track_id` per camera |
| Cross-camera identity | 512-d appearance embedding (OSNet when available) + FAISS cosine index, threshold `> 0.78` |
| Handoff topology | a vector is broadcast **only** to cameras adjacent to the source camera in `zones.json` |
| Walking-speed window | a neighbour may adopt an identity only 3-15 s after the vector was broadcast |
| Anomaly rules | `LOITERING`, `BYPASS_CHECKOUT`, `UNAUTHORIZED_ZONE` |
| Escalation | `ACTIVE_TRACKING` (amber) → `ESCALATED` (pulsing red) only on exit-gate-without-checkout or staff-zone entry |
| Evidence | face-blurred `.jpg` snapshot + 5 s looping H.264 `.mp4` clip per incident (and per escalation) |
| Human-in-the-loop | every alert needs **Confirm Threat** or **False Alarm**; nothing is auto-accused |
| Live UI | 3 MJPEG feeds with boxes + zones, interactive floorplan with breadcrumb pins, alert queue, event stream |

---

## 2. Quick start

### Docker (recommended)

```bash
docker compose up --build          # dashboard on http://localhost:12000
```

The image builds the dashboard, installs the Python stack and renders the demo clips at build time,
so the container is plug-and-play.

Optional heavy CV stack (YOLOv8 + ByteTrack + OSNet):

```bash
INSTALL_FULL_STACK=1 docker compose up --build
```

### Local

```bash
./start.sh                         # venv + deps + demo videos + dashboard build + API
# dashboard: http://localhost:12000     API docs: http://localhost:12000/docs
```

`start.sh` is idempotent: it creates `.venv`, installs `requirements.txt`, generates the demo videos
if they are missing, builds `frontend/dist` once, then runs Uvicorn.

### Development (hot reload)

```bash
python -m uvicorn backend.main:app --port 12000 --reload      # API
cd frontend && npm install && npm run dev                     # UI on :12001, proxies /api + /ws
```

Then press **Run Demo Videos** in the header.

---

## 3. The demo script (what you will see)

All three clips are 46 s long, start together on a shared wall clock, and loop.

| time | CAM_01 · Aisle 7 | CAM_02 · Corridor/Checkout | CAM_03 · Staff door/Exit |
| --- | --- | --- | --- |
| 1-6 s | red-jacket shopper walks into the high-value aisle | a blue-jacket shopper pays and leaves through a checkout lane (no alert) | yellow-jacket person walks to the staff-only door |
| 6-14 s | shopper lingers → **LOITERING** incident at 8 s dwell (amber) | - | enters `staff_only` → **UNAUTHORIZED_ZONE**, escalated instantly (red) |
| 14-18 s | dwell continues, picks up an item | - | - |
| 19-22 s | walks out of frame | Re-ID match `CAM_01 → CAM_02` (cosine ≈ 0.82-0.93, 6-7 s later) | - |
| 21-30 s | - | walks past the checkout lanes → reaches the exit gate → **ESCALATED** (bypass) | - |
| 31-38 s | - | leaves | Re-ID match `CAM_02 → CAM_03` → third breadcrumb on the floorplan |
| 33-44 s | - | blue shopper returns **through** a checkout lane and exits (no alert — the rule is provably not a blanket "person near exit" rule) | - |

Every incident writes `/clips/INC-0001.jpg` (blurred snapshot) and `/clips/INC-0001.mp4`
(5 s loop, H.264, `+faststart`). Escalations add `INC-0001_escalated.*`.

Regenerate the videos at any time:

```bash
python -m cv_pipeline.generate_sample_videos --force
```

---

## 4. Privacy & responsible AI (mandatory design rules)

| Rule | How it is enforced in code |
| --- | --- |
| **No facial recognition** | there is no face-embedding model anywhere in the repository; the only face model is a Haar *detector* whose output is immediately destroyed |
| **Face blurring before anything leaves the pipeline** | `cv_pipeline/privacy.py::FaceBlurrer` runs on every frame *before* overlay rendering, JPEG encoding, snapshot writing and clip writing. Detected faces are pixelated + Gaussian-blurred; the upper-head box is **always** redacted as well, so a missed detection cannot leak a face |
| **Ephemeral embeddings** | 512-d vectors live in `HandoffHub` (RAM) only. They expire after `embedding_ttl_seconds` (30 min) or immediately when staff reviews the incident (`hub.revoke()`), and are never serialised to disk or sent over the API — only a non-reversible 12-char fingerprint is exposed |
| **Human-in-the-loop** | incidents are never auto-closed; `POST /api/incidents/{id}/review` is the only way to reach `RESOLVED` / `FALSE_ALARM`, and reviewing purges the vectors |
| **Data minimisation** | incidents, clips and vectors are in-memory / local files with a 30 min TTL; `POST /api/demo/reset` wipes everything |

`GET /api/privacy` returns the machine-readable manifest plus live counters
(`faces_blurred`, `head_fallbacks`, `head_boxes_redacted`).

---

## 5. API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/demo/start` | start the three demo cameras |
| `POST` | `/api/demo/reset` | stop, wipe incidents, clips and Re-ID vectors |
| `GET` | `/api/incidents` | newest-first queue (`?status=ESCALATED` to filter) |
| `GET` | `/api/incidents/{id}` | one incident with trail + handoffs |
| `POST` | `/api/incidents/{id}/review` | `{"action": "CONFIRM_THREAT" \| "FALSE_ALARM", "reviewer": "..."}` |
| `GET` | `/api/stream/{camera_id}` | MJPEG stream (boxes, zones, blurred faces) |
| `WS` | `/ws/alerts` | real-time events |
| `GET` | `/api/status` | cameras, stats, Re-ID + privacy counters |
| `GET` | `/api/config` | store, zones, topology, thresholds, rules |
| `GET` | `/api/cameras` · `POST` · `DELETE /{id}` | production RTSP cameras |
| `GET` | `/api/privacy` · `/api/health` · `/api/stats` | diagnostics |

WebSocket event types: `hello`, `system`, `track_update` (≈3 Hz, drives the floorplan pins),
`incident_created`, `incident_updated`, `incident_escalated`, `incident_reviewed`,
`incident_expired`, `handoff`, `reid_broadcast`, `reset`, `ping`.

```jsonc
// /ws/alerts → handoff
{
  "type": "handoff",
  "ts": 1798141265.31,
  "payload": {
    "incident_id": "INC-0002",
    "from_camera": "CAM_01",
    "to_camera": "CAM_02",
    "similarity": 0.838,
    "latency_seconds": 6.5,
    "hop": 2,
    "incident": { "status": "ACTIVE_TRACKING", "risk_score": 61, "...": "..." }
  }
}
```

---

## 6. Production mode (live RTSP)

Demo and production share the same pipeline; only the frame source changes.

```bash
curl -X POST localhost:12000/api/cameras \
  -H 'Content-Type: application/json' \
  -d '{"id":"CAM_04","name":"Aisle 9","rtsp_url":"rtsp://user:pass@10.0.0.14:554/stream1"}'
```

* the camera joins the topology (edit `zones.json` for a real adjacency graph),
* `POST` while the demo is running starts the new worker immediately,
* `DELETE /api/cameras/CAM_04` stops it (demo cameras cannot be removed),
* RTSP cameras use `detector: "auto"` → YOLOv8 when installed, else the background-subtraction
  detector, and reconnect automatically.

For a fixed-camera deployment you normally want:

```bash
INSTALL_FULL_STACK=1 ./start.sh
```

---

## 7. Configuration

`cv_pipeline/zones.json` is the single source of truth: store metadata, thresholds, camera
topology, and per-camera zones (normalised polygons) plus their floorplan projection.

```jsonc
{
  "thresholds": {
    "loiter_seconds": 8,          // LOITERING trigger (demo value; production ~45 s)
    "handoff_min_seconds": 3,     // walking-speed window
    "handoff_max_seconds": 15,
    "reid_similarity": 0.78,      // cosine threshold
    "embedding_ttl_seconds": 1800,
    "incident_ttl_seconds": 1800,
    "clip_seconds": 5,
    "clip_pre_roll_seconds": 3,
    "reid_confirm_frames": 3      // consecutive frames needed before adopting an identity
  },
  "topology": { "CAM_01": ["CAM_02"], "CAM_02": ["CAM_01", "CAM_03"], "CAM_03": ["CAM_02"] },
  "cameras": [{
    "id": "CAM_01",
    "video": "videos/cam_01_aisle.mp4",   // or an rtsp:// URL
    "detector": "motion",                  // motion | yolo | auto
    "node": { "x": 200, "y": 62 },         // floorplan camera pin
    "map_area": { "x": 64, "y": 100, "w": 300, "h": 169 },
    "zones": [{ "id": "high_value_aisle", "type": "high_value_aisle",
                "label": "High-Value Aisle", "color": "#f59e0b",
                "polygon": [[0.255,0.27],[0.745,0.27],[0.785,0.93],[0.215,0.93]] }]
  }]
}
```

Zone `type` is what the rules understand: `high_value_aisle`, `shelf`, `checkout`, `transit`,
`staff_only`, `exit`.

Environment variables: see `.env.example` (`PORT`, `SAFEAISLE_AUTOSTART`,
`SAFEAISLE_INCIDENT_TTL`, `SAFEAISLE_LOG_LEVEL`, `INSTALL_FULL_STACK`).

---

## 8. Project structure

```
cv_pipeline/
  detector_tracker.py        YOLOv8 detector + ByteTrack, with dependency-free fallbacks
  reid_handoff.py            512-d appearance embedder, FAISS index, adjacency handoff hub
  anomaly_rules.py           zone map, Journey state, the three rules, risk score
  privacy.py                 face blurrer + blurred-media writer (jpg/mp4) + privacy manifest
  zones.json                 store topology, zones, thresholds, floorplan layout
  generate_sample_videos.py  synthetic 3-camera demo footage (numpy/cv2 renderer)
  video_io.py                H.264 writer (ffmpeg) + wall-clock-aligned frame source
backend/
  main.py                    FastAPI routes, MJPEG stream, WebSocket
  engine.py                  per-camera worker threads, incidents, clips, handoff glue
  state.py                   incident store (30 min TTL) + WebSocket broadcaster
  models.py                  pydantic models shared by API/WS/engine
  clips/                     generated evidence (blurred jpg + mp4 + json sidecar)
frontend/                    React 18 + Vite + Tailwind dashboard (Lucide icons)
videos/                      cam_01_aisle.mp4, cam_02_corridor_checkout.mp4, cam_03_staff_exit.mp4
docker-compose.yml · Dockerfile · start.sh · requirements*.txt
```

### Fallbacks (why it runs anywhere)

The full stack is used when installed, but the demo must never depend on a 2 GB download:

| Layer | Primary | Fallback |
| --- | --- | --- |
| Detector | `ultralytics` YOLOv8n (person class) | colour background-subtraction detector that keeps a stationary person as foreground (needed for loitering) |
| Tracker | `boxmot` ByteTrack | two-stage IoU + constant-velocity tracker with track confirmation |
| Re-ID | `boxmot` OSNet 512-d | 512-d HSV clothing descriptor (Hellinger-normalised, background down-weighted) |
| Similarity | `faiss` `IndexFlatIP` | numpy dot product |

Both paths expose identical interfaces, so `/api/status` reports which backend is live.

**Which path runs when?** Demo cameras are pinned to `motion` + `iou` in `zones.json` because the
synthetic footage is tuned for them and they hold 15 fps on a plain CPU. Production cameras default to
`auto` → YOLOv8 + ByteTrack whenever `ultralytics`/`boxmot` are installed (verify in `/api/status`).
To push the demo through the full stack as well:

```bash
SAFEAISLE_DEMO_DETECTOR=auto SAFEAISLE_DEMO_TRACKER=auto ./start.sh
```

YOLOv8n costs roughly 0.5 s/frame on CPU (a few ms on GPU), so keep the tuned defaults unless you have
hardware acceleration.

---

## 9. Tests

```bash
python -m tests.smoke_test          # 32 checks: zones, rules, Re-ID, handoff window, TTL, blur, clips
python -m tests.smoke_test --e2e    # + runs 20 s of the real engine and asserts incidents + evidence
```

The suite needs no test framework and no network; it exercises the real pipeline objects
(no mocks) and finishes in about 5 s (≈30 s with `--e2e`).

---

## 10. Troubleshooting

| Symptom | Fix |
| --- | --- |
| Dashboard loads but feeds say "feed idle" | press **Run Demo Videos** (or set `SAFEAISLE_AUTOSTART=1`) |
| `frontend not built` JSON at `/` | `cd frontend && npm install && npm run build` |
| Clips do not play in the browser | ffmpeg missing → `pip install imageio-ffmpeg` (bundles a static binary) or `apt install ffmpeg` |
| `ultralytics` import errors | demo mode does not need it; install with `INSTALL_FULL_STACK=1` |
| No Re-ID handoffs | check `/api/status` → `reid.matches`, the topology in `zones.json`, and that both cameras see the person 3-15 s apart |
| Port already in use | `PORT=13000 ./start.sh` |
| Demo runs at ~10 fps instead of 15 | CPU contention; the pipeline skips frames by wall clock, so timing stays correct |

---

## 11. Known limitations

* Re-ID is appearance-only by design (no gait, no face). Identical uniforms can confuse it; that is
  why a match needs 3 consecutive confirmations and a human decision.
* The bundled demo footage is synthetic (rendered by `generate_sample_videos.py`) so the repository
  ships without real customer video.
* Incident history is in-memory: restarting the API clears the queue (clips stay on disk until reset).
* One process, one node: the store and the Re-ID index are per-instance, not shared.

---

Built with FastAPI · OpenCV · ultralytics/boxmot · FAISS · React · Tailwind CSS · Lucide.
