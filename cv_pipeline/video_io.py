"""Video I/O helpers: H.264 encoding via ffmpeg and looping/RTSP frame sources."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from typing import Optional

import cv2
import numpy as np

_FFMPEG_LOCK = threading.Lock()
_FFMPEG_CACHE: Optional[str] = None


def ffmpeg_exe() -> Optional[str]:
    """Locate an ffmpeg binary (imageio-ffmpeg wheel first, then PATH)."""
    global _FFMPEG_CACHE
    with _FFMPEG_LOCK:
        if _FFMPEG_CACHE is None:
            candidate = shutil.which("ffmpeg")
            try:
                import imageio_ffmpeg

                candidate = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                pass
            _FFMPEG_CACHE = candidate or ""
        return _FFMPEG_CACHE or None


class VideoWriter:
    """Writes browser-compatible H.264/MP4 when ffmpeg exists, else cv2 fallback."""

    def __init__(self, path: str, fps: int = 15, crf: int = 26, preset: str = "veryfast"):
        self.path = path
        self.fps = max(1, int(fps))
        self.size: Optional[tuple[int, int]] = None
        self.codec = "unknown"
        self._proc: Optional[subprocess.Popen] = None
        self._cv2_writer: Optional[cv2.VideoWriter] = None
        self._closed = True
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self._crf = crf
        self._preset = preset

    def _start(self, width: int, height: int) -> None:
        width -= width % 2
        height -= height % 2
        self.size = (width, height)
        exe = ffmpeg_exe()
        if exe:
            cmd = [
                exe, "-y", "-loglevel", "error",
                "-f", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{width}x{height}", "-r", str(self.fps), "-i", "-",
                "-an", "-c:v", "libx264", "-preset", self._preset, "-crf", str(self._crf),
                "-pix_fmt", "yuv420p", "-profile:v", "main", "-g", str(self.fps * 2),
                "-movflags", "+faststart", self.path,
            ]
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE)
            self.codec = "h264"
        else:
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            self._cv2_writer = cv2.VideoWriter(self.path, fourcc, self.fps, (width, height))
            self.codec = "mp4v"
        self._closed = False

    def write(self, frame: np.ndarray) -> None:
        if self._closed and self.size is None:
            h, w = frame.shape[:2]
            self._start(w, h)
        if self.size is not None:
            h, w = frame.shape[:2]
            if (w, h) != self.size:
                frame = cv2.resize(frame, self.size)
        if self._proc is not None and self._proc.stdin is not None:
            try:
                self._proc.stdin.write(frame.tobytes())
            except (BrokenPipeError, ValueError):
                pass
        elif self._cv2_writer is not None:
            self._cv2_writer.write(frame)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=30)
            except Exception:
                self._proc.kill()
            self._proc = None
        if self._cv2_writer is not None:
            self._cv2_writer.release()
            self._cv2_writer = None

    def __enter__(self) -> "VideoWriter":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class FrameSource:
    """Frame reader for demo files (looping, wall-clock aligned) or live RTSP."""

    def __init__(self, source: str | int, loop: bool = True, target_fps: float = 15.0):
        self.source = source
        self.loop = loop
        self.target_fps = target_fps
        self.cap: Optional[cv2.VideoCapture] = None
        self.fps = float(target_fps)
        self.index = 0
        self.frame_count = 0
        self.ahead = False
        self._next_emit = 0.0
        self._open()

    @property
    def is_live(self) -> bool:
        return isinstance(self.source, str) and self.source.lower().startswith(
            ("rtsp://", "rtsps://", "http://", "https://", "rtmp://")
        )

    @property
    def duration(self) -> float:
        return self.frame_count / self.fps if self.fps else 0.0

    def _open(self) -> bool:
        if isinstance(self.source, str) and not self.is_live and not os.path.exists(self.source):
            self.cap = None
            return False
        self.cap = cv2.VideoCapture(self.source)
        if not self.cap or not self.cap.isOpened():
            self.cap = None
            return False
        self.index = 0
        if self.is_live:
            try:
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            self.frame_count = 0
        else:
            src_fps = self.cap.get(cv2.CAP_PROP_FPS) or 0
            if 1 <= src_fps <= 120:
                self.fps = float(src_fps)
            self.frame_count = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if self.frame_count < 0:
                self.frame_count = 0
        return True

    def reopen(self) -> bool:
        self.release()
        return self._open()

    def _read_raw(self) -> Optional[np.ndarray]:
        if self.cap is None and not self._open():
            return None
        ok, frame = self.cap.read() if self.cap is not None else (False, None)
        if not ok or frame is None:
            if self.loop and not self.is_live:
                if not self.reopen():
                    return None
                ok, frame = self.cap.read() if self.cap is not None else (False, None)
            if not ok or frame is None:
                return None
        return frame

    def read(self, pace: bool = True) -> Optional[np.ndarray]:
        """Sequential read with optional real-time pacing."""
        if pace and self._next_emit:
            wait = self._next_emit - time.monotonic()
            if wait > 0:
                time.sleep(min(wait, 0.25))
        frame = self._read_raw()
        if frame is None:
            return None
        self.index += 1
        if pace:
            self._next_emit = time.monotonic() + 1.0 / max(self.fps, 1.0)
        return frame

    def read_index(self, target_index: int, max_skip: int = 60) -> Optional[np.ndarray]:
        """Read exactly the frame at `target_index` of the clip timeline.

        Returns None when the wall clock has not reached that frame yet
        (`ahead` is set) so a fast machine never fast-forwards a demo clip and
        never desynchronises the other cameras. When the machine is too slow,
        frames are dropped instead.
        """
        if self.is_live or self.frame_count <= 0:
            return self.read(pace=False)
        target = target_index % self.frame_count
        if target + 2 < self.index:
            if not self.reopen():
                return None
        skipped = 0
        while self.index < target and skipped < max_skip:
            if self._read_raw() is None:
                return None
            self.index += 1
            skipped += 1
        if self.index > target:
            self.ahead = True
            return None
        frame = self._read_raw()
        if frame is None:
            return None
        self.index += 1
        self.ahead = False
        return frame

    def release(self) -> None:
        if self.cap is not None:
            self.cap.release()
            self.cap = None
