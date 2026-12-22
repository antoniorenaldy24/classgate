"""RPL-19: setiap skenario emas J-03 diputar dari kamera sampai keputusan notifikasi.

Uji ini menjadi syarat rilis milestone (TASKS.md J-05).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

import pytest
from classgate_hub.integrity import check_audit, check_events
from classgate_hub.models import (
    KasusAig,
    KehadiranSesi,
    LogAudit,
    NotifikasiOutbox,
    Sesi,
    SinyalEss,
)
from sqlalchemy import func, select

from .conftest import Open
from .school_day import FIXTURES, School, at, moment, scenario

SCENARIOS: Final = sorted(path.parent.name for path in FIXTURES.glob("scenarios/*/events.json"))
LONG: Final = "ess-4-minggu"


def _plan_leave(school: School, leave: dict[str, Any]) -> None:
    """Izin diajukan wali murid sebelum sesi pertama; keputusannya lima menit kemudian."""

    asked = at(school.lessons[leave["sesi_ids"][0]].mulai.date(), "06:45")
    ids: list[str] = []
    school.when(
        asked,
        lambda: ids.append(
            school.request_leave(leave["siswa_id"], leave["kategori_izin"], leave["sesi_ids"])
        ),
    )
    if leave["status_izin"] != "MENUNGGU":
        school.when(
            asked + timedelta(minutes=5),
            lambda: school.decide_leave(ids[0], leave["status_izin"]),
        )


def _plan_verification(school: School, sesi_id: str, detail: dict[str, Any]) -> None:
    """Guru memverifikasi pada waktu di skenario, atau 10 menit sebelum sesi selesai."""

    planned = detail.get("terverifikasi_pada")
    confirmations = detail.get("konfirmasi", [])

    def verify() -> None:
        reply = school.verify(
            sesi_id,
            audit=detail.get("audit", []),
            hadir=[item["siswa_id"] for item in confirmations if item["hadir"]],
            tidak_hadir=detail.get("alfa_eksplisit", []),
        )
        assert reply.status_code == 200, reply.text

    default = school.lessons[sesi_id].selesai - timedelta(minutes=10)
    school.when(moment(planned) if planned else default, verify)


def play(school: School, name: str) -> dict[str, Any]:
    """Jalankan skenario sebagai kamera dan tindakan orang, lalu putar waktu sampai titik uji."""

    context: dict[str, Any] = scenario(name, "context")
    for event in scenario(name, "events")["events"]:
        school.when(
            moment(event["ts"]),
            lambda event=event: school.camera(event["type"], event["payload"]),
        )
    for leave in context["leaves"]:
        _plan_leave(school, leave)
    details = {item["sesi_id"]: item for item in context["verifications"]}
    for item in context["sessions"]:
        detail = details.get(item["sesi_id"], {})
        if item["status_sesi"] == "FINAL" or "terverifikasi_pada" in detail:
            _plan_verification(school, item["sesi_id"], detail)
    school.run_until(
        moment(context["evaluated_at"]),
        step=timedelta(seconds=150),
        hub_every=timedelta(minutes=15 if name == LONG else 5),
    )
    return context


def result(school: School, context: dict[str, Any]) -> dict[str, Any]:
    """Isi basis data hub dalam bentuk ``expected.json``."""

    scope = context["scope_siswa"]
    sessions = [item["sesi_id"] for item in context["sessions"]]
    with school.session() as session:
        rows = {
            (row.sesi_id, row.siswa_id): row
            for row in session.scalars(
                select(KehadiranSesi).where(KehadiranSesi.siswa_id.in_(scope))
            )
        }
        outbox = session.scalars(
            select(NotifikasiOutbox)
            .where(NotifikasiOutbox.siswa_id.in_(scope))
            .order_by(NotifikasiOutbox.tanggal, NotifikasiOutbox.siswa_id)
        ).all()
        signals = session.scalars(
            select(SinyalEss)
            .where(SinyalEss.siswa_id.in_(scope))
            .order_by(SinyalEss.siswa_id, SinyalEss.minggu_iso)
        ).all()
        cases = session.scalars(
            select(KasusAig).where(KasusAig.siswa_id.in_(scope)).order_by(KasusAig.siswa_id)
        ).all()
        return {
            "sesi": [
                (row.id, row.status_sesi, row.cakupan if row.status_sesi == "FINAL" else "OK")
                for row in (session.get(Sesi, sesi_id) for sesi_id in sessions)
            ],
            "status_akhir": [
                _filled(
                    rows[sesi_id, siswa_id],
                    ("sesi_id", "siswa_id", "status_hadir", "sumber_status", "aal"),
                )
                for sesi_id in sessions
                for siswa_id in scope
            ],
            "pnc": [
                {
                    "siswa_id": row.siswa_id,
                    "sesi_id": row.sesi_id,
                    "tanggal": row.tanggal.isoformat(),
                    "keputusan": row.keputusan_pnc,
                    "alasan": row.alasan_pnc,
                    "kunci_idempoten": row.kunci_idempoten,
                }
                for row in outbox
            ],
            "ess": [
                {
                    "siswa_id": row.siswa_id,
                    "minggu_iso": row.minggu_iso,
                    "n_efektif": row.n_efektif,
                    "y": round(float(row.y), 3),
                    "skor_ewma": round(float(row.skor_ewma), 3),
                    "level_ess": row.level_ess,
                }
                for row in signals
            ],
            "aig": [
                {
                    "siswa_id": row.siswa_id,
                    "sesi_id": row.sesi_id,
                    "kode_aturan_aig": row.kode_aturan_aig,
                    "tingkat_bukti": row.tingkat_bukti,
                    "status_kasus": row.status_kasus,
                }
                for row in cases
            ],
        }


def _filled(row: Any, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(row, name) for name in names if getattr(row, name) is not None}


def assert_healthy(school: School) -> None:
    """Berlaku di semua skenario, apa pun isinya."""

    assert school.node.store.pending_count() == 0
    assert school.node.store.verify_chain().valid
    with school.session() as session:
        assert [*check_events(session), *check_audit(session)] == []
        failed = select(func.count()).where(LogAudit.aksi == "EVENT_EFEK_GAGAL")
        assert session.scalar(failed) == 0
        # INV-09: mode bawaan SHADOW; tidak satu pun pesan mulai dikirim.
        started = select(func.count()).where(NotifikasiOutbox.kirim_mulai_pada.is_not(None))
        assert session.scalar(started) == 0


@pytest.mark.parametrize("name", SCENARIOS)
def test_golden_scenario(open_school: Open, name: str) -> None:
    school = open_school(weeks=4 if name == LONG else 1)
    context = play(school, name)
    expected = scenario(name, "expected")
    actual = result(school, context)
    # Cakupan baru dihitung setelah jendela masuk lewat, jadi dibandingkan saat FINAL.
    assert actual["sesi"] == [
        (item["sesi_id"], item["status_sesi"], item["cakupan"]) for item in context["sessions"]
    ]
    status = {(row["sesi_id"], row["siswa_id"]): row for row in actual["status_akhir"]}
    assert status == {(row["sesi_id"], row["siswa_id"]): row for row in expected["status_akhir"]}
    levels = {(row["sesi_id"], row["siswa_id"]): row.get("aal") for row in expected["status_akhir"]}
    for row in expected["pnc"]:
        # AAL pada fixture PNC menunjuk status kehadiran yang dilaporkan.
        if "aal" in row:
            assert levels[row["sesi_id"], row["siswa_id"]] == row.pop("aal")
    for row in expected["ess"]:  # TC-14: sama sampai tiga desimal
        row["y"], row["skor_ewma"] = round(row["y"], 3), round(row["skor_ewma"], 3)
    for part in ("pnc", "ess", "aig"):
        assert actual[part] == expected[part], part
    assert_healthy(school)


def test_headcount_blocks_save_until_absent_student_is_marked(open_school: Open) -> None:
    """TC-21: 31 kepala di kelas, 32 hadir menurut sistem."""

    school = open_school()
    play(school, "tc21-hitung-kepala")
    second = scenario("tc21-hitung-kepala", "context")["verifications"][1]
    rule = scenario("tc21-hitung-kepala", "expected")["verification"]
    sesi_id, counted = rule["sesi_id"], rule["hitung_kepala"]
    teacher = school.teacher(school.lessons[sesi_id].guru_id)
    view = teacher.ok("GET", f"sesi/{sesi_id}/kehadiran")
    assert view["syarat"]["hadir_sistem"] == rule["system_hadir"]

    blocked = school.verify(sesi_id, hitung_kepala=counted)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "VERIFICATION_BLOCKED"
    assert second["siswa_tidak_hadir"] == rule["siswa_wajib_ditandai"]
    saved = school.verify(sesi_id, hitung_kepala=counted, ditandai=rule["siswa_wajib_ditandai"])
    assert saved.status_code == 200, saved.text
    assert (saved.json()["ringkasan"]["hadir"], saved.json()["ringkasan"]["alfa"]) == (counted, 1)
