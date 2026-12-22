"""Konfigurasi hub dari environment dan berkas .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SESSION_SECRET = "classgate-dev-session-secret-change-me"


class Settings(BaseSettings):
    """Pengaturan proses hub; rahasia tidak ditampilkan di repr."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "ClassGate Hub"
    app_version: str = "0.0.0"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    database_url: str = ""
    notify_mode: Literal["SHADOW", "LIVE"] = "SHADOW"
    timezone: str = "Asia/Jakarta"
    upload_dir: str = "var/uploads"
    session_secret: SecretStr = SecretStr(DEV_SESSION_SECRET)
    session_cookie_secure: bool = True
    session_max_age_minutes: int = 30
    login_max_attempts: int = 5
    login_lock_minutes: int = 15
    scheduler_enabled: bool = False
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_graph_version: str = "v24.0"
    portal_url: str = ""
    hub_url: str = ""
    """Alamat hub di LAN yang diketik saat memasang node."""
    hub_cert_fingerprint: str = ""
    """SHA-256 sertifikat hub; diisi infra/setup-hub.sh."""

    @model_validator(mode="after")
    def _production_is_safe(self) -> Self:
        """Tolak nilai bawaan pengembangan di produksi."""

        if self.environment != "production":
            return self
        secret = self.session_secret.get_secret_value()
        if secret == DEV_SESSION_SECRET or len(secret) < 32:
            raise ValueError("SESSION_SECRET produksi wajib acak, minimal 32 karakter")
        if not self.database_url.startswith("postgresql"):
            raise ValueError("DATABASE_URL produksi wajib PostgreSQL")
        if not self.session_cookie_secure:
            raise ValueError("SESSION_COOKIE_SECURE produksi wajib true")
        return self


@lru_cache
def get_settings() -> Settings:
    """Ambil satu instance pengaturan untuk proses hub."""

    return Settings()
