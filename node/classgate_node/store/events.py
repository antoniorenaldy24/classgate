"""EventStore/Outbox berantai hash dan Emitter node.

Pemilik: ST — ST-04.
Rujukan: SSOT §8.2-8.4, §10.2, §10.3.

``seq`` dan ``prev_hash`` dibaca dan ditulis dalam satu transaksi ``BEGIN
IMMEDIATE``. Proses yang mati di tengah penulisan membatalkan event itu saja,
sehingga rantai tidak pernah bercelah.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from classgate_common.events import PAYLOAD_MODELS, EventType, validate_event
from classgate_common.hashing import genesis_hash, hash_event, verify_event_hash
from classgate_common.signing import sign_event, verify_event
from classgate_common.timeutil import format_timestamp, now_wib, parse_timestamp
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from ulid import ULID

from .database import NodeDatabase

BATCH_LIMIT: Final = 200
RETENTION: Final = timedelta(days=30)

logger = logging.getLogger("classgate_node.store")


@dataclass(frozen=True)
class ChainReport:
    """Hasil pemeriksaan rantai event lokal."""

    valid: bool
    checked: int
    last_seq: int
    error: str | None = None


class EventStore:
    """Penyimpanan event bertanda tangan sekaligus outbox sinkronisasi."""

    def __init__(
        self,
        database: NodeDatabase,
        node_id: str,
        private_key: Ed25519PrivateKey,
        *,
        clock: Callable[[], datetime] = now_wib,
    ) -> None:
        self.database = database
        self.node_id = node_id
        self._private_key = private_key
        self._clock = clock

    def _tail(self) -> tuple[int, str]:
        for table in ("event_outbox", "checkpoint"):
            column = "envelope_json" if table == "event_outbox" else "hash"
            rows = self.database.query(
                f"SELECT seq, {column} AS isi FROM {table} ORDER BY seq DESC LIMIT 1"
            )
            if rows:
                value = str(rows[0]["isi"])
                last_hash = json.loads(value)["hash"] if table == "event_outbox" else value
                return int(rows[0]["seq"]), str(last_hash)
        return 0, genesis_hash(self.node_id)

    @property
    def last_seq(self) -> int:
        """``seq`` terakhir yang pernah ditulis, termasuk yang sudah dipangkas."""

        return self._tail()[0]

    def append(
        self, event_type: str, payload: Mapping[str, Any], *, clock_suspect: bool = False
    ) -> dict[str, Any]:
        """Validasi, rantai, tanda tangani, dan simpan satu event."""

        kind = EventType(event_type)
        clean = PAYLOAD_MODELS[kind].model_validate(dict(payload)).model_dump(mode="json")
        with self.database.transaction() as connection:
            last_seq, prev_hash = self._tail()
            timestamp = format_timestamp(self._clock())
            body: dict[str, Any] = {
                "event_id": str(ULID()),
                "node_id": self.node_id,
                "seq": last_seq + 1,
                "type": kind.value,
                "ts": timestamp,
                "payload": clean,
                "clock_suspect": clock_suspect,
            }
            envelope = {**body, "prev_hash": prev_hash, "hash": hash_event(prev_hash, body)}
            envelope["sig"] = sign_event(self._private_key, envelope)
            validate_event(envelope)
            connection.execute(
                "INSERT INTO event_outbox (seq, event_id, envelope_json, synced, dibuat_pada)"
                " VALUES (?, ?, ?, 0, ?)",
                (
                    envelope["seq"],
                    envelope["event_id"],
                    json.dumps(envelope, ensure_ascii=False, separators=(",", ":")),
                    timestamp,
                ),
            )
        return envelope

    def pending(self, limit: int = BATCH_LIMIT) -> list[dict[str, Any]]:
        """Event yang belum diakui hub, urut ``seq``."""

        rows = self.database.query(
            "SELECT envelope_json FROM event_outbox WHERE synced = 0 ORDER BY seq LIMIT ?",
            (min(limit, BATCH_LIMIT),),
        )
        return [json.loads(row["envelope_json"]) for row in rows]

    def pending_count(self) -> int:
        """Jumlah event yang menunggu dikirim."""

        rows = self.database.query("SELECT COUNT(*) AS n FROM event_outbox WHERE synced = 0")
        return int(rows[0]["n"])

    def mark_synced(self, ack_seq: int) -> None:
        """Tandai semua event sampai ``ack_seq`` sudah diterima hub."""

        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE event_outbox SET synced = 1, disinkron_pada = ?"
                " WHERE seq <= ? AND synced = 0",
                (format_timestamp(self._clock()), ack_seq),
            )

    def rewind(self, expected_seq: int) -> bool:
        """Kirim ulang mulai ``expected_seq``; False bila event itu sudah tidak ada."""

        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT 1 FROM event_outbox WHERE seq = ?", (expected_seq,)
            ).fetchone()
            if row is None:
                return False
            connection.execute(
                "UPDATE event_outbox SET synced = 0, disinkron_pada = NULL WHERE seq >= ?",
                (expected_seq,),
            )
        return True

    def purge(self) -> int:
        """Hapus event yang sudah tersinkron lebih dari 30 hari.

        Hanya awalan yang utuh yang dipangkas. ``checkpoint`` menyimpan hash
        terakhir yang dihapus agar sisa rantai tetap dapat diperiksa.
        """

        limit = self._clock() - RETENTION
        with self.database.transaction() as connection:
            last: tuple[int, str] | None = None
            for row in connection.execute(
                "SELECT seq, synced, disinkron_pada, envelope_json FROM event_outbox ORDER BY seq"
            ):
                if not row["synced"] or parse_timestamp(row["disinkron_pada"]) >= limit:
                    break
                last = int(row["seq"]), str(json.loads(row["envelope_json"])["hash"])
            if last is None:
                return 0
            connection.execute(
                "INSERT OR REPLACE INTO checkpoint (seq, hash, pada) VALUES (?, ?, ?)",
                (*last, format_timestamp(self._clock())),
            )
            return connection.execute(
                "DELETE FROM event_outbox WHERE seq <= ?", (last[0],)
            ).rowcount

    def verify_chain(self, public_key: Ed25519PublicKey | None = None) -> ChainReport:
        """Periksa urutan, ``prev_hash``, hash, dan tanda tangan event lokal."""

        key = public_key or self._private_key.public_key()
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT seq, hash FROM checkpoint ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            seq, previous = (
                (int(row["seq"]), str(row["hash"])) if row else (0, genesis_hash(self.node_id))
            )
            checked = 0
            for item in connection.execute(
                "SELECT seq, envelope_json FROM event_outbox ORDER BY seq"
            ):
                event = json.loads(item["envelope_json"])
                error = None
                if item["seq"] != seq + 1 or event["seq"] != seq + 1:
                    error = f"celah seq: diharapkan {seq + 1}, ditemukan {item['seq']}"
                elif event["prev_hash"] != previous:
                    error = f"prev_hash seq {seq + 1} tidak cocok"
                elif not verify_event_hash(event):
                    error = f"hash seq {seq + 1} tidak cocok"
                elif not verify_event(key, event):
                    error = f"tanda tangan seq {seq + 1} tidak sah"
                if error is not None:
                    return ChainReport(False, checked, seq, error)
                seq, previous = seq + 1, str(event["hash"])
                checked += 1
        return ChainReport(True, checked, seq)


class StoreEmitter:
    """Implementasi ``Emitter`` yang menulis ke EventStore."""

    def __init__(
        self,
        store: EventStore,
        *,
        clock_suspect: Callable[[], bool] = lambda: False,
        on_emit: Callable[[str], None] | None = None,
    ) -> None:
        self.store = store
        self._clock_suspect = clock_suspect
        self._on_emit = on_emit

    def emit(self, type: str, payload: dict[str, Any]) -> str:
        """Tulis satu event dan kembalikan ``event_id``."""

        event = self.store.append(type, payload, clock_suspect=self._clock_suspect())
        if self._on_emit is not None:
            try:
                self._on_emit(event["type"])
            except Exception:
                logger.exception("pemberitahuan event gagal")
        return str(event["event_id"])


__all__ = ["BATCH_LIMIT", "RETENTION", "ChainReport", "EventStore", "StoreEmitter"]
