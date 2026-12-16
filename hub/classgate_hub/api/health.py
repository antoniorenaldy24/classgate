"""Endpoint health check."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from classgate_hub.services.health import HealthService
from classgate_hub.settings import Settings

router = APIRouter(tags=["healthz"])


class HealthResponse(BaseModel):
    """Bentuk respons GET /healthz."""

    status: Literal["ok"]
    version: str
    timestamp: str
    checks: dict[str, str]


@router.get(
    "/healthz",
    response_model=HealthResponse,
    operation_id="healthz",
    summary="Kesehatan proses dan basis data",
)
def healthz(request: Request) -> HealthResponse:
    """Laporkan kesehatan proses; DB ditambahkan pada tahap model data."""

    settings: Settings = request.app.state.settings
    report = HealthService(settings).check()
    return HealthResponse(
        status="ok",
        version=report.version,
        timestamp=report.timestamp,
        checks=report.checks,
    )
