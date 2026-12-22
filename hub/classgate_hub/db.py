"""Engine dan sesi SQLAlchemy hub."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from classgate_hub.settings import Settings


def database_url(settings: Settings) -> str:
    """URL DB; pengembangan lokal memakai SQLite bila DATABASE_URL kosong."""

    return settings.database_url or "sqlite:///./classgate.db"


def create_engine_for(settings: Settings) -> Engine:
    """Buat engine SQLAlchemy untuk SQLite lokal atau PostgreSQL."""

    url = database_url(settings)
    kwargs: dict[str, object] = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        # Sama seperti PostgreSQL; tanpa ini urutan simpan yang salah lolos dari uji.
        event.listen(engine, "connect", _enforce_foreign_keys)
    return engine


def _enforce_foreign_keys(connection: Any, _: object) -> None:
    connection.execute("PRAGMA foreign_keys=ON")


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Buat factory sesi; commit dikendalikan jelas oleh pemanggil."""

    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db(request: Request) -> Iterator[Session]:
    """Dependensi FastAPI yang memberi satu sesi per request."""

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        yield session
