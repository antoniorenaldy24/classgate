"""API dan layar portal wali murid/siswa (RPL-12)."""

from __future__ import annotations

from typing import Annotated

from classgate_common.enums import Peran
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from classgate_hub.api.auth import PORTAL_ROLES, LoginResponse, _start_session, _user_response
from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_roles,
)
from classgate_hub.auth.service import authenticate
from classgate_hub.db import get_db
from classgate_hub.portal import PortalService

router = APIRouter(tags=["portal"])

DbSession = Annotated[Session, Depends(get_db)]
PortalUser = Annotated[
    CurrentUser,
    Depends(require_roles(Peran.WALI_MURID, Peran.SISWA)),
]
CsrfDep = Annotated[None, Depends(require_csrf)]


class ActivationBody(BaseModel):
    """Aktivasi akun portal dengan kode consent."""

    kode: str = Field(min_length=1)
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8)


class TicketBody(BaseModel):
    """Tiket koreksi portal."""

    siswa_id: str
    sesi_id: str
    isi: str = Field(min_length=1)


@router.post("/api/v1/portal/auth/aktivasi", response_model=LoginResponse)
def activate_portal(
    payload: ActivationBody,
    request: Request,
    db: DbSession,
) -> LoginResponse:
    """Aktivasi wali dengan kode dari formulir consent."""

    PortalService(db).activate(
        code=payload.kode,
        username=payload.username,
        password=payload.password,
    )
    user = authenticate(
        db,
        username=payload.username,
        password=payload.password,
        allowed_roles=set(PORTAL_ROLES),
    )
    token = _start_session(request, user)
    return LoginResponse(user=_user_response(user), csrf_token=token)


@router.get("/api/v1/portal/kehadiran")
def portal_attendance(
    db: DbSession,
    user: PortalUser,
) -> dict[str, object]:
    """Linimasa dan riwayat anak sendiri."""

    return PortalService(db).home(user)


@router.post("/api/v1/portal/koreksi")
def portal_correction(
    payload: TicketBody,
    db: DbSession,
    user: PortalUser,
    __: CsrfDep,
) -> dict[str, object]:
    """Tiket koreksi untuk anak sendiri."""

    return PortalService(db).create_ticket(
        user,
        siswa_id=payload.siswa_id,
        sesi_id=payload.sesi_id,
        isi=payload.isi,
    )


@router.get("/api/v1/portal/kotak-masuk")
def portal_inbox(db: DbSession, user: PortalUser) -> list[dict[str, object]]:
    """Kotak masuk notifikasi portal."""

    return PortalService(db).inbox(user)


@router.get("/portal", response_class=HTMLResponse, include_in_schema=False)
def portal_home_page(
    request: Request,
    db: DbSession,
    user: PortalUser,
) -> HTMLResponse:
    """Layar P-01/P-02/P-04."""

    service = PortalService(db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="portal_home.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "home": service.home(user),
            "inbox": service.inbox(user),
        },
    )


@router.get("/portal/aktivasi", response_class=HTMLResponse, include_in_schema=False)
def portal_activation_page(request: Request) -> HTMLResponse:
    """Halaman aktivasi kode consent."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="portal_aktivasi.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
        },
    )
