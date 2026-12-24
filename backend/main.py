"""SafeAisle FastAPI application.

Endpoints
---------
POST /api/demo/start                 start the recorded demo (3 cameras)
POST /api/demo/reset                 wipe incidents, clips and Re-ID vectors
GET  /api/incidents                  newest-first incident queue
GET  /api/incidents/{id}             single incident
POST /api/incidents/{id}/review      {"action": "CONFIRM_THREAT" | "FALSE_ALARM"}
GET  /api/stream/{camera_id}         MJPEG stream (boxes + zones + blurred faces)
WS   /ws/alerts                      real-time incident / handoff / track events
GET  /api/status | /api/config       system + topology information
GET/POST/DELETE /api/cameras         production mode (RTSP cameras)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from cv_pipeline.privacy import PRIVACY_MANIFEST

from .engine import SafeAisleEngine
from .models import (ActiveIncident, CameraCreate, DemoStartResponse, IncidentStats,
                     ReviewRequest, SystemStatus)
from .state import Broadcaster, IncidentStore

logging.basicConfig(
    level=os.environ.get("SAFEAISLE_LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)-7s | %(name)-18s | %(message)s",
)
log = logging.getLogger("safeaisle.api")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIPS_DIR = os.path.join(ROOT_DIR, "backend", "clips")
FRONTEND_DIST = os.path.join(ROOT_DIR, "frontend", "dist")
ZONES_PATH = os.path.join(ROOT_DIR, "cv_pipeline", "zones.json")

STORE_TTL = float(os.environ.get("SAFEAISLE_INCIDENT_TTL", "1800"))

store = IncidentStore(ttl_seconds=STORE_TTL)
broadcaster = Broadcaster()
engine = SafeAisleEngine(ZONES_PATH, CLIPS_DIR, store, broadcaster, root_dir=ROOT_DIR)

app = FastAPI(title="SafeAisle", version="1.0.0",
              description="AI multi-camera anomaly tracking & smart loss prevention")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------
@app.on_event("startup")
async def _startup() -> None:
    broadcaster.bind_loop(asyncio.get_running_loop())
    os.makedirs(CLIPS_DIR, exist_ok=True)

    def _prepare_videos() -> None:
        try:
            written = engine.ensure_demo_videos()
            if written:
                log.info("generated demo videos: %s", [os.path.basename(p) for p in written])
        except Exception as exc:  # noqa: BLE001
            log.warning("could not generate demo videos: %s", exc)

    asyncio.create_task(asyncio.to_thread(_prepare_videos))
    if os.environ.get("SAFEAISLE_AUTOSTART", "0") == "1":
        asyncio.create_task(asyncio.to_thread(engine.start_demo))
    log.info("SafeAisle ready - demo mode is %s", "auto-starting" if
             os.environ.get("SAFEAISLE_AUTOSTART") == "1" else "idle (press Run Demo Videos)")


@app.on_event("shutdown")
async def _shutdown() -> None:
    engine.stop()


# ---------------------------------------------------------------------------
# demo control
# ---------------------------------------------------------------------------
@app.post("/api/demo/start", response_model=DemoStartResponse)
async def demo_start() -> DemoStartResponse:
    result = await asyncio.to_thread(engine.start_demo)
    return DemoStartResponse(
        status=result["status"], detail=result["detail"], started_at=engine.started_at,
        cameras=list(engine.cameras.keys()),
    )


@app.post("/api/demo/reset", response_model=dict)
async def demo_reset() -> dict:
    result = await asyncio.to_thread(engine.reset)
    return result


# ---------------------------------------------------------------------------
# incidents
# ---------------------------------------------------------------------------
@app.get("/api/incidents", response_model=list[ActiveIncident])
async def list_incidents(status: Optional[str] = Query(default=None,
                                                      description="filter by status")):
    incidents = store.all()
    if status:
        incidents = [i for i in incidents if i.status == status]
    return incidents


@app.get("/api/incidents/{incident_id}", response_model=ActiveIncident)
async def get_incident(incident_id: str) -> ActiveIncident:
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@app.post("/api/incidents/{incident_id}/review", response_model=ActiveIncident)
async def review_incident(incident_id: str, body: ReviewRequest) -> ActiveIncident:
    incident = engine.review_incident(incident_id, body.action, body.reviewer)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@app.get("/api/stats", response_model=IncidentStats)
async def stats() -> IncidentStats:
    return store.stats()


# ---------------------------------------------------------------------------
# system
# ---------------------------------------------------------------------------
@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "demo_running": engine.running, "mode": engine.mode,
            "clients": broadcaster.clients, "ts": time.time()}


@app.get("/api/status", response_model=SystemStatus)
async def status() -> SystemStatus:
    return engine.status()


@app.get("/api/config")
async def config() -> dict:
    return engine.config_payload()


@app.get("/api/privacy")
async def privacy() -> dict:
    return {"manifest": PRIVACY_MANIFEST, "runtime": engine.blurrer.stats(),
            "embedding_ttl_seconds": engine.embedding_ttl,
            "incident_ttl_seconds": engine.incident_ttl}


# ---------------------------------------------------------------------------
# production cameras (RTSP)
# ---------------------------------------------------------------------------
@app.get("/api/cameras")
async def list_cameras() -> list[dict]:
    return [info.model_dump() for info in engine.camera_infos()]


@app.post("/api/cameras")
async def add_camera(body: CameraCreate) -> dict:
    try:
        return engine.add_rtsp_camera(body.id, body.rtsp_url, body.name, body.location,
                                      [z.model_dump() for z in body.zones] if body.zones else None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/cameras/{camera_id}")
async def delete_camera(camera_id: str) -> dict:
    if not engine.remove_camera(camera_id):
        raise HTTPException(status_code=400, detail="demo cameras cannot be removed")
    return {"status": "removed", "camera": camera_id}


# ---------------------------------------------------------------------------
# MJPEG stream
# ---------------------------------------------------------------------------
@app.get("/api/stream/{camera_id}")
async def stream(camera_id: str) -> StreamingResponse:
    if camera_id not in engine.cameras:
        raise HTTPException(status_code=404, detail="unknown camera")

    async def frames():
        last = 0.0
        idle_since = time.time()
        while True:
            jpeg, ts = await asyncio.to_thread(engine.frame_for_stream, camera_id, last, 0.5)
            if jpeg is None:
                if time.time() - idle_since > 20:
                    break
                await asyncio.sleep(0.15)
                continue
            idle_since = time.time()
            if ts != last:
                last = ts
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
            await asyncio.sleep(0.01)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store, no-cache, must-revalidate",
                                      "Pragma": "no-cache"})


# ---------------------------------------------------------------------------
# websocket
# ---------------------------------------------------------------------------
@app.websocket("/ws/alerts")
async def ws_alerts(websocket: WebSocket) -> None:
    await websocket.accept()
    queue = broadcaster.register()
    try:
        await websocket.send_json({
            "type": "hello",
            "ts": time.time(),
            "payload": {
                "status": engine.status().model_dump(),
                "incidents": [i.model_dump() for i in store.all()],
                "config": engine.config_payload(),
                "privacy": PRIVACY_MANIFEST,
            },
        })
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), timeout=15.0)
                await websocket.send_json(message)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "ts": time.time(), "payload": {}})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("websocket closed: %s", exc)
    finally:
        broadcaster.unregister(queue)


# ---------------------------------------------------------------------------
# static assets
# ---------------------------------------------------------------------------
os.makedirs(CLIPS_DIR, exist_ok=True)
app.mount("/clips", StaticFiles(directory=CLIPS_DIR), name="clips")

if os.path.isdir(FRONTEND_DIST):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="dashboard")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:  # pragma: no cover - served by StaticFiles
        return FileResponse(os.path.join(FRONTEND_DIST, "index.html"))
else:  # pragma: no cover
    @app.get("/", include_in_schema=False)
    async def index_missing() -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={"service": "SafeAisle API",
                     "hint": "frontend not built - run `cd frontend && npm install && npm run build`",
                     "docs": "/docs"},
        )


def run() -> None:
    import uvicorn

    port = int(os.environ.get("PORT", os.environ.get("SAFEAISLE_PORT", "12000")))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    run()
