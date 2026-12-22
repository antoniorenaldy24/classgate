"""Data layar Admin TI: kesiapan, perangkat, persetujuan, dan notifikasi.

Pemilik: RPL — RPL-14, RPL-16.
Rujukan: SSOT §9.10; C300 §8.2.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from classgate_common.enums import KeputusanPnc, StatusConsent
from classgate_common.timeutil import WIB, now_wib
from sqlalchemy import Select, distinct, func, select
from sqlalchemy.orm import Session

from classgate_hub.models import (
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    KesehatanPerangkat,
    Node,
    NotifikasiOutbox,
    PlacementProfile,
    Siswa,
    SiswaWali,
    TemplateMeta,
    WaliMurid,
)
from classgate_hub.services.consent import form_number
from classgate_hub.services.holidays import holidays

OFFLINE_AFTER: Final = timedelta(minutes=3)
"""Node menarik konfigurasi tiap 60 s; tiga kali terlewat berarti terputus."""

CAMERA_LABELS: Final = {
    "OK": "Baik",
    "DEGRADED": "Terganggu",
    "DOWN": "Mati",
    "OCCLUDED": "Tertutup",
    "MOVED": "Bergeser",
}
COMMAND_LABELS: Final = {
    "ENROLL_START": "Pendaftaran wajah",
    "TEMPLATE_DELETE": "Hapus data wajah",
    "PQT_START": "Uji penempatan",
    "PQT_STOP": "Selesai uji penempatan",
    "RELOAD_PROFILE": "Muat ulang profil",
}
STATUS_LABELS: Final = {"TERTUNDA": "menunggu node", "SELESAI": "selesai", "GAGAL": "gagal"}


@dataclass(frozen=True)
class Step:
    """Satu baris daftar kesiapan."""

    nama: str
    selesai: bool
    keterangan: str
    tautan: str


def _wib(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=WIB) if value.tzinfo is None else value.astimezone(WIB)


def _count(session: Session, statement: Select[Any]) -> int:
    return int(session.scalar(statement) or 0)


def readiness(session: Session, now: datetime | None = None) -> list[Step]:
    """Apa yang masih kurang sebelum kelas dapat memakai ClassGate."""

    today = (now or now_wib()).date()
    teachers = _count(session, select(func.count()).select_from(Guru))
    with_account = _count(
        session, select(func.count()).select_from(Guru).where(Guru.pengguna_id.is_not(None))
    )
    students = _count(session, select(func.count()).select_from(Siswa).where(Siswa.aktif))
    guardians = _count(session, select(func.count(distinct(SiswaWali.siswa_id))))
    scheduled = _count(
        session,
        select(func.count(distinct(Jadwal.kelas_id))).where(Jadwal.berlaku_sampai >= today),
    )
    last = session.scalar(select(func.max(Jadwal.berlaku_sampai)))
    classes = _count(session, select(func.count()).select_from(Kelas))
    consents = _count(
        session,
        select(func.count(distinct(ConsentBiometrik.siswa_id))).where(
            ConsentBiometrik.status_consent == StatusConsent.AKTIF
        ),
    )
    paired = _count(
        session, select(func.count()).select_from(Kelas).join(Node, Node.id == Kelas.node_id)
    )
    closed = sum(day >= today for day in holidays(session))
    return [
        Step(
            "Guru dan akun",
            teachers > 0 and with_account == teachers,
            f"{with_account} dari {teachers} guru punya akun",
            "/admin/akun" if teachers else "/admin/impor",
        ),
        Step(
            "Siswa dan wali murid",
            students > 0 and guardians >= students,
            f"{students} siswa, {guardians} sudah ada walinya",
            "/admin/impor",
        ),
        Step(
            "Jadwal pelajaran",
            classes > 0 and scheduled == classes,
            f"{scheduled} dari {classes} kelas"
            + (f", berlaku sampai {last:%d-%m-%Y}" if last else ""),
            "/admin/impor",
        ),
        Step("Hari libur", closed > 0, f"{closed} hari libur ke depan", "/admin/impor"),
        Step(
            "Persetujuan wali murid",
            consents > 0,
            f"{consents} siswa; lainnya diverifikasi manual oleh guru",
            "/admin/persetujuan",
        ),
        Step("Perangkat kelas", paired > 0, f"{paired} kelas memiliki node", "/admin/perangkat"),
    ]


def device_rows(session: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """A-01: satu baris per kelas dengan node dan kameranya."""

    moment = now or now_wib()
    nodes = {node.id: node for node in session.scalars(select(Node)).all()}
    profiles = set(
        session.scalars(
            select(PlacementProfile.node_id).where(PlacementProfile.status == "LULUS")
        ).all()
    )
    rows = []
    for kelas in session.scalars(select(Kelas).order_by(Kelas.nama_rombel)).all():
        node = nodes.get(kelas.node_id or "")
        if node is None or node.pubkey_ed25519 is None:
            rows.append({"kelas_id": kelas.id, "kelas": kelas.nama_rombel, "node": None})
            continue
        health = session.scalar(
            select(KesehatanPerangkat)
            .where(KesehatanPerangkat.node_id == node.id)
            .order_by(KesehatanPerangkat.ts.desc())
            .limit(1)
        )
        seen = _wib(node.terakhir_terlihat)
        rows.append(
            {
                "kelas_id": kelas.id,
                "kelas": kelas.nama_rombel,
                "node": node.id,
                "terhubung": seen is not None and moment - seen <= OFFLINE_AFTER,
                "terlihat": seen,
                "kamera": CAMERA_LABELS.get(health.status_kamera, health.status_kamera)
                if health
                else "Belum ada data",
                "kamera_baik": health is not None and health.status_kamera == "OK",
                "health": health,
                "alamat": node.alamat,
                "profil": node.id in profiles,
                "versi": node.versi_software,
            }
        )
    return rows


def consent_rows(session: Session, kelas_id: str) -> list[dict[str, Any]]:
    """A-03: persetujuan dan data wajah per siswa, tanpa vektor."""

    students = session.scalars(
        select(Siswa).where(Siswa.kelas_id == kelas_id, Siswa.aktif).order_by(Siswa.nama)
    ).all()
    ids = [item.id for item in students]
    consents: dict[str, ConsentBiometrik] = {}
    for row in session.scalars(
        select(ConsentBiometrik)
        .where(ConsentBiometrik.siswa_id.in_(ids))
        .order_by(ConsentBiometrik.tgl_berlaku)
    ):
        consents[row.siswa_id] = row
    templates = set(
        session.scalars(
            select(TemplateMeta.siswa_id).where(
                TemplateMeta.siswa_id.in_(ids), TemplateMeta.dihapus_pada.is_(None)
            )
        ).all()
    )
    guardians: dict[str, list[str]] = {}
    whatsapp: dict[str, bool] = {}
    activated: set[str] = set()
    for link, wali in session.execute(
        select(SiswaWali, WaliMurid)
        .join(WaliMurid, WaliMurid.id == SiswaWali.wali_id)
        .where(SiswaWali.siswa_id.in_(ids))
        .order_by(WaliMurid.id)
    ):
        guardians.setdefault(link.siswa_id, []).append(wali.nama)
        whatsapp.setdefault(link.siswa_id, wali.setuju_notif_wa)  # wali penanda tangan
        if wali.pengguna_id is not None:
            activated.add(link.siswa_id)
    kelas = session.get(Kelas, kelas_id)
    node = session.get(Node, kelas.node_id) if kelas is not None and kelas.node_id else None
    commands: dict[str, str] = {}
    for item in node.perintah if node is not None else []:
        if item["type"] in {"ENROLL_START", "TEMPLATE_DELETE"}:
            text = f"{COMMAND_LABELS[item['type']]}: {STATUS_LABELS[item['status']]}"
            detail = f" ({item['detail']})" if item.get("detail") else ""
            commands[item["args"]["siswa_id"]] = text + detail
    return [
        {
            "siswa_id": item.id,
            "nama": item.nama,
            "nomor": form_number(item),
            "wali": guardians.get(item.id, []),
            "portal": item.id in activated,
            "wa": whatsapp.get(item.id, False),
            "setuju": item.opt_in
            and item.id in consents
            and consents[item.id].status_consent == StatusConsent.AKTIF,
            "dicabut": item.id in consents
            and consents[item.id].status_consent == StatusConsent.DICABUT,
            "template": item.id in templates,
            "perintah": commands.get(item.id),
        }
        for item in students
    ]


def notification_summary(session: Session, now: datetime | None = None) -> dict[str, Any]:
    """A-07: jumlah pesan 7 hari terakhir, tanpa nama siswa dan nomor telepon."""

    since = (now or now_wib()).date() - timedelta(days=6)
    rows = session.execute(
        select(
            NotifikasiOutbox.tanggal,
            NotifikasiOutbox.keputusan_pnc,
            NotifikasiOutbox.status_kirim,
            func.count(),
        )
        .where(NotifikasiOutbox.tanggal >= since)
        .group_by(
            NotifikasiOutbox.tanggal,
            NotifikasiOutbox.keputusan_pnc,
            NotifikasiOutbox.status_kirim,
        )
    ).all()
    days: dict[Any, Counter[str]] = {}
    for day, decision, status, total in rows:
        key = str(status) if decision == KeputusanPnc.RELEASE else str(decision)
        days.setdefault(day, Counter())[key] += total
    columns = sorted({key for counts in days.values() for key in counts})
    return {
        "kolom": [(key, NOTIFICATION_LABELS[key]) for key in columns],
        "hari": sorted(days.items(), reverse=True),
    }


NOTIFICATION_LABELS: Final = {
    "HOLD": "Ditahan",
    "CANCELLED": "Dibatalkan",
    "SKIP": "Tidak perlu dikirim",
    "MENUNGGU": "Menunggu",
    "SHADOW": "Bayangan",
    "TERKIRIM": "Terkirim",
    "DITERIMA": "Diterima HP",
    "DIBACA": "Dibaca",
    "GAGAL": "Gagal",
}


__all__ = ["Step", "consent_rows", "device_rows", "notification_summary", "readiness"]
