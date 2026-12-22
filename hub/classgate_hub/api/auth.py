"""Endpoint autentikasi staf dan portal."""

from __future__ import annotations

import secrets
import time
from typing import Annotated

from classgate_common.enums import Peran
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    get_current_user,
    get_session_user,
    require_csrf,
)
from classgate_hub.auth.service import AuthUser, authenticate, change_password
from classgate_hub.db import get_db
from classgate_hub.settings import Settings

router = APIRouter(prefix="/api/v1", tags=["auth"])

STAFF_ROLES = frozenset(
    {
        Peran.GURU,
        Peran.WALI_KELAS,
        Peran.GURU_BK,
        Peran.KESISWAAN,
        Peran.KEPSEK,
        Peran.ADMIN_TI,
    }
)
PORTAL_ROLES = frozenset({Peran.SISWA, Peran.WALI_MURID})

DbSession = Annotated[Session, Depends(get_db)]
CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
SessionUserDep = Annotated[CurrentUser, Depends(get_session_user)]
CsrfDep = Annotated[None, Depends(require_csrf)]


class LoginRequest(BaseModel):
    """Kredensial masuk."""

    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class UserResponse(BaseModel):
    """Identitas pengguna yang dikembalikan ke klien."""

    pengguna_id: str
    username: str
    nama: str
    roles: list[str]


class LoginResponse(BaseModel):
    """Respons login; token CSRF dapat dipakai untuk request berikutnya."""

    user: UserResponse
    csrf_token: str
    wajib_ganti_sandi: bool = False


class PasswordChange(BaseModel):
    """Penggantian sandi sendiri."""

    sandi_lama: str = Field(min_length=1)
    sandi_baru: str = Field(min_length=10, max_length=128)


def _start_session(request: Request, user: AuthUser) -> str:
    session = request.session
    session.clear()
    session["pengguna_id"] = str(user.id)
    session["username"] = user.username
    session["nama"] = user.nama
    session["roles"] = [role.value for role in user.roles]
    session["last_seen"] = time.time()
    session["wajib_ganti_sandi"] = user.wajib_ganti_sandi
    session["sandi"] = user.sidik_sandi
    token = secrets.token_urlsafe(32)
    session["csrf_token"] = token
    session.modified = True
    return token


def _user_response(user: AuthUser) -> UserResponse:
    return UserResponse(
        pengguna_id=str(user.id),
        username=user.username,
        nama=user.nama,
        roles=[role.value for role in user.roles],
    )


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.post("/auth/login", response_model=LoginResponse)
def staff_login(
    payload: LoginRequest,
    request: Request,
    db: DbSession,
) -> LoginResponse:
    """Masuk staf; akun dikunci setelah lima percobaan gagal."""

    settings = _settings(request)
    user = authenticate(
        db,
        username=payload.username,
        password=payload.password,
        allowed_roles=set(STAFF_ROLES),
        max_attempts=settings.login_max_attempts,
        lock_minutes=settings.login_lock_minutes,
    )
    token = _start_session(request, user)
    return LoginResponse(
        user=_user_response(user), csrf_token=token, wajib_ganti_sandi=user.wajib_ganti_sandi
    )


@router.post("/portal/auth/login", response_model=LoginResponse)
def portal_login(
    payload: LoginRequest,
    request: Request,
    db: DbSession,
) -> LoginResponse:
    """Masuk portal untuk siswa atau wali murid."""

    settings = _settings(request)
    user = authenticate(
        db,
        username=payload.username,
        password=payload.password,
        allowed_roles=set(PORTAL_ROLES),
        max_attempts=settings.login_max_attempts,
        lock_minutes=settings.login_lock_minutes,
    )
    token = _start_session(request, user)
    return LoginResponse(
        user=_user_response(user), csrf_token=token, wajib_ganti_sandi=user.wajib_ganti_sandi
    )


@router.post("/auth/sandi", status_code=204)
def change_own_password(
    payload: PasswordChange, request: Request, db: DbSession, user: SessionUserDep, _: CsrfDep
) -> None:
    """Ganti sandi sendiri; wajib untuk akun yang masih memakai sandi awal."""

    request.session["sandi"] = change_password(
        db, user.id, current=payload.sandi_lama, new=payload.sandi_baru
    )
    request.session["wajib_ganti_sandi"] = False


@router.post("/portal/auth/logout")
@router.post("/auth/logout")
def logout(
    request: Request,
    _: SessionUserDep,
    __: CsrfDep,
) -> dict[str, bool]:
    """Keluar dan hapus cookie sesi."""

    request.session.clear()
    request.session.modified = True
    return {"ok": True}


@router.get("/auth/csrf")
def csrf_token(request: Request) -> dict[str, str]:
    """Ambil atau buat token CSRF untuk sesi ini."""

    return {"csrf_token": ensure_csrf_token(request)}


@router.get("/auth/me", response_model=UserResponse)
def whoami(user: CurrentUserDep) -> UserResponse:
    """Identitas pengguna yang sedang login."""

    return UserResponse(
        pengguna_id=str(user.id),
        username=user.username,
        nama=user.nama,
        roles=[role.value for role in user.roles],
    )
