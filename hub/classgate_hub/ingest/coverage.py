"""Cakupan kamera per sesi.

Pemilik: ST — ST-08.
Rujukan: SSOT §9.5, §13; C300 §5.5.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from classgate_common.enums import Cakupan, StatusKamera
from classgate_common.timeutil import format_timestamp, now_wib, parse_timestamp
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.models import Kelas, KesehatanPerangkat, Sesi

from .parameters import system_parameters
from .service import open_ticket

WINDOW_BEFORE: Final = timedelta(minutes=15)
WINDOW_AFTER: Final = timedelta(minutes=10)
MAX_OUTAGE: Final = timedelta(minutes=5)
REPORT_VALID_FOR: Final = timedelta(seconds=150)
"""Satu laporan berlaku paling lama 2,5 kali jarak HEARTBEAT."""

Report = tuple[datetime, StatusKamera]


def to_wib(value: datetime) -> datetime:
    """Waktu WIB; SQLite mengembalikan nilai tanpa zona yang berarti WIB."""

    return parse_timestamp(format_timestamp(value))


def _spans(
    reports: Sequence[Report], start: datetime, end: datetime
) -> list[tuple[datetime, datetime, StatusKamera | None]]:
    """Pecah ``[start, end]`` menjadi rentang status; None berarti tanpa laporan."""

    spans: list[tuple[datetime, datetime, StatusKamera | None]] = []
    cursor = start
    for index, (moment, status) in enumerate(reports):
        until = moment + REPORT_VALID_FOR
        if index + 1 < len(reports):
            until = min(until, reports[index + 1][0])
        begin, until = max(moment, cursor), min(until, end)
        if until <= begin:
            continue
        if begin > cursor:
            spans.append((cursor, begin, None))
        spans.append((begin, until, status))
        cursor = until
    if cursor < end:
        spans.append((cursor, end, None))
    return spans


def session_coverage(
    reports: Sequence[Report],
    *,
    mulai: datetime,
    selesai: datetime,
    ok_pct: float,
    degraded_pct: float,
) -> Cakupan:
    """Terapkan rumus cakupan SSOT §13 pada laporan kamera urut waktu."""

    start, end = mulai - WINDOW_BEFORE, mulai + WINDOW_AFTER
    entry = _spans(reports, start, end)
    healthy = sum(
        (until - begin for begin, until, status in entry if status == StatusKamera.OK),
        timedelta(),
    )
    percent = 100.0 * (healthy / (end - start))
    during = _spans(reports, mulai, selesai)
    if percent < degraded_pct or any(
        status == StatusKamera.MOVED for _, _, status in [*entry, *during]
    ):
        return Cakupan.DOWN
    outage = longest = timedelta()
    for begin, until, status in during:
        blind = status in {None, StatusKamera.DOWN, StatusKamera.OCCLUDED}
        outage = outage + (until - begin) if blind else timedelta()
        longest = max(longest, outage)
    if percent < ok_pct or longest > MAX_OUTAGE:
        return Cakupan.DEGRADED
    return Cakupan.OK


def update_coverage(session: Session, sesi: Sesi) -> bool:
    """Hitung ulang cakupan satu sesi; True bila nilainya berubah."""

    kelas = session.get(Kelas, sesi.kelas_id)
    if kelas is None or kelas.node_id is None:
        return False
    mulai = to_wib(sesi.mulai)
    selesai = max(min(to_wib(sesi.selesai), now_wib()), mulai)
    rows = session.scalars(
        select(KesehatanPerangkat)
        .where(
            KesehatanPerangkat.node_id == kelas.node_id,
            KesehatanPerangkat.ts >= mulai - WINDOW_BEFORE - REPORT_VALID_FOR,
            KesehatanPerangkat.ts <= max(selesai, mulai + WINDOW_AFTER),
        )
        .order_by(KesehatanPerangkat.ts, KesehatanPerangkat.id)
    ).all()
    parameters = system_parameters(session)
    result = session_coverage(
        [(to_wib(row.ts), row.status_kamera) for row in rows],
        mulai=mulai,
        selesai=selesai,
        ok_pct=parameters["coverage_ok_pct"],
        degraded_pct=parameters["coverage_degraded_pct"],
    )
    if result == sesi.cakupan:
        return False
    sesi.cakupan = result
    if result != Cakupan.OK:
        open_ticket(
            session,
            kelas.node_id,
            "PERANGKAT",
            f"Cakupan sesi {sesi.id} {result.value}: periksa kamera dan node.",
        )
    return True


__all__ = ["session_coverage", "to_wib", "update_coverage"]
