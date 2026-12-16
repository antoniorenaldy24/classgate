"""Endpoint dan layar admin A-04."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
)
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.services.importer import import_csv_files

router = APIRouter(tags=["admin"])
MAX_IMPORT_BYTES = 5 * 1024 * 1024

DbSession = Annotated[Session, Depends(get_db)]
AdminPermission = Annotated[
    CurrentUser,
    Depends(require_permission("node_parameter_impor", "create")),
]
CsrfDep = Annotated[None, Depends(require_csrf)]
FileField = Annotated[UploadFile | None, File()]


class ImportFailure(BaseModel):
    """Baris impor yang gagal."""

    file: str
    baris: int
    pesan: str


class ImportResponse(BaseModel):
    """Laporan impor A-04."""

    ok: bool
    diproses: dict[str, int]
    gagal: list[ImportFailure]


@router.post("/api/v1/admin/impor", response_model=ImportResponse)
async def import_admin_csv(
    request: Request,
    db: DbSession,
    _: AdminPermission,
    __: CsrfDep,
    guru: FileField = None,
    kelas: FileField = None,
    siswa: FileField = None,
    wali: FileField = None,
    jadwal: FileField = None,
) -> ImportResponse:
    """Impor CSV; hanya ADMIN_TI dan wajib token CSRF."""

    uploads = {
        "guru": guru,
        "kelas": kelas,
        "siswa": siswa,
        "wali": wali,
        "jadwal": jadwal,
    }
    if not any(upload is not None for upload in uploads.values()):
        raise ApiError("NO_FILES", "Tidak ada berkas yang diunggah.", status_code=422)
    contents: dict[str, bytes] = {}
    for name, upload in uploads.items():
        if upload is None:
            continue
        content = await upload.read()
        if len(content) > MAX_IMPORT_BYTES:
            raise ApiError("FILE_TOO_LARGE", f"Berkas {name} melebihi 5 MB.", status_code=413)
        contents[name] = content
    result = import_csv_files(db, contents)
    return ImportResponse(
        ok=result.ok,
        diproses=result.diproses,
        gagal=[
            ImportFailure(file=item.file, baris=item.baris, pesan=item.pesan)
            for item in result.gagal
        ],
    )


@router.get("/admin/impor", response_class=HTMLResponse, include_in_schema=False)
def import_screen(
    request: Request,
    _: Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "read"))],
) -> HTMLResponse:
    """Layar A-04 untuk ADMIN_TI."""

    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="admin_import.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "notify_mode": request.app.state.settings.notify_mode,
        },
    )
