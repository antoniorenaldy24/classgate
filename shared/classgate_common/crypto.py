"""Enkripsi AES-256-GCM dan penyimpanan kunci berkas 0600.

Pemilik: ST — ST-03.
Rujukan: SSOT §6, §11.1.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES: Final = 32
NONCE_BYTES: Final = 12
TAG_BYTES: Final = 16


def _require_key(key: bytes) -> None:
    if len(key) != KEY_BYTES:
        raise ValueError("kunci AES-256 harus 32 byte")


def generate_key() -> bytes:
    """Buat kunci AES-256 acak."""

    return secrets.token_bytes(KEY_BYTES)


def encrypt(plaintext: bytes, key: bytes, aad: bytes | None = None) -> bytes:
    """Enkripsi menjadi nonce || ciphertext || tag."""

    _require_key(key)
    nonce = secrets.token_bytes(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad or b"")
    return nonce + ciphertext


def decrypt(blob: bytes, key: bytes, aad: bytes | None = None) -> bytes:
    """Dekripsi format nonce || ciphertext || tag."""

    _require_key(key)
    if len(blob) < NONCE_BYTES + TAG_BYTES:
        raise ValueError("ciphertext terlalu pendek")
    nonce = blob[:NONCE_BYTES]
    ciphertext = blob[NONCE_BYTES:]
    return AESGCM(key).decrypt(nonce, ciphertext, aad or b"")


def save_key(path: str | Path, key: bytes) -> None:
    """Simpan kunci 32 byte dengan izin berkas 0600."""

    _require_key(key)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key)
    finally:
        os.chmod(target, 0o600)


def load_key(path: str | Path) -> bytes:
    """Baca kunci 32 byte dari berkas."""

    key = Path(path).read_bytes()
    _require_key(key)
    return key


def load_or_create_key(path: str | Path) -> bytes:
    """Baca kunci; bila belum ada, buat dan simpan."""

    target = Path(path)
    if target.exists():
        return load_key(target)
    key = generate_key()
    save_key(target, key)
    return key
