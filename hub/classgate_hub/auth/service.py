"""Layanan autentikasi dan manajemen pengguna."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from classgate_common.enums import Peran
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.auth.passwords import hash_password, verify_password
from classgate_hub.errors import ApiError
from classgate_hub.models import Pengguna, PeranPengguna


@dataclass(frozen=True)
class AuthUser:
    """Identitas ringkas yang disimpan di sesi."""

    id: uuid.UUID
    username: str
    nama: str
    roles: tuple[Peran, ...]


def utcnow() -> datetime:
    """Waktu UTC aware untuk lockout."""

    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def create_user(
    session: Session,
    *,
    username: str,
    password: str,
    nama: str,
    roles: list[Peran],
    aktif: bool = True,
) -> Pengguna:
    """Buat akun dan pasang peran; username harus unik."""

    existing = session.scalar(select(Pengguna).where(Pengguna.username == username))
    if existing is not None:
        raise ApiError("USERNAME_EXISTS", "Username sudah dipakai.", status_code=409)
    if not roles:
        raise ValueError("pengguna harus memiliki minimal satu peran")
    user = Pengguna(
        username=username,
        nama=nama,
        hash_sandi=hash_password(password),
        aktif=aktif,
    )
    session.add(user)
    session.flush()
    for role in roles:
        session.add(PeranPengguna(pengguna_id=user.id, peran=Peran(role)))
    session.commit()
    session.refresh(user)
    return user


def _load_roles(session: Session, pengguna_id: uuid.UUID) -> tuple[Peran, ...]:
    roles = session.scalars(
        select(PeranPengguna.peran).where(PeranPengguna.pengguna_id == pengguna_id)
    ).all()
    return tuple(Peran(role) for role in roles)


def authenticate(
    session: Session,
    *,
    username: str,
    password: str,
    allowed_roles: set[Peran] | None = None,
    max_attempts: int = 5,
    lock_minutes: int = 15,
    now: datetime | None = None,
) -> AuthUser:
    """Autentikasi staf/portal dengan lockout 5 kegagalan."""

    current = _aware(now) or utcnow()
    user = session.scalar(select(Pengguna).where(Pengguna.username == username))
    if user is None:
        raise ApiError(
            "INVALID_CREDENTIALS",
            "Username atau kata sandi salah.",
            status_code=401,
        )
    if not user.aktif:
        raise ApiError("ACCOUNT_INACTIVE", "Akun tidak aktif.", status_code=403)

    locked_until = _aware(user.terkunci_sampai)
    if locked_until is not None and current < locked_until:
        raise ApiError(
            "ACCOUNT_LOCKED",
            "Akun terkunci sementara karena percobaan gagal.",
            status_code=423,
        )
    if locked_until is not None:
        user.gagal_login = 0
        user.terkunci_sampai = None
        session.commit()

    if not verify_password(user.hash_sandi, password):
        user.gagal_login += 1
        if user.gagal_login >= max_attempts:
            user.terkunci_sampai = current + timedelta(minutes=lock_minutes)
        session.commit()
        raise ApiError(
            "INVALID_CREDENTIALS",
            "Username atau kata sandi salah.",
            status_code=401,
        )

    user.gagal_login = 0
    user.terkunci_sampai = None
    session.commit()
    roles = _load_roles(session, user.id)
    if allowed_roles is not None and not set(roles) & allowed_roles:
        raise ApiError(
            "ROLE_NOT_ALLOWED",
            "Peran tidak diizinkan menggunakan pintu ini.",
            status_code=403,
        )
    return AuthUser(id=user.id, username=user.username, nama=user.nama, roles=roles)
