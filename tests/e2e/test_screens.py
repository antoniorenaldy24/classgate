"""RPL-18: setiap layar hub dirender dengan data hari sekolah lalu diperiksa (TC-42)."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import classgate_hub
from classgate_common.enums import LevelEss, Peran
from classgate_common.screen_check import problems
from classgate_hub.auth.service import create_user
from classgate_hub.ess import StatusKartu
from classgate_hub.labels import ISTILAH
from classgate_hub.models import SinyalEss
from fastapi.testclient import TestClient

from .school_day import INSTALL_DAY, PASSWORD, Person, School, at

DAY = INSTALL_DAY + timedelta(days=1)
TEMPLATES = Path(classgate_hub.__file__).parents[1] / "templates"
# Kerangka, potongan layar, dan isi PDF.
NOT_SCREENS = {"base.html", "admin_base.html", "_formulir.html", "laporan_cetak.html"}
SESSIONS = [f"ses-20270111-{number}" for number in range(1, 6)]
STUDENTS = [f"sis-{100 + number:04d}" for number in range(1, 33)]
OPT_OUT = ["sis-0111", "sis-0127"]
ABSENT, LATE, LEFT = "sis-0102", "sis-0105", "sis-0104"


def busy_day(school: School) -> None:
    """Senin pukul 13.05: satu kasus terbuka, izin menunggu, dan sesi 4 belum diverifikasi."""

    present = [item for item in STUDENTS if item not in {ABSENT, *OPT_OUT}]

    def arrive(clock: str, students: list[str]) -> None:
        for siswa_id in students:
            school.when(at(DAY, clock), lambda siswa_id=siswa_id: school.cross(siswa_id))

    def verify(clock: str, number: int, hadir: list[str]) -> None:
        school.when(at(DAY, clock), lambda: school.verify(SESSIONS[number - 1], hadir=hadir))

    arrive("06:50", [item for item in present if item != LATE])
    arrive("07:25", [LATE])
    verify("07:15", 1, OPT_OUT)
    verify("08:45", 2, [])
    arrive("10:10", [item for item in present if item != LEFT])
    verify("10:30", 3, OPT_OUT)
    arrive("12:25", [item for item in present if item not in {LEFT, "sis-0106"}])
    school.run_until(at(DAY, "13:05"))

    school.request_leave(ABSENT, "SAKIT", SESSIONS[4:])
    school.guardian(ABSENT).ok(
        "POST",
        "portal/koreksi",
        {"siswa_id": ABSENT, "sesi_id": SESSIONS[0], "isi": "Mohon diperiksa."},
    )
    with school.session() as session:
        create_user(
            session, username="bk", password=PASSWORD, nama="Guru BK", roles=[Peran.GURU_BK]
        )
        create_user(
            session, username="kepsek", password=PASSWORD, nama="Kepsek", roles=[Peran.KEPSEK]
        )
        for week in range(1, 3):
            session.add(
                SinyalEss(
                    siswa_id=LATE,
                    minggu_iso=f"2027-W{week:02d}",
                    semester="2026/2027-2",
                    n_efektif=20,
                    sesi_bermasalah=4,
                    y=Decimal("0.3"),
                    skor_ewma=Decimal("0.12") * week,
                    level_ess=LevelEss.L1 if week == 1 else LevelEss.L2,
                    status_kartu=StatusKartu.DIBUKA.value,
                )
            )
        session.commit()


def test_every_screen_is_accessible_and_uses_plain_terms(school: School) -> None:
    busy_day(school)
    homeroom, teacher = school.teacher("guru-01"), school.teacher("guru-04")
    counselor, principal = (Person(school.app, name, PASSWORD) for name in ("bk", "kepsek"))
    [case] = homeroom.ok("GET", "aig/kasus")
    [card] = homeroom.ok("GET", "ess/kartu")
    visits = [
        (TestClient(school.app), ["/", "/login", "/portal/login", "/portal/aktivasi"]),
        (
            homeroom.http,
            ["/guru", "/guru/izin", "/aig", f"/aig/{case['id']}", "/ess", f"/ess/{card['id']}"],
        ),
        (homeroom.http, ["/laporan", "/akun/sandi"]),
        (teacher.http, ["/guru", f"/guru/sesi/{SESSIONS[3]}"]),
        (counselor.http, ["/ess"]),
        (principal.http, ["/ess", "/laporan"]),
        (school.guardian(ABSENT).http, ["/portal", "/portal/izin"]),
        (
            school.admin.http,
            [
                f"/admin/{name}"
                for name in (
                    "perangkat",
                    "impor",
                    "akun",
                    "persetujuan",
                    "tiket",
                    "notifikasi",
                    "akurasi",
                    "parameter",
                )
            ],
        ),
    ]
    # Gaya, skrip, dan ikon yang dirujuk kerangka halaman harus ada.
    public = TestClient(school.app)
    assets = re.findall(r'(?:href|src)="(/static/[^"]+)"', public.get("/login").text)
    assert len(assets) >= 3
    assert [path for path in assets if public.get(path).status_code != 200] == []

    found: dict[str, list[str]] = {}
    rendered: set[str] = set()
    for http, paths in visits:
        for path in paths:
            page = http.get(path)
            assert page.status_code == 200, path
            rendered.add(page.template.name)  # type: ignore[attr-defined]
            if errors := problems(page.text, codes=set(ISTILAH)):
                found[path] = errors
    assert found == {}
    # Layar baru wajib ditambahkan ke daftar kunjungan di atas.
    assert {item.name for item in TEMPLATES.glob("*.html")} - NOT_SCREENS == rendered
