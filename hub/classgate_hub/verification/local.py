"""Pemrosesan hub untuk event LOCAL_VERIFY (RPL-08)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from classgate_hub.models import EventNode
from classgate_hub.verification.service import VerificationService


def process_local_verify(session: Session, event: EventNode) -> dict[str, object]:
    """Terapkan verifikasi offline yang dikirim node."""

    return VerificationService(session).process_local_verify(event)
