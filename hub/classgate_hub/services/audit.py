"""Rantai hash log_audit hub."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from classgate_common.hashing import canonical_json
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.models import LogAudit

GENESIS_AUDIT_HASH = "0" * 64


def record_audit(
    session: Session,
    *,
    aktor: uuid.UUID | None,
    aksi: str,
    objek: str,
    detail: Any,
) -> LogAudit:
    """Tambahkan satu baris log audit dengan prev_hash/hash berantai."""

    previous = session.scalar(select(LogAudit).order_by(LogAudit.id.desc()).limit(1))
    prev_hash = previous.hash if previous is not None else GENESIS_AUDIT_HASH
    body = {
        "aktor": str(aktor) if aktor is not None else None,
        "aksi": aksi,
        "objek": objek,
        "detail": detail,
    }
    material = prev_hash.encode("utf-8") + b"\n" + canonical_json(body)
    row = LogAudit(
        aktor=aktor,
        aksi=aksi,
        objek=objek,
        detail=detail,
        prev_hash=prev_hash,
        hash=hashlib.sha256(material).hexdigest(),
    )
    session.add(row)
    return row
