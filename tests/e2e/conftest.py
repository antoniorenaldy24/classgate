"""Basis data dan jam untuk uji e2e.

Setiap uji berjalan di SQLite. Bila ``CLASSGATE_TEST_PG_URL`` diisi (CI), uji yang sama
diulang di PostgreSQL dengan migrasi asli dan akun ``classgate_app`` seperti di sekolah.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from classgate_common import timeutil
from classgate_hub.dbroles import APP_ROLE, apply_roles
from classgate_hub.models import Base
from classgate_hub.settings import get_settings
from fastapi import FastAPI

from .school_day import INSTALL_DAY, PASSWORD, Clock, School, at

PG_URL = os.environ.get("CLASSGATE_TEST_PG_URL", "")

Open = Callable[..., School]


def _create_tables(app: FastAPI) -> None:
    # Berkas uji dibuang sesudahnya, jadi tidak perlu menunggu disk pada setiap commit.
    sa.event.listen(
        app.state.db_engine, "connect", lambda raw, _: raw.execute("PRAGMA synchronous=OFF")
    )
    Base.metadata.create_all(app.state.db_engine)


def _fresh_postgres(monkeypatch: pytest.MonkeyPatch) -> str:
    """Kosongkan basis data uji, jalankan migrasi, dan kembalikan URL akun aplikasi."""

    url = sa.make_url(PG_URL)
    assert (url.database or "").endswith("_uji"), "hanya untuk basis data uji"
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    with monkeypatch.context() as patch:
        patch.setenv("DATABASE_URL", PG_URL)
        get_settings.cache_clear()
        command.upgrade(Config(Path(__file__).parents[2] / "hub/alembic.ini"), "head")
    get_settings.cache_clear()
    with engine.begin() as connection:
        apply_roles(connection, app_password=PASSWORD, retention_password=PASSWORD)
    engine.dispose()
    return url.set(username=APP_ROLE, password=PASSWORD).render_as_string(hide_password=False)


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgresql",
            marks=pytest.mark.skipif(not PG_URL, reason="CLASSGATE_TEST_PG_URL kosong"),
        ),
    ]
)
def open_school(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Open]:
    """Pasang hub dan node pada hari Minggu, sehari sebelum sekolah dimulai."""

    opened: list[School] = []
    clock = Clock(at(INSTALL_DAY, "15:00"))
    monkeypatch.setattr(timeutil, "_system_clock", clock)

    def build(*, weeks: int = 1) -> School:
        if request.param == "sqlite":
            url, prepare = f"sqlite:///{tmp_path / 'hub.db'}", _create_tables
        else:
            url, prepare = _fresh_postgres(monkeypatch), lambda _: None
        opened.append(School(tmp_path, clock, url, prepare, weeks=weeks))
        return opened[-1]

    yield build
    for school in opened:
        school.close()


@pytest.fixture
def school(open_school: Open) -> School:
    return open_school()
