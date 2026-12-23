"""Rantai hash log_audit hub."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from classgate_common.hashing import canonical_json
from classgate_common.timeutil import WIB, format_timestamp, now_wib
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from classgate_hub.models import LogAudit

GENESIS_AUDIT_HASH = "0" * 64
_AUDIT_LOCK = 0x434C4155
"""Kunci advisory PostgreSQL: satu penulis rantai pada satu waktu."""


def audit_hash(row: LogAudit) -> str:
    """Hash isi baris, termasuk waktunya, yang dirantai ke ``prev_hash``."""

    # SQLite mengembalikan waktu tanpa zona; nilainya disimpan dalam WIB.
    moment = row.pada if row.pada.tzinfo is not None else row.pada.replace(tzinfo=WIB)
    body = {
        "pada": format_timestamp(moment),
        "aktor": str(row.aktor) if row.aktor is not None else None,
        "aksi": row.aksi,
        "objek": row.objek,
        "detail": row.detail,
    }
    material = row.prev_hash.encode("utf-8") + b"\n" + canonical_json(body)
    return hashlib.sha256(material).hexdigest()


def record_audit(
    session: Session,
    *,
    aktor: uuid.UUID | None,
    aksi: str,
    objek: str,
    detail: Any,
) -> LogAudit:
    """Tambahkan satu baris log audit dengan prev_hash/hash berantai."""

    session.flush()  # baris audit sebelumnya di transaksi ini harus terlihat
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(func.pg_advisory_xact_lock(_AUDIT_LOCK)))
    prev_hash = session.scalar(select(LogAudit.hash).order_by(LogAudit.id.desc()).limit(1))
    row = LogAudit(
        pada=now_wib(),
        aktor=aktor,
        aksi=aksi,
        objek=objek,
        detail=detail,
        prev_hash=prev_hash or GENESIS_AUDIT_HASH,
    )
    row.hash = audit_hash(row)
    session.add(row)
    session.flush()
    return row
