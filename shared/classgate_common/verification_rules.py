"""Aturan verifikasi sesi yang dipakai hub dan FallbackAPI node.

Pemilik: RPL — RPL-08. Rujukan: SSOT §9.4.
"""

from __future__ import annotations

import random
from collections.abc import Iterable

AUDIT_COUNT = 2


def select_audit_students(sesi_id: str, eligible_siswa_ids: Iterable[str]) -> tuple[str, ...]:
    """Pilih dua siswa audit secara deterministik dengan benih sesi_id."""

    eligible = sorted(set(eligible_siswa_ids))
    if len(eligible) <= AUDIT_COUNT:
        return tuple(eligible)
    return tuple(random.Random(sesi_id).sample(eligible, AUDIT_COUNT))


def headcount_blockers(
    *,
    hadir_sistem: int,
    hitung_kepala: int,
    t1_tersisa: int,
    opt_out_tersisa: int = 0,
) -> tuple[str, ...]:
    """Kembalikan alasan yang membuat tombol simpan verifikasi nonaktif."""

    blockers: list[str] = []
    if hitung_kepala < hadir_sistem:
        blockers.append(
            "Hitung kepala lebih kecil dari jumlah hadir sistem; "
            "tandai siswa yang tidak hadir terlebih dahulu."
        )
    elif hitung_kepala > hadir_sistem:
        blockers.append(
            "Hitung kepala lebih besar dari jumlah hadir sistem; "
            "konfirmasi siswa yang belum tercatat terlebih dahulu."
        )
    if t1_tersisa > 0:
        blockers.append(f"Masih ada {t1_tersisa} siswa yang perlu dikonfirmasi.")
    if opt_out_tersisa > 0:
        blockers.append(f"Masih ada {opt_out_tersisa} siswa tanpa kamera yang belum dikonfirmasi.")
    return tuple(blockers)


def can_save_verification(
    *,
    hadir_sistem: int,
    hitung_kepala: int,
    t1_tersisa: int,
    opt_out_tersisa: int = 0,
) -> bool:
    """True bila semua syarat simpan SSOT §9.4 terpenuhi."""

    return not headcount_blockers(
        hadir_sistem=hadir_sistem,
        hitung_kepala=hitung_kepala,
        t1_tersisa=t1_tersisa,
        opt_out_tersisa=opt_out_tersisa,
    )
