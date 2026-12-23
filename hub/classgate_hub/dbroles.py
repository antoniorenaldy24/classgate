"""Peran PostgreSQL hub: aplikasi dan pemeliharaan retensi.

Pemilik: ST — ST-16.
Rujukan: SSOT §3 (INV-12), §11.1.

Dijalankan sebagai pemilik basis data setelah setiap migrasi. Hub masuk sebagai
``classgate_app``: tidak memiliki tabel, sehingga tidak dapat mematikan trigger
append-only. ``classgate_retensi`` hanya boleh menghapus data yang lewat retensi.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from psycopg import sql

from classgate_hub.db import create_engine_for
from classgate_hub.settings import get_settings

APP_ROLE = "classgate_app"
RETENTION_ROLE = "classgate_retensi"
APPEND_ONLY = ("event_node", "log_audit")


def apply_roles(connection: sa.Connection, *, app_password: str, retention_password: str) -> None:
    """Buat atau perbarui kedua peran beserta haknya; aman diulang."""

    if min(len(app_password), len(retention_password)) < 16:
        raise ValueError("sandi peran basis data minimal 16 karakter")
    for role, password in ((APP_ROLE, app_password), (RETENTION_ROLE, retention_password)):
        exists = connection.scalar(
            sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
        )
        # CREATE/ALTER ROLE tidak menerima parameter; psycopg yang mengutip sandinya.
        cursor = connection.connection.cursor()
        cursor.execute(
            sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
                sql.SQL("ALTER" if exists else "CREATE"),
                sql.Identifier(role),
                sql.Literal(password),
            )
        )
        cursor.close()
    tables = ", ".join(APPEND_ONLY)
    for statement in (
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}, {RETENTION_ROLE}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}",
        f"REVOKE UPDATE, DELETE, TRUNCATE ON {tables} FROM {APP_ROLE}",
        f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {APP_ROLE}",
        f"GRANT SELECT, DELETE ON {tables} TO {RETENTION_ROLE}",
    ):
        connection.execute(sa.text(statement))


def main() -> int:
    """Pakai ``DATABASE_URL`` pemilik, ``APP_DB_PASSWORD``, dan ``RETENSI_DB_PASSWORD``."""

    engine = create_engine_for(get_settings())
    try:
        with engine.begin() as connection:
            apply_roles(
                connection,
                app_password=os.environ["APP_DB_PASSWORD"],
                retention_password=os.environ["RETENSI_DB_PASSWORD"],
            )
    finally:
        engine.dispose()
    print(f"Peran {APP_ROLE} dan {RETENTION_ROLE} siap.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
