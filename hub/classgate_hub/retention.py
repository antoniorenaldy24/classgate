"""Retensi harian: perangkat dan isi pesan 90 hari, ESS satu semester, lampiran izin.

Pemilik: ST — ST-08/ST-16.
Rujukan: SSOT §10.3.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from classgate_common.timeutil import now_wib
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from classgate_hub.ess import EssJob, semester_untuk
from classgate_hub.models import (
    KesehatanPerangkat,
    NotifikasiOutbox,
    PengajuanIzin,
    SinyalEss,
)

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


def purge_past_semesters(session: Session, today: date | None = None) -> int:
    """Hapus sinyal ESS dan tindak lanjut semester yang sudah berakhir."""

    current = semester_untuk(today or now_wib().date())
    past = session.scalars(
        select(SinyalEss.semester).where(SinyalEss.semester != current).distinct()
    ).all()
    job = EssJob(session)
    return sum(job.delete_semester(semester) for semester in past)


def purge_attachments(session: Session, upload_dir: str, today: date | None = None) -> int:
    """Hapus lampiran izin tahun ajaran lalu; pengajuan dan hash berkasnya tetap ada."""

    day = today or now_wib().date()
    year_start = date(day.year if day.month >= 7 else day.year - 1, 7, 1)
    folder = (Path(upload_dir) / "izin").resolve()
    leaves = session.scalars(
        select(PengajuanIzin).where(
            PengajuanIzin.selesai < year_start, PengajuanIzin.berkas_path.is_not(None)
        )
    ).all()
    for leave in leaves:
        path = Path(leave.berkas_path or "").resolve()
        if path.is_relative_to(folder):
            path.unlink(missing_ok=True)
        leave.berkas_path = None
    session.commit()
    return len(leaves)
