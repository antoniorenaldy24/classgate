"""Hari libur sekolah: sesi tidak dibuat, sehingga tidak ada siswa yang tercatat alfa.

Pemilik: RPL — RPL-04.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Final

from sqlalchemy.orm import Session

from classgate_hub.models import ParameterSistem

KEY: Final = "hari_libur"


def holidays(session: Session) -> dict[date, str]:
    """Tanggal libur beserta keterangannya."""

    row = session.get(ParameterSistem, KEY)
    return {date.fromisoformat(day): text for day, text in (row.nilai if row else {}).items()}


def add_holidays(session: Session, days: Mapping[date, str]) -> None:
    """Tambahkan atau perbarui tanggal libur; tidak menghapus yang sudah ada."""

    merged = {**holidays(session), **days}
    values = {day.isoformat(): merged[day] for day in sorted(merged)}
    row = session.get(ParameterSistem, KEY)
    if row is None:
        session.add(ParameterSistem(kunci=KEY, nilai=values))
    else:
        row.nilai = values


__all__ = ["add_holidays", "holidays"]
