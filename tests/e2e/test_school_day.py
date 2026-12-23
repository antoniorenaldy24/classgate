"""RPL-19: satu hari sekolah penuh, dari impor data sampai laporan.

Rujukan: SSOT §9.2-§9.8. Setiap siswa di bawah mewakili satu kejadian yang berbeda;
siswa lain hadir sepanjang hari.
"""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

from classgate_hub.models import NotifikasiOutbox
from openpyxl import load_workbook
from sqlalchemy import select

from .school_day import INSTALL_DAY, KELAS, School, at
from .test_golden import assert_healthy

DAY = INSTALL_DAY + timedelta(days=1)
SESSIONS = [f"ses-20270111-{number}" for number in range(1, 6)]
STUDENTS = [f"sis-{100 + number:04d}" for number in range(1, 33)]
OPT_OUT = ["sis-0111", "sis-0127"]
STATUSES = ("Hadir", "Terlambat", "Sakit", "Izin", "Dispensasi", "Alfa", "Belum tercatat")
ABSENT = "sis-0102"
SICK = "sis-0103"
LEFT = "sis-0104"
"""Di UKS selama sesi ketiga."""
LATE = "sis-0105"
MISSED = "sis-0106"
"""Tidak dikenali kamera sesudah istirahat, tetapi guru melihatnya di kelas."""


def _arrive(school: School, clock: str, students: list[str]) -> None:
    """Siswa opt-in melintas berurutan, satu per detik."""

    for number, siswa_id in enumerate(students):
        school.when(
            at(DAY, clock) + timedelta(seconds=number),
            lambda siswa_id=siswa_id: school.cross(siswa_id),
        )


def _verify(school: School, number: int, clock: str, **answers: Any) -> None:
    def save() -> None:
        reply = school.verify(SESSIONS[number - 1], hadir=answers.pop("hadir", []), **answers)
        assert reply.status_code == 200, reply.text

    school.when(at(DAY, clock), save)


def test_import_to_report(school: School) -> None:
    present = [item for item in STUDENTS if item not in {ABSENT, SICK, *OPT_OUT}]
    on_time = [item for item in present if item != LATE]
    after_break = [item for item in present if item not in {LEFT, MISSED}]
    leave: list[str] = []
    school.when(
        at(DAY, "06:40"), lambda: leave.append(school.request_leave(SICK, "SAKIT", SESSIONS))
    )
    school.when(at(DAY, "06:50"), lambda: school.decide_leave(leave[0], "DISETUJUI"))

    _arrive(school, "06:50", on_time)
    _arrive(school, "07:25", [LATE])
    _verify(school, 1, "07:15", hadir=OPT_OUT)
    _verify(school, 2, "08:45")  # opt-out diwariskan dalam segmen yang sama
    _arrive(school, "10:10", after_break)
    _verify(school, 3, "10:30", hadir=[*OPT_OUT, MISSED])
    # Jaringan putus selama istirahat kedua; lintasan disimpan node lalu menyusul.
    school.when(at(DAY, "12:00"), lambda: setattr(school.link, "online", False))
    _arrive(school, "12:25", present)
    school.when(at(DAY, "13:00"), lambda: setattr(school.link, "online", True))
    _verify(school, 4, "13:10", hadir=OPT_OUT)
    # Sesi terakhir baru diverifikasi sesudah bel pulang.
    _verify(school, 5, "15:35")

    # --- siang: tidak hadir tanpa izin menjadi pesan, yang meragukan ditahan -----------
    school.run_until(at(DAY, "11:50"))
    inbox = school.guardian(ABSENT).ok("GET", "portal/kotak-masuk")
    assert [item["siswa_id"] for item in inbox] == [ABSENT]
    assert "belum tercatat hadir dan telah diverifikasi guru" in inbox[0]["isi_pesan"]
    assert school.guardian(LEFT).ok("GET", "portal/kotak-masuk") == []
    homeroom = school.teacher("guru-01")
    [case] = homeroom.ok("GET", "aig/kasus")
    assert (case["siswa_id"], case["sesi_id"]) == (LEFT, SESSIONS[2])
    assert case["kode_aturan_aig"] == "SESSION_GAP"
    assert _messages(school) == {ABSENT: ("RELEASE", "NONE"), LEFT: ("HOLD", "OPEN_AIG_CASE")}
    homeroom.ok(
        "POST",
        f"aig/kasus/{case['id']}/resolusi",
        {"resolusi": "DIKONFIRMASI_IZIN", "catatan": "Di UKS", "status_hadir": "SAKIT"},
    )
    assert _messages(school)[LEFT] == ("CANCELLED", "UNVERIFIED")

    # --- sore: semua sesi final -------------------------------------------------------
    school.run_until(at(DAY, "16:00"))
    assert _messages(school) == {ABSENT: ("RELEASE", "NONE"), LEFT: ("CANCELLED", "UNVERIFIED")}
    child = school.guardian(LATE).ok("GET", "portal/kehadiran")["anak"]
    assert [item["siswa_id"] for item in child] == [LATE], "wali hanya melihat anaknya"
    assert [item["status"] for item in child[0]["hari_ini"]] == ["TERLAMBAT"] + ["HADIR"] * 4

    # --- laporan cocok dengan yang terjadi di kelas ------------------------------------
    query = f"laporan?kelas={KELAS}&dari={DAY}&sampai={DAY}&format=xlsx"
    reply = homeroom.call("GET", query)
    assert reply.status_code == 200, reply.text
    assert _recap(reply.content) == {
        ABSENT: {"Alfa": 5},
        SICK: {"Sakit": 5},
        LEFT: {"Hadir": 4, "Sakit": 1},
        LATE: {"Hadir": 4, "Terlambat": 1},
    }
    assert school.teacher("guru-02").call("GET", query.replace(KELAS, "kls-x9")).status_code == 403
    assert_healthy(school)


def _messages(school: School) -> dict[str, tuple[str, str]]:
    """Paling banyak satu baris per siswa sehari (INV-07)."""

    with school.session() as session:
        rows = session.scalars(select(NotifikasiOutbox)).all()
        assert len({row.siswa_id for row in rows}) == len(rows)
        return {row.siswa_id: (row.keputusan_pnc.value, row.alasan_pnc.value) for row in rows}


def _recap(content: bytes) -> dict[str, dict[str, int]]:
    """Isi lembar rekap Excel untuk siswa yang tidak hadir penuh."""

    rows = load_workbook(io.BytesIO(content))["Rekap siswa"].iter_rows(values_only=True)
    head = next(row for row in rows if "NISN" in row)
    result = {}
    for row in rows:
        values = dict(zip(head, row, strict=True))
        if not str(values["NISN"] or "").isdigit():
            continue
        counts = {name: values[name] for name in STATUSES if values[name]}
        assert sum(counts.values()) == len(SESSIONS)
        if counts != {"Hadir": len(SESSIONS)}:
            result[f"sis-01{values['NISN'][-2:]}"] = counts
    return result
