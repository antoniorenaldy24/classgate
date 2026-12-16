"""Model input modul izin."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from classgate_common.enums import KategoriIzin


@dataclass(frozen=True)
class LeaveFile:
    """Berkas bukti dari multipart."""

    filename: str
    content: bytes


@dataclass(frozen=True)
class LeaveRequest:
    """Pengajuan izin baru."""

    siswa_id: str
    kategori_izin: KategoriIzin
    mulai: date
    selesai: date
    cakupan: str = "SEHARI"
    sesi_ids: tuple[str, ...] = ()
    catatan: str | None = None
    file: LeaveFile | None = None
