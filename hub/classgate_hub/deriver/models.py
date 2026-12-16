"""Model input/output murni StatusDeriver (SSOT §9.2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from classgate_common.enums import (
    Aal,
    Cakupan,
    KategoriIzin,
    StatusHadir,
    StatusIzin,
    StatusSesi,
    SumberStatus,
)


@dataclass(frozen=True)
class StudentInput:
    """Siswa dan hak kamera."""

    siswa_id: str
    kelas_id: str
    opt_in: bool = True


@dataclass(frozen=True)
class SessionInput:
    """Sesi yang akan dihitung statusnya."""

    sesi_id: str
    kelas_id: str
    mulai: datetime
    selesai: datetime
    reset_sebelum: bool = False
    status_sesi: StatusSesi = StatusSesi.TERJADWAL
    cakupan: Cakupan | None = None
    terverifikasi_pada: datetime | None = None


@dataclass(frozen=True)
class DetectedInput:
    """Event DETECTED; waktu efektif mengikuti aturan clock_suspect."""

    event_id: str
    siswa_id: str
    ts: datetime
    waktu_lintas: datetime | None = None
    clock_suspect: bool = False
    diterima_pada: datetime | None = None
    skor_match: float | None = None
    skor_pad: float | None = None

    @property
    def effective_time(self) -> datetime:
        if self.clock_suspect and self.diterima_pada is not None:
            return self.diterima_pada
        return self.waktu_lintas or self.ts


@dataclass(frozen=True)
class LeaveInput:
    """Izin yang sudah diputuskan; hanya DISETUJUI yang menimpa kamera."""

    siswa_id: str
    kategori_izin: KategoriIzin
    status_izin: StatusIzin
    sesi_ids: tuple[str, ...]
    diputuskan_pada: datetime | None = None


@dataclass(frozen=True)
class OverrideInput:
    """Koreksi manual, AIG, audit, atau konfirmasi guru."""

    siswa_id: str
    sesi_id: str
    status_hadir: StatusHadir
    sumber_status: SumberStatus | None = None
    aal: Aal | None = None
    pada: datetime | None = None
    alasan: str | None = None


@dataclass(frozen=True)
class DerivedStatus:
    """Status akhir satu siswa pada satu sesi."""

    sesi_id: str
    siswa_id: str
    status_hadir: StatusHadir
    sumber_status: SumberStatus | None = None
    aal: Aal | None = None
    event_ref: str | None = None
    waktu_lintas: datetime | None = None
    skor_match: float | None = None
    skor_pad: float | None = None

    def to_dict(self) -> dict[str, str]:
        """Bentuk status_akhir J-03; field kosong tidak ditulis."""

        result = {
            "sesi_id": self.sesi_id,
            "siswa_id": self.siswa_id,
            "status_hadir": self.status_hadir.value,
        }
        if self.sumber_status is not None:
            result["sumber_status"] = self.sumber_status.value
        if self.aal is not None:
            result["aal"] = self.aal.value
        return result
