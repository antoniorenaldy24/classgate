"""Seed data fiktif J-03 ke basis data hub."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from classgate_common.enums import StatusConsent, StatusSesi
from sqlalchemy.orm import Session

from classgate_hub.models import (
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)

WIB = timezone(timedelta(hours=7))
CONSENT_SEJAK = datetime(2027, 1, 1, tzinfo=WIB)
HARI_KE = {"Senin": 1, "Selasa": 2, "Rabu": 3, "Kamis": 4, "Jumat": 5, "Sabtu": 6, "Minggu": 7}


def _stable_uuid(kind: str, value: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"classgate:{kind}:{value}")


def _load(fixtures_dir: Path, name: str) -> dict[str, Any]:
    return json.loads((fixtures_dir / name).read_text(encoding="utf-8"))


def seed_j03(session: Session, fixtures_dir: Path | None = None) -> dict[str, int]:
    """Upsert kelas, guru, siswa, wali, consent, jadwal, dan sesi J-03."""

    root = fixtures_dir or Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
    roster = _load(root, "roster.json")
    guru_data = _load(root, "guru.json")["guru"]
    jadwal_data = _load(root, "jadwal.json")["sesi"]

    kelas_data = roster["kelas"]
    session.merge(
        Kelas(
            id=kelas_data["kelas_id"],
            nama_rombel=kelas_data["nama"],
            tahun_ajaran=kelas_data["tahun_ajaran"],
            wali_kelas_id=kelas_data.get("wali_kelas_id"),
        )
    )

    for source in guru_data:
        session.merge(
            Guru(
                id=source["guru_id"],
                nama=source["nama"],
                nip=source.get("nip"),
                mapel=source.get("mapel"),
            )
        )

    for student in roster["siswa"]:
        wali = student["wali"]
        session.merge(
            Siswa(
                id=student["siswa_id"],
                nisn=student["nisn"],
                nama=student["nama"],
                kelas_id=student["kelas_id"],
                opt_in=student["opt_in"],
                aktif=True,
            )
        )
        session.merge(
            WaliMurid(
                id=wali["wali_id"],
                nama=wali["nama"],
                no_whatsapp=wali["no_whatsapp"],
                setuju_notif_wa=wali["setuju_notif_wa"],
            )
        )
        session.merge(
            SiswaWali(
                siswa_id=student["siswa_id"],
                wali_id=wali["wali_id"],
                hubungan=wali["hubungan"],
            )
        )
        session.merge(
            ConsentBiometrik(
                id=_stable_uuid("consent", student["siswa_id"]),
                siswa_id=student["siswa_id"],
                wali_id=wali["wali_id"],
                status_consent=StatusConsent(student["status_consent"]),
                tgl_berlaku=CONSENT_SEJAK,
            )
        )

    for source in jadwal_data:
        mulai_dt = datetime.fromisoformat(source["mulai"])
        selesai_dt = datetime.fromisoformat(source["selesai"])
        jadwal_id = f"jdw-{source['sesi_id']}"
        session.merge(
            Jadwal(
                id=jadwal_id,
                kelas_id=source["kelas_id"],
                hari=HARI_KE[source["hari"]],
                jam_ke=source["nomor"],
                mulai=mulai_dt.time(),
                selesai=selesai_dt.time(),
                mapel=source["mapel"],
                guru_id=source["guru_id"],
                reset_sebelum=source["reset_sebelum"],
                berlaku_dari=date.fromisoformat(source["tanggal"]),
                berlaku_sampai=date.fromisoformat(source["tanggal"]),
            )
        )
        session.merge(
            Sesi(
                id=source["sesi_id"],
                jadwal_id=jadwal_id,
                kelas_id=source["kelas_id"],
                tanggal=date.fromisoformat(source["tanggal"]),
                mulai=mulai_dt,
                selesai=selesai_dt,
                reset_sebelum=source["reset_sebelum"],
                status_sesi=StatusSesi.TERJADWAL,
            )
        )
    session.commit()
    return {
        "kelas": 1,
        "guru": len(guru_data),
        "siswa": len(roster["siswa"]),
        "wali": len(roster["siswa"]),
        "jadwal": len(jadwal_data),
        "sesi": len(jadwal_data),
    }
