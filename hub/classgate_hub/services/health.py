"""Servis health check hub."""

from __future__ import annotations

from dataclasses import dataclass

from classgate_common.timeutil import format_timestamp, now_wib
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from classgate_hub.settings import Settings


@dataclass(frozen=True)
class HealthReport:
    """Hasil pemeriksaan proses dan basis data."""

    status: str
    version: str
    timestamp: str
    checks: dict[str, str]


class HealthService:
    """Kesehatan proses dan koneksi basis data."""

    def __init__(self, settings: Settings, engine: Engine) -> None:
        self._settings = settings
        self._engine = engine

    def check(self) -> HealthReport:
        """Jalankan satu kueri; ``status`` bernilai ``error`` bila DB tidak menjawab."""

        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            database = "ok"
        except SQLAlchemyError:
            database = "error"
        return HealthReport(
            status=database,
            version=self._settings.app_version,
            timestamp=format_timestamp(now_wib()),
            checks={"process": "ok", "database": database},
        )
