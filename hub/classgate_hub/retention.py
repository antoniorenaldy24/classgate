"""Retensi harian: kesehatan perangkat dan isi pesan 90 hari.

Pemilik: ST — ST-08/ST-16.
Rujukan: SSOT §10.3.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from classgate_common.timeutil import now_wib
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from classgate_hub.models import KesehatanPerangkat, NotifikasiOutbox

KEEP = timedelta(days=90)


def purge_expired(session: Session, now: datetime | None = None) -> tuple[int, int]:
    """Hapus baris kesehatan dan kosongkan isi pesan yang lewat 90 hari."""

    limit = (now or now_wib()) - KEEP
    health = session.execute(delete(KesehatanPerangkat).where(KesehatanPerangkat.ts < limit))
    messages = session.execute(
        update(NotifikasiOutbox)
        .where(NotifikasiOutbox.tanggal < limit.date(), NotifikasiOutbox.isi_pesan.is_not(None))
        .values(isi_pesan=None)
    )
    session.commit()
    return health.rowcount, messages.rowcount
