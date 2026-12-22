"""Pendorong event dari outbox ke hub.

Pemilik: ST — ST-05.
Rujukan: SSOT §8.6, §9.9, §12.2.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any, Final

from classgate_common.timeutil import CLOCK_SUSPECT_MS, CLOCK_WARN_MS, now_wib

from classgate_node.identity import NodeIdentity
from classgate_node.store import EventStore

from .transport import HubResponse, HubTransport, TransportError

EVENTS_PATH: Final = "/api/v1/sync/events"
BACKOFF_START_S: Final = 2.0
BACKOFF_MAX_S: Final = 300.0

logger = logging.getLogger("classgate_node.sync")


class PushResult(StrEnum):
    """Hasil satu putaran pengiriman."""

    IDLE = "IDLE"
    SENT = "SENT"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class ClockMonitor:
    """Selisih jam node terhadap hub dari header ``Date`` balasan HTTP."""

    def __init__(self, clock: Callable[[], datetime] = now_wib) -> None:
        self._clock = clock
        self.skew_ms = 0.0

    def observe(self, response: HubResponse) -> None:
        """Perbarui selisih; ``Date`` berpresisi 1 s sehingga dipakai titik tengahnya."""

        value = response.headers.get("date")
        if value is None:
            return
        try:
            hub = parsedate_to_datetime(value) + timedelta(milliseconds=500)
        except ValueError:
            return
        was_suspect = self.suspect()
        self.skew_ms = (self._clock() - hub).total_seconds() * 1000.0
        if abs(self.skew_ms) > CLOCK_WARN_MS:
            logger.warning("selisih jam node-hub", extra={"skew_ms": round(self.skew_ms)})
        elif was_suspect:
            logger.info("jam node kembali selaras dengan hub")

    def suspect(self) -> bool:
        """True bila event berikutnya wajib ditandai ``clock_suspect``."""

        return abs(self.skew_ms) > CLOCK_SUSPECT_MS


class Backoff:
    """Jeda ulang 2, 4, 8, ... sampai 300 detik."""

    def __init__(self) -> None:
        self._next = BACKOFF_START_S

    def fail(self) -> float:
        """Jeda untuk kegagalan ini, lalu gandakan jeda berikutnya."""

        delay = self._next
        self._next = min(self._next * 2, BACKOFF_MAX_S)
        return delay

    def reset(self) -> None:
        """Kembali ke jeda awal setelah berhasil."""

        self._next = BACKOFF_START_S


def _field(response: HubResponse, name: str) -> Any:
    try:
        data = json.loads(response.body)
    except ValueError:
        return None
    return data.get(name) if isinstance(data, dict) else None


class SyncClient:
    """Kirim event urut ``seq`` dan tandai yang sudah diakui hub."""

    def __init__(
        self,
        store: EventStore,
        identity: NodeIdentity,
        transport: HubTransport,
        *,
        clock_monitor: ClockMonitor | None = None,
    ) -> None:
        self.store = store
        self.identity = identity
        self.transport = transport
        self.clock_monitor = clock_monitor or ClockMonitor()
        self.quarantine_id: str | None = None

    def push(self) -> PushResult:
        """Kirim semua event tertunda, maksimum 200 per batch."""

        sent = False
        realigned = False
        while batch := self.store.pending():
            body = json.dumps(
                {"node_id": self.identity.node_id, "events": batch}, separators=(",", ":")
            ).encode()
            headers = {
                "Content-Type": "application/json",
                "X-Node-Id": self.identity.node_id,
            }
            try:
                response = self.transport.request("POST", EVENTS_PATH, headers=headers, body=body)
            except TransportError as exc:
                logger.warning("sinkronisasi gagal: %s", exc)
                return PushResult.FAILED
            self.clock_monitor.observe(response)
            if response.status == 200:
                ack = _field(response, "ack_seq")
                if not isinstance(ack, int) or not batch[0]["seq"] <= ack <= self.store.last_seq:
                    logger.error("ack_seq hub tidak masuk akal")
                    return PushResult.FAILED
                self.store.mark_synced(ack)
                self.quarantine_id = None
                sent, realigned = True, False
                continue
            if response.status == 409 and not realigned:
                expected = _field(response, "expected_seq")
                if isinstance(expected, int) and self._realign(expected):
                    realigned = True
                    continue
            if response.status == 422 and (found := _field(response, "quarantine_id")):
                self.quarantine_id = str(found)
                logger.error("batch dikarantina hub", extra={"quarantine_id": self.quarantine_id})
                return PushResult.QUARANTINED
            logger.warning("hub menolak batch", extra={"status": response.status})
            return PushResult.FAILED
        return PushResult.SENT if sent else PushResult.IDLE

    def _realign(self, expected: int) -> bool:
        """Selaraskan outbox dengan ``expected_seq``; False bila event itu tidak ada lagi."""

        if expected > self.store.last_seq + 1 or expected < 1:
            logger.error("hub mengharapkan seq di luar rantai node", extra={"seq": expected})
            return False
        self.store.mark_synced(expected - 1)
        if expected <= self.store.last_seq and not self.store.rewind(expected):
            logger.error("event yang diminta hub sudah dipangkas", extra={"seq": expected})
            return False
        return True


__all__ = ["BACKOFF_MAX_S", "Backoff", "ClockMonitor", "PushResult", "SyncClient"]
