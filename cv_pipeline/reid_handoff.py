"""Cross-camera person Re-ID handoff.

Design notes
------------
* 512-d appearance vectors are extracted per track and live in RAM only.
* A vector is broadcast *only* to cameras adjacent to the source camera in the
  `zones.json` topology graph.
* Neighbouring cameras match new detections against those vectors with cosine
  similarity (FAISS inner product on L2-normalised vectors) and accept a match
  above `reid_similarity` inside a walking-speed window (3-15 s).
* Vectors expire after `embedding_ttl_seconds` (30 min) or immediately when the
  incident is resolved by staff.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

log = logging.getLogger("safeaisle.reid")

EMBED_DIM = 512


# ---------------------------------------------------------------------------
# embedders
# ---------------------------------------------------------------------------
class AppearanceEmbedder:
    """512-d clothing descriptor: HSV histogram with Hellinger normalisation.

    Low-saturation pixels (floor, walls, glass) are down-weighted so the vector
    describes what the person is *wearing*, which is what survives a camera
    change. Crops without enough clothing pixels are rejected instead of being
    turned into a background fingerprint. No biometric or facial data is used.
    """

    name = "appearance-hsv-512"
    dim = EMBED_DIM

    def __init__(self, min_saturation: int = 45, neutral_weight: float = 0.05,
                 center_only: bool = True, min_clothing_fraction: float = 0.12,
                 min_height: float = 90.0, min_width: float = 30.0, border_margin: float = 4.0):
        self.min_saturation = min_saturation
        self.neutral_weight = neutral_weight
        self.center_only = center_only
        self.min_clothing_fraction = min_clothing_fraction
        self.min_height = min_height
        self.min_width = min_width
        self.border_margin = border_margin
        self.rejected = 0

    def embed(self, frame: np.ndarray, bbox: tuple[float, float, float, float]) -> Optional[np.ndarray]:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = bbox
        # A person who is cut off by the frame edge (or too small) cannot be
        # described reliably; emitting a vector there is what produces
        # background-driven false handoffs.
        if (y2 - y1) < self.min_height or (x2 - x1) < self.min_width:
            self.rejected += 1
            return None
        if (x1 <= self.border_margin or x2 >= w - self.border_margin
                or y1 <= self.border_margin or y2 >= h - self.border_margin):
            self.rejected += 1
            return None
        pad_x = (x2 - x1) * 0.04
        pad_y = (y2 - y1) * 0.03
        x1 = int(max(0, min(w - 2, x1 + pad_x)))
        x2 = int(max(x1 + 2, min(w, x2 - pad_x)))
        y1 = int(max(0, min(h - 2, y1 + pad_y)))
        y2 = int(max(y1 + 2, min(h, y2 - pad_y)))
        if self.center_only:
            inset = int((x2 - x1) * 0.16)
            x1, x2 = x1 + inset, max(x1 + inset + 2, x2 - inset)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0 or crop.shape[0] < 12 or crop.shape[1] < 6:
            return None
        crop = cv2.resize(crop, (64, 128), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)

        clothing = (hsv[:, 1] >= self.min_saturation) & (hsv[:, 2] >= 30)
        if float(np.count_nonzero(clothing)) / clothing.size < self.min_clothing_fraction:
            self.rejected += 1
            return None

        weights = np.where(clothing, 1.0, self.neutral_weight).astype(np.float32)
        # emphasise the torso band, keep the legs informative but lighter
        row_w = np.concatenate([np.full(13, 0.4, dtype=np.float32),
                                np.full(96, 1.0, dtype=np.float32),
                                np.full(19, 0.7, dtype=np.float32)])
        weights = weights * np.repeat(row_w, 64)

        hist, _ = np.histogramdd(
            (hsv[:, 0], hsv[:, 1], hsv[:, 2]),
            bins=(8, 8, 8),
            range=((0, 180), (0, 256), (0, 256)),
            weights=weights,
        )
        vec = np.sqrt(hist.ravel().astype(np.float32))  # Hellinger
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-8:
            return None
        return (vec / norm).astype(np.float32)


class OSNetEmbedder:
    """512-d OSNet body embedding through `boxmot` (optional dependency)."""

    name = "osnet-x0.25-512"
    dim = EMBED_DIM

    def __init__(self, weights: str = "osnet_x0_25_msmt17.pt"):
        from boxmot.appearance.reid.registry import ReIDModel  # type: ignore

        self.model = ReIDModel("osnet_x0_25_msmt17", device="cpu", half=False)
        self.weights = weights

    def embed(self, frame: np.ndarray, bbox: tuple[float, float, float, float]) -> Optional[np.ndarray]:
        x1, y1, x2, y2 = [int(v) for v in bbox]
        x1, y1 = max(0, x1), max(0, y1)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        feats = np.asarray(self.model([crop]), dtype=np.float32)
        if feats.ndim > 1:
            feats = feats.reshape(-1)
        norm = float(np.linalg.norm(feats))
        return (feats / norm).astype(np.float32) if norm > 1e-8 else None


def build_embedder(prefer_osnet: bool = True):
    """Return (embedder, backend_name)."""
    if prefer_osnet:
        try:
            emb = OSNetEmbedder()
            log.info("reid: OSNet (boxmot)")
            return emb, "osnet"
        except Exception as exc:  # noqa: BLE001 - optional dependency
            log.info("reid: appearance descriptor fallback (%s)", type(exc).__name__)
    return AppearanceEmbedder(), "appearance"


# ---------------------------------------------------------------------------
# vector index
# ---------------------------------------------------------------------------
class VectorIndex:
    """Cosine-similarity index; uses FAISS when available, numpy otherwise."""

    def __init__(self, dim: int = EMBED_DIM, prefer_faiss: bool = True):
        self.dim = dim
        self.backend = "numpy"
        self._faiss = None
        if prefer_faiss:
            try:
                import faiss  # type: ignore

                self._faiss = faiss
                self.backend = "faiss"
            except Exception:  # noqa: BLE001
                self._faiss = None
        self._ids: list[str] = []
        self._vectors = np.zeros((0, dim), dtype=np.float32)
        self._dirty = True

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, key: str, vector: np.ndarray) -> None:
        if key in self._ids:
            self._vectors[self._ids.index(key)] = vector
        else:
            self._ids.append(key)
            self._vectors = np.vstack([self._vectors, vector.reshape(1, -1).astype(np.float32)])
        self._dirty = True

    def remove(self, key: str) -> None:
        if key in self._ids:
            i = self._ids.index(key)
            self._ids.pop(i)
            self._vectors = np.delete(self._vectors, i, axis=0)
            self._dirty = True

    def search(self, vector: np.ndarray, k: int = 8) -> list[tuple[str, float]]:
        if not self._ids:
            return []
        q = vector.reshape(1, -1).astype(np.float32)
        if self._faiss is not None:
            if self._dirty or getattr(self, "_index", None) is None:
                self._index = self._faiss.IndexFlatIP(self.dim)
                self._index.add(self._vectors)
                self._dirty = False
            scores, idx = self._index.search(q, min(k, len(self._ids)))
            return [(self._ids[i], float(s)) for s, i in zip(scores[0], idx[0]) if i >= 0]
        sims = self._vectors @ q.reshape(-1)
        order = np.argsort(-sims)[: min(k, len(self._ids))]
        return [(self._ids[int(i)], float(sims[int(i)])) for i in order]


# ---------------------------------------------------------------------------
# handoff hub
# ---------------------------------------------------------------------------
@dataclass
class LockedVector:
    incident_id: str
    camera_id: str
    vector: np.ndarray
    created_ts: float
    hop: int = 1
    fingerprint: str = ""
    meta: dict = field(default_factory=dict)

    def public(self, now: Optional[float] = None) -> dict:
        now = now or time.time()
        return {
            "incident_id": self.incident_id,
            "camera_id": self.camera_id,
            "hop": self.hop,
            "age_seconds": round(now - self.created_ts, 1),
            "fingerprint": self.fingerprint,
            "dim": int(self.vector.shape[0]),
        }


@dataclass
class HandoffMatch:
    incident_id: str
    source_camera: str
    similarity: float
    latency_seconds: float
    hop: int


class HandoffHub:
    """Broadcasts locked appearance vectors to adjacent cameras and matches them."""

    max_locks_per_source = 8

    def __init__(self, topology: dict[str, list[str]], similarity_threshold: float = 0.78,
                 min_gap: float = 3.0, max_gap: float = 15.0, ttl: float = 1800.0,
                 prefer_faiss: bool = True):
        self.topology = {k: list(v) for k, v in topology.items()}
        self.similarity_threshold = similarity_threshold
        self.min_gap = min_gap
        self.max_gap = max_gap
        self.ttl = ttl
        self.index = VectorIndex(prefer_faiss=prefer_faiss)
        self._locks: dict[str, LockedVector] = {}
        self._seq = 0
        self._lock = threading.RLock()
        self.matches_total = 0
        self.broadcasts_total = 0
        self.purged_total = 0

    # -- adjacency ---------------------------------------------------------
    def neighbours(self, camera_id: str) -> list[str]:
        return self.topology.get(camera_id, [])

    @staticmethod
    def fingerprint(vector: np.ndarray) -> str:
        """Stable, non-reversible tag so the UI can show a vector id without
        ever seeing (or storing) the embedding itself."""
        return hashlib.sha256(np.round(vector, 4).tobytes()).hexdigest()[:12]

    # -- publish -----------------------------------------------------------
    def publish(self, incident_id: str, camera_id: str, vector: np.ndarray,
                hop: int = 1, now: Optional[float] = None) -> list[str]:
        """Register a locked vector; returns the adjacent cameras it was sent to."""
        now = now or time.time()
        targets = self.neighbours(camera_id)
        with self._lock:
            self._seq += 1
            # keep a short ring of locks per source so a neighbour arriving
            # 3-15 s later still finds a vector inside the walking window
            key = f"{incident_id}:{camera_id}:{self._seq}"
            self._locks[key] = LockedVector(
                incident_id=incident_id, camera_id=camera_id, vector=vector.astype(np.float32),
                created_ts=now, hop=hop, fingerprint=self.fingerprint(vector),
                meta={"targets": targets},
            )
            self.index.add(key, vector)
            stale = [k for k, v in self._locks.items()
                     if v.incident_id == incident_id and v.camera_id == camera_id]
            stale.sort(key=lambda k: self._locks[k].created_ts)
            for k in stale[:-self.max_locks_per_source]:
                del self._locks[k]
                self.index.remove(k)
            self.broadcasts_total += 1
        return targets

    # -- match -------------------------------------------------------------
    def match(self, camera_id: str, vector: np.ndarray, now: Optional[float] = None,
              exclude: Optional[set[str]] = None) -> Optional[HandoffMatch]:
        now = now or time.time()
        exclude = exclude or set()
        allowed_sources = set(self.neighbours(camera_id))
        if not allowed_sources:
            return None
        with self._lock:
            candidates = self.index.search(vector, k=12)
            best: Optional[HandoffMatch] = None
            for key, score in candidates:
                if score < self.similarity_threshold:
                    continue
                lock = self._locks.get(key)
                if lock is None or lock.camera_id not in allowed_sources:
                    continue
                if lock.incident_id in exclude:
                    continue
                gap = now - lock.created_ts
                if gap < self.min_gap or gap > self.max_gap:
                    continue
                if best is None or score > best.similarity:
                    best = HandoffMatch(incident_id=lock.incident_id, source_camera=lock.camera_id,
                                        similarity=float(score), latency_seconds=float(gap),
                                        hop=lock.hop)
            if best is not None:
                self.matches_total += 1
            return best

    # -- lifecycle ---------------------------------------------------------
    def revoke(self, incident_id: str) -> int:
        with self._lock:
            keys = [k for k, v in self._locks.items() if v.incident_id == incident_id]
            for k in keys:
                del self._locks[k]
                self.index.remove(k)
            self.purged_total += len(keys)
            return len(keys)

    def purge(self, now: Optional[float] = None) -> int:
        now = now or time.time()
        with self._lock:
            expired = [k for k, v in self._locks.items() if now - v.created_ts > self.ttl]
            for k in expired:
                del self._locks[k]
                self.index.remove(k)
            self.purged_total += len(expired)
            return len(expired)

    def snapshot(self, now: Optional[float] = None) -> list[dict]:
        now = now or time.time()
        with self._lock:
            return [v.public(now) for v in self._locks.values()]

    def stats(self) -> dict:
        return {
            "active_vectors": len(self.index),
            "broadcasts": self.broadcasts_total,
            "matches": self.matches_total,
            "purged": self.purged_total,
            "backend": self.index.backend,
            "dim": self.index.dim,
            "similarity_threshold": self.similarity_threshold,
            "window_seconds": [self.min_gap, self.max_gap],
            "ttl_seconds": self.ttl,
        }
