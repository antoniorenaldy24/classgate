"""Identitas node: kunci Ed25519, kunci AES template, dan tanda tangan permintaan.

Pemilik: ST — ST-07.
Rujukan: SSOT §8.6, §11.1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from classgate_common.crypto import load_key, load_or_create_key
from classgate_common.events import NODE_ID_PATTERN
from classgate_common.signing import (
    private_key_from_seed,
    public_key_base64,
    sign_request,
)
from classgate_common.timeutil import format_timestamp, now_wib
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import __version__
from .store import NodeDatabase

DATABASE_NAME: Final = "node.db"
SIGNING_KEY_NAME: Final = "node_ed25519.key"
TEMPLATE_KEY_NAME: Final = "template_aes.key"


class IdentityError(RuntimeError):
    """Identitas node belum ada atau tidak cocok dengan datanya."""


@dataclass(frozen=True)
class NodeIdentity:
    """ID node beserta kuncinya; kunci tidak ikut tampil di ``repr``."""

    node_id: str
    private_key: Ed25519PrivateKey = field(repr=False)
    template_key: bytes = field(repr=False)

    @property
    def public_key(self) -> str:
        """Kunci publik base64 untuk didaftarkan Admin TI."""

        return public_key_base64(self.private_key.public_key())

    def request_headers(self, path: str) -> dict[str, str]:
        """Header autentikasi permintaan node untuk ``path`` tanpa query."""

        timestamp = format_timestamp(now_wib())
        return {
            "X-Node-Id": self.node_id,
            "X-Node-Ts": timestamp,
            "X-Node-Sig": sign_request(self.private_key, self.node_id, timestamp, path),
        }


def initialize(directory: str | Path, node_id: str) -> NodeIdentity:
    """Buat identitas node; aman diulang dan tidak pernah mengganti kunci yang ada."""

    if re.fullmatch(NODE_ID_PATTERN, node_id) is None:
        raise IdentityError("ID node harus berbentuk node-<huruf kecil, angka, atau tanda hubung>")
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    database = NodeDatabase(root / DATABASE_NAME)
    try:
        rows = database.query("SELECT node_id FROM node_meta")
        if rows:
            if rows[0]["node_id"] != node_id:
                raise IdentityError(f"folder ini sudah dipakai {rows[0]['node_id']}")
            return load_identity(root, database)
        identity = NodeIdentity(
            node_id=node_id,
            private_key=private_key_from_seed(load_or_create_key(root / SIGNING_KEY_NAME)),
            template_key=load_or_create_key(root / TEMPLATE_KEY_NAME),
        )
        with database.transaction() as connection:
            connection.execute(
                "INSERT INTO node_meta (node_id, pubkey, versi) VALUES (?, ?, ?)",
                (node_id, identity.public_key, __version__),
            )
        return identity
    finally:
        database.close()


def load_identity(directory: str | Path, database: NodeDatabase) -> NodeIdentity:
    """Muat identitas dan pastikan kuncinya cocok dengan rantai event yang ada."""

    root = Path(directory)
    rows = database.query("SELECT node_id, pubkey FROM node_meta")
    if not rows:
        raise IdentityError("node belum diinisialisasi; jalankan classgate-node init")
    try:
        identity = NodeIdentity(
            node_id=rows[0]["node_id"],
            private_key=private_key_from_seed(load_key(root / SIGNING_KEY_NAME)),
            template_key=load_key(root / TEMPLATE_KEY_NAME),
        )
    except FileNotFoundError as exc:
        raise IdentityError(f"berkas kunci hilang: {Path(str(exc.filename)).name}") from exc
    if identity.public_key != rows[0]["pubkey"]:
        raise IdentityError("kunci node tidak cocok dengan kunci yang terdaftar")
    return identity


__all__ = [
    "DATABASE_NAME",
    "IdentityError",
    "NodeIdentity",
    "initialize",
    "load_identity",
]
