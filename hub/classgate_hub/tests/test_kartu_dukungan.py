"""Uji RPL-15: layar W-03 Kartu Dukungan dan visibilitas per peran."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from classgate_common.enums import (
    Cakupan,
    KategoriIzin,
    LevelEss,
    Peran,
    StatusHadir,
    StatusIzin,
    StatusSesi,
)
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.ess import EssJob, StatusKartu
from classgate_hub.models import (
    Base,
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    LogAudit,
    PengajuanIzin,
    Sesi,
    SinyalEss,
    Siswa,
    TindakLanjutEss,
)
from classgate_hub.services import kartu_dukungan
from classgate_hub.settings import Settings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

WIB = ZoneInfo("Asia/Jakarta")
SEKARANG = datetime(2027, 3, 27, 9, 0, tzinfo=WIB)
MINGGU_INI = "2027-W12"
SENIN_INI = date(2027, 3, 22)
SEMESTER = "2026/2027-2"
AKUN = {
    "wali": (Peran.GURU, Peran.WALI_KELAS),
    "wali-lain": (Peran.WALI_KELAS,),
    "guru": (Peran.GURU,),
    "bk": (Peran.GURU_BK,),
    "kesiswaan": (Peran.KESISWAAN,),
    "kepsek": (Peran.KEPSEK,),
    "admin": (Peran.ADMIN_TI,),
    "ortu": (Peran.WALI_MURID,),
    "murid": (Peran.SISWA,),
}


@dataclass
class Klien:
    http: TestClient
    csrf: str

    def kartu(self) -> dict[str, dict[str, object]]:
        response = self.http.get("/api/v1/ess/kartu")
        assert response.status_code == 200, response.text
        return {item["siswa_id"]: item for item in response.json()}

    def catat(self, kartu_id: object, **body: object):  # type: ignore[no-untyped-def]
        return self.http.post(
            f"/api/v1/ess/kartu/{kartu_id}/tindak-lanjut",
            headers={"X-CSRF-Token": self.csrf},
            json=body,
        )


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    monkeypatch.setattr(kartu_dukungan, "_sekarang", lambda: SEKARANG)
    aplikasi = create_app(
        Settings(
            _env_file=None,
            database_url=f"sqlite:///{tmp_path / 'ess.db'}",
            environment="test",
            log_level="CRITICAL",
            session_cookie_secure=False,
        )
    )
    Base.metadata.create_all(aplikasi.state.db_engine)
    with aplikasi.state.session_factory() as session:
        for username, roles in AKUN.items():
            user = create_user(
                session,
                username=username,
                password="sandi-uji-fiktif",
                nama=f"Pengguna {username}",
                roles=list(roles),
            )
            if username in {"wali", "wali-lain", "guru"}:
                session.add(Guru(id=f"guru-{username}", nama=user.nama, pengguna_id=user.id))
        session.flush()
        for kelas_id, nama, guru in (
            ("kls-x1", "X-1", "guru-wali"),
            ("kls-x2", "X-2", "guru-wali-lain"),
        ):
            session.add(
                Kelas(id=kelas_id, nama_rombel=nama, tahun_ajaran="2026/2027", wali_kelas_id=guru)
            )
        session.commit()
    yield aplikasi
    aplikasi.state.db_engine.dispose()


def masuk(app: FastAPI, username: str) -> Klien:
    http = TestClient(app)
    response = http.post(
        "/api/v1/auth/login", json={"username": username, "password": "sandi-uji-fiktif"}
    )
    if response.status_code != 200:
        response = http.post(
            "/api/v1/portal/auth/login",
            json={"username": username, "password": "sandi-uji-fiktif"},
        )
    assert response.status_code == 200, response.text
    return Klien(http=http, csrf=str(response.json()["csrf_token"]))


def tambah_siswa(app: FastAPI, siswa_id: str, kelas_id: str = "kls-x1", aktif: bool = True) -> None:
    with app.state.session_factory() as session:
        session.add(
            Siswa(
                id=siswa_id,
                nisn=f"{uuid.uuid4().int % 10**10:010d}",
                nama=f"Siswa {siswa_id}",
                kelas_id=kelas_id,
                aktif=aktif,
            )
        )
        session.commit()


def tambah_sinyal(
    app: FastAPI,
    siswa_id: str,
    level: LevelEss,
    *,
    minggu: str = MINGGU_INI,
    skor: str | None = None,
    status: StatusKartu | None = None,
    semester: str = SEMESTER,
    n_efektif: int = 20,
) -> uuid.UUID:
    bawaan = {"L0": "0.05", "L1": "0.15", "L2": "0.25", "L3": "0.40"}[level.value]
    with app.state.session_factory() as session:
        sinyal = SinyalEss(
            siswa_id=siswa_id,
            minggu_iso=minggu,
            semester=semester,
            n_efektif=n_efektif,
            sesi_bermasalah=0,
            y=Decimal("0.1") if n_efektif >= 10 else None,
            skor_ewma=Decimal(skor or bawaan),
            level_ess=level,
            status_kartu=(
                status or (StatusKartu.DITUTUP if level == LevelEss.L0 else StatusKartu.DIBUKA)
            ).value,
        )
        session.add(sinyal)
        session.commit()
        return sinyal.id


def siapkan_semua_level(app: FastAPI) -> dict[str, uuid.UUID]:
    ids = {}
    for kelas in ("x1", "x2"):
        for level in LevelEss:
            siswa_id = f"{kelas}-{level.value}"
            tambah_siswa(app, siswa_id, f"kls-{kelas}")
            ids[siswa_id] = tambah_sinyal(app, siswa_id, level)
    return ids


def test_visibilitas_wali_kelas_dan_bk(app: FastAPI) -> None:
    siapkan_semua_level(app)
    assert set(masuk(app, "wali").kartu()) == {"x1-L1", "x1-L2"}
    assert set(masuk(app, "wali-lain").kartu()) == {"x2-L1", "x2-L2"}
    assert set(masuk(app, "bk").kartu()) == {"x1-L2", "x1-L3", "x2-L2", "x2-L3"}


@pytest.mark.parametrize("username", ["guru", "admin", "ortu", "murid", "kesiswaan", "kepsek"])
def test_peran_lain_tidak_membaca_kartu_individu(app: FastAPI, username: str) -> None:
    ids = siapkan_semua_level(app)
    klien = masuk(app, username)
    assert klien.http.get("/api/v1/ess/kartu").status_code == 403
    assert klien.http.get(f"/ess/{ids['x1-L2']}").status_code == 403
    assert klien.catat(ids["x1-L2"], jenis="SAPAAN").status_code == 403


def test_tanpa_login_ditolak(app: FastAPI) -> None:
    http = TestClient(app)
    assert http.get("/api/v1/ess/kartu").status_code == 401
    assert http.get("/ess").status_code == 401


@pytest.mark.parametrize("username", ["kesiswaan", "kepsek"])
def test_agregat_anonim(app: FastAPI, username: str) -> None:
    ids = siapkan_semua_level(app)
    tambah_siswa(app, "x1-tahan")
    tambah_sinyal(app, "x1-tahan", LevelEss.L2, status=StatusKartu.DITAHAN)
    page = masuk(app, username).http.get("/ess")
    assert page.status_code == 200
    assert re.findall(r'text-end">(\d+)<', page.text) == ["2", "2", "2", "2", "1"]
    for rahasia in ["Siswa x", "X-1", "X-2", *map(str, ids.values())]:
        assert rahasia not in page.text


@pytest.mark.parametrize("username", ["guru", "admin", "ortu", "murid"])
def test_halaman_daftar_ditolak_untuk_peran_tanpa_izin(app: FastAPI, username: str) -> None:
    assert masuk(app, username).http.get("/ess").status_code == 403


def test_di_luar_kewenangan_tidak_membocorkan_keberadaan(app: FastAPI) -> None:
    ids = siapkan_semua_level(app)
    wali = masuk(app, "wali")
    for target in (ids["x2-L1"], ids["x1-L3"], ids["x1-L0"], uuid.uuid4()):
        response = wali.catat(target, jenis="SAPAAN")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "KARTU_TIDAK_DITEMUKAN"
        assert wali.http.get(f"/ess/{target}").status_code == 404


def test_kartu_ditahan_tidak_ditayangkan(app: FastAPI) -> None:
    tambah_siswa(app, "s1")
    ditahan = tambah_sinyal(app, "s1", LevelEss.L1, status=StatusKartu.DITAHAN)
    wali = masuk(app, "wali")
    assert wali.kartu() == {}
    page = wali.http.get("/ess").text
    assert "1 kartu belum ditampilkan" in page
    assert "Siswa s1" not in page
    assert wali.http.get(f"/ess/{ditahan}").status_code == 404


def test_hanya_sinyal_terbaru_semester_ini_dan_siswa_aktif(app: FastAPI) -> None:
    for siswa_id in ("pulih", "lama"):
        tambah_siswa(app, siswa_id)
    tambah_siswa(app, "keluar", aktif=False)
    tambah_sinyal(app, "pulih", LevelEss.L2, minggu="2027-W11")
    tambah_sinyal(app, "pulih", LevelEss.L0)
    tambah_sinyal(app, "lama", LevelEss.L2, minggu="2026-W50", semester="2026/2027-1")
    tambah_sinyal(app, "keluar", LevelEss.L2)
    assert masuk(app, "wali").kartu() == {}


def test_grafik_delapan_minggu(app: FastAPI) -> None:
    tambah_siswa(app, "s1")
    for pekan in range(1, 12):
        tambah_sinyal(
            app,
            "s1",
            LevelEss.L1,
            minggu=f"2027-W{pekan:02d}",
            skor=f"0.1{pekan:02d}",
            n_efektif=6 if pekan == 9 else 20,
        )
    kartu_id = tambah_sinyal(app, "s1", LevelEss.L2, skor="0.2085")
    page = masuk(app, "wali").http.get(f"/ess/{kartu_id}").text
    assert page.count('class="titik"') == 8
    assert "0,105" in page and "0,104" not in page
    assert page.count("(skor tetap)") == 1
    assert "0,209" in page


def _isi_minggu(app: FastAPI, siswa_id: str) -> None:
    """20 sesi: 0-4 ALFA (4 tainted), 5 TERLAMBAT, 6 ALFA berizin, 7 cakupan kosong."""

    with app.state.session_factory() as session:
        for index in range(20):
            hari = SENIN_INI + timedelta(days=index // 4)
            mulai = datetime.combine(hari, time(7 + index % 4, 0), tzinfo=WIB)
            status = StatusHadir.HADIR
            if index <= 4 or index in {6, 7}:
                status = StatusHadir.ALFA
            elif index == 5:
                status = StatusHadir.TERLAMBAT
            session.add(
                Jadwal(
                    id=f"jdw-{index:02d}",
                    kelas_id="kls-x1",
                    hari=hari.isoweekday(),
                    jam_ke=1 + index % 4,
                    mulai=mulai.time(),
                    selesai=(mulai + timedelta(minutes=45)).time(),
                    mapel="Matematika",
                    guru_id="guru-wali",
                    berlaku_dari=hari,
                    berlaku_sampai=hari,
                )
            )
            session.flush()
            session.add(
                Sesi(
                    id=f"ses-{index:02d}",
                    jadwal_id=f"jdw-{index:02d}",
                    kelas_id="kls-x1",
                    tanggal=hari,
                    mulai=mulai,
                    selesai=mulai + timedelta(minutes=45),
                    reset_sebelum=False,
                    status_sesi=StatusSesi.FINAL,
                    cakupan={4: Cakupan.DOWN, 7: None}.get(index, Cakupan.OK),
                )
            )
            session.flush()
            session.add(
                KehadiranSesi(sesi_id=f"ses-{index:02d}", siswa_id=siswa_id, status_hadir=status)
            )
        session.add(
            PengajuanIzin(
                siswa_id=siswa_id,
                kategori_izin=KategoriIzin.IZIN,
                mulai=SENIN_INI,
                selesai=SENIN_INI + timedelta(days=1),
                sesi_ids=["ses-06"],
                status_izin=StatusIzin.DISETUJUI,
            )
        )
        session.commit()


def test_daftar_sesi_sama_dengan_hitungan_job_ess(app: FastAPI) -> None:
    tambah_siswa(app, "s1")
    tambah_sinyal(app, "s1", LevelEss.L1, minggu="2027-W11")
    _isi_minggu(app, "s1")
    with app.state.session_factory() as session:
        sinyal = EssJob(session, now=SEKARANG).run_week()[0]
        kartu_id, jumlah = sinyal.id, sinyal.sesi_bermasalah
        assert sinyal.status_kartu == StatusKartu.DIBUKA
    with app.state.session_factory() as session:
        service = kartu_dukungan.KartuDukunganService(session)
        kartu = next(item for item, *_ in service._sinyal_terbaru() if item.id == kartu_id)
        assert kartu.sesi_bermasalah == jumlah == 6
    page = masuk(app, "wali").http.get(f"/ess/{kartu_id}").text
    baris = re.findall(
        r"<span>(\d+ \w+, \d\d\.\d\d) · Matematika</span>\s*<span>(\w+)</span>", page
    )
    assert len(baris) == jumlah
    assert ("22 Mar, 07.00", "Alfa") in baris
    assert ("23 Mar, 08.00", "Terlambat") in baris
    assert ("23 Mar, 07.00", "Alfa") not in baris  # kamera DOWN
    assert ("23 Mar, 09.00", "Alfa") not in baris  # izin disetujui
    assert ("23 Mar, 10.00", "Alfa") in baris  # cakupan belum dinilai


def test_tindak_lanjut_tersimpan_dan_terbaca_pendamping(app: FastAPI) -> None:
    tambah_siswa(app, "s1")
    lama = tambah_sinyal(app, "s1", LevelEss.L2, minggu="2027-W11")
    wali = masuk(app, "wali")
    response = wali.catat(lama, jenis="KOMUNIKASI_WALI", catatan="  Catatan fiktif <b>uji</b>  ")
    assert response.status_code == 200, response.text
    assert response.json()["catatan"] == "Catatan fiktif <b>uji</b>"

    # Minggu berikutnya kartu baru tetap membawa tindak lanjut sebelumnya.
    baru = tambah_sinyal(app, "s1", LevelEss.L2)
    bk = masuk(app, "bk")
    assert bk.kartu()["s1"]["tindak_lanjut"][0]["jenis"] == "KOMUNIKASI_WALI"  # type: ignore[index]
    page = bk.http.get(f"/ess/{baru}").text
    assert "Catatan fiktif &lt;b&gt;uji&lt;/b&gt;" in page
    assert "Pengguna wali" in page

    with app.state.session_factory() as session:
        assert session.scalar(select(TindakLanjutEss)).sinyal_id == lama
        audit = session.scalar(select(LogAudit).where(LogAudit.aksi == "TINDAK_LANJUT_ESS"))
        assert audit.objek == f"sinyal_ess:{lama}"
        assert audit.detail == {"jenis": "KOMUNIKASI_WALI"}


def test_validasi_tindak_lanjut(app: FastAPI) -> None:
    tambah_siswa(app, "s1")
    kartu_id = tambah_sinyal(app, "s1", LevelEss.L1)
    wali = masuk(app, "wali")
    assert wali.catat(kartu_id, jenis="SANKSI").status_code == 422
    assert wali.catat(kartu_id, jenis="SAPAAN", catatan="a" * 256).status_code == 400
    assert wali.catat(kartu_id, jenis="TIDAK_PERLU", catatan="   ").json()["catatan"] is None
    tanpa_csrf = wali.http.post(
        f"/api/v1/ess/kartu/{kartu_id}/tindak-lanjut", json={"jenis": "SAPAAN"}
    )
    assert tanpa_csrf.status_code == 403
    with app.state.session_factory() as session:
        assert len(session.scalars(select(TindakLanjutEss)).all()) == 1


def test_draf_pesan_hanya_l2_untuk_wali_kelas(app: FastAPI) -> None:
    ids = siapkan_semua_level(app)
    wali, bk = masuk(app, "wali"), masuk(app, "bk")
    assert 'id="draf"' in wali.http.get(f"/ess/{ids['x1-L2']}").text
    assert 'id="draf"' not in wali.http.get(f"/ess/{ids['x1-L1']}").text
    assert 'id="draf"' not in bk.http.get(f"/ess/{ids['x1-L2']}").text


def test_istilah_tidak_menghakimi(app: FastAPI) -> None:
    ids = siapkan_semua_level(app)
    wali, bk = masuk(app, "wali"), masuk(app, "bk")
    halaman = [
        wali.http.get("/ess").text,
        wali.http.get(f"/ess/{ids['x1-L2']}").text,
        bk.http.get(f"/ess/{ids['x1-L3']}").text,
    ]
    for teks in halaman:
        assert not re.search(r"bolos|pelanggar|bermasalah|curang|sanksi", teks, re.IGNORECASE)


def test_tautan_beranda_hanya_untuk_wali_kelas(app: FastAPI) -> None:
    assert 'href="/ess"' in masuk(app, "wali").http.get("/guru").text
    assert 'href="/ess"' not in masuk(app, "guru").http.get("/guru").text
