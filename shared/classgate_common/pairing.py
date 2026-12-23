"""Bukti kode pasang antara node baru dan hub.

Kode 60 bit dari layar Admin TI tidak pernah dikirim. Kedua pihak membuktikan
bahwa mereka memegang kode yang sama untuk sidik jari sertifikat dan kunci publik
yang sama, sehingga perangkat yang menyamar sebagai hub atau node tertolak.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Final, Literal

from .codes import normalize_code

NONCE_HEX_LENGTH: Final = 32


def pairing_key(code: str) -> str:
    """Kunci heks dari kode; hub menyimpan ini, bukan kodenya."""

    return hashlib.sha256(b"classgate-pasang\0" + normalize_code(code).encode()).hexdigest()


def pairing_proof(
    key: str, sender: Literal["node", "hub"], *, fingerprint: str, pubkey: str, nonce: str
) -> str:
    """HMAC-SHA256 heks atas sidik jari sertifikat hub, kunci publik node, dan nonce."""

    message = "|".join((sender, fingerprint, pubkey, nonce)).encode()
    return hmac.new(bytes.fromhex(key), message, hashlib.sha256).hexdigest()


def proof_matches(expected: str, received: str) -> bool:
    """Bandingkan dua bukti dalam waktu tetap."""

    return hmac.compare_digest(expected.encode(), received.encode())


__all__ = ["NONCE_HEX_LENGTH", "pairing_key", "pairing_proof", "proof_matches"]
