"""Aturan murni ESS mingguan (SSOT §9.7)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from classgate_common.enums import LevelEss

from classgate_hub.ess.models import StatusKartu

MIN_N_EFEKTIF = 10
ALPHA = Decimal("0.3")
BETA = Decimal("0.7")
BATAS_L1 = Decimal("0.10")
BATAS_L2 = Decimal("0.20")
BATAS_L3 = Decimal("0.35")
EMPAT_DESIMAL = Decimal("0.0001")


def ke_desimal(nilai: Decimal | float | int | str) -> Decimal:
    """Ubah angka menjadi Decimal tanpa melewati representasi biner float."""

    if isinstance(nilai, Decimal):
        return nilai
    return Decimal(str(nilai))


def bulatkan_skor(nilai: Decimal | float | int | str) -> Decimal:
    """Bulatkan skor ke skala Numeric(5,4) basis data hub."""

    return ke_desimal(nilai).quantize(EMPAT_DESIMAL, rounding=ROUND_HALF_UP)


def hitung_n_efektif(sesi_final: int, sesi_tainted: int, sesi_izin: int) -> int:
    """N_efektif = sesi FINAL - sesi tainted - sesi S/I/D disetujui."""

    return max(0, sesi_final - sesi_tainted - sesi_izin)


def hitung_y(sesi_bermasalah: int, n_efektif: int) -> Decimal | None:
    """Y_t = sesi bermasalah / N_efektif; None bila N_efektif < 10."""

    if n_efektif < MIN_N_EFEKTIF:
        return None
    return ke_desimal(sesi_bermasalah) / ke_desimal(n_efektif)


def hitung_ewma(
    y: Decimal | float | int | str,
    sebelumnya: Decimal | float | int | str = Decimal("0"),
) -> Decimal:
    """S_t = 0,3·Y_t + 0,7·S_(t-1), dengan S_0 = 0."""

    return ALPHA * ke_desimal(y) + BETA * ke_desimal(sebelumnya)


def tentukan_level(skor: Decimal | float | int | str) -> LevelEss:
    """L0 < 0,10 <= L1 < 0,20 <= L2 < 0,35 <= L3."""

    nilai = ke_desimal(skor)
    if nilai < BATAS_L1:
        return LevelEss.L0
    if nilai < BATAS_L2:
        return LevelEss.L1
    if nilai < BATAS_L3:
        return LevelEss.L2
    return LevelEss.L3


def tentukan_status_kartu(level: LevelEss, ada_kasus_terbuka: bool) -> StatusKartu:
    """Kartu dibuka >= L1, ditahan bila ada AIG TERBUKA, ditutup saat L0."""

    if level == LevelEss.L0:
        return StatusKartu.DITUTUP
    if ada_kasus_terbuka:
        return StatusKartu.DITAHAN
    return StatusKartu.DIBUKA
