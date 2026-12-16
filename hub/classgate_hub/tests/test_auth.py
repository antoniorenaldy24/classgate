"""Uji RPL-03: auth, lockout, sesi, CSRF, dan RBAC."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from classgate_common.enums import Peran
from classgate_hub.app import create_app
from classgate_hub.auth.dependencies import CurrentUser, require_permission
from classgate_hub.auth.passwords import hash_password, verify_password
from classgate_hub.auth.rbac import load_rbac
from classgate_hub.auth.service import create_user
from classgate_hub.models import Base
from classgate_hub.settings import Settings
from fastapi import Depends
from fastapi.testclient import TestClient

ADMIN_READ_PERMISSION = require_permission("node_parameter_impor", "read")


def make_settings(database_url: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": database_url,
        "environment": "test",
        "log_level": "CRITICAL",
        "session_cookie_secure": False,
    }
    values.update(overrides)
    return Settings(**values)


def create_app_with_db(tmp_path: Path, **overrides: object) -> tuple[TestClient, object]:
    settings = make_settings(f"sqlite:///{tmp_path / 'auth-test.db'}", **overrides)
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    return TestClient(app), app


def add_user(app: object, username: str, password: str, roles: list[Peran]) -> None:
    factory = app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        create_user(session, username=username, password=password, nama=username, roles=roles)


def test_password_hash() -> None:
    """Hash Argon2id dapat diverifikasi dan menolak input salah."""

    digest = hash_password("rahasia-uji")
    assert digest.startswith("$argon2id$")
    assert verify_password(digest, "rahasia-uji")
    assert not verify_password(digest, "salah")
    assert not verify_password("bukan-hash", "rahasia-uji")


def test_rbac_matrix_examples() -> None:
    """Matriks SSOT §11.3 membaca peran dan aksi."""

    rbac = load_rbac()
    assert rbac.can({Peran.GURU}, "kehadiran", "read")
    assert rbac.can({Peran.GURU}, "kehadiran", "create")
    assert not rbac.can({Peran.GURU}, "node_parameter_impor", "read")
    assert rbac.can({Peran.ADMIN_TI}, "node_parameter_impor", "update")
    assert rbac.can({Peran.WALI_MURID}, "consent_template", "read")
    assert not rbac.can({Peran.SISWA}, "laporan", "read")


def test_login_me_logout_csrf(tmp_path: Path) -> None:
    """Login memasang cookie, /me membaca sesi, logout butuh CSRF."""

    client, app = create_app_with_db(tmp_path)
    add_user(app, "admin", "admin-pass", [Peran.ADMIN_TI])
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "admin-pass"},
    )
    assert login.status_code == 200
    body = login.json()
    assert body["user"]["roles"] == ["ADMIN_TI"]
    assert body["csrf_token"]
    cookie = login.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "max-age=1800" in cookie

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "admin"

    denied = client.post("/api/v1/auth/logout")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "CSRF_INVALID"

    allowed = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": body["csrf_token"]},
    )
    assert allowed.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_five_failures_lock_account(tmp_path: Path) -> None:
    """Lima percobaan salah mengunci akun; password benar ditolak sementara."""

    client, app = create_app_with_db(tmp_path)
    add_user(app, "guru", "benar", [Peran.GURU])
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "guru", "password": "salah"},
        )
        assert response.status_code == 401
    locked = client.post(
        "/api/v1/auth/login",
        json={"username": "guru", "password": "benar"},
    )
    assert locked.status_code == 423
    assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"


def test_portal_login_role_boundary(tmp_path: Path) -> None:
    """Staf tidak bisa memakai pintu portal, dan portal tidak bisa pintu staf."""

    client, app = create_app_with_db(tmp_path)
    add_user(app, "guru", "benar", [Peran.GURU])
    add_user(app, "wali", "benar", [Peran.WALI_MURID])
    staff_as_portal = client.post(
        "/api/v1/portal/auth/login",
        json={"username": "guru", "password": "benar"},
    )
    assert staff_as_portal.status_code == 403
    portal_as_staff = client.post(
        "/api/v1/auth/login",
        json={"username": "wali", "password": "benar"},
    )
    assert portal_as_staff.status_code == 403


def test_rbac_dependency_admin_vs_guru(tmp_path: Path) -> None:
    """Dependensi RBAC menolak guru dan mengizinkan admin."""

    client, app = create_app_with_db(tmp_path)
    add_user(app, "admin2", "benar", [Peran.ADMIN_TI])
    add_user(app, "guru2", "benar", [Peran.GURU])

    @app.get("/_uji/admin-only")
    def admin_only(_: Annotated[CurrentUser, Depends(ADMIN_READ_PERMISSION)]) -> dict[str, bool]:
        return {"ok": True}

    for username, expected in (("admin2", 200), ("guru2", 403)):
        login = client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": "benar"},
        )
        assert login.status_code == 200
        assert client.get("/_uji/admin-only").status_code == expected
        # logout via CSRF for the next user
        csrf = login.json()["csrf_token"]
        assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
