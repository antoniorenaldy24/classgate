"""Layanan autentikasi dan manajemen pengguna."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from classgate_common.enums import Peran
from classgate_common.passwords import hash_password, verify_password
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import Pengguna, PeranPengguna


@dataclass(frozen=True)
class AuthUser:
    """Identitas ringkas yang disimpan di sesi."""

    id: uuid.UUID
    username: str
    nama: str
    roles: tuple[Peran, ...]
    wajib_ganti_sandi: bool = False
    sidik_sandi: str = ""
    """Penanda versi sandi di sesi; bukan hash sandi itu sendiri."""


def _password_mark(hashed: str) -> str:
    return hashlib.sha256(hashed.encode()).hexdigest()[:16]


def active_roles(session: Session, user_id: uuid.UUID, mark: str) -> tuple[Peran, ...] | None:
    """Peran terkini; None bila akun nonaktif atau sandinya berubah sejak masuk."""

    rows = session.execute(
        select(Pengguna.hash_sandi, PeranPengguna.peran)
        .outerjoin(PeranPengguna, PeranPengguna.pengguna_id == Pengguna.id)
        .where(Pengguna.id == user_id, Pengguna.aktif)
    ).all()
    if not rows or _password_mark(rows[0].hash_sandi) != mark:
        return None
    return tuple(sorted(Peran(row.peran) for row in rows if row.peran is not None))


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
    wajib_ganti_sandi: bool = False,
    commit: bool = True,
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
        wajib_ganti_sandi=wajib_ganti_sandi,
    )
    session.add(user)
    session.flush()
    for role in roles:
        session.add(PeranPengguna(pengguna_id=user.id, peran=Peran(role)))
    if not commit:
        session.flush()
        return user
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
    return AuthUser(
        id=user.id,
        username=user.username,
        nama=user.nama,
        roles=roles,
        wajib_ganti_sandi=user.wajib_ganti_sandi,
        sidik_sandi=_password_mark(user.hash_sandi),
    )


def change_password(session: Session, user_id: uuid.UUID, *, current: str, new: str) -> str:
    """Ganti sandi sendiri; kembalikan penanda baru, sehingga sesi di perangkat lain berakhir."""

    user = session.get(Pengguna, user_id)
    if user is None or not verify_password(user.hash_sandi, current):
        raise ApiError("SANDI_LAMA_SALAH", "Kata sandi lama salah.", status_code=403)
    if verify_password(user.hash_sandi, new):
        raise ApiError("SANDI_SAMA", "Kata sandi baru harus berbeda.", status_code=422)
    user.hash_sandi = hash_password(new)
    user.wajib_ganti_sandi = False
    session.commit()
    return _password_mark(user.hash_sandi)
