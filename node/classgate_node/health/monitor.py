"""HealthMonitor: status kamera dan HEARTBEAT node.

Pemilik: ST — ST-08.
Rujukan: SSOT §5.2, §8.4, §13; C300 §5.5; INV-01.

Frame hanya dibaca di RAM untuk menghitung kecerahan dan tanda tangan tepi.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cv2
import numpy as np
import psutil
from classgate_common.enums import StatusKamera
from classgate_common.events import EventType
from classgate_common.timeutil import format_timestamp, now_wib

from classgate_node.interfaces import Emitter, Frame
from classgate_node.pqt.profile import edge_signature, edge_signature_from_hex, edge_similarity

DOWN_AFTER_S: Final = 5.0
OCCLUDED_AFTER_S: Final = 30.0
MOVED_CHECK_S: Final = 60.0
MOVED_CONFIRMATIONS: Final = 2
MIN_FPS: Final = 8.0
FPS_WINDOW_S: Final = 60.0
HEARTBEAT_S: Final = 60.0
SAMPLE_S: Final = 1.0

logger = logging.getLogger("classgate_node.health")


@dataclass(frozen=True)
class HealthSettings:
    """Ambang hasil kalibrasi dan referensi PQT; None mematikan pemeriksaannya."""

    occluded_max_mean: float | None = None
    occluded_max_std: float | None = None
    moved_min_similarity: float | None = None
    edge_reference_hex: str | None = None
    roi: object = None
    masker: object = None


def _roi_pixels(gray: np.ndarray, roi: object) -> np.ndarray:
    if not roi:
        return gray
    polygons = roi if isinstance(roi[0][0], (list, tuple)) else [roi]  # type: ignore[index]
    mask = np.zeros(gray.shape, dtype=np.uint8)
    points = [np.rint(np.asarray(item, dtype=np.float64)).astype(np.int32) for item in polygons]
    cv2.fillPoly(mask, points, 1)
    selected = gray[mask.astype(bool)]
    return selected if selected.size else gray


class HealthMonitor:
    """``observe`` dipanggil per frame oleh pipeline; ``tick`` oleh thread terpisah."""

    def __init__(
        self,
        emitter: Emitter,
        settings: HealthSettings | None = None,
        *,
        skew_ms: Callable[[], float] = lambda: 0.0,
        data_dir: str | Path = ".",
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._emitter = emitter
        self._skew_ms = skew_ms
        self._data_dir = Path(data_dir)
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._stream_start = self._last_frame = monotonic()
        self._arrivals: deque[float] = deque()
        self._last_sample = self._last_edge = float("-inf")
        self._late_at: float | None = None
        self._dark_since: float | None = None
        self._moved_hits = 0
        self._moved = False
        self._fault: str | None = None
        self._next_heartbeat = self._stream_start + HEARTBEAT_S
        self.status: StatusKamera | None = None
        self.configure(settings or HealthSettings())

    def configure(self, settings: HealthSettings) -> None:
        """Pakai ambang/profil baru; penilaian geser dimulai dari awal."""

        reference = (
            edge_signature_from_hex(settings.edge_reference_hex)
            if settings.edge_reference_hex
            else None
        )
        with self._lock:
            self._settings = settings
            self._reference = reference
            self._dark_since = None
            self._moved_hits, self._moved = 0, False
            self._last_edge = float("-inf")
        if settings.occluded_max_mean is None or settings.occluded_max_std is None:
            logger.warning("pemeriksaan OCCLUDED mati: ambang belum diukur")
        if reference is None or settings.moved_min_similarity is None:
            logger.warning("pemeriksaan MOVED mati: ambang atau referensi PQT belum ada")

    def set_fault(self, reason: str | None) -> None:
        """Alasan pencatatan mati walau gambar ada, misalnya model belum terpasang.

        Selama ada alasan, kamera dilaporkan DEGRADED sehingga sesi menjadi tainted
        dan siswa tidak dianggap alfa karena node tidak bekerja.
        """

        with self._lock:
            self._fault = reason

    def observe(self, frame: Frame) -> None:
        """Catat kedatangan frame dan ambil contoh kecerahan/tepi berkala."""

        now = self._monotonic()
        with self._lock:
            if now - self._last_frame >= DOWN_AFTER_S:
                # Aliran baru pulih; fps dihitung dari sini, bukan dari masa putus.
                self._arrivals.clear()
                self._stream_start = now
            self._last_frame = now
            self._arrivals.append(now)
            if frame.late:
                self._late_at = now
            while self._arrivals and self._arrivals[0] < now - FPS_WINDOW_S:
                self._arrivals.popleft()
            settings, reference = self._settings, self._reference
            sample = now - self._last_sample >= SAMPLE_S
            edge = now - self._last_edge >= MOVED_CHECK_S
            if sample:
                self._last_sample = now
            if edge:
                self._last_edge = now
        dark = self._is_dark(frame, settings) if sample else None
        shifted = None
        if edge and reference is not None and settings.moved_min_similarity is not None:
            current = edge_signature(frame, masker=settings.masker)
            shifted = edge_similarity(current, reference) < settings.moved_min_similarity
        with self._lock:
            if self._settings is not settings:
                return
            if dark is not None:
                if not dark:
                    self._dark_since = None
                elif self._dark_since is None:
                    self._dark_since = now
            if shifted is not None and self._dark_since is None:
                # Dua hasil berturut-turut, agar kerumunan di pintu tidak dianggap geser.
                self._moved_hits = self._moved_hits + 1 if shifted else 0
                self._moved = self._moved_hits >= MOVED_CONFIRMATIONS

    @staticmethod
    def _is_dark(frame: Frame, settings: HealthSettings) -> bool | None:
        if settings.occluded_max_mean is None or settings.occluded_max_std is None:
            return None
        image = frame.image
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        pixels = _roi_pixels(gray, settings.roi)
        return bool(
            pixels.mean() <= settings.occluded_max_mean
            and pixels.std() <= settings.occluded_max_std
        )

    def fps(self) -> float:
        """Rata-rata frame per detik dalam 60 detik terakhir."""

        now = self._monotonic()
        with self._lock:
            recent = sum(1 for moment in self._arrivals if moment > now - FPS_WINDOW_S)
            span = min(FPS_WINDOW_S, now - self._stream_start)
        return recent / span if span > 0 else 0.0

    def seconds_since_frame(self) -> float:
        """Umur frame terakhir; dipakai watchdog runner."""

        with self._lock:
            return self._monotonic() - self._last_frame

    def _evaluate(self, now: float) -> tuple[StatusKamera, str | None]:
        idle = self.seconds_since_frame()
        fps = self.fps()
        with self._lock:
            if idle >= DOWN_AFTER_S:
                return StatusKamera.DOWN, f"tidak ada frame {idle:.0f} s"
            if self._dark_since is not None and now - self._dark_since >= OCCLUDED_AFTER_S:
                return StatusKamera.OCCLUDED, "gambar gelap dan rata"
            if self._moved:
                return StatusKamera.MOVED, "tepi gambar berbeda dari referensi PQT"
            if self._fault is not None:
                return StatusKamera.DEGRADED, self._fault
            if self._late_at is not None and now - self._late_at < FPS_WINDOW_S:
                return StatusKamera.DEGRADED, "gambar terlambat, jaringan kamera lambat"
            if now - self._stream_start >= FPS_WINDOW_S and fps < MIN_FPS:
                return StatusKamera.DEGRADED, f"fps {fps:.1f}"
        return StatusKamera.OK, None

    def tick(self) -> StatusKamera:
        """Evaluasi status; kirim event saat berubah dan HEARTBEAT tiap 60 s."""

        now = self._monotonic()
        status, detail = self._evaluate(now)
        if self.status is None and status is StatusKamera.OK and not self._arrivals:
            return status
        if status is not self.status:
            self._emitter.emit(
                EventType.CAMERA_STATUS.value,
                {"status": status.value, "sejak": format_timestamp(now_wib()), "detail": detail},
            )
            self.status = status
        if now >= self._next_heartbeat:
            self._next_heartbeat = now + HEARTBEAT_S
            self._emitter.emit(EventType.HEARTBEAT.value, self._metrics())
        return status

    def _metrics(self) -> dict[str, float]:
        megabyte = 1024 * 1024
        return {
            "cpu_pct": min(100.0, max(0.0, psutil.cpu_percent())),
            "ram_mb": round(psutil.virtual_memory().used / megabyte, 1),
            "disk_free_mb": round(shutil.disk_usage(self._data_dir).free / megabyte, 1),
            "fps": round(self.fps(), 2),
            "skew_ms": round(self._skew_ms(), 1),
        }

    def run(self, stop: threading.Event) -> None:
        """Panggil ``tick`` tiap detik sampai ``stop``."""

        while not stop.wait(SAMPLE_S):
            try:
                self.tick()
            except Exception:
                logger.exception("putaran kesehatan gagal")


__all__ = ["HealthMonitor", "HealthSettings"]
