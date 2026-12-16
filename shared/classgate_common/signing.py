"""Tanda tangan Ed25519 event dan permintaan node.

Pemilik: ST — ST-03.
Rujukan: SSOT §8.3, §8.6.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any, Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

SEED_BYTES: Final = 32


def generate_private_key(seed: bytes | None = None) -> Ed25519PrivateKey:
    """Buat kunci Ed25519; seed 32 byte dipakai untuk kunci uji."""

    if seed is None:
        return Ed25519PrivateKey.generate()
    if len(seed) != SEED_BYTES:
        raise ValueError("seed Ed25519 harus 32 byte")
    return Ed25519PrivateKey.from_private_bytes(seed)


def private_key_seed(private_key: Ed25519PrivateKey) -> bytes:
    """Ambil seed mentah 32 byte dari kunci privat."""

    return private_key.private_bytes(
        Encoding.Raw,
        PrivateFormat.Raw,
        NoEncryption(),
    )


def private_key_from_seed(seed: bytes) -> Ed25519PrivateKey:
    """Muat kunci privat dari seed mentah."""

    return generate_private_key(seed)


def public_key_base64(public_key: Ed25519PublicKey) -> str:
    """Encode kunci publik Ed25519 sebagai base64 raw 32 byte."""

    raw = public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def public_key_from_base64(encoded: str) -> Ed25519PublicKey:
    """Decode kunci publik Ed25519 base64 raw 32 byte."""

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("kunci publik base64 tidak valid") from exc
    return Ed25519PublicKey.from_public_bytes(raw)


def sign_bytes(private_key: Ed25519PrivateKey, data: bytes) -> str:
    """Tanda tangani data dan kembalikan base64 Ed25519."""

    return base64.b64encode(private_key.sign(data)).decode("ascii")


def verify_bytes(public_key: Ed25519PublicKey, data: bytes, signature: str) -> bool:
    """Verifikasi tanda tangan base64; tanda tangan rusak menjadi False."""

    try:
        raw = base64.b64decode(signature, validate=True)
        public_key.verify(raw, data)
    except (InvalidSignature, binascii.Error, ValueError):
        return False
    return True


def sign_hash(private_key: Ed25519PrivateKey, event_hash: str) -> str:
    """Tanda tangani bytes.fromhex(hash) event."""

    return sign_bytes(private_key, bytes.fromhex(event_hash))


def verify_hash(public_key: Ed25519PublicKey, event_hash: str, signature: str) -> bool:
    """Verifikasi tanda tangan atas hash event."""

    try:
        material = bytes.fromhex(event_hash)
    except ValueError:
        return False
    return verify_bytes(public_key, material, signature)


def sign_event(private_key: Ed25519PrivateKey, event: Mapping[str, Any]) -> str:
    """Tanda tangani event berdasarkan field hash-nya."""

    return sign_hash(private_key, str(event["hash"]))


def verify_event(public_key: Ed25519PublicKey, event: Mapping[str, Any]) -> bool:
    """Verifikasi tanda tangan event."""

    return verify_hash(public_key, str(event["hash"]), str(event["sig"]))


def request_message(node_id: str, timestamp: str, path: str) -> bytes:
    """Pesan bertanda tangan permintaan node: node_id|ts|path."""

    return f"{node_id}|{timestamp}|{path}".encode()


def sign_request(
    private_key: Ed25519PrivateKey,
    node_id: str,
    timestamp: str,
    path: str,
) -> str:
    """Tanda tangani permintaan node ke hub."""

    return sign_bytes(private_key, request_message(node_id, timestamp, path))


def verify_request(
    public_key: Ed25519PublicKey,
    node_id: str,
    timestamp: str,
    path: str,
    signature: str,
) -> bool:
    """Verifikasi tanda tangan permintaan node."""

    return verify_bytes(public_key, request_message(node_id, timestamp, path), signature)
