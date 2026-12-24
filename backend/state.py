"""In-memory state: incident store with 30-minute TTL and the alert broadcaster."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Optional

from .models import ActiveIncident, IncidentStats, Review, ReviewAction, iso

log = logging.getLogger("safeaisle.state")


class IncidentStore:
    """Thread-safe incident store. Everything lives in RAM and expires."""

    def __init__(self, ttl_seconds: float = 1800.0, max_incidents: int = 120):
        self.ttl_seconds = float(ttl_seconds)
        self.max_incidents = max_incidents
        self._incidents: dict[str, ActiveIncident] = {}
        self._lock = threading.RLock()
        self._counter = 0
        self._seq = 0
        self.expired_total = 0

    # -- writes ------------------------------------------------------------
    def next_id(self) -> tuple[str, str]:
        with self._lock:
            self._counter += 1
            self._seq += 1
            incident_id = f"INC-{self._counter:04d}"
            return incident_id, f"GID-{self._seq:04d}"

    def add(self, incident: ActiveIncident) -> ActiveIncident:
        with self._lock:
            self._incidents[incident.incident_id] = incident
            if len(self._incidents) > self.max_incidents:
                oldest = sorted(self._incidents.values(), key=lambda i: i.created_at)[0]
                if not oldest.is_open:
                    self._incidents.pop(oldest.incident_id, None)
        return incident

    def get(self, incident_id: str) -> Optional[ActiveIncident]:
        with self._lock:
            return self._incidents.get(incident_id)

    def touch(self, incident: ActiveIncident) -> ActiveIncident:
        incident.updated_at = time.time()
        return incident

    def all(self) -> list[ActiveIncident]:
        with self._lock:
            return sorted(self._incidents.values(), key=lambda i: i.created_at, reverse=True)

    def open_incidents(self) -> list[ActiveIncident]:
        return [i for i in self.all() if i.is_open]

    def review(self, incident_id: str, action: ReviewAction, reviewer: str = "Store Manager",
               now: Optional[float] = None) -> Optional[ActiveIncident]:
        now = now or time.time()
        with self._lock:
            incident = self._incidents.get(incident_id)
            if incident is None:
                return None
            incident.status = "RESOLVED" if action == "CONFIRM_THREAT" else "FALSE_ALARM"
            incident.resolved_at = now
            incident.updated_at = now
            incident.review = Review(action=action, reviewer=reviewer, ts=now, iso=iso(now))
            return incident

    # -- housekeeping ------------------------------------------------------
    def purge_expired(self, now: Optional[float] = None) -> list[ActiveIncident]:
        now = now or time.time()
        removed: list[ActiveIncident] = []
        with self._lock:
            for incident_id, incident in list(self._incidents.items()):
                if now - incident.created_at > self.ttl_seconds:
                    removed.append(self._incidents.pop(incident_id))
            self.expired_total += len(removed)
        return removed

    def clear(self) -> None:
        with self._lock:
            self._incidents.clear()
            self._counter = 0
            self._seq = 0

    # -- read models -------------------------------------------------------
    def stats(self) -> IncidentStats:
        incidents = self.all()
        return IncidentStats(
            active=sum(1 for i in incidents if i.status == "ACTIVE_TRACKING"),
            escalated=sum(1 for i in incidents if i.status == "ESCALATED"),
            resolved=sum(1 for i in incidents if i.status == "RESOLVED"),
            false_alarm=sum(1 for i in incidents if i.status == "FALSE_ALARM"),
            total=len(incidents),
            confirmed_threats=sum(1 for i in incidents
                                  if i.review and i.review.action == "CONFIRM_THREAT"),
        )


class Broadcaster:
    """Fan-out of engine events to every connected WebSocket client."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.sent_total = 0

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def register(self, maxsize: int = 200) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        with self._lock:
            self._queues.add(queue)
        return queue

    def unregister(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._queues.discard(queue)

    @property
    def clients(self) -> int:
        with self._lock:
            return len(self._queues)

    def publish(self, event_type: str, payload: dict, ts: Optional[float] = None) -> None:
        """Safe to call from any thread."""
        message = {"type": event_type, "ts": ts or time.time(), "payload": payload}
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._deliver, message)
        except RuntimeError:  # loop shutting down
            pass

    def _deliver(self, message: dict) -> None:
        with self._lock:
            queues = list(self._queues)
        for queue in queues:
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(message)
                except Exception:  # noqa: BLE001
                    pass
        self.sent_total += 1
