"""API dan layar G-01/G-02 verifikasi sesi."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from classgate_common.enums import Peran, StatusHadir
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
    require_roles,
)
from classgate_hub.db import get_db
from classgate_hub.verification.models import (
    AuditAnswer,
    Confirmation,
    Correction,
    VerificationInput,
)
from classgate_hub.verification.service import VerificationService

router = APIRouter(tags=["verification"])

DbSession = Annotated[Session, Depends(get_db)]
Teacher = Annotated[
    CurrentUser,
    Depends(require_roles(Peran.GURU, Peran.WALI_KELAS)),
]
Verifier = Annotated[
    CurrentUser,
    Depends(require_permission("verifikasi", "create")),
]
Corrector = Annotated[
    CurrentUser,
    Depends(require_permission("kehadiran", "update")),
]
CsrfDep = Annotated[None, Depends(require_csrf)]


class AuditAnswerIn(BaseModel):
    """Jawaban audit."""

    siswa_id: str
    ada: bool


class ConfirmationIn(BaseModel):
    """Konfirmasi manual."""

    siswa_id: str
    hadir: bool


class CorrectionIn(BaseModel):
    """Koreksi status dengan alasan."""

    siswa_id: str
    status_hadir: StatusHadir
    alasan: str = Field(min_length=1)


class VerificationBody(BaseModel):
    """Payload simpan verifikasi."""

    hitung_kepala: int = Field(ge=0)
    audit: list[AuditAnswerIn] = Field(default_factory=list)
    konfirmasi: list[ConfirmationIn] = Field(default_factory=list)
    siswa_tidak_hadir: list[str] = Field(default_factory=list)
    koreksi: list[CorrectionIn] = Field(default_factory=list)
    konfirmasi_ulang: bool = False


class CorrectionBody(BaseModel):
    """Payload koreksi manual."""

    siswa_id: str
    status_hadir: StatusHadir
    alasan: str = Field(min_length=1)


def _service(request: Request, db: Session) -> VerificationService:
    settings = request.app.state.settings
    return VerificationService(db, now=lambda: datetime.now(ZoneInfo(settings.timezone)))


@router.get("/api/v1/sesi/aktif")
def active_sessions(
    request: Request,
    db: DbSession,
    user: Teacher,
) -> list[dict[str, object]]:
    """Sesi berjalan/menunggu milik guru/wali kelas."""

    return _service(request, db).active_sessions(user)


@router.get("/api/v1/sesi/{sesi_id}/kehadiran")
def attendance(
    sesi_id: str,
    request: Request,
    db: DbSession,
    user: Teacher,
) -> dict[str, object]:
    """Ringkasan dan daftar status siswa untuk verifikasi."""

    return _service(request, db).attendance(sesi_id, user)


@router.get("/api/v1/sesi/{sesi_id}/audit")
def audit(
    sesi_id: str,
    request: Request,
    db: DbSession,
    user: Teacher,
) -> dict[str, object]:
    """Dua siswa audit acak yang stabil untuk sesi."""

    return _service(request, db).audit(sesi_id, user)


@router.post("/api/v1/sesi/{sesi_id}/verifikasi")
def save_verification(
    sesi_id: str,
    payload: VerificationBody,
    request: Request,
    db: DbSession,
    user: Verifier,
    __: CsrfDep,
) -> dict[str, object]:
    """Simpan verifikasi dengan validasi bersama."""

    result = _service(request, db).verify(
        sesi_id,
        user,
        VerificationInput(
            hitung_kepala=payload.hitung_kepala,
            audit=tuple(
                AuditAnswer(siswa_id=item.siswa_id, ada=item.ada) for item in payload.audit
            ),
            konfirmasi=tuple(
                Confirmation(siswa_id=item.siswa_id, hadir=item.hadir)
                for item in payload.konfirmasi
            ),
            siswa_tidak_hadir=tuple(payload.siswa_tidak_hadir),
            koreksi=tuple(
                Correction(
                    siswa_id=item.siswa_id,
                    status_hadir=item.status_hadir,
                    alasan=item.alasan,
                )
                for item in payload.koreksi
            ),
            konfirmasi_ulang=payload.konfirmasi_ulang,
        ),
    )
    return result


@router.post("/api/v1/sesi/{sesi_id}/koreksi")
def correct_attendance(
    sesi_id: str,
    payload: CorrectionBody,
    request: Request,
    db: DbSession,
    user: Corrector,
    __: CsrfDep,
) -> dict[str, object]:
    """Koreksi status siswa dengan alasan wajib."""

    result = _service(request, db).correct(
        sesi_id,
        user,
        siswa_id=payload.siswa_id,
        status_hadir=payload.status_hadir,
        alasan=payload.alasan,
    )
    return result


@router.get("/guru", response_class=HTMLResponse, include_in_schema=False)
def guru_home(
    request: Request,
    user: Teacher,
) -> HTMLResponse:
    """Layar G-01: beranda guru."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="guru_home.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "wali_kelas": Peran.WALI_KELAS in user.roles,
        },
    )


@router.get("/guru/sesi/{sesi_id}", response_class=HTMLResponse, include_in_schema=False)
def guru_verification(
    sesi_id: str,
    request: Request,
    _: Teacher,
) -> HTMLResponse:
    """Layar G-02: verifikasi sesi."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="guru_verification.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "csrf_token": ensure_csrf_token(request),
            "sesi_id": sesi_id,
        },
    )
