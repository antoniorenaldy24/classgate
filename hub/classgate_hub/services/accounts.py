"""Akun staf: daftar, sandi awal baru, peran, dan nonaktif.

Pemilik: RPL — RPL-14.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from classgate_common.codes import random_code
from classgate_common.enums import Peran
from classgate_common.passwords import hash_password
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import Pengguna, PeranPengguna
from classgate_hub.services.audit import record_audit
from classgate_hub.services.importer import STAFF_ROLES


@dataclass(frozen=True)
class StaffAccount:
    """Satu baris layar Akun."""

    id: uuid.UUID
    username: str
    nama: str
    peran: tuple[Peran, ...]
    aktif: bool
    wajib_ganti_sandi: bool


def staff_accounts(session: Session) -> list[StaffAccount]:
    """Semua akun staf menurut nama; akun portal tidak ikut."""

    roles: dict[uuid.UUID, list[Peran]] = {}
    for row in session.scalars(select(PeranPengguna)).all():
        roles.setdefault(row.pengguna_id, []).append(Peran(row.peran))
    users = session.scalars(select(Pengguna).order_by(Pengguna.nama)).all()
    return [
        StaffAccount(
            user.id,
            user.username,
            user.nama,
            tuple(sorted(roles.get(user.id, []))),
            user.aktif,
            user.wajib_ganti_sandi,
        )
        for user in users
        if STAFF_ROLES & set(roles.get(user.id, []))
    ]


def _staff(session: Session, user_id: uuid.UUID) -> Pengguna:
    user = session.scalar(select(Pengguna).where(Pengguna.id == user_id).with_for_update())
    if user is None or not _roles(session, user_id) & STAFF_ROLES:
        raise ApiError("AKUN_NOT_FOUND", "Akun staf tidak ditemukan.", status_code=404)
    return user


def _roles(session: Session, user_id: uuid.UUID) -> set[Peran]:
    rows = session.scalars(
        select(PeranPengguna.peran).where(PeranPengguna.pengguna_id == user_id)
    ).all()
    return {Peran(item) for item in rows}


def reset_password(session: Session, user_id: uuid.UUID, *, actor: uuid.UUID) -> str:
    """Sandi awal baru sekali tampil; kuncian login dibuka dan sesi lama berakhir."""

    if user_id == actor:
        raise ApiError("AKUN_SENDIRI", "Ganti sandi sendiri lewat Ganti sandi.", status_code=409)
    user = _staff(session, user_id)
    password = random_code()
    user.hash_sandi = hash_password(password)
    user.wajib_ganti_sandi = True
    user.gagal_login = 0
    user.terkunci_sampai = None
    record_audit(
        session, aktor=actor, aksi="AKUN_SANDI_AWAL", objek=f"pengguna:{user.id}", detail={}
    )
    session.commit()
    return password


def update_account(
    session: Session,
    user_id: uuid.UUID,
    *,
    aktif: bool,
    roles: Collection[Peran],
    actor: uuid.UUID,
) -> None:
    """Ubah peran atau nonaktifkan; admin tidak dapat mengunci dirinya sendiri."""

    wanted = set(roles)
    if not wanted or not wanted <= STAFF_ROLES:
        raise ApiError("PERAN_TIDAK_VALID", "Pilih minimal satu peran staf.", status_code=422)
    if user_id == actor and (not aktif or Peran.ADMIN_TI not in wanted):
        raise ApiError(
            "AKUN_SENDIRI", "Akses Admin TI milik sendiri tidak dapat dicabut.", status_code=409
        )
    user = _staff(session, user_id)
    before = _roles(session, user_id)
    user.aktif = aktif
    session.execute(
        delete(PeranPengguna).where(
            PeranPengguna.pengguna_id == user_id, PeranPengguna.peran.in_(before - wanted)
        )
    )
    session.add_all(PeranPengguna(pengguna_id=user_id, peran=item) for item in wanted - before)
    record_audit(
        session,
        aktor=actor,
        aksi="AKUN_DIUBAH",
        objek=f"pengguna:{user.id}",
        detail={"aktif": aktif, "peran": sorted(wanted), "sebelumnya": sorted(before)},
    )
    session.commit()


__all__ = ["StaffAccount", "reset_password", "staff_accounts", "update_account"]
