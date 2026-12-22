"""Uji cakupan sesi ST-08."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from classgate_common.enums import AlasanPnc, Cakupan, KeputusanPnc, StatusKamera, StatusSesi
from classgate_common.timeutil import WIB, format_timestamp, now_wib
from classgate_hub.ingest.coverage import session_coverage
from classgate_hub.models import NotifikasiOutbox, Sesi, TiketKoreksi
from sqlalchemy import select
from test_ingest import NODE, Env

MULAI = datetime(2026, 12, 28, 7, 0, tzinfo=WIB)
SELESAI = MULAI + timedelta(minutes=45)
OK, DOWN = StatusKamera.OK, StatusKamera.DOWN


def reports(*changes: tuple[int, StatusKamera], skip: range = range(0)) -> list:
    """Laporan tiap menit dari -16 sampai +45; ``changes`` = (menit, status baru)."""

    status, result = OK, []
    plan = dict(changes)
    for minute in range(-16, 46):
        status = plan.get(minute, status)
        if minute not in skip:
            result.append((MULAI + timedelta(minutes=minute), status))
    return result


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (reports(), Cakupan.OK),
        (reports((-10, DOWN), (-8, OK)), Cakupan.OK),
        (reports((-10, DOWN), (-7, OK)), Cakupan.DEGRADED),
        (reports((-10, DOWN), (3, OK)), Cakupan.DOWN),
        (reports((20, DOWN), (25, OK)), Cakupan.OK),
        (reports((20, DOWN), (26, OK)), Cakupan.DEGRADED),
        (reports((20, StatusKamera.OCCLUDED), (23, DOWN), (26, OK)), Cakupan.DEGRADED),
        (reports((30, StatusKamera.MOVED)), Cakupan.DOWN),
        (reports((20, StatusKamera.DEGRADED), (40, OK)), Cakupan.OK),
        (reports(skip=range(20, 24)), Cakupan.OK),
        (reports(skip=range(20, 40)), Cakupan.DEGRADED),
        ([], Cakupan.DOWN),
    ],
)
def test_formula(rows: list, expected: Cakupan) -> None:
    result = session_coverage(rows, mulai=MULAI, selesai=SELESAI, ok_pct=90, degraded_pct=50)
    assert result == expected


def test_late_health_data_reopens_evaluation(tmp_path: Path) -> None:
    """Data node terlambat: HOLD DEVICE_TAINTED dievaluasi ulang setelah cakupan OK."""

    env = Env(tmp_path)
    env.register()
    day = now_wib().date() - timedelta(days=1)
    start = datetime.combine(day, time(7, 0), tzinfo=WIB)
    sesi_id = env.schedule(day, time(7, 0), time(7, 45))
    verify = {"sesi_id": sesi_id, "guru_id": "guru-01", "hitung_kepala": 2}
    verify |= {"audit": [], "konfirmasi": [], "koreksi": []}
    env.send(
        env.node.detected("sis-0101", start),
        env.node.detected("sis-0102", start),
        env.node.event("LOCAL_VERIFY", verify, ts=start + timedelta(minutes=50)),
    )
    with env.session() as session:
        assert session.get(Sesi, sesi_id).cakupan == Cakupan.DOWN
        assert (
            session.scalars(select(NotifikasiOutbox)).one().alasan_pnc == AlasanPnc.DEVICE_TAINTED
        )
        assert session.scalars(select(TiketKoreksi)).one().jenis == "PERANGKAT"
    beat = {"cpu_pct": 1.0, "ram_mb": 1.0, "disk_free_mb": 1.0, "fps": 12.0, "skew_ms": 0.0}
    env.send(
        *[
            env.node.event("HEARTBEAT", beat, ts=start + timedelta(minutes=minute))
            for minute in range(-16, 46)
        ]
    )
    with env.session() as session:
        sesi = session.get(Sesi, sesi_id)
        assert (sesi.cakupan, sesi.status_sesi) == (Cakupan.OK, StatusSesi.FINAL)
        outbox = session.scalars(select(NotifikasiOutbox)).one()
        assert outbox.alasan_pnc in {AlasanPnc.NONE, AlasanPnc.OUTSIDE_HOURS}
        assert outbox.keputusan_pnc in {KeputusanPnc.RELEASE, KeputusanPnc.HOLD}


def test_camera_down_opens_single_ticket(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.register()
    now = now_wib()
    for status in ("DOWN", "OK", "OCCLUDED"):
        env.send(
            env.node.event(
                "CAMERA_STATUS",
                {"status": status, "sejak": format_timestamp(now), "detail": None},
                ts=now,
            )
        )
    with env.session() as session:
        ticket = session.scalars(select(TiketKoreksi)).one()
        assert (ticket.jenis, ticket.node_id) == ("PERANGKAT", NODE)
