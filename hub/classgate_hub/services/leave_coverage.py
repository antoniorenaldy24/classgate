"""Sesi yang dicakup satu pengajuan izin.

Sesi baru dibuat pukul 05.00 pada harinya, sedangkan izin boleh diajukan sebelumnya atau
untuk beberapa hari. Karena itu izin sehari penuh disimpan sebagai rentang tanggal
(``sesi_ids`` kosong) dan dicocokkan dengan sesi saat dibutuhkan.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.models import PengajuanIzin, Sesi, Siswa


def covers(leave: PengajuanIzin, sesi: Sesi) -> bool:
    """True bila ``sesi`` milik kelas siswa tersebut tercakup izinnya."""

    if leave.sesi_ids:
        return sesi.id in leave.sesi_ids
    return leave.mulai <= sesi.tanggal <= leave.selesai


def covered_sessions(session: Session, leave: PengajuanIzin) -> list[Sesi]:
    """Sesi tercakup yang sudah dibuat, urut waktu."""

    query = select(Sesi).order_by(Sesi.mulai)
    if leave.sesi_ids:
        return list(session.scalars(query.where(Sesi.id.in_(leave.sesi_ids))))
    kelas_id = select(Siswa.kelas_id).where(Siswa.id == leave.siswa_id).scalar_subquery()
    return list(
        session.scalars(
            query.where(Sesi.kelas_id == kelas_id, Sesi.tanggal.between(leave.mulai, leave.selesai))
        )
    )
