"""API dan layar W-02 AIG."""

from __future__ import annotations

from typing import Annotated

from classgate_common.enums import Peran, StatusHadir, StatusKasus
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.aig import AigEngine
from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
    require_roles,
)
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.models import BuktiKasus, KasusAig, Sesi, Siswa

router = APIRouter(tags=["aig"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[CurrentUser, Depends(require_permission("kasus_aig", "read"))]
Resolver = Annotated[CurrentUser, Depends(require_permission("kasus_aig", "update"))]
CsrfDep = Annotated[None, Depends(require_csrf)]
Screen = Annotated[
    CurrentUser,
    Depends(require_roles(Peran.WALI_KELAS, Peran.GURU_BK, Peran.KESISWAAN)),
]


class ResolutionBody(BaseModel):
    """Resolusi kasus integritas."""

    resolusi: StatusKasus
    catatan: str
    status_hadir: StatusHadir | None = None


def _view(session: Session, kasus: KasusAig) -> dict[str, object]:
    siswa = session.get(Siswa, kasus.siswa_id) if kasus.siswa_id else None
    sesi = session.get(Sesi, kasus.sesi_id) if kasus.sesi_id else None
    bukti = session.scalars(select(BuktiKasus).where(BuktiKasus.kasus_id == kasus.id)).all()
    return {
        "id": kasus.id,
        "siswa_id": kasus.siswa_id,
        "siswa_nama": siswa.nama if siswa is not None else "",
        "sesi_id": kasus.sesi_id,
        "sesi_tanggal": sesi.tanggal.isoformat() if sesi is not None else None,
        "cakupan": sesi.cakupan.value if sesi is not None else None,
        "kode_aturan_aig": kasus.kode_aturan_aig.value,
        "tingkat_bukti": kasus.tingkat_bukti.value,
        "status_kasus": kasus.status_kasus.value,
        "catatan": kasus.catatan,
        "catatan_resolusi": kasus.catatan_resolusi,
        "dibuka_pada": kasus.dibuka_pada.isoformat() if kasus.dibuka_pada else None,
        "bukti": [
            {"jenis": item.jenis, "ref_id": item.ref_id, "ringkasan": item.ringkasan}
            for item in bukti
        ],
    }


@router.get("/api/v1/aig/kasus")
def list_cases(db: DbSession, user: Reader) -> list[dict[str, object]]:
    """Daftar kasus integritas."""

    return [_view(db, item) for item in AigEngine(db).list_cases(user)]


@router.post("/api/v1/aig/kasus/{kasus_id}/resolusi")
def resolve_case(
    kasus_id: str,
    payload: ResolutionBody,
    db: DbSession,
    user: Resolver,
    __: CsrfDep,
) -> dict[str, object]:
    """Tutup kasus dengan catatan wajib."""

    kasus = AigEngine(db).resolve(
        user,
        kasus_id,
        resolusi=payload.resolusi,
        catatan=payload.catatan,
        status_hadir=payload.status_hadir,
    )
    return _view(db, kasus)


@router.get("/aig", response_class=HTMLResponse, include_in_schema=False)
def cases_page(request: Request, db: DbSession, user: Screen) -> HTMLResponse:
    """Layar W-02: daftar kasus integritas."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="aig_cases.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "items": [_view(db, item) for item in AigEngine(db).list_cases(user)],
        },
    )


@router.get("/aig/{kasus_id}", response_class=HTMLResponse, include_in_schema=False)
def case_page(
    kasus_id: str,
    request: Request,
    db: DbSession,
    user: Screen,
) -> HTMLResponse:
    """Layar W-02: resolusi kasus."""

    engine = AigEngine(db)
    visible = {item.id for item in engine.list_cases(user)}
    kasus = db.get(KasusAig, kasus_id) if kasus_id in visible else None
    if kasus is None:
        raise ApiError("KASUS_TIDAK_DITEMUKAN", "Kasus tidak ditemukan.", status_code=404)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="aig_case.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "item": _view(db, kasus),
        },
    )
