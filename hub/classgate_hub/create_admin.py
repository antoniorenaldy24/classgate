"""Buat akun Admin TI pertama setelah hub dipasang.

``docker compose exec hub python -m classgate_hub.create_admin admin-ti "Admin TI"``
Kata sandi diketik di terminal, tidak lewat argumen, supaya tidak tersimpan di riwayat shell.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from getpass import getpass

from classgate_common.enums import Peran
from sqlalchemy import select

from classgate_hub.auth.service import create_user
from classgate_hub.db import create_engine_for, create_session_factory
from classgate_hub.models import PeranPengguna
from classgate_hub.services.audit import record_audit
from classgate_hub.settings import get_settings

MIN_LENGTH = 12


def main(argv: Sequence[str] | None = None) -> int:
    """Kode keluar 1 bila akun tidak dibuat."""

    parser = argparse.ArgumentParser(prog="python -m classgate_hub.create_admin")
    parser.add_argument("username", nargs="?")
    parser.add_argument("nama", nargs="?", default="Admin TI")
    parser.add_argument("--cek", action="store_true", help="hanya periksa apakah Admin TI ada")
    options = parser.parse_args(argv)
    if not options.cek and not options.username:
        parser.error("username wajib diisi")
    engine = create_engine_for(get_settings())
    try:
        with create_session_factory(engine)() as session:
            admin = select(PeranPengguna).where(PeranPengguna.peran == Peran.ADMIN_TI)
            exists = session.scalar(admin.limit(1)) is not None
            if options.cek:
                return 0 if exists else 1
            if exists:
                print("Admin TI sudah ada; akun berikutnya dibuat oleh Admin TI.", file=sys.stderr)
                return 1
            password = getpass("Kata sandi (minimal 12 karakter): ")
            if len(password) < MIN_LENGTH or password != getpass("Ulangi kata sandi: "):
                print("Kata sandi terlalu pendek atau tidak sama.", file=sys.stderr)
                return 1
            user = create_user(
                session,
                username=options.username,
                password=password,
                nama=options.nama,
                roles=[Peran.ADMIN_TI],
            )
            record_audit(
                session,
                aktor=None,
                aksi="ADMIN_PERTAMA_DIBUAT",
                objek=f"pengguna:{user.id}",
                detail={"username": user.username},
            )
            session.commit()
    finally:
        engine.dispose()
    print(f"Akun {options.username} dibuat.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
