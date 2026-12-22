"""Endpoint health check."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from classgate_hub.services.health import HealthService
from classgate_hub.settings import Settings

router = APIRouter(tags=["healthz"])


class HealthResponse(BaseModel):
    """Bentuk respons GET /healthz."""

    status: Literal["ok", "error"]
    version: str
    timestamp: str
    checks: dict[str, str]


@router.get(
    "/healthz",
    response_model=HealthResponse,
    operation_id="healthz",
    summary="Kesehatan proses dan basis data",
)
def healthz(request: Request, response: Response) -> HealthResponse:
    """Laporkan kesehatan proses dan basis data; 503 bila DB tidak menjawab."""

    settings: Settings = request.app.state.settings
    report = HealthService(settings, request.app.state.db_engine).check()
    if report.status != "ok":
        response.status_code = 503
    return HealthResponse(
        status="ok" if report.status == "ok" else "error",
        version=report.version,
        timestamp=report.timestamp,
        checks=report.checks,
    )
