"""Uji model dan migrasi RPL-02."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from classgate_hub.models import (
    Base,
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    Sesi,
    Siswa,
    WaliMurid,
)
from classgate_hub.seed import seed_j03
from classgate_hub.settings import get_settings
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def sqlite_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    url = f"sqlite:///{tmp_path / 'classgate-test.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    yield url
    get_settings.cache_clear()


def test_metadata_has_27_tables() -> None:
    """SSOT §10.1 berisi tepat 27 tabel hub."""

    assert len(Base.metadata.tables) == 27


def test_alembic_upgrade_and_downgrade(sqlite_url: str) -> None:
    """Migrasi naik dari DB kosong lalu turun satu revisi."""

    config = Config(str(ROOT / "hub" / "alembic.ini"))
    command.upgrade(config, "head")
    engine = create_engine(sqlite_url)
    assert len(inspect(engine).get_table_names()) == 28  # 27 tabel + alembic_version
    command.downgrade(config, "-1")
    assert len(inspect(engine).get_table_names()) == 28
    command.downgrade(config, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    engine.dispose()


def test_seed_j03(sqlite_url: str) -> None:
    """Seed J-03 mengisi kelas, guru, siswa, wali, jadwal, dan sesi."""

    config = Config(str(ROOT / "hub" / "alembic.ini"))
    command.upgrade(config, "head")
    engine = create_engine(sqlite_url)
    with Session(engine) as session:
        counts = seed_j03(session)
        assert counts == {
            "kelas": 1,
            "guru": 6,
            "siswa": 32,
            "wali": 32,
            "jadwal": 25,
            "sesi": 25,
        }
        for model, expected in (
            (Kelas, 1),
            (Guru, 6),
            (Siswa, 32),
            (WaliMurid, 32),
            (ConsentBiometrik, 32),
            (Jadwal, 25),
            (Sesi, 25),
        ):
            assert session.scalar(select(func.count()).select_from(model)) == expected
    engine.dispose()
