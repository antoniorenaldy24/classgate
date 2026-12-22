"""Perintah ``classgate-node``.

Pemilik: ST — ST-07.
Rujukan: SSOT §8.6; TASKS.md ST-07.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .identity import DATABASE_NAME, IdentityError, NodeIdentity, initialize, load_identity
from .store import NodeDatabase

DEFAULT_DATA_DIR = "/var/lib/classgate"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="classgate-node", description="Layanan node ClassGate.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("NODE_DATA_DIR") or DEFAULT_DATA_DIR),
        help="folder kunci dan node.db (bawaan: NODE_DATA_DIR atau %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="buat kunci node dan tampilkan kunci publiknya")
    init.add_argument("--node-id", default=os.environ.get("NODE_ID"), help="contoh: node-x1")
    pairing = commands.add_parser("pasang", help="hubungkan node ke hub dengan kode dari Admin TI")
    pairing.add_argument("hub", help="alamat hub, contoh 192.168.1.10")
    pairing.add_argument("kode", help="kode pasang, contoh K7MP-2XQD-9FHN")
    commands.add_parser("pubkey", help="tampilkan kunci publik node")
    commands.add_parser("verify", help="periksa rantai event lokal")
    return parser


def _show(identity: NodeIdentity) -> None:
    print(f"ID node      : {identity.node_id}")
    print(f"Kunci publik : {identity.public_key}")


def main(argv: Sequence[str] | None = None) -> int:
    """Jalankan satu perintah; kode keluar 1 berarti gagal."""

    parser = _parser()
    options = parser.parse_args(argv)
    try:
        if options.command == "init":
            if not options.node_id:
                parser.error("--node-id atau NODE_ID wajib diisi")
            _show(initialize(options.data_dir, options.node_id))
            print("Daftarkan kunci publik ini di hub sebagai Admin TI (POST /api/v1/admin/nodes).")
            return 0
        if options.command == "pasang":
            from .pairing import pair

            result = pair(options.data_dir, options.hub, options.kode)
            print(f"Node {result.node_id} terpasang untuk kelas {result.kelas}.", file=sys.stderr)
            print(f"HUB_URL={result.hub_url}")
            print(f"HUB_CERT_FINGERPRINT={result.fingerprint}")
            return 0
        path = options.data_dir / DATABASE_NAME
        if not path.exists():
            raise IdentityError("node belum diinisialisasi; jalankan classgate-node init")
        database = NodeDatabase(path)
        try:
            identity = load_identity(options.data_dir, database)
            if options.command == "pubkey":
                _show(identity)
                return 0
            from .store import EventStore

            report = EventStore(database, identity.node_id, identity.private_key).verify_chain()
        finally:
            database.close()
        if not report.valid:
            print(f"Rantai event RUSAK: {report.error}", file=sys.stderr)
            return 1
        print(f"Rantai event utuh: {report.checked} event, seq terakhir {report.last_seq}.")
        return 0
    except (RuntimeError, OSError) as exc:
        print(f"Gagal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
