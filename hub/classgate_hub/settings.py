"""Konfigurasi hub dari environment dan berkas .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    session_secret: SecretStr = SecretStr("classgate-dev-session-secret-change-me")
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
    cloudflare_tunnel_token: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    """Ambil satu instance pengaturan untuk proses hub."""

    return Settings()
