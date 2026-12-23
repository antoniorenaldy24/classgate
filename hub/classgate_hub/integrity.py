"""Pemeriksa integritas rantai ``event_node`` dan ``log_audit``.

Pemilik: ST — ST-16.
Rujukan: SSOT §3 (INV-12), §8.3, §11.1; TC-38.

Setiap event diperiksa hash, sambungan, urutan ``seq``, dan tanda tangannya; ujung
rantai dicocokkan dengan catatan node. Ujung ``log_audit`` tidak dicatat di tempat
lain, jadi pemotongan baris terakhir hanya terlihat lewat berkas jangkar yang
disimpan bersama cadangan harian.
"""

from __future__ import annotations

import argparse
import base64
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from classgate_common.hashing import genesis_hash, verify_event_hash
from classgate_common.signing import verify_event
from classgate_common.timeutil import WIB, format_timestamp
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.db import create_engine_for, create_session_factory
from classgate_hub.models import EventNode, LogAudit, Node
from classgate_hub.services.audit import GENESIS_AUDIT_HASH, audit_hash
from classgate_hub.settings import get_settings

_CHUNK = 1000


def _envelope(row: EventNode) -> dict[str, Any]:
    moment = row.ts if row.ts.tzinfo is not None else row.ts.replace(tzinfo=WIB)
    return {
        "event_id": row.event_id,
        "node_id": row.node_id,
        "seq": row.seq,
        "type": row.type,
        "ts": format_timestamp(moment),
        "payload": row.payload,
        "clock_suspect": row.clock_suspect,
        "prev_hash": row.prev_hash,
        "hash": row.hash,
        "sig": base64.b64encode(row.sig).decode(),
    }


def check_events(session: Session) -> Iterator[str]:
    """Masalah pada rantai setiap node."""

    known = set()
    for node in session.scalars(select(Node).order_by(Node.id)):
        known.add(node.id)
        key = (
            Ed25519PublicKey.from_public_bytes(node.pubkey_ed25519) if node.pubkey_ed25519 else None
        )
        seq, previous = 0, genesis_hash(node.id)
        rows = session.scalars(
            select(EventNode)
            .where(EventNode.node_id == node.id)
            .order_by(EventNode.seq)
            .execution_options(yield_per=_CHUNK)
        )
        for row in rows:
            label = f"event_node {node.id} seq {row.seq}"
            if row.seq != seq + 1:
                yield f"{label}: seq {seq + 1} hilang"
            elif row.prev_hash != previous:
                yield f"{label}: prev_hash tidak menyambung"
            event = _envelope(row)
            if not verify_event_hash(event):
                yield f"{label}: isi tidak cocok dengan hash"
            elif key is None or not verify_event(key, event):
                yield f"{label}: tanda tangan tidak sah"
            seq, previous = row.seq, row.hash
        if seq != node.last_seq or (seq and previous != node.last_hash):
            yield f"event_node {node.id}: ujung rantai seq {seq}, seharusnya {node.last_seq}"
    for node_id in session.scalars(select(EventNode.node_id).distinct()):
        if node_id not in known:
            yield f"event_node {node_id}: node tidak terdaftar"


def check_audit(session: Session, anchor: dict[str, Any] | None = None) -> Iterator[str]:
    """Masalah pada rantai log audit; ``anchor`` adalah ujung rantai sebelumnya."""

    previous = GENESIS_AUDIT_HASH
    anchored = anchor is None or anchor["id"] == 0
    rows = session.scalars(
        select(LogAudit).order_by(LogAudit.id).execution_options(yield_per=_CHUNK)
    )
    for row in rows:
        if row.prev_hash != previous:
            yield f"log_audit id {row.id}: prev_hash tidak menyambung"
        if audit_hash(row) != row.hash:
            yield f"log_audit id {row.id}: isi tidak cocok dengan hash"
        if anchor is not None and row.id == anchor["id"] and row.hash == anchor["hash"]:
            anchored = True
        previous = row.hash
    if not anchored and anchor is not None:
        yield f"log_audit: baris jangkar id {anchor['id']} hilang atau berubah"


def audit_tail(session: Session) -> dict[str, Any]:
    """Ujung rantai log audit saat ini."""

    row = session.scalar(select(LogAudit).order_by(LogAudit.id.desc()).limit(1))
    return {"id": row.id, "hash": row.hash} if row else {"id": 0, "hash": GENESIS_AUDIT_HASH}


def main(argv: Sequence[str] | None = None) -> int:
    """Kode keluar 1 bila ada masalah."""

    parser = argparse.ArgumentParser(prog="python -m classgate_hub.integrity")
    parser.add_argument("--anchor", help="JSON jangkar log audit dari pemeriksaan sebelumnya")
    parser.add_argument("--write-anchor", type=Path, help="tulis jangkar baru bila rantai utuh")
    options = parser.parse_args(argv)
    engine = create_engine_for(get_settings())
    try:
        with create_session_factory(engine)() as session:
            anchor = json.loads(options.anchor) if options.anchor else None
            problems = [*check_events(session), *check_audit(session, anchor)]
            tail = audit_tail(session)
    finally:
        engine.dispose()
    for problem in problems:
        print(f"RUSAK {problem}")
    if problems:
        return 1
    if options.write_anchor:
        options.write_anchor.write_text(json.dumps(tail), encoding="utf-8")
    print(f"UTUH log_audit id terakhir {tail['id']} {json.dumps(tail)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
