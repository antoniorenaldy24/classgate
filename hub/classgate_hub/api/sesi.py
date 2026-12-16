"""Endpoint pembatalan sesi."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser, require_csrf, require_permission
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.models import Sesi
from classgate_hub.scheduler.service import SessionScheduler

router = APIRouter(tags=["sesi"])
DbSession = Annotated[Session, Depends(get_db)]
CancelPermission = Annotated[
    CurrentUser,
    Depends(require_permission("kehadiran", "cancel")),
]
CsrfDep = Annotated[None, Depends(require_csrf)]


class CancelRequest(BaseModel):
    """Alasan pembatalan wajib."""

    alasan: str = Field(min_length=1)


class CancelResponse(BaseModel):
    """Status sesi setelah dibatalkan."""

    id: str
    status_sesi: str
    alasan_pembatalan: str


@router.post("/api/v1/sesi/{sesi_id}/batal", response_model=CancelResponse)
def cancel_sesi(
    sesi_id: str,
    payload: CancelRequest,
    db: DbSession,
    user: CancelPermission,
    __: CsrfDep,
) -> CancelResponse:
    """Kesiswaan/Admin TI membatalkan sesi dengan alasan."""

    sesi = db.get(Sesi, sesi_id)
    if sesi is None:
        raise ApiError("SESI_NOT_FOUND", "Sesi tidak ditemukan.", status_code=404)
    try:
        SessionScheduler().cancel_session(
            db,
            sesi,
            reason=payload.alasan,
            roles=user.roles,
        )
    except PermissionError as exc:
        raise ApiError("FORBIDDEN", str(exc), status_code=403) from exc
    except ValueError as exc:
        raise ApiError("SESI_TIDAK_DAPAT_DIBATALKAN", str(exc), status_code=409) from exc
    return CancelResponse(
        id=sesi.id,
        status_sesi=sesi.status_sesi.value,
        alasan_pembatalan=sesi.alasan_pembatalan or "",
    )
