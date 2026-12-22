"""Uji RPL-12 portal wali murid dan siswa."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from classgate_common.enums import Cakupan, Peran, StatusConsent, StatusSesi
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.models import (
    Base,
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    Sesi,
    Siswa,
    SiswaWali,
    TiketKoreksi,
    WaliMurid,
)
from classgate_hub.pnc import PncEngine
from classgate_hub.portal import hash_code
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient

WIB = ZoneInfo("Asia/Jakarta")


@dataclass
class Env:
    app: object
    today: datetime


def make_env(tmp_path: Path) -> Env:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'portal.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    now = datetime.now(WIB)
    with app.state.session_factory() as session:
        teacher = create_user(
            session,
            username="guru",
            password="rahasia-guru",
            nama="Guru Uji",
            roles=[Peran.GURU, Peran.WALI_KELAS],
        )
        session.add(Guru(id="guru-01", nama="Guru Uji", pengguna_id=teacher.id))
        session.add(
            Kelas(
                id="kls-x1",
                nama_rombel="X-1",
                tahun_ajaran="2026/2027",
                wali_kelas_id="guru-01",
            )
        )
        session.add(
            Siswa(
                id="sis-0101", nisn="0099000101", nama="Siswa Uji", kelas_id="kls-x1", opt_in=True
            )
        )
        session.add(
            Siswa(
                id="sis-0102", nisn="0099000102", nama="Siswa Lain", kelas_id="kls-x1", opt_in=True
            )
        )
        session.add(
            WaliMurid(
                id="wali-0101",
                nama="Wali Uji",
                no_whatsapp="+628000000001",
                setuju_notif_wa=True,
                kode_aktivasi_hash=hash_code("KODE-UJI-1"),
            )
        )
        session.add(
            WaliMurid(
                id="wali-0102",
                nama="Wali Lain",
                no_whatsapp="+628000000002",
                setuju_notif_wa=True,
            )
        )
        session.flush()
        session.add(SiswaWali(siswa_id="sis-0101", wali_id="wali-0101", hubungan="IBU"))
        session.flush()
        session.add(SiswaWali(siswa_id="sis-0102", wali_id="wali-0102", hubungan="AYAH"))
        session.add(
            Jadwal(
                id="jdw-01",
                kelas_id="kls-x1",
                hari=now.isoweekday(),
                jam_ke=1,
                mulai=(now - timedelta(minutes=30)).timetz().replace(tzinfo=None),
                selesai=(now + timedelta(minutes=30)).timetz().replace(tzinfo=None),
                mapel="Matematika",
                guru_id="guru-01",
                reset_sebelum=True,
                berlaku_dari=now.date(),
                berlaku_sampai=now.date(),
            )
        )
        session.flush()
        session.add(
            Sesi(
                id="ses-hari-ini",
                jadwal_id="jdw-01",
                kelas_id="kls-x1",
                tanggal=now.date(),
                mulai=now - timedelta(minutes=30),
                selesai=now + timedelta(minutes=30),
                reset_sebelum=True,
                cakupan=Cakupan.OK,
                status_sesi=StatusSesi.FINAL,
            )
        )
        session.commit()
    return Env(app=app, today=now)


def test_activation_today_labels_inbox_and_ticket(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        PncEngine(session, now=env.today.replace(hour=9, minute=0)).evaluate_session("ses-hari-ini")
    client = TestClient(env.app)
    activation = client.post(
        "/api/v1/portal/auth/aktivasi",
        json={"kode": "KODE-UJI-1", "username": "waliuji", "password": "rahasia-wali"},
    )
    assert activation.status_code == 200, activation.text
    csrf = str(activation.json()["csrf_token"])
    assert client.get("/portal").status_code == 200
    page = client.get("/portal")
    assert "bolos" not in page.text.lower()
    home = client.get("/api/v1/portal/kehadiran")
    assert home.status_code == 200, home.text
    data = home.json()
    assert data["anak"][0]["nama"] == "Siswa Uji"
    assert data["anak"][0]["hari_ini"][0]["status_label"] == "Belum tercatat hadir"
    inbox = client.get("/api/v1/portal/kotak-masuk")
    assert inbox.status_code == 200
    assert len(inbox.json()) == 1
    assert "belum tercatat hadir" in inbox.json()[0]["isi_pesan"]
    ticket = client.post(
        "/api/v1/portal/koreksi",
        json={
            "siswa_id": "sis-0101",
            "sesi_id": "ses-hari-ini",
            "isi": "Saya berangkat bersama anak",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert ticket.status_code == 200, ticket.text
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert session.query(TiketKoreksi).count() == 1

    reused = TestClient(env.app).post(
        "/api/v1/portal/auth/aktivasi",
        json={"kode": "KODE-UJI-1", "username": "waliuji2", "password": "rahasia-wali"},
    )
    assert reused.status_code == 400


def test_portal_scope_and_student_account(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    client = TestClient(env.app)
    login = client.post(
        "/api/v1/portal/auth/aktivasi",
        json={"kode": "KODE-UJI-1", "username": "waliuji", "password": "rahasia-wali"},
    )
    assert login.status_code == 200
    csrf = str(login.json()["csrf_token"])
    forbidden = client.post(
        "/api/v1/portal/koreksi",
        json={"siswa_id": "sis-0102", "sesi_id": "ses-hari-ini", "isi": "Bukan anak saya"},
        headers={"X-CSRF-Token": csrf},
    )
    assert forbidden.status_code == 403

    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        student_user = create_user(
            session,
            username="siswa0101",
            password="rahasia-siswa",
            nama="Siswa Uji",
            roles=[Peran.SISWA],
        )
        siswa = session.get(Siswa, "sis-0101")
        assert siswa is not None
        siswa.pengguna_id = student_user.id
        session.commit()
    student_client = TestClient(env.app)
    login = student_client.post(
        "/api/v1/portal/auth/login",
        json={"username": "siswa0101", "password": "rahasia-siswa"},
    )
    assert login.status_code == 200
    student_home = student_client.get("/api/v1/portal/kehadiran")
    assert student_home.status_code == 200
    assert student_home.json()["anak"][0]["siswa_id"] == "sis-0101"
    assert client.get("/portal/login").status_code == 200
    assert client.get("/portal/aktivasi").status_code == 200


def test_activation_from_consent_code(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        wali = session.get(WaliMurid, "wali-0101")
        assert wali is not None
        wali.kode_aktivasi_hash = None
        session.add(
            ConsentBiometrik(
                siswa_id="sis-0101",
                wali_id="wali-0101",
                status_consent=StatusConsent.AKTIF,
                kode_aktivasi_hash=hash_code("KODE-CONSENT-1"),
                tgl_berlaku=env.today,
            )
        )
        session.commit()
    client = TestClient(env.app)
    response = client.post(
        "/api/v1/portal/auth/aktivasi",
        json={"kode": "KODE-CONSENT-1", "username": "waliconsent", "password": "rahasia-wali"},
    )
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/portal/kehadiran").status_code == 200
