"""Dependensi FastAPI untuk sesi, RBAC, dan CSRF."""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from classgate_common.enums import Peran
from fastapi import Request

from classgate_hub.auth.rbac import load_rbac
from classgate_hub.auth.service import active_roles
from classgate_hub.errors import ApiError
from classgate_hub.settings import Settings

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


@dataclass(frozen=True)
class CurrentUser:
    """Pengguna yang lolos autentikasi sesi."""

    id: uuid.UUID
    username: str
    nama: str
    roles: tuple[Peran, ...]


def ensure_csrf_token(request: Request) -> str:
    """Pastikan sesi memiliki token CSRF dan kembalikan nilainya."""

    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
        request.session.modified = True
    return str(token)


def require_csrf(request: Request) -> None:
    """Tolak request non-GET tanpa token CSRF yang cocok."""

    if request.method.upper() in SAFE_METHODS:
        return
    expected = request.session.get("csrf_token")
    supplied = request.headers.get("X-CSRF-Token")
    if not expected or not supplied or not secrets.compare_digest(str(expected), supplied):
        raise ApiError("CSRF_INVALID", "Token CSRF tidak valid.", status_code=403)


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_current_user(request: Request) -> CurrentUser:
    """Pengguna sesi ini; akun dengan sandi awal harus menggantinya dulu."""

    user = get_session_user(request)
    if request.session.get("wajib_ganti_sandi"):
        raise ApiError(
            "GANTI_SANDI_WAJIB", "Ganti kata sandi awal terlebih dahulu.", status_code=403
        )
    return user


def get_session_user(request: Request) -> CurrentUser:
    """Baca pengguna dari cookie sesi dan periksa batas diam 30 menit."""

    settings = _settings(request)
    session = request.session
    raw_id = session.get("pengguna_id")
    if not raw_id:
        raise ApiError("UNAUTHENTICATED", "Silakan masuk terlebih dahulu.", status_code=401)
    now = time.time()
    last_seen = session.get("last_seen")
    if last_seen is not None and now - float(last_seen) > settings.session_max_age_minutes * 60:
        session.clear()
        session.modified = True
        raise ApiError("SESSION_EXPIRED", "Sesi telah berakhir.", status_code=401)
    session["last_seen"] = now
    session.modified = True
    try:
        user_id = uuid.UUID(str(raw_id))
    except (ValueError, TypeError):
        session.clear()
        session.modified = True
        raise ApiError("UNAUTHENTICATED", "Sesi tidak valid.", status_code=401) from None
    # Akun dinonaktifkan, sandi diatur ulang, atau peran diubah berlaku seketika.
    with request.app.state.session_factory() as db:
        roles = active_roles(db, user_id, str(session.get("sandi", "")))
    if roles is None:
        session.clear()
        session.modified = True
        raise ApiError("SESSION_EXPIRED", "Sesi telah berakhir.", status_code=401)
    return CurrentUser(
        id=user_id,
        username=str(session.get("username", "")),
        nama=str(session.get("nama", "")),
        roles=roles,
    )


def require_roles(*roles: Peran) -> Callable[[Request], CurrentUser]:
    """Dependensi yang mensyaratkan salah satu peran."""

    allowed = set(roles)

    def dependency(request: Request) -> CurrentUser:
        user = get_current_user(request)
        if not set(user.roles) & allowed:
            raise ApiError("FORBIDDEN", "Akses ditolak.", status_code=403)
        return user

    return dependency


def require_permission(resource: str, action: str) -> Callable[[Request], CurrentUser]:
    """Dependensi RBAC berbasis objek dan aksi."""

    def dependency(request: Request) -> CurrentUser:
        user = get_current_user(request)
        if not load_rbac().can(user.roles, resource, action):
            raise ApiError("FORBIDDEN", "Akses ditolak.", status_code=403)
        return user

    return dependency
