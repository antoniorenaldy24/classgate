"""FrameSource untuk RTSP, berkas video, dan webcam.

Pemilik: SC — SC-03.
Rujukan: SSOT §5.2.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Protocol

import cv2
import numpy as np
from classgate_common.timeutil import format_timestamp, now_wib

from ..interfaces import Frame
from .lag import LagMeter, steady_clock

logger = logging.getLogger("classgate_node.source")


class Capture(Protocol):
    """Bagian kecil cv2.VideoCapture yang dipakai sumber frame."""

    def isOpened(self) -> bool: ...

    def read(self) -> tuple[bool, np.ndarray | None]: ...

    def release(self) -> None: ...


READ_TIMEOUT_S = 5.0
"""Batas baca stream. Setelah batas ini OpenCV masih mengeluarkan sisa frame lama
dari dekoder, jadi pembacaan yang selama ini dianggap putus, bukan frame baru."""

CaptureFactory = Callable[[str | int], Capture]

REMOTE_PREFIXES = ("rtsp://", "rtmp://", "http://", "https://")


def _is_remote(source: str) -> bool:
    return source.lower().startswith(REMOTE_PREFIXES)


def _position_s(capture: Capture) -> float:
    """Jam putar video; 0 bila sumber tidak menyediakannya."""

    getter = getattr(capture, "get", None)
    return 0.0 if getter is None else float(getter(cv2.CAP_PROP_POS_MSEC)) / 1000.0


def _open_capture(source: str | int) -> Capture:
    """Buka capture OpenCV; RTSP memakai FFmpeg dengan transport TCP."""

    if isinstance(source, str) and _is_remote(source):
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        timeout_ms = int(READ_TIMEOUT_S * 1000)
        props = [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
            timeout_ms,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC,
            timeout_ms,
        ]
        capture = cv2.VideoCapture(source, cv2.CAP_FFMPEG, props)
    else:
        capture = cv2.VideoCapture(source)
    return capture


class OpenCVFrameSource:
    """Sumber frame dengan resize, batas fps, dan reconnect ber-backoff.

    `index` adalah urutan frame yang dikirim (mulai 0). `dropped_before` adalah
    jumlah frame yang dilewati sebelum frame ini karena batas fps atau kegagalan
    baca. Sumber berkas berhenti di EOF; RTSP dan webcam tersambung ulang.
    """

    def __init__(
        self,
        source: str | int,
        *,
        proc_width: int = 1280,
        proc_height: int = 720,
        proc_fps: float = 12.0,
        healthy_timeout_s: float = 5.0,
        reconnect_initial_s: float = 0.5,
        reconnect_max_s: float = 5.0,
        loop_file: bool = False,
        capture_factory: CaptureFactory | None = None,
        monotonic: Callable[[], float] = steady_clock,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = now_wib,
    ) -> None:
        if proc_width <= 0 or proc_height <= 0:
            raise ValueError("proc_width dan proc_height harus positif")
        if proc_fps <= 0:
            raise ValueError("proc_fps harus positif")
        if healthy_timeout_s <= 0:
            raise ValueError("healthy_timeout_s harus positif")
        if reconnect_initial_s <= 0 or reconnect_max_s < reconnect_initial_s:
            raise ValueError("parameter backoff tidak valid")

        self.source = source
        self.proc_width = proc_width
        self.proc_height = proc_height
        self.proc_fps = proc_fps
        self.healthy_timeout_s = healthy_timeout_s
        self.reconnect_initial_s = reconnect_initial_s
        self.reconnect_max_s = reconnect_max_s
        self.loop_file = loop_file

        self._capture_factory = capture_factory or _open_capture
        self._monotonic = monotonic
        self._sleep = sleep
        self._now = now
        self._is_file = isinstance(source, str) and not _is_remote(source)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._capture: Capture | None = None
        self._last_frame_at: float | None = None

    @property
    def is_file(self) -> bool:
        """True bila sumber adalah berkas video lokal."""

        return self._is_file

    def frames(self) -> Iterator[Frame]:
        """Hasilkan frame yang sudah di-resize sampai sumber berhenti/ditutup."""

        capture: Capture | None = None
        dropped = 0
        index = 0
        next_due: float | None = None
        backoff = self.reconnect_initial_s
        emit_interval = 1.0 / self.proc_fps
        meter = LagMeter()

        try:
            while not self._stop.is_set():
                if capture is None:
                    capture = self._capture_factory(self.source)
                    if not capture.isOpened():
                        capture.release()
                        capture = None
                        if self._is_file:
                            raise FileNotFoundError(
                                f"sumber video tidak dapat dibuka: {self.source}"
                            )
                        self._sleep(backoff)
                        backoff = min(backoff * 2.0, self.reconnect_max_s)
                        continue
                    backoff = self.reconnect_initial_s
                    meter = LagMeter()
                    with self._lock:
                        self._capture = capture

                read_started = self._monotonic()
                ok, image = capture.read()
                read_at = self._monotonic()
                stale = not self._is_file and read_at - read_started >= READ_TIMEOUT_S
                if not ok or image is None or stale:
                    dropped += 1
                    capture.release()
                    capture = None
                    with self._lock:
                        self._capture = None
                    if self._is_file and not self.loop_file:
                        break
                    self._sleep(backoff)
                    backoff = min(backoff * 2.0, self.reconnect_max_s)
                    continue

                with self._lock:
                    self._last_frame_at = read_at

                late = not self._is_file and meter.update(read_at, _position_s(capture))
                if not late and next_due is not None and read_at < next_due:
                    dropped += 1
                    continue

                resized = cv2.resize(
                    image,
                    (self.proc_width, self.proc_height),
                    interpolation=cv2.INTER_AREA,
                )
                yield Frame(
                    image=resized,
                    ts=format_timestamp(self._now()),
                    index=index,
                    dropped_before=dropped,
                    late=late,
                    full=image if image.shape[1] > self.proc_width else None,
                )
                index += 1
                dropped = 0
                # Jadwal berjalan dari jatuh tempo, bukan dari frame terakhir; bila tidak,
                # kamera 15 fps dengan batas 12 hanya menghasilkan 7,5 fps.
                due = read_at if next_due is None else next_due
                next_due = max(due + emit_interval, read_at - emit_interval)
                backoff = self.reconnect_initial_s
                if late:
                    # Gambar lama masih menumpuk di kamera; sambungan baru mulai dari sekarang.
                    logger.warning("gambar terlambat %.1f s; menyambung ulang", meter.lag_s)
                    capture.release()
                    capture = None
                    with self._lock:
                        self._capture = None
        finally:
            with self._lock:
                self._capture = None
            if capture is not None:
                capture.release()

    def healthy(self) -> bool:
        """False bila belum ada frame atau frame terakhir lebih dari 5 detik lalu."""

        with self._lock:
            last = self._last_frame_at
        return last is not None and self._monotonic() - last <= self.healthy_timeout_s

    def close(self) -> None:
        """Hentikan iterasi dan lepaskan capture."""

        self._stop.set()
        with self._lock:
            capture = self._capture
            self._capture = None
        if capture is not None:
            capture.release()

    def __enter__(self) -> OpenCVFrameSource:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# Nama pendek untuk pemakai yang tidak ingin detail backend OpenCV.
FrameSource = OpenCVFrameSource

__all__ = ["Capture", "FrameSource", "OpenCVFrameSource"]
