"""RPL-13: rekap kehadiran dan ekspor (TC-17, TC-39)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from classgate_common.enums import Peran, StatusHadir, StatusSesi
from classgate_common.timeutil import WIB
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.models import Base, Guru, Jadwal, KehadiranSesi, Kelas, LogAudit, Sesi, Siswa
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select

AWAL = date(2026, 10, 1)
URL = "/api/v1/laporan"
BULAN = {"dari": "2026-10-01", "sampai": "2026-10-31"}
STATUS = list(StatusHadir)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.app = create_app(
            Settings(
                _env_file=None,
                database_url=f"sqlite:///{tmp_path / 'laporan.db'}",
                environment="test",
                log_level="CRITICAL",
                session_cookie_secure=False,
            )
        )
        Base.metadata.create_all(self.app.state.db_engine)
        with self.app.state.session_factory() as session:
            for name, roles in {
                "wali": [Peran.GURU, Peran.WALI_KELAS],
                "mapel": [Peran.GURU],
                "kepsek": [Peran.KEPSEK],
                "admin": [Peran.ADMIN_TI],
            }.items():
                user = create_user(
                    session, username=name, password=f"rahasia-{name}", nama=name, roles=roles
                )
                if Peran.GURU in roles:
                    session.add(Guru(id=f"guru-{name}", nama=f"Guru {name}", pengguna_id=user.id))
            session.flush()
            for kelas, wali in (("kls-x1", "guru-wali"), ("kls-x2", None)):
                session.add(
                    Kelas(
                        id=kelas,
                        nama_rombel=kelas[4:].upper().replace("X", "X-"),
                        tahun_ajaran="2026/2027",
                        wali_kelas_id=wali,
                    )
                )
            session.flush()
            for number in range(8):
                session.add(
                    Siswa(
                        id=f"sis-{number}",
                        nisn=f"00990000{number:02d}",
                        nama="=1+1" if number == 0 else f"Siswa {number}",
                        kelas_id="kls-x1",
                    )
                )
            for mapel, guru in (("Matematika", "guru-wali"), ("Biologi", "guru-mapel")):
                session.add(
                    Jadwal(
                        id=mapel,
                        kelas_id="kls-x1",
                        hari=1,
                        jam_ke=1,
                        mulai=datetime(2026, 10, 1, 7).time(),
                        selesai=datetime(2026, 10, 1, 8).time(),
                        mapel=mapel,
                        guru_id=guru,
                        berlaku_dari=AWAL,
                        berlaku_sampai=AWAL,
                    )
                )
            session.flush()
            for day in range(20):  # 20 hari x 2 sesi; hari terakhir belum diverifikasi
                for hour, mapel in ((7, "Matematika"), (9, "Biologi")):
                    start = datetime(2026, 10, 1 + day, hour, tzinfo=WIB)
                    session.add(
                        Sesi(
                            id=f"{mapel}-{day}",
                            jadwal_id=mapel,
                            kelas_id="kls-x1",
                            tanggal=start.date(),
                            mulai=start,
                            selesai=start + timedelta(minutes=90),
                            status_sesi=StatusSesi.FINAL
                            if day < 19
                            else StatusSesi.MENUNGGU_VERIFIKASI,
                        )
                    )
            session.flush()
            for day in range(20):
                for shift, mapel in enumerate(("Matematika", "Biologi")):
                    for number in range(8):
                        session.add(
                            KehadiranSesi(
                                sesi_id=f"{mapel}-{day}",
                                siswa_id=f"sis-{number}",
                                status_hadir=STATUS[(day + number * shift) % len(STATUS)],
                            )
                        )
            session.commit()

    def login(self, name: str) -> TestClient:
        client = TestClient(self.app)
        body = {"username": name, "password": f"rahasia-{name}"}
        assert client.post("/api/v1/auth/login", json=body).status_code == 200
        return client

    def count(self, status: StatusHadir, *, mapel: str = "%") -> int:
        with self.app.state.session_factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(KehadiranSesi)
                    .join(Sesi)
                    .where(
                        Sesi.status_sesi == StatusSesi.FINAL,
                        Sesi.jadwal_id.like(mapel),
                        KehadiranSesi.status_hadir == status,
                    )
                )
                or 0
            )


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    value = Env(tmp_path)
    yield value
    value.app.state.db_engine.dispose()


def workbook(client: TestClient, **query: str):  # type: ignore[no-untyped-def]
    response = client.get(URL, params={"kelas": "kls-x1", "format": "xlsx", **BULAN, **query})
    assert response.status_code == 200, response.text
    assert "rekap-X-1-20261001-20261031.xlsx" in response.headers["content-disposition"]
    return load_workbook(BytesIO(response.content))


def test_tc17_totals_match_database(env: Env) -> None:
    book = workbook(env.login("wali"))
    recap = list(book["Rekap siswa"].iter_rows(min_row=5, values_only=True))
    head, students, total = recap[0], recap[1:-1], recap[-1]
    assert head[:3] == ("No", "NISN", "Nama") and head[-2:] == ("Jumlah sesi", "Hadir (%)")
    assert len(students) == 8 and all(row[10] == 38 for row in students)
    expected = [
        *(env.count(status) for status in STATUS[:6]),
        env.count(StatusHadir.T1_KONFIRMASI) + env.count(StatusHadir.BELUM_DIKETAHUI),
    ]
    assert list(total[3:10]) == expected
    assert [sum(row[index] for row in students) for index in range(3, 11)] == list(total[3:11])
    assert total[10] == 8 * 38
    assert total[11] == round(100 * (expected[0] + expected[1]) / sum(expected[:6]), 1)

    journal = list(book["Jurnal per sesi"].iter_rows(min_row=6, values_only=True))
    assert len(journal) == 39 and list(journal[-1][6:14]) == list(total[3:11])
    assert journal[0][1] == "Kamis" and journal[0][3] == "07.00–08.30"
    names = [row for row in book["Rekap siswa"].iter_rows(min_row=6) if row[2].value == "=1+1"]
    assert names[0][2].data_type == "s"  # bukan rumus


def test_subject_teacher_only_gets_own_sessions(env: Env) -> None:
    client = env.login("mapel")
    book = workbook(client)
    rows = list(book["Jurnal per sesi"].iter_rows(min_row=6, max_col=5, values_only=True))
    assert {row[4] for row in rows[:-1]} == {"Biologi"} and len(rows) == 20
    page = client.get("/laporan", params={"kelas": "kls-x1", **BULAN}).text
    assert "Hanya sesi yang Anda ajar (Biologi)" in page


def test_other_class_is_refused_and_logged(env: Env) -> None:
    response = env.login("mapel").get(URL, params={"kelas": "kls-x2", **BULAN})
    assert response.status_code == 403
    with env.app.state.session_factory() as session:
        row = session.scalar(select(LogAudit).where(LogAudit.aksi == "LAPORAN_DITOLAK"))
        assert row is not None and row.objek == "kelas:kls-x2"
    assert env.login("admin").get(URL, params={"kelas": "kls-x1", **BULAN}).status_code == 403
    assert TestClient(env.app).get(URL, params={"kelas": "kls-x1", **BULAN}).status_code == 401


def test_empty_and_invalid_ranges(env: Env) -> None:
    client = env.login("kepsek")
    empty = {"kelas": "kls-x1", "dari": "2026-09-01", "sampai": "2026-09-30"}
    message = "Tidak ada catatan kehadiran pada rentang tanggal yang dipilih."
    response = client.get(URL, params=empty)
    assert response.status_code == 404 and response.json()["error"]["message"] == message
    assert message in client.get("/laporan", params=empty).text
    for start, end in (("2026-10-31", "2026-10-01"), ("2025-10-01", "2026-10-31")):
        query = {"kelas": "kls-x1", "dari": start, "sampai": end}
        assert client.get(URL, params=query).status_code == 422


def test_screen_and_export_audit(env: Env) -> None:
    client = env.login("kepsek")
    page = client.get("/laporan", params={"kelas": "kls-x1", **BULAN}).text
    assert "38 sesi, 8 siswa" in page and "2 sesi belum diverifikasi guru" in page
    assert len(re.findall(r'class="batang"', page)) >= 14
    assert "T1_KONFIRMASI" not in page and "BELUM_DIKETAHUI" not in page
    workbook(client)
    with env.app.state.session_factory() as session:
        row = session.scalar(select(LogAudit).where(LogAudit.aksi == "LAPORAN_DIEKSPOR"))
        assert row is not None and row.detail["format"] == "xlsx"


def test_tc39_pdf(env: Env) -> None:
    try:
        import weasyprint  # noqa: F401
    except OSError:
        if os.environ.get("CI"):
            raise
        response = env.login("wali").get(URL, params={"kelas": "kls-x1", "format": "pdf", **BULAN})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "PDF_TIDAK_TERSEDIA"
        pytest.skip("Pango tidak terpasang")
    response = env.login("wali").get(URL, params={"kelas": "kls-x1", "format": "pdf", **BULAN})
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    assert len(response.content) > 10_000
