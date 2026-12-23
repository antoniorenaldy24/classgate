"""Hash kata sandi Argon2id."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from argon2.low_level import Type

_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def hash_password(password: str) -> str:
    """Hash kata sandi dengan Argon2id."""

    if not password:
        raise ValueError("kata sandi tidak boleh kosong")
    return _HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verifikasi kata sandi tanpa melempar galat untuk hash/input salah."""

    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
