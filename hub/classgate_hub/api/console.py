"""Konsol Admin TI: A-01, A-03, A-05, A-06, A-07, akurasi harian, akun staf, dan persetujuan.

Pemilik: RPL — RPL-14, RPL-16; SC — SC-18.
Rujukan: SSOT §8.8, §9.9, §11.3.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from classgate_common.enums import Peran
from classgate_common.timeutil import now_wib
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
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
from classgate_hub.ingest.parameters import DEFAULT_PARAMETERS, system_parameters
from classgate_hub.ingest.rules import RULES, set_parameter
from classgate_hub.models import KarantinaEvent, Kelas, ParameterSistem, TiketKoreksi
from classgate_hub.services import console
from classgate_hub.services.accounts import reset_password, staff_accounts, update_account
from classgate_hub.services.audit import record_audit
from classgate_hub.services.consent import activation_letters, grant_consent, revoke_consent
from classgate_hub.services.importer import STAFF_ROLES

router = APIRouter(tags=["admin"])

DbSession = Annotated[Session, Depends(get_db)]
CsrfDep = Annotated[None, Depends(require_csrf)]
AdminRead = Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "read"))]
AdminUpdate = Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "update"))]
ConsentCreate = Annotated[CurrentUser, Depends(require_permission("consent_template", "create"))]
ConsentDelete = Annotated[CurrentUser, Depends(require_permission("consent_template", "delete"))]

ROLE_LABELS = {
    Peran.GURU: "Guru",
    Peran.WALI_KELAS: "Wali kelas",
    Peran.GURU_BK: "Guru BK",
    Peran.KESISWAAN: "Kesiswaan",
    Peran.KEPSEK: "Kepala sekolah",
    Peran.ADMIN_TI: "Admin TI",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConsentGrant(StrictModel):
    """Siswa yang formulirnya sudah ditandatangani."""

    siswa_ids: list[str] = Field(default_factory=list, max_length=100)
    notif_wa: dict[str, bool] = Field(default_factory=dict, max_length=100)
    """Pilihan WhatsApp wali per siswa."""
    wali_id: str | None = None


class ConsentRecorded(BaseModel):
    dicatat: int


class ConsentRevoke(StrictModel):
    alasan: str = Field(min_length=1, max_length=255)


class ConsentRevoked(BaseModel):
    perintah_hapus: bool
    """False bila kelas belum memiliki node, sehingga tidak ada data wajah."""


class LetterRequest(StrictModel):
    kelas_id: str
    siswa_id: str | None = None


class LetterView(BaseModel):
    """Surat aktivasi satu wali; kode hanya tampil di respons ini."""

    wali: str
    siswa: list[str]
    nomor_formulir: list[str]
    kode: str | None


class ParameterUpdate(StrictModel):
    nilai: float | None


class ParameterView(BaseModel):
    kunci: str
    nilai: float | None


class AccountUpdate(StrictModel):
    aktif: bool
    peran: list[Peran]


class PasswordView(BaseModel):
    sandi_awal: str


@router.post("/api/v1/admin/consent", response_model=ConsentRecorded, status_code=201)
def record_consent(
    body: ConsentGrant, db: DbSession, user: ConsentCreate, _: CsrfDep
) -> ConsentRecorded:
    """Catat persetujuan biometrik dari formulir kertas."""

    total = grant_consent(
        db, body.siswa_ids, actor=user.id, wali_id=body.wali_id, notify=body.notif_wa
    )
    return ConsentRecorded(dicatat=total)


@router.post("/api/v1/admin/consent/{siswa_id}/cabut", response_model=ConsentRevoked)
def withdraw_consent(
    siswa_id: str, body: ConsentRevoke, db: DbSession, user: ConsentDelete, _: CsrfDep
) -> ConsentRevoked:
    """Cabut persetujuan dan perintahkan node menghapus data wajah."""

    queued = revoke_consent(db, siswa_id, alasan=body.alasan, actor=user.id)
    return ConsentRevoked(perintah_hapus=queued)


@router.post("/api/v1/admin/kode-aktivasi", response_model=list[LetterView], status_code=201)
def create_letters(
    body: LetterRequest, db: DbSession, user: ConsentCreate, _: CsrfDep
) -> list[LetterView]:
    """Kode aktivasi portal baru untuk satu kelas atau satu siswa."""

    letters = activation_letters(db, body.kelas_id, siswa_id=body.siswa_id, actor=user.id)
    return [
        LetterView(
            wali=item.wali, siswa=item.siswa, nomor_formulir=item.nomor_formulir, kode=item.kode
        )
        for item in letters
    ]


@router.put("/api/v1/admin/parameter/{kunci}", response_model=ParameterView)
def change_parameter(
    kunci: str, body: ParameterUpdate, db: DbSession, user: AdminUpdate, _: CsrfDep
) -> ParameterView:
    """Ubah satu ambang; nilai lama dan baru tercatat di log audit."""

    return ParameterView(kunci=kunci, nilai=set_parameter(db, kunci, body.nilai, actor=user.id))


@router.post("/api/v1/admin/karantina/{karantina_id}/selesai", status_code=204)
def close_quarantine(karantina_id: int, db: DbSession, user: AdminUpdate, _: CsrfDep) -> None:
    """Tandai batch karantina sudah diperiksa; isinya tidak diubah."""

    row = db.get(KarantinaEvent, karantina_id)
    if row is None:
        raise ApiError("KARANTINA_NOT_FOUND", "Data karantina tidak ditemukan.", status_code=404)
    if row.ditangani_pada is None:
        row.ditangani_oleh, row.ditangani_pada = user.id, now_wib()
        record_audit(
            db,
            aktor=user.id,
            aksi="KARANTINA_SELESAI",
            objek=f"karantina:{row.id}",
            detail={"node_id": row.node_id},
        )
    db.commit()


@router.post("/api/v1/admin/tiket/{tiket_id}/selesai", status_code=204)
def close_ticket(tiket_id: uuid.UUID, db: DbSession, user: AdminUpdate, _: CsrfDep) -> None:
    """Tutup tiket perangkat atau integritas."""

    row = db.get(TiketKoreksi, tiket_id)
    if row is None or row.jenis not in {"PERANGKAT", "INTEGRITAS"}:
        raise ApiError("TIKET_NOT_FOUND", "Tiket tidak ditemukan.", status_code=404)
    if row.status == "TERBUKA":
        row.status, row.ditangani_oleh = "SELESAI", user.id
        record_audit(
            db,
            aktor=user.id,
            aksi="TIKET_SELESAI",
            objek=f"tiket:{row.id}",
            detail={"node_id": row.node_id, "jenis": row.jenis},
        )
    db.commit()


@router.post("/api/v1/admin/akun/{pengguna_id}/sandi", response_model=PasswordView)
def new_password(
    pengguna_id: uuid.UUID, db: DbSession, user: AdminUpdate, _: CsrfDep
) -> PasswordView:
    """Buat sandi awal baru untuk akun staf."""

    return PasswordView(sandi_awal=reset_password(db, pengguna_id, actor=user.id))


@router.put("/api/v1/admin/akun/{pengguna_id}", status_code=204)
def change_account(
    pengguna_id: uuid.UUID, body: AccountUpdate, db: DbSession, user: AdminUpdate, _: CsrfDep
) -> None:
    """Ubah peran atau nonaktifkan akun staf."""

    update_account(db, pengguna_id, aktif=body.aktif, roles=body.peran, actor=user.id)


# --- layar --------------------------------------------------------------------


def _screen(request: Request, name: str, active: str, **context: Any) -> HTMLResponse:
    return render(request, name, csrf_token=ensure_csrf_token(request), menu=active, **context)


@router.get("/admin/perangkat", response_class=HTMLResponse, include_in_schema=False)
def devices_page(request: Request, db: DbSession, _: AdminRead) -> HTMLResponse:
    """A-01: kesiapan, node, dan kamera."""

    return _screen(
        request,
        "admin_perangkat.html",
        "perangkat",
        steps=console.readiness(db),
        rows=console.device_rows(db),
    )


@router.get("/admin/persetujuan", response_class=HTMLResponse, include_in_schema=False)
def consent_page(
    request: Request, db: DbSession, _: ConsentCreate, kelas: str | None = None
) -> HTMLResponse:
    """A-03: persetujuan, kode aktivasi, dan data wajah."""

    classes = db.scalars(select(Kelas).order_by(Kelas.nama_rombel)).all()
    chosen = next((item for item in classes if item.id == kelas), classes[0] if classes else None)
    return _screen(
        request,
        "admin_persetujuan.html",
        "persetujuan",
        classes=classes,
        chosen=chosen,
        rows=console.consent_rows(db, chosen.id) if chosen else [],
        punya_node=bool(chosen and chosen.node_id),
        portal_url=request.app.state.settings.portal_url,
    )


@router.get("/admin/parameter", response_class=HTMLResponse, include_in_schema=False)
def parameters_page(request: Request, db: DbSession, _: AdminRead) -> HTMLResponse:
    """A-05: ambang yang dapat diubah."""

    changed = {
        row.kunci: row.diubah_pada
        for row in db.scalars(select(ParameterSistem)).all()
        if row.kunci in RULES
    }
    return _screen(
        request,
        "admin_parameter.html",
        "parameter",
        rules=RULES,
        values=system_parameters(db),
        defaults=DEFAULT_PARAMETERS,
        changed=changed,
    )


@router.get("/admin/tiket", response_class=HTMLResponse, include_in_schema=False)
def tickets_page(request: Request, db: DbSession, _: AdminRead) -> HTMLResponse:
    """A-06: tiket perangkat dan karantina event."""

    tickets = db.scalars(
        select(TiketKoreksi)
        .where(TiketKoreksi.jenis.in_(["PERANGKAT", "INTEGRITAS"]))
        .order_by(TiketKoreksi.status.desc(), TiketKoreksi.pada.desc())
        .limit(100)
    ).all()
    quarantine = db.scalars(
        select(KarantinaEvent)
        .order_by(KarantinaEvent.ditangani_pada.is_not(None), KarantinaEvent.id.desc())
        .limit(100)
    ).all()
    return _screen(request, "admin_tiket.html", "tiket", tickets=tickets, quarantine=quarantine)


@router.get("/admin/notifikasi", response_class=HTMLResponse, include_in_schema=False)
def notifications_page(request: Request, db: DbSession, _: AdminRead) -> HTMLResponse:
    """A-07: mode dan hasil pengiriman notifikasi."""

    return _screen(
        request,
        "admin_notifikasi.html",
        "notifikasi",
        live=request.app.state.settings.notify_mode == "LIVE",
        summary=console.notification_summary(db),
    )


@router.get("/admin/akurasi", response_class=HTMLResponse, include_in_schema=False)
def accuracy_page(request: Request, db: DbSession, _: AdminRead) -> HTMLResponse:
    """SC-18: ringkasan akurasi harian dari event kamera, tanpa citra."""

    return _screen(request, "admin_akurasi.html", "akurasi", summary=console.accuracy_summary(db))


@router.get("/admin/akun", response_class=HTMLResponse, include_in_schema=False)
def accounts_page(request: Request, db: DbSession, user: AdminRead) -> HTMLResponse:
    """Akun staf."""

    return _screen(
        request,
        "admin_akun.html",
        "akun",
        accounts=staff_accounts(db),
        labels={item: ROLE_LABELS[item] for item in ROLE_LABELS if item in STAFF_ROLES},
        own_id=user.id,
    )
