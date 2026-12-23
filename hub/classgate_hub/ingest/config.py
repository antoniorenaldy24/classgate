"""Penyusun konfigurasi node dan nomor versinya.

Pemilik: ST — ST-06.
Rujukan: SSOT §8.6, §8.7, §13.

``config_version`` naik hanya bila isi berubah. Isi dibandingkan lewat
``node.config_hash``, sehingga perubahan roster, jadwal, parameter, profil, atau
perintah dari modul mana pun terkirim tanpa pemicu tambahan.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from typing import Any, Final

from classgate_common.enums import Peran, StatusSesi
from classgate_common.hashing import canonical_json
from classgate_common.timeutil import WIB, format_timestamp, now_wib, parse_timestamp
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import (
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    Pengguna,
    PeranPengguna,
    PlacementProfile,
    Sesi,
    Siswa,
)
from classgate_hub.scheduler.service import session_id
from classgate_hub.services.holidays import holidays

from .nodes import PENDING, get_node
from .parameters import system_parameters

SCHEDULE_DAYS: Final = 7
FALLBACK_ROLES: Final = frozenset({Peran.GURU, Peran.WALI_KELAS})
CAMERA_REF: Final = "env:CAMERA_RTSP_URL"
PROFILE_KEYS: Final = ("versi", "roi", "gate_line", "arah_masuk", "masker", "ref_hash")


def _roster(session: Session, kelas_id: str) -> list[dict[str, Any]]:
    consenting = set(
        session.scalars(
            select(ConsentBiometrik.siswa_id).where(ConsentBiometrik.status_consent == "AKTIF")
        ).all()
    )
    students = session.scalars(
        select(Siswa).where(Siswa.kelas_id == kelas_id, Siswa.aktif.is_(True)).order_by(Siswa.id)
    ).all()
    return [
        {
            "siswa_id": item.id,
            "nama": item.nama,
            "opt_in": bool(item.opt_in and item.id in consenting),
        }
        for item in students
    ]


def _teachers(session: Session, kelas: Kelas, guru_ids: set[str]) -> list[dict[str, Any]]:
    """Akun guru untuk verifikasi lokal.

    Akun yang juga memegang peran lain tidak dikirim, supaya node yang dicuri
    tidak membocorkan hash sandi admin atau pimpinan.
    """

    rows = session.execute(
        select(Guru, Pengguna)
        .join(Pengguna, Guru.pengguna_id == Pengguna.id)
        .where(Guru.id.in_(guru_ids), Pengguna.aktif.is_(True))
        .order_by(Guru.id)
    ).all()
    result = []
    for guru, user in rows:
        roles = set(
            session.scalars(
                select(PeranPengguna.peran).where(PeranPengguna.pengguna_id == user.id)
            ).all()
        )
        if roles and roles <= FALLBACK_ROLES:
            result.append(
                {
                    "guru_id": guru.id,
                    "nama": guru.nama,
                    "username": user.username,
                    "password_hash": user.hash_sandi,
                }
            )
    return result


def _entry(
    sesi_id: str,
    start: datetime,
    end: datetime,
    jadwal: Jadwal,
    reset: bool,
    kelas: Kelas,
) -> dict[str, Any]:
    return {
        "sesi_id": sesi_id,
        "mulai": format_timestamp(start),
        "selesai": format_timestamp(end),
        "mapel": jadwal.mapel,
        "reset_sebelum": bool(reset),
        "guru_ids": sorted({jadwal.guru_id, kelas.wali_kelas_id} - {None}),
    }


def _schedule(session: Session, kelas: Kelas, today: date) -> list[dict[str, Any]]:
    """Jadwal 7 hari: sesi yang sudah dibuat, sisanya dihitung dari ``jadwal``."""

    kelas_id = kelas.id
    end = today + timedelta(days=SCHEDULE_DAYS)
    schedules = session.scalars(
        select(Jadwal).where(Jadwal.kelas_id == kelas_id).order_by(Jadwal.jam_ke, Jadwal.id)
    ).all()
    by_id = {item.id: item for item in schedules}
    existing = session.scalars(
        select(Sesi).where(Sesi.kelas_id == kelas_id, Sesi.tanggal >= today, Sesi.tanggal < end)
    ).all()
    result: list[dict[str, Any]] = []
    taken: set[tuple[date, str]] = set()
    starts: set[tuple[date, Any]] = set()
    for sesi in existing:
        jadwal = by_id[sesi.jadwal_id]
        taken.add((sesi.tanggal, jadwal.id))
        starts.add((sesi.tanggal, parse_timestamp(format_timestamp(sesi.mulai)).time()))
        if sesi.status_sesi != StatusSesi.DIBATALKAN:
            result.append(
                _entry(sesi.id, sesi.mulai, sesi.selesai, jadwal, sesi.reset_sebelum, kelas)
            )
    closed = holidays(session)
    for offset in range(SCHEDULE_DAYS):
        day = today + timedelta(days=offset)
        if day in closed:
            continue
        for jadwal in schedules:
            if jadwal.hari != day.isoweekday() or not (
                jadwal.berlaku_dari <= day <= jadwal.berlaku_sampai
            ):
                continue
            if (day, jadwal.id) in taken or (day, jadwal.mulai) in starts:
                continue
            starts.add((day, jadwal.mulai))
            result.append(
                _entry(
                    session_id(day, kelas_id, jadwal.jam_ke),
                    datetime.combine(day, jadwal.mulai, tzinfo=WIB),
                    datetime.combine(day, jadwal.selesai, tzinfo=WIB),
                    jadwal,
                    jadwal.reset_sebelum,
                    kelas,
                )
            )
    return sorted(result, key=lambda item: (item["mulai"], item["sesi_id"]))


def _profile(session: Session, node_id: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """Profil LULUS terbaru; bila belum ada, DRAF terbaru supaya PQT dapat berjalan.

    ``versi = 0`` berarti belum ada profil sama sekali: node tidak boleh memakai
    garis pintu bawaan ini untuk mencatat kehadiran.
    """

    for status in ("LULUS", "DRAF"):
        row = session.scalar(
            select(PlacementProfile)
            .where(PlacementProfile.node_id == node_id, PlacementProfile.status == status)
            .order_by(PlacementProfile.versi.desc())
            .limit(1)
        )
        if row is not None:
            source = row.isi_json.get("placement_profile", row.isi_json)
            reference = row.isi_json.get("referensi_pergeseran") or {}
            return {key: source[key] for key in PROFILE_KEYS} | {
                "versi": row.versi,
                "edge_signature_hex": reference.get("edge_signature_hex"),
            }
    width, height = parameters["proc_width"], parameters["proc_height"]
    return {
        "versi": 0,
        "roi": [[0, 0], [width, 0], [width, height], [0, height]],
        "gate_line": [[0, height / 2], [width, height / 2]],
        "arah_masuk": "atas_ke_bawah",
        "masker": [],
        "ref_hash": "belum-ada-profil",
        "edge_signature_hex": None,
    }


def build_config(session: Session, node_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Susun konfigurasi node dan naikkan ``config_version`` bila isinya berubah."""

    node = get_node(session, node_id, lock=True)
    kelas = session.get(Kelas, node.kelas_id) if node.kelas_id else None
    if kelas is None:
        raise ApiError("NODE_TANPA_KELAS", "Node belum dipasangkan ke kelas.", status_code=409)
    current = now or now_wib()
    parameters = system_parameters(session)
    schedule = _schedule(session, kelas, current.astimezone(WIB).date())
    content: dict[str, Any] = {
        "node_id": node.id,
        "kelas": {"kelas_id": kelas.id, "nama": kelas.nama_rombel},
        "roster": _roster(session, kelas.id),
        "guru": _teachers(session, kelas, {item for row in schedule for item in row["guru_ids"]}),
        "jadwal": schedule,
        "parameter": parameters,
        "placement_profile": _profile(session, node.id, parameters),
        "camera": {"rtsp_url_ref": CAMERA_REF},
        "commands": [
            {"cmd_id": item["cmd_id"], "type": item["type"], "args": item["args"]}
            for item in node.perintah
            if item["status"] == PENDING
        ],
    }
    digest = hashlib.sha256(canonical_json(content)).hexdigest()
    if digest != node.config_hash:
        node.config_version = (node.config_version or 0) + 1
        node.config_hash = digest
    node.terakhir_terlihat = current
    session.commit()
    return {"config_version": node.config_version, **content}


__all__ = ["build_config"]
