"""Servis health check hub."""

from __future__ import annotations

from dataclasses import dataclass

from classgate_common.timeutil import format_timestamp, now_wib

from classgate_hub.settings import Settings


@dataclass(frozen=True)
class HealthReport:
    """Hasil pemeriksaan proses dan basis data."""

    status: str
    version: str
    timestamp: str
    checks: dict[str, str]


class HealthService:
    """Pemeriksaan kesehatan yang dapat diperluas saat DB tersedia."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def check(self) -> HealthReport:
        """Periksa proses; DB belum tersedia pada kerangka ini."""

        database = "not_configured" if not self._settings.database_url else "not_checked"
        return HealthReport(
            status="ok",
            version=self._settings.app_version,
            timestamp=format_timestamp(now_wib()),
            checks={"process": "ok", "database": database},
        )
