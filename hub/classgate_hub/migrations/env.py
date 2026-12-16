"""Konfigurasi Alembic hub."""

from __future__ import annotations

from alembic import context

from classgate_hub.db import create_engine_for, database_url
from classgate_hub.models import Base
from classgate_hub.settings import get_settings

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Buat SQL tanpa koneksi DB."""

    context.configure(
        url=database_url(get_settings()),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Jalankan migrasi dengan koneksi aktif."""

    connectable = create_engine_for(get_settings())
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
