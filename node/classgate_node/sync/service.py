"""Penjadwal sinkronisasi node.

Pemilik: ST — ST-05.
Rujukan: SSOT §10.3, §12.2.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Final

from classgate_common.events import EventType

from .client import Backoff, PushResult, SyncClient
from .config import ConfigSync

PUSH_INTERVAL_S: Final = 10.0
CONFIG_INTERVAL_S: Final = 60.0
PURGE_INTERVAL_S: Final = 86_400.0

logger = logging.getLogger("classgate_node.sync")


class SyncService:
    """Dorong tiap 10 s, tarik konfigurasi tiap 60 s, pangkas event tiap hari.

    Kegagalan memakai jeda bertingkat. Pengiriman langsung dicoba lagi setelah
    ``LOCAL_VERIFY`` dan saat tarikan konfigurasi membuktikan hub sudah pulih.
    """

    def __init__(
        self,
        client: SyncClient,
        config: ConfigSync,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.config = config
        self._monotonic = monotonic
        self._backoff = Backoff()
        self._failing = False
        self._urgent = threading.Event()
        self._wake = threading.Event()
        start = monotonic()
        self.next_push = self.next_config = self.next_purge = start

    def notify(self, event_type: str) -> None:
        """Dipanggil Emitter; hanya ``LOCAL_VERIFY`` yang menyela jeda."""

        if event_type == EventType.LOCAL_VERIFY.value:
            self._urgent.set()
            self._wake.set()

    def tick(self) -> float:
        """Jalankan pekerjaan yang jatuh tempo; kembalikan detik sampai berikutnya."""

        if self._monotonic() >= self.next_config:
            recovered = self.config.pull() and self._failing
            self.next_config = self._monotonic() + CONFIG_INTERVAL_S
            if recovered:
                self._urgent.set()
        if self._urgent.is_set() or self._monotonic() >= self.next_push:
            self._urgent.clear()
            result = self.client.push()
            self._failing = result in {PushResult.FAILED, PushResult.QUARANTINED}
            if self._failing:
                delay = self._backoff.fail()
            else:
                self._backoff.reset()
                delay = PUSH_INTERVAL_S
            self.next_push = self._monotonic() + delay
        if self._monotonic() >= self.next_purge:
            self.client.store.purge()
            self.next_purge = self._monotonic() + PURGE_INTERVAL_S
        due = min(self.next_push, self.next_config, self.next_purge)
        return max(0.0, due - self._monotonic())

    def run(self, stop: threading.Event) -> None:
        """Berjalan sampai ``stop``; galat tak terduga dicatat dan dicoba lagi."""

        while not stop.is_set():
            self._wake.clear()
            try:
                delay = self.tick()
            except Exception:
                logger.exception("putaran sinkronisasi gagal")
                delay = PUSH_INTERVAL_S
            if self._urgent.is_set():
                continue
            self._wake.wait(min(delay, 1.0) if delay else 0.0)


__all__ = ["SyncService"]
