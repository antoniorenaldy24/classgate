"""Uji aturan verifikasi bersama (RPL-08)."""

from __future__ import annotations

from classgate_common.verification_rules import (
    can_save_verification,
    headcount_blockers,
    select_audit_students,
)


def test_audit_selection_deterministik() -> None:
    """Benih sesi_id menghasilkan dua siswa yang sama dan tidak dapat diacak guru."""

    eligible = ["sis-0103", "sis-0101", "sis-0102", "sis-0104"]
    first = select_audit_students("ses-20270111-1", eligible)
    second = select_audit_students("ses-20270111-1", reversed(eligible))
    assert len(first) == 2
    assert first == second
    assert select_audit_students("ses-20270111-2", eligible) != first or len(eligible) < 3


def test_t1_menahan_simpan() -> None:
    """T1 tersisa menahan simpan; setelah nol, simpan diizinkan."""

    assert not can_save_verification(hadir_sistem=32, hitung_kepala=32, t1_tersisa=1)
    assert any(
        "perlu dikonfirmasi" in text
        for text in headcount_blockers(hadir_sistem=32, hitung_kepala=32, t1_tersisa=1)
    )
    assert can_save_verification(hadir_sistem=32, hitung_kepala=32, t1_tersisa=0)


def test_hitung_kepala_31_vs_32_menahan_simpan() -> None:
    """Selisih hitung kepala harus nol."""

    blockers = headcount_blockers(hadir_sistem=32, hitung_kepala=31, t1_tersisa=0)
    assert blockers
    assert "Hitung kepala" in blockers[0]
    assert can_save_verification(hadir_sistem=32, hitung_kepala=32, t1_tersisa=0)


def test_opt_out_tersisa_menahan_simpan() -> None:
    """Siswa opt-out yang belum dikonfirmasi menahan simpan."""

    assert not can_save_verification(
        hadir_sistem=32,
        hitung_kepala=32,
        t1_tersisa=0,
        opt_out_tersisa=1,
    )
