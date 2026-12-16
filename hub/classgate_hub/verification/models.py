"""Model input verifikasi sesi."""

from __future__ import annotations

from dataclasses import dataclass

from classgate_common.enums import StatusHadir


@dataclass(frozen=True)
class AuditAnswer:
    """Jawaban audit acak untuk siswa terpilih."""

    siswa_id: str
    ada: bool


@dataclass(frozen=True)
class Confirmation:
    """Konfirmasi manual siswa T1/opt-out/belum tercatat."""

    siswa_id: str
    hadir: bool


@dataclass(frozen=True)
class Correction:
    """Koreksi status guru dengan alasan."""

    siswa_id: str
    status_hadir: StatusHadir
    alasan: str


@dataclass(frozen=True)
class VerificationInput:
    """Payload penyimpanan verifikasi sesi."""

    hitung_kepala: int
    audit: tuple[AuditAnswer, ...] = ()
    konfirmasi: tuple[Confirmation, ...] = ()
    siswa_tidak_hadir: tuple[str, ...] = ()
    koreksi: tuple[Correction, ...] = ()
    konfirmasi_ulang: bool = False
