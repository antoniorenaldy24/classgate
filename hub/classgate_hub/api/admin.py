"""Endpoint dan layar admin A-04."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from classgate_hub.api.web import render
from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
)
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.services.audit import record_audit
from classgate_hub.services.importer import import_csv_files

router = APIRouter(tags=["admin"])
SAMPLES = Path(__file__).resolve().parents[2] / "static" / "contoh-impor"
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


class NewAccountView(BaseModel):
    """Akun baru; sandi awal tidak dapat dilihat lagi setelah respons ini."""

    username: str
    nama: str
    peran: list[str]
    sandi_awal: str


class ImportResponse(BaseModel):
    """Laporan impor A-04."""

    ok: bool
    diproses: dict[str, int]
    gagal: list[ImportFailure]
    akun: list[NewAccountView]


@router.post("/api/v1/admin/impor", response_model=ImportResponse)
async def import_admin_csv(
    request: Request,
    db: DbSession,
    user: AdminPermission,
    __: CsrfDep,
    guru: FileField = None,
    kelas: FileField = None,
    siswa: FileField = None,
    wali: FileField = None,
    jadwal: FileField = None,
    pengguna: FileField = None,
    libur: FileField = None,
) -> ImportResponse:
    """Impor CSV; hanya ADMIN_TI dan wajib token CSRF."""

    uploads = {
        "guru": guru,
        "kelas": kelas,
        "siswa": siswa,
        "wali": wali,
        "jadwal": jadwal,
        "pengguna": pengguna,
        "libur": libur,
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
    record_audit(
        db,
        aktor=user.id,
        aksi="IMPOR_DATA",
        objek="impor",
        detail={
            "diproses": result.diproses,
            "gagal": len(result.gagal),
            "akun_baru": [item.username for item in result.akun],
        },
    )
    db.commit()
    return ImportResponse(
        ok=result.ok,
        diproses=result.diproses,
        gagal=[
            ImportFailure(file=item.file, baris=item.baris, pesan=item.pesan)
            for item in result.gagal
        ],
        akun=[
            NewAccountView(
                username=item.username,
                nama=item.nama,
                peran=list(item.peran),
                sandi_awal=item.sandi_awal,
            )
            for item in result.akun
        ],
    )


@router.get("/admin/impor", response_class=HTMLResponse, include_in_schema=False)
def import_screen(
    request: Request,
    _: Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "read"))],
) -> HTMLResponse:
    """Layar A-04 untuk ADMIN_TI."""

    return render(request, "admin_import.html", csrf_token=ensure_csrf_token(request), menu="impor")


@router.get("/admin/impor/contoh.zip", include_in_schema=False)
def import_samples(
    _: Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "read"))],
) -> Response:
    """Contoh setiap berkas CSV dengan data buatan."""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(SAMPLES.glob("*.csv")):
            archive.write(path, path.name)
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="contoh-impor-classgate.zip"'},
    )
