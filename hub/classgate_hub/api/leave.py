"""API dan layar P-03/W-01 modul izin."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from classgate_common.enums import KategoriIzin, Peran, StatusIzin
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
    require_roles,
)
from classgate_hub.db import get_db
from classgate_hub.leave import LeaveFile, LeaveRequest, LeaveService
from classgate_hub.pnc import PncEngine

router = APIRouter(tags=["izin"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[
    CurrentUser,
    Depends(require_roles(Peran.WALI_MURID, Peran.WALI_KELAS)),
]
Creator = Annotated[
    CurrentUser,
    Depends(require_permission("izin", "create")),
]
Decider = Annotated[
    CurrentUser,
    Depends(require_permission("izin", "update")),
]
CsrfDep = Annotated[None, Depends(require_csrf)]
Portal = Annotated[CurrentUser, Depends(require_roles(Peran.WALI_MURID))]
Homeroom = Annotated[CurrentUser, Depends(require_roles(Peran.WALI_KELAS))]


class DecisionBody(BaseModel):
    """Keputusan wali kelas."""

    keputusan: StatusIzin
    alasan: str | None = None


def _service(request: Request, db: Session) -> LeaveService:
    settings = request.app.state.settings
    return LeaveService(
        db,
        upload_dir=settings.upload_dir,
        now=lambda: datetime.now(ZoneInfo(settings.timezone)),
        pnc_recheck=lambda session, leave: PncEngine(session).recheck_leave(leave),
    )


@router.get("/api/v1/portal/izin")
@router.get("/api/v1/izin")
def list_leave(
    request: Request,
    db: DbSession,
    user: Reader,
) -> list[dict[str, object]]:
    """Daftar izin anak/kelas pengguna."""

    return _service(request, db).list(user)


@router.post("/api/v1/portal/izin")
@router.post("/api/v1/izin")
async def create_leave(
    request: Request,
    db: DbSession,
    user: Creator,
    __: CsrfDep,
    siswa_id: Annotated[str, Form()],
    kategori_izin: Annotated[KategoriIzin, Form()],
    mulai: Annotated[date, Form()],
    selesai: Annotated[date, Form()],
    cakupan: Annotated[str, Form()] = "SEHARI",
    sesi_ids: Annotated[list[str] | None, Form()] = None,
    catatan: Annotated[str | None, Form()] = None,
    berkas: Annotated[UploadFile | None, File()] = None,
) -> dict[str, object]:
    """Ajukan izin; wali murid wajib berkas dan maksimal H+2."""

    file = None
    if berkas is not None:
        file = LeaveFile(
            filename=berkas.filename or "",
            content=await berkas.read(),
        )
    return _service(request, db).create(
        user,
        LeaveRequest(
            siswa_id=siswa_id,
            kategori_izin=kategori_izin,
            mulai=mulai,
            selesai=selesai,
            cakupan=cakupan,
            sesi_ids=tuple(sesi_ids or ()),
            catatan=catatan,
            file=file,
        ),
    )


@router.post("/api/v1/izin/{izin_id}/keputusan")
def decide_leave(
    izin_id: str,
    payload: DecisionBody,
    request: Request,
    db: DbSession,
    user: Decider,
    __: CsrfDep,
) -> dict[str, object]:
    """Setujui/tolak izin."""

    return _service(request, db).decide(
        user,
        izin_id,
        keputusan=payload.keputusan,
        alasan=payload.alasan,
    )


@router.get("/api/v1/portal/izin/{izin_id}/berkas")
@router.get("/api/v1/izin/{izin_id}/berkas")
def leave_file(
    izin_id: str,
    request: Request,
    db: DbSession,
    user: Reader,
) -> FileResponse:
    """Berkas bukti terproteksi (di luar webroot)."""

    return FileResponse(_service(request, db).file_path(user, izin_id))


@router.get("/portal/izin", response_class=HTMLResponse, include_in_schema=False)
def portal_leave_page(
    request: Request,
    db: DbSession,
    user: Portal,
) -> HTMLResponse:
    """Layar P-03: form izin wali murid."""

    service = _service(request, db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="portal_izin.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "children": service.children(user),
        },
    )


@router.get("/guru/izin", response_class=HTMLResponse, include_in_schema=False)
def homeroom_leave_page(
    request: Request,
    db: DbSession,
    user: Homeroom,
) -> HTMLResponse:
    """Layar W-01: daftar dan keputusan izin wali kelas."""

    service = _service(request, db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="guru_izin.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "items": service.list(user),
        },
    )
