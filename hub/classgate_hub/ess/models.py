"""Status Kartu Dukungan ESS (SSOT §9.7)."""

from __future__ import annotations

from enum import StrEnum


class StatusKartu(StrEnum):
    """Status Kartu Dukungan pada sinyal ESS satu minggu."""

    DITUTUP = "DITUTUP"
    DIBUKA = "DIBUKA"
    DITAHAN = "DITAHAN"
