"""Persetujuan biometrik wali murid: catat, cabut, dan kode aktivasi portal.

Pemilik: RPL — RPL-16.
Rujukan: SSOT §10.3, §11.3; C300 §8.2.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from classgate_common.codes import random_code
from classgate_common.enums import StatusConsent
from classgate_common.timeutil import now_wib
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.ingest.nodes import queue_command
from classgate_hub.models import ConsentBiometrik, Kelas, Node, Siswa, SiswaWali, WaliMurid
from classgate_hub.portal.service import hash_code
from classgate_hub.services.audit import record_audit


@dataclass(frozen=True)
class ActivationLetter:
    """Satu surat untuk satu wali; kode hanya ada di respons ini."""

    wali_id: str
    wali: str
    siswa: list[str] = field(default_factory=list)
    nomor_formulir: list[str] = field(default_factory=list)
    kode: str | None = None
    """None bila wali sudah mengaktifkan portal."""


def form_number(siswa: Siswa) -> str:
    """Nomor formulir tetap per siswa, tercetak di formulir dan dicatat saat disetujui."""

    return f"CG-{siswa.id.removeprefix('sis-').upper()}"


def _guardian(session: Session, siswa: Siswa, wali_id: str | None) -> str:
    links = session.scalars(
        select(SiswaWali.wali_id).where(SiswaWali.siswa_id == siswa.id).order_by(SiswaWali.wali_id)
    ).all()
    if not links:
        raise ApiError(
            "WALI_BELUM_ADA", f"{siswa.nama} belum memiliki data wali murid.", status_code=409
        )
    if wali_id is not None and wali_id not in links:
        raise ApiError("WALI_TIDAK_SESUAI", "Bukan wali murid siswa ini.", status_code=422)
    return wali_id or links[0]


def grant_consent(
    session: Session,
    siswa_ids: list[str],
    *,
    actor: uuid.UUID,
    wali_id: str | None = None,
    notify: Mapping[str, bool] | None = None,
    now: datetime | None = None,
) -> int:
    """Catat formulir yang sudah ditandatangani; siswa yang sudah setuju dilewati.

    ``notify`` berisi pilihan WhatsApp wali per siswa, terpisah dari data wajah.
    """

    moment, recorded = now or now_wib(), 0
    for siswa_id, allowed in (notify or {}).items():
        siswa = session.get(Siswa, siswa_id)
        if siswa is None:
            raise ApiError("SISWA_NOT_FOUND", "Siswa tidak ditemukan.", status_code=404)
        wali = session.get(WaliMurid, _guardian(session, siswa, wali_id))
        if wali is not None and wali.setuju_notif_wa != allowed:
            wali.setuju_notif_wa = allowed
            record_audit(
                session,
                aktor=actor,
                aksi="NOTIFIKASI_WA_DIUBAH",
                objek=f"wali:{wali.id}",
                detail={"setuju": allowed},
            )
    for siswa_id in dict.fromkeys(siswa_ids):
        siswa = session.scalar(select(Siswa).where(Siswa.id == siswa_id).with_for_update())
        if siswa is None:
            raise ApiError("SISWA_NOT_FOUND", "Siswa tidak ditemukan.", status_code=404)
        active = session.scalar(
            select(ConsentBiometrik.id).where(
                ConsentBiometrik.siswa_id == siswa.id,
                ConsentBiometrik.status_consent == StatusConsent.AKTIF,
            )
        )
        if active is not None and siswa.opt_in:
            continue
        guardian = _guardian(session, siswa, wali_id)
        if active is None:
            session.add(
                ConsentBiometrik(
                    siswa_id=siswa.id,
                    wali_id=guardian,
                    status_consent=StatusConsent.AKTIF,
                    nomor_formulir=form_number(siswa),
                    tgl_berlaku=moment,
                )
            )
        siswa.opt_in = True
        record_audit(
            session,
            aktor=actor,
            aksi="CONSENT_DICATAT",
            objek=f"siswa:{siswa.id}",
            detail={"wali_id": guardian, "nomor_formulir": form_number(siswa)},
        )
        recorded += 1
    session.commit()
    return recorded


def queue_template_delete(
    session: Session, siswa: Siswa, alasan: str, *, actor: uuid.UUID | None
) -> bool:
    """Perintahkan node kelas siswa menghapus template wajahnya; tidak meng-commit."""

    kelas = session.get(Kelas, siswa.kelas_id)
    node = session.get(Node, kelas.node_id) if kelas is not None and kelas.node_id else None
    if node is None or node.pubkey_ed25519 is None:
        return False
    args: dict[str, Any] = {"siswa_id": siswa.id, "alasan": alasan}
    queue_command(session, node.id, "TEMPLATE_DELETE", args, actor=actor, commit=False)
    return True


def revoke_consent(
    session: Session,
    siswa_id: str,
    *,
    alasan: str,
    actor: uuid.UUID,
    now: datetime | None = None,
) -> bool:
    """Cabut persetujuan; mengembalikan True bila node diperintah menghapus template.

    Mulai saat ini siswa diverifikasi manual oleh guru.
    """

    reason = alasan.strip()
    if not reason:
        raise ApiError("ALASAN_WAJIB", "Alasan pencabutan wajib diisi.", status_code=422)
    siswa = session.scalar(select(Siswa).where(Siswa.id == siswa_id).with_for_update())
    if siswa is None:
        raise ApiError("SISWA_NOT_FOUND", "Siswa tidak ditemukan.", status_code=404)
    active = session.scalars(
        select(ConsentBiometrik).where(
            ConsentBiometrik.siswa_id == siswa_id,
            ConsentBiometrik.status_consent == StatusConsent.AKTIF,
        )
    ).all()
    if not active and not siswa.opt_in:
        raise ApiError("CONSENT_TIDAK_AKTIF", "Persetujuan sudah tidak aktif.", status_code=409)
    for row in active:
        row.status_consent = StatusConsent.DICABUT
        row.dicabut_pada = now or now_wib()
    siswa.opt_in = False
    queued = queue_template_delete(session, siswa, "Persetujuan dicabut", actor=actor)
    record_audit(
        session,
        aktor=actor,
        aksi="CONSENT_DICABUT",
        objek=f"siswa:{siswa_id}",
        detail={"alasan": reason, "perintah_hapus": queued},
    )
    session.commit()
    return queued


def activation_letters(
    session: Session, kelas_id: str, *, siswa_id: str | None = None, actor: uuid.UUID
) -> list[ActivationLetter]:
    """Buat kode baru untuk wali yang belum punya akun; kode lamanya tidak berlaku lagi."""

    if session.get(Kelas, kelas_id) is None:
        raise ApiError("KELAS_NOT_FOUND", "Kelas tidak ditemukan.", status_code=404)
    query = (
        select(WaliMurid, Siswa)
        .join(SiswaWali, SiswaWali.wali_id == WaliMurid.id)
        .join(Siswa, Siswa.id == SiswaWali.siswa_id)
        .where(Siswa.kelas_id == kelas_id, Siswa.aktif)
        .order_by(Siswa.nama, WaliMurid.id)
    )
    if siswa_id is not None:
        query = query.where(Siswa.id == siswa_id)
    letters: dict[str, ActivationLetter] = {}
    for wali, siswa in session.execute(query):
        letter = letters.get(wali.id)
        if letter is None:
            code = random_code() if wali.pengguna_id is None else None
            if code is not None:
                wali.kode_aktivasi_hash = hash_code(code)
            letter = letters[wali.id] = ActivationLetter(wali.id, wali.nama, kode=code)
        letter.siswa.append(siswa.nama)
        letter.nomor_formulir.append(form_number(siswa))
    record_audit(
        session,
        aktor=actor,
        aksi="KODE_AKTIVASI_DICETAK",
        objek=f"kelas:{kelas_id}",
        detail={"jumlah": sum(item.kode is not None for item in letters.values())},
    )
    session.commit()
    return list(letters.values())


__all__ = [
    "ActivationLetter",
    "activation_letters",
    "form_number",
    "grant_consent",
    "queue_template_delete",
    "revoke_consent",
]
