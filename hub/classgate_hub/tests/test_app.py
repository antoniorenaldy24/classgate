"""Uji kerangka hub RPL-01."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from classgate_hub.app import create_app
from classgate_hub.errors import ApiError
from classgate_hub.export_openapi import DEFAULT_OUTPUT, render_openapi
from classgate_hub.logging_config import JsonFormatter
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "log_level": "CRITICAL",
        "environment": "test",
    }
    values.update(overrides)
    return Settings(**values)


def test_settings_load_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings membaca .env/environment dan menyembunyikan rahasia."""

    monkeypatch.setenv("DATABASE_URL", "postgresql://lokal/classgate")
    monkeypatch.setenv("NOTIFY_MODE", "SHADOW")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "rahasia-uji")
    settings = Settings(_env_file=None)

    assert settings.database_url == "postgresql://lokal/classgate"
    assert settings.notify_mode == "SHADOW"
    assert settings.whatsapp_access_token is not None
    assert settings.whatsapp_access_token.get_secret_value() == "rahasia-uji"
    assert "rahasia-uji" not in repr(settings)


def test_health_openapi_and_root() -> None:
    """Health, OpenAPI, dan halaman Jinja2+Bootstrap merespons."""

    app = create_app(make_settings())
    with TestClient(app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["checks"]["process"] == "ok"
        assert health.json()["checks"]["database"] == "not_configured"

        openapi = client.get("/api/v1/openapi.json")
        assert openapi.status_code == 200
        assert "/healthz" in openapi.json()["paths"]

        page = client.get("/")
        assert page.status_code == 200
        assert "ClassGate Hub" in page.text
        assert "bootstrap" in page.text

        missing = client.get("/tidak-ada")
        assert missing.status_code == 404
        body = missing.json()["error"]
        assert body["code"] == "NOT_FOUND"
        assert body["message"] == "Sumber daya tidak ditemukan."


def test_error_shapes_for_validation_and_application_error() -> None:
    """Galat validasi dan ApiError memakai format SSOT §8.8."""

    app = create_app(make_settings())

    @app.get("/_uji/validasi")
    def validation_probe(number: int) -> dict[str, int]:
        return {"number": number}

    @app.get("/_uji/galat")
    def error_probe() -> None:
        raise ApiError(
            "UJI_GAGAL",
            "Galat uji.",
            status_code=409,
            detail={"hari": "Senin"},
        )

    with TestClient(app) as client:
        validation = client.get("/_uji/validasi", params={"number": "bukan-angka"})
        assert validation.status_code == 422
        assert validation.json()["error"]["code"] == "VALIDATION_ERROR"
        assert validation.json()["error"]["detail"]["errors"]

        application_error = client.get("/_uji/galat")
        assert application_error.status_code == 409
        assert application_error.json() == {
            "error": {
                "code": "UJI_GAGAL",
                "message": "Galat uji.",
                "detail": {"hari": "Senin"},
            }
        }


def test_json_formatter() -> None:
    """Formatter log menghasilkan JSON dengan field request."""

    record = logging.LogRecord(
        "classgate_hub.uji",
        logging.INFO,
        __file__,
        1,
        "halo",
        (),
        None,
    )
    record.method = "GET"
    record.path = "/healthz"
    record.status = 200
    record.duration_ms = 1.25
    payload = json.loads(JsonFormatter().format(record))

    assert payload["message"] == "halo"
    assert payload["level"] == "INFO"
    assert payload["method"] == "GET"
    assert payload["path"] == "/healthz"
    assert payload["status"] == 200
    assert payload["duration_ms"] == 1.25


def test_unexpected_error_uses_internal_error_shape() -> None:
    """Exception tak terduga tidak membocorkan traceback ke klien."""

    app = create_app(make_settings())

    @app.get("/_uji/runtime")
    def runtime_error_probe() -> None:
        raise RuntimeError("kesalahan internal uji")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_uji/runtime")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert response.json()["error"]["message"] == "Terjadi kesalahan pada server."
    assert response.json()["error"]["detail"] == {}


def test_checked_in_openapi_matches_application() -> None:
    """Berkas OpenAPI yang di-commit berasal dari aplikasi FastAPI."""

    expected = json.loads(render_openapi())
    checked_in = json.loads((ROOT / DEFAULT_OUTPUT).read_text(encoding="utf-8"))
    assert checked_in == expected
