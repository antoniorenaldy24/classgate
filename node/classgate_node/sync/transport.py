"""HTTPS ke hub dengan sidik jari sertifikat yang disematkan.

Pemilik: ST — ST-05.
Rujukan: SSOT §8.6, §11.1.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Protocol
from urllib.parse import urlsplit

MAX_RESPONSE_BYTES: Final = 8 * 1024 * 1024
LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1"})


class TransportError(OSError):
    """Hub tidak terjangkau atau identitasnya tidak cocok."""


@dataclass(frozen=True)
class HubResponse:
    """Balasan HTTP dari hub; nama header huruf kecil."""

    status: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)


class HubTransport(Protocol):
    """Pengirim permintaan; diganti klien uji di pengujian."""

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse: ...


def normalize_fingerprint(value: str) -> str:
    """Sidik jari SHA-256 sertifikat menjadi 64 digit heks huruf kecil."""

    text = value.strip().lower().removeprefix("sha256:").replace(":", "")
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise ValueError("HUB_CERT_FINGERPRINT harus SHA-256 (64 digit heks)")
    return text


class PinnedHubTransport:
    """Satu koneksi per permintaan.

    Kepercayaan berasal dari sidik jari, bukan dari CA publik, karena hub memakai
    sertifikat internal. Sidik jari diperiksa sebelum satu byte pun dikirim. HTTP
    polos hanya diterima untuk loopback saat pengembangan.
    """

    def __init__(
        self, base_url: str, fingerprint: str | None = None, *, timeout: float = 10.0
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("HUB_URL harus berupa alamat http(s) lengkap")
        if parts.scheme == "http" and parts.hostname not in LOOPBACK:
            raise ValueError("HUB_URL wajib https kecuali untuk localhost")
        if parts.scheme == "https" and not fingerprint:
            raise ValueError("HUB_CERT_FINGERPRINT wajib diisi untuk https")
        self._host = parts.hostname
        self._port = parts.port
        self._prefix = parts.path.rstrip("/")
        self._timeout = timeout
        self._pin = (
            normalize_fingerprint(fingerprint) if parts.scheme == "https" and fingerprint else None
        )

    def _connect(self) -> http.client.HTTPConnection:
        if self._pin is None:
            return http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        connection = http.client.HTTPSConnection(
            self._host, self._port, timeout=self._timeout, context=context
        )
        connection.connect()
        certificate = connection.sock.getpeercert(binary_form=True) or b""
        if not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), self._pin):
            connection.close()
            raise TransportError("sidik jari sertifikat hub tidak cocok")
        return connection

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        """Kirim satu permintaan; semua kegagalan jaringan menjadi ``TransportError``."""

        try:
            connection = self._connect()
            try:
                connection.request(method, self._prefix + path, body=body, headers=dict(headers))
                response = connection.getresponse()
                content = response.read(MAX_RESPONSE_BYTES + 1)
                if len(content) > MAX_RESPONSE_BYTES:
                    raise TransportError("balasan hub terlalu besar")
                return HubResponse(
                    status=response.status,
                    body=content,
                    headers={key.lower(): value for key, value in response.getheaders()},
                )
            finally:
                connection.close()
        except TransportError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise TransportError(f"hub tidak terjangkau: {type(exc).__name__}") from exc


__all__ = [
    "HubResponse",
    "HubTransport",
    "PinnedHubTransport",
    "TransportError",
    "normalize_fingerprint",
]
