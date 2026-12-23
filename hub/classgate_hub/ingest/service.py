"""Penerimaan batch event dan ChainVerifier.

Pemilik: ST — ST-06.
Rujukan: SSOT §8.2-8.6, §11.1; INV-03 s.d. INV-05.

Satu batch diterima utuh atau ditolak utuh. Baris ``node`` dikunci selama
pemeriksaan sehingga dua kiriman bersamaan dari node yang sama tetap berurutan.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from classgate_common.events import validate_event
from classgate_common.hashing import genesis_hash, verify_event_hash
from classgate_common.signing import verify_event
from classgate_common.timeutil import now_wib, parse_timestamp
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import EventNode, KarantinaEvent, Node, TiketKoreksi

from .nodes import get_node, node_public_key


@dataclass
class IngestResult:
    """Hasil satu batch: tepat satu dari tiga bidang pertama terisi."""

    ack_seq: int | None = None
    expected_seq: int | None = None
    quarantine_id: str | None = None
    accepted: list[EventNode] = field(default_factory=list)
    replayed: list[EventNode] = field(default_factory=list)


class _Broken(Exception):
    """Event tidak lolos pemeriksaan integritas."""


def open_ticket(session: Session, node_id: str, jenis: str, isi: str) -> None:
    """Buka satu tiket per node dan jenis; tiket yang masih terbuka tidak digandakan."""

    existing = session.scalar(
        select(TiketKoreksi.id).where(
            TiketKoreksi.node_id == node_id,
            TiketKoreksi.jenis == jenis,
            TiketKoreksi.status == "TERBUKA",
        )
    )
    if existing is None:
        session.add(TiketKoreksi(node_id=node_id, jenis=jenis, isi=isi, status="TERBUKA"))


class IngestService:
    """Verifikasi rantai lalu simpan event node."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def ingest(self, node_id: str, events: Sequence[Mapping[str, Any]]) -> IngestResult:
        """Terima batch urut ``seq``; aman diulang untuk batch yang sama."""

        node = get_node(self.session, node_id, lock=True)
        if node.kelas_id is None:
            raise ApiError("NODE_DIGANTI", "Node ini sudah diganti.", status_code=401)
        key = node_public_key(node)
        seq = node.last_seq
        previous = node.last_hash or genesis_hash(node_id)
        known = self._known(node_id, events)
        accepted: list[EventNode] = []
        try:
            for event in events:
                self._check(event, node_id, key)
                number = int(event["seq"])
                if number <= seq:
                    if known.get(number, previous if number == seq else None) != event["hash"]:
                        raise _Broken(f"seq {number} sudah tercatat dengan isi berbeda")
                    continue
                if number > seq + 1:
                    self.session.rollback()
                    return IngestResult(expected_seq=node_seq(self.session, node_id) + 1)
                if event["prev_hash"] != previous:
                    raise _Broken(f"prev_hash seq {number} tidak cocok")
                accepted.append(self._row(event))
                seq, previous = number, str(event["hash"])
            self._reject_reused_ids(accepted)
        except _Broken as exc:
            return self._quarantine(node, events, str(exc))
        self.session.add_all(accepted)
        node.last_seq = seq
        node.last_hash = previous if seq else None
        node.terakhir_terlihat = now_wib()
        self.session.commit()
        return IngestResult(ack_seq=seq, accepted=accepted, replayed=self._stored(node_id, known))

    def _stored(self, node_id: str, known: Mapping[int, str]) -> list[EventNode]:
        """Event kiriman ulang; balasan sebelumnya hilang atau efeknya terputus."""

        if not known:
            return []
        return list(
            self.session.scalars(
                select(EventNode)
                .where(EventNode.node_id == node_id, EventNode.seq.in_(known))
                .order_by(EventNode.seq)
            )
        )

    def _known(self, node_id: str, events: Sequence[Mapping[str, Any]]) -> dict[int, str]:
        numbers = [event["seq"] for event in events if isinstance(event.get("seq"), int)]
        if not numbers:
            return {}
        rows = self.session.execute(
            select(EventNode.seq, EventNode.hash).where(
                EventNode.node_id == node_id,
                EventNode.seq.between(min(numbers), max(numbers)),
            )
        ).all()
        return {int(row.seq): str(row.hash) for row in rows}

    @staticmethod
    def _check(event: Mapping[str, Any], node_id: str, key: Any) -> None:
        label = f"seq {event.get('seq')}"
        try:
            validate_event(event)
            intact = verify_event_hash(event)
        except ValueError as exc:
            raise _Broken(f"skema {label} tidak valid") from exc
        if event["node_id"] != node_id:
            raise _Broken(f"node_id {label} berbeda dari pengirim")
        if not intact:
            raise _Broken(f"hash {label} tidak cocok")
        if not verify_event(key, event):
            raise _Broken(f"tanda tangan {label} tidak sah")

    def _reject_reused_ids(self, rows: Sequence[EventNode]) -> None:
        ids = [row.event_id for row in rows]
        duplicate = len(set(ids)) != len(ids) or (
            ids
            and self.session.scalar(
                select(EventNode.event_id).where(EventNode.event_id.in_(ids)).limit(1)
            )
            is not None
        )
        if duplicate:
            raise _Broken("event_id sudah dipakai event lain")

    @staticmethod
    def _row(event: Mapping[str, Any]) -> EventNode:
        return EventNode(
            event_id=event["event_id"],
            node_id=event["node_id"],
            seq=event["seq"],
            type=event["type"],
            ts=parse_timestamp(event["ts"]),
            payload=event["payload"],
            clock_suspect=event["clock_suspect"],
            prev_hash=event["prev_hash"],
            hash=event["hash"],
            sig=base64.b64decode(event["sig"]),
            diterima_pada=now_wib(),
        )

    def _quarantine(
        self, node: Node, events: Sequence[Mapping[str, Any]], reason: str
    ) -> IngestResult:
        """Simpan batch rusak dan buka tiket INTEGRITAS.

        Node mengirim ulang batch yang sama sampai diperbaiki, jadi kiriman
        identik memakai ulang catatan karantina yang belum ditangani.
        """

        batch = [dict(event) for event in events]
        latest = self.session.scalar(
            select(KarantinaEvent)
            .where(KarantinaEvent.node_id == node.id, KarantinaEvent.ditangani_pada.is_(None))
            .order_by(KarantinaEvent.id.desc())
            .limit(1)
        )
        if latest is None or latest.batch != batch:
            latest = KarantinaEvent(node_id=node.id, batch=batch, alasan=reason[:255])
            self.session.add(latest)
            open_ticket(
                self.session, node.id, "INTEGRITAS", f"Batch event {node.id} dikarantina: {reason}."
            )
        node.terakhir_terlihat = now_wib()
        self.session.commit()
        return IngestResult(quarantine_id=str(latest.id))


def node_seq(session: Session, node_id: str) -> int:
    """``seq`` terakhir yang tersimpan untuk satu node."""

    return int(session.scalar(select(Node.last_seq).where(Node.id == node_id)) or 0)


__all__ = ["IngestResult", "IngestService", "open_ticket"]
