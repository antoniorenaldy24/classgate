"""Kode pendek yang diketik manusia: sandi awal, kode aktivasi, dan kode pasang node."""

from __future__ import annotations

import re
import secrets
from typing import Final

ALPHABET: Final = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
"""32 karakter tanpa 0/O dan 1/I supaya tidak salah baca di kertas."""


def random_code(groups: int = 3) -> str:
    """Kode acak berkelompok empat, 20 bit per kelompok: ``K7MP-2XQD-9FHN``."""

    if groups < 3:
        raise ValueError("kode minimal 12 karakter")
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(groups))


def normalize_code(text: str) -> str:
    """Abaikan huruf kecil, spasi, dan tanda hubung saat kode diketik ulang."""

    return re.sub(r"[\s-]", "", text).upper()


__all__ = ["ALPHABET", "normalize_code", "random_code"]
