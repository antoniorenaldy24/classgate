"""Pasang node ke hub dengan alamat hub dan kode dari layar Admin TI.

Pemilik: ST — ST-07.
Rujukan: SSOT §8.6, §11.1.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from classgate_common.codes import normalize_code
from classgate_common.crypto import load_or_create_key
from classgate_common.pairing import NONCE_HEX_LENGTH, pairing_key, pairing_proof, proof_matches
from classgate_common.signing import private_key_from_seed, public_key_base64

from .identity import SIGNING_KEY_NAME, initialize
from .sync import HubTransport, PinnedHubTransport, TransportError

PATH = "/api/v1/nodes/pasang"


class PairingError(RuntimeError):
    """Pemasangan gagal; pesannya dapat langsung ditampilkan."""


@dataclass(frozen=True)
class PairResult:
    """Nilai untuk berkas lingkungan node."""

    node_id: str
    kelas: str
    hub_url: str
    fingerprint: str


def hub_address(text: str) -> str:
    """``192.168.1.10`` atau ``hub.sekolah.lan:8443`` menjadi URL https tanpa path."""

    value = text.strip()
    parts = urlsplit(value if "://" in value else f"https://{value}")
    if parts.scheme != "https" or not parts.hostname or parts.path not in {"", "/"}:
        raise PairingError("alamat hub tidak valid; contoh: 192.168.1.10")
    port = "" if parts.port in {None, 443} else f":{parts.port}"
    return f"https://{parts.hostname}{port}"


def hub_fingerprint(url: str, timeout: float = 10.0) -> str:
    """Sidik jari sertifikat yang ditunjukkan server; belum dipercaya sampai kode cocok."""

    parts = urlsplit(url)
    address = (parts.hostname or "", parts.port or 443)
    try:
        pem = ssl.get_server_certificate(address, timeout=timeout)
    except OSError as exc:
        raise PairingError(f"hub {address[0]} tidak terjangkau: {exc}") from exc
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def pair(
    data_dir: Path,
    hub: str,
    code: str,
    *,
    address: str = "",
    fingerprint: Callable[[str], str] = hub_fingerprint,
    transport: Callable[[str, str], HubTransport] = PinnedHubTransport,
) -> PairResult:
    """Buat kunci node, buktikan kode ke hub, lalu simpan identitas yang diberikan hub.

    ``address`` adalah IP node ini, supaya hub dapat menampilkan tautan verifikasi cadangan.
    """

    if len(normalize_code(code)) != 12:
        raise PairingError("kode pasang harus 12 huruf/angka, contoh K7MP-2XQD-9FHN")
    url = hub_address(hub)
    pin = fingerprint(url)
    data_dir.mkdir(parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    # Kunci dibuat sekali; mengulang perintah ini memakai kunci yang sama.
    seed = load_or_create_key(data_dir / SIGNING_KEY_NAME)
    pubkey = public_key_base64(private_key_from_seed(seed).public_key())
    nonce, key = secrets.token_hex(NONCE_HEX_LENGTH // 2), pairing_key(code)
    values = {"fingerprint": pin, "pubkey": pubkey, "nonce": nonce}
    body = {"pubkey": pubkey, "nonce": nonce, "bukti": pairing_proof(key, "node", **values)}
    if address:
        body["alamat"] = address
    try:
        reply = transport(url, pin).request(
            "POST",
            PATH,
            headers={"Content-Type": "application/json"},
            body=json.dumps(body).encode(),
        )
        content = json.loads(reply.body)
    except (TransportError, ValueError) as exc:
        raise PairingError(f"hub tidak menjawab dengan benar: {exc}") from exc
    if reply.status != 200:
        message = content.get("error", {}).get("message") if isinstance(content, dict) else None
        raise PairingError(message or f"hub menolak pemasangan ({reply.status})")
    if not proof_matches(pairing_proof(key, "hub", **values), str(content.get("bukti", ""))):
        raise PairingError("server ini bukan hub ClassGate yang membuat kode tersebut")
    identity = initialize(data_dir, content["node_id"])
    return PairResult(identity.node_id, str(content["kelas"]), url, pin)


__all__ = ["PairResult", "PairingError", "hub_address", "hub_fingerprint", "pair"]
