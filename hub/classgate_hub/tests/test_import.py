"""Uji RPL-04: impor CSV dan layar A-04."""

from __future__ import annotations

from pathlib import Path

from classgate_common.enums import Peran
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.models import Base, Jadwal, Kelas, Sesi, Siswa, WaliMurid
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[3]
IMPORT_DIR = ROOT / "contracts" / "fixtures" / "impor"


def make_app(tmp_path: Path) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'import-test.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        create_user(
            session,
            username="admin-import",
            password="rahasia-impor",
            nama="Admin Impor",
            roles=[Peran.ADMIN_TI],
        )
    return TestClient(app)


def login(
    client: TestClient, username: str = "admin-import", password: str = "rahasia-impor"
) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200
    return str(response.json()["csrf_token"])


def fixture_files() -> dict[str, tuple[str, bytes, str]]:
    return {
        "guru": ("guru.csv", (IMPORT_DIR / "guru.csv").read_bytes(), "text/csv"),
        "kelas": ("kelas.csv", (IMPORT_DIR / "kelas.csv").read_bytes(), "text/csv"),
        "siswa": ("siswa.csv", (IMPORT_DIR / "siswa.csv").read_bytes(), "text/csv"),
        "wali": ("wali_murid.csv", (IMPORT_DIR / "wali_murid.csv").read_bytes(), "text/csv"),
        "jadwal": ("jadwal.csv", (IMPORT_DIR / "jadwal.csv").read_bytes(), "text/csv"),
    }


def test_import_j03_idempotent_and_screen(tmp_path: Path) -> None:
    """Impor J-03 dua kali tetap menghasilkan jumlah yang sama."""

    client = make_app(tmp_path)
    csrf = login(client)
    assert (
        client.post(
            "/api/v1/admin/impor",
            headers={"X-CSRF-Token": csrf},
            files=fixture_files(),
        ).status_code
        == 200
    )
    response = client.post(
        "/api/v1/admin/impor",
        headers={"X-CSRF-Token": csrf},
        files=fixture_files(),
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["diproses"] == {
        "guru": 6,
        "kelas": 1,
        "siswa": 32,
        "wali": 32,
        "jadwal": 25,
    }
    with client.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Siswa)) == 32
        assert session.scalar(select(func.count()).select_from(WaliMurid)) == 32
        assert session.scalar(select(func.count()).select_from(Kelas)) == 1
        assert session.scalar(select(func.count()).select_from(Jadwal)) == 25
        assert session.scalar(select(func.count()).select_from(Sesi)) == 25
        first = session.get(Sesi, "ses-20270111-1")
        assert first is not None
        assert first.reset_sebelum is True

    screen = client.get("/admin/impor")
    assert screen.status_code == 200
    assert "A-04" in screen.text
    assert 'name="csrf-token"' in screen.text and "/static/app.js" in screen.text
    assert "X-CSRF-Token" in client.get("/static/app.js").text


def test_import_reports_duplicate_nisn(tmp_path: Path) -> None:
    """NISN ganda dilaporkan tanpa menggagalkan baris lain."""

    client = make_app(tmp_path)
    csrf = login(client)
    bad = (
        b"siswa_id,nisn,nama,kelas_id,opt_in,status_consent\n"
        b"sis-9001,0099009001,Siswa Satu,kls-x1,true,AKTIF\n"
        b"sis-9002,0099009001,Siswa Dua,kls-x1,true,AKTIF\n"
    )
    files = {
        "guru": ("guru.csv", (IMPORT_DIR / "guru.csv").read_bytes(), "text/csv"),
        "kelas": ("kelas.csv", (IMPORT_DIR / "kelas.csv").read_bytes(), "text/csv"),
        "siswa": ("siswa.csv", bad, "text/csv"),
    }
    response = client.post(
        "/api/v1/admin/impor",
        headers={"X-CSRF-Token": csrf},
        files=files,
    )
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert any("NISN ganda" in item["pesan"] for item in response.json()["gagal"])
    with client.app.state.session_factory() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Siswa)
                .where(Siswa.id.in_(["sis-9001", "sis-9002"]))
            )
            == 1
        )


def test_import_requires_admin_and_csrf(tmp_path: Path) -> None:
    """Import menolak guru dan request tanpa CSRF."""

    client = make_app(tmp_path)
    csrf = login(client)
    without_csrf = client.post("/api/v1/admin/impor", files=fixture_files())
    assert without_csrf.status_code == 403
    assert without_csrf.json()["error"]["code"] == "CSRF_INVALID"

    with client.app.state.session_factory() as session:
        create_user(
            session,
            username="guru-impor",
            password="rahasia-impor",
            nama="Guru Impor",
            roles=[Peran.GURU],
        )
    client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf},
    )
    login(client, "guru-impor", "rahasia-impor")
    response = client.post(
        "/api/v1/admin/impor",
        headers={"X-CSRF-Token": client.get("/api/v1/auth/csrf").json()["csrf_token"]},
    )
    assert response.status_code == 403
