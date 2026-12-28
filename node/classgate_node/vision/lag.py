"""LagMeter: mengukur gambar kamera yang datang terlambat.

Pemilik: ST — ST-08.
Rujukan: SSOT §12, §13.

Jaringan yang lebih lambat dari laju video membuat kamera menahan gambar, sehingga
keterlambatannya menumpuk sementara fps masih terlihat wajar.
"""

from __future__ import annotations

import math
import statistics
import time
from collections import deque
from typing import Final

MAX_LAG_S: Final = 1.5
LATE_AFTER_S: Final = 5.0
BASELINE_S: Final = 300.0
BUCKET_S: Final = 1.0


def steady_clock() -> float:
    """Jam yang tidak ikut dipercepat saat waktu sistem disesuaikan (NTP, hypervisor)."""

    raw = getattr(time, "CLOCK_MONOTONIC_RAW", None)
    # perf_counter: time.monotonic di Windows hanya berganti tiap ±15 ms.
    return time.perf_counter() if raw is None else time.clock_gettime(raw)


class LagMeter:
    """Bandingkan jam tiba dengan jam putar video dalam satu sambungan.

    Selisih terkecil selama ``BASELINE_S`` dianggap tepat waktu. Nilai yang dipakai
    adalah median per detik, karena C100 memberi sebagian frame cap waktu yang meloncat.
    """

    def __init__(self) -> None:
        self.lag_s = 0.0
        self._bucket: list[float] = []
        self._bucket_started: float | None = None
        self._history: deque[tuple[float, float]] = deque()
        self._late_since: float | None = None

    def update(self, arrived_s: float, position_s: float) -> bool:
        """True bila gambar terlambat lebih dari ``MAX_LAG_S`` selama ``LATE_AFTER_S``."""

        if not math.isfinite(position_s) or position_s <= 0.0:
            return False
        if self._bucket_started is None:
            self._bucket_started = arrived_s
        self._bucket.append(arrived_s - position_s)
        if arrived_s - self._bucket_started >= BUCKET_S:
            offset = statistics.median(self._bucket)
            self._bucket.clear()
            self._bucket_started = arrived_s
            self._history.append((arrived_s, offset))
            while self._history[0][0] < arrived_s - BASELINE_S:
                self._history.popleft()
            self.lag_s = offset - min(value for _, value in self._history)
            if self.lag_s <= MAX_LAG_S:
                self._late_since = None
            elif self._late_since is None:
                self._late_since = arrived_s
        return self._late_since is not None and arrived_s - self._late_since >= LATE_AFTER_S


__all__ = ["BASELINE_S", "LATE_AFTER_S", "MAX_LAG_S", "LagMeter", "steady_clock"]
