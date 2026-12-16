"""Impor CSV data induk dan jadwal."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from classgate_common.enums import StatusSesi
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from classgate_hub.models import Guru, Jadwal, Kelas, Sesi, Siswa, SiswaWali, WaliMurid

HARI_KE = {"Senin": 1, "Selasa": 2, "Rabu": 3, "Kamis": 4, "Jumat": 5, "Sabtu": 6, "Minggu": 7}
FILES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("guru", ("guru_id", "nama")),
    ("kelas", ("kelas_id", "nama_rombel", "tahun_ajaran")),
    ("siswa", ("siswa_id", "nisn", "nama", "kelas_id")),
    ("wali", ("wali_id", "nama", "siswa_id")),
    (
        "jadwal",
        ("sesi_id", "kelas_id", "tanggal", "mulai", "selesai", "mapel", "guru_id", "reset_sebelum"),
    ),
)


@dataclass(frozen=True)
class ImportIssue:
    """Satu baris/kondisi yang gagal diimpor."""

    file: str
    baris: int
    pesan: str


@dataclass
class ImportResult:
    """Ringkasan hasil impor per jenis berkas."""

    diproses: dict[str, int] = field(default_factory=dict)
    gagal: list[ImportIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.gagal


def _bool(value: str | None, *, field_name: str) -> bool:
    normalized = (value or "").strip().lower()
    if normalized in {"1", "true", "ya", "y"}:
        return True
    if normalized in {"0", "false", "tidak", "t"}:
        return False
    raise ValueError(f"Nilai {field_name} harus boolean (true/false).")


def _required(row: Mapping[str, str], column: str) -> str:
    value = (row.get(column) or "").strip()
    if not value:
        raise ValueError(f"Kolom {column} wajib diisi.")
    return value


def _read_rows(raw: bytes, required: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Berkas harus berencoding UTF-8.") from exc
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError("CSV kosong atau tanpa header.")
    missing = [column for column in required if column not in reader.fieldnames]
    if missing:
        raise ValueError(f"Kolom wajib tidak ada: {', '.join(missing)}.")
    return [
        (index, dict(row))
        for index, row in enumerate(reader, start=2)
        if any((value or "").strip() for value in row.values())
    ]


def _apply_guru(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    guru_id = _required(row, "guru_id")
    guru = session.get(Guru, guru_id)
    if guru is None:
        guru = Guru(id=guru_id, nama=_required(row, "nama"))
        session.add(guru)
    guru.nama = _required(row, "nama")
    if (row.get("nip") or "").strip():
        guru.nip = row["nip"].strip()


def _apply_kelas(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    kelas_id = _required(row, "kelas_id")
    kelas = session.get(Kelas, kelas_id)
    if kelas is None:
        kelas = Kelas(
            id=kelas_id,
            nama_rombel=_required(row, "nama_rombel"),
            tahun_ajaran=_required(row, "tahun_ajaran"),
        )
        session.add(kelas)
    kelas.nama_rombel = _required(row, "nama_rombel")
    kelas.tahun_ajaran = _required(row, "tahun_ajaran")
    wali_kelas = (row.get("wali_kelas_id") or "").strip()
    if wali_kelas:
        if session.get(Guru, wali_kelas) is None:
            raise ValueError(f"Guru wali kelas tidak ditemukan: {wali_kelas}.")
        kelas.wali_kelas_id = wali_kelas


def _apply_siswa(session: Session, row: Mapping[str, str], state: dict[str, Any]) -> None:
    siswa_id = _required(row, "siswa_id")
    nisn = _required(row, "nisn")
    kelas_id = _required(row, "kelas_id")
    seen_nisn: set[str] = state.setdefault("nisn", set())
    if nisn in seen_nisn:
        raise ValueError(f"NISN ganda di berkas: {nisn}.")
    duplicate = session.scalar(select(Siswa).where(Siswa.nisn == nisn))
    if duplicate is not None and duplicate.id != siswa_id:
        raise ValueError(f"NISN sudah dipakai siswa lain: {nisn}.")
    if session.get(Kelas, kelas_id) is None:
        raise ValueError(f"Kelas tidak ditemukan: {kelas_id}.")
    siswa = session.get(Siswa, siswa_id)
    if siswa is None:
        siswa = Siswa(
            id=siswa_id,
            nisn=nisn,
            nama=_required(row, "nama"),
            kelas_id=kelas_id,
            opt_in=_bool(row.get("opt_in"), field_name="opt_in")
            if (row.get("opt_in") or "").strip()
            else False,
        )
        session.add(siswa)
    siswa.nisn = nisn
    siswa.nama = _required(row, "nama")
    siswa.kelas_id = kelas_id
    siswa.opt_in = (
        _bool(row.get("opt_in"), field_name="opt_in")
        if (row.get("opt_in") or "").strip()
        else siswa.opt_in
    )
    seen_nisn.add(nisn)


def _apply_wali(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    wali_id = _required(row, "wali_id")
    siswa_id = _required(row, "siswa_id")
    if session.get(Siswa, siswa_id) is None:
        raise ValueError(f"Siswa tidak ditemukan: {siswa_id}.")
    wali = session.get(WaliMurid, wali_id)
    if wali is None:
        wali = WaliMurid(
            id=wali_id,
            nama=_required(row, "nama"),
            no_whatsapp=(row.get("no_whatsapp") or "").strip() or None,
            setuju_notif_wa=(
                _bool(row.get("setuju_notif_wa"), field_name="setuju_notif_wa")
                if (row.get("setuju_notif_wa") or "").strip()
                else False
            ),
        )
        session.add(wali)
    wali.nama = _required(row, "nama")
    if (row.get("no_whatsapp") or "").strip():
        wali.no_whatsapp = row["no_whatsapp"].strip()
    if (row.get("setuju_notif_wa") or "").strip():
        wali.setuju_notif_wa = _bool(
            row.get("setuju_notif_wa"),
            field_name="setuju_notif_wa",
        )
    link = session.get(SiswaWali, (siswa_id, wali_id))
    hubungan = (row.get("hubungan") or "").strip() or "WALI"
    if link is None:
        session.add(SiswaWali(siswa_id=siswa_id, wali_id=wali_id, hubungan=hubungan))
    else:
        link.hubungan = hubungan


def _apply_jadwal(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    sesi_id = _required(row, "sesi_id")
    kelas_id = _required(row, "kelas_id")
    guru_id = _required(row, "guru_id")
    if session.get(Kelas, kelas_id) is None:
        raise ValueError(f"Kelas tidak ditemukan: {kelas_id}.")
    if session.get(Guru, guru_id) is None:
        raise ValueError(f"Guru tidak ditemukan: {guru_id}.")
    tanggal = date.fromisoformat(_required(row, "tanggal"))
    mulai_dt = datetime.fromisoformat(_required(row, "mulai"))
    selesai_dt = datetime.fromisoformat(_required(row, "selesai"))
    hari = _required(row, "hari") if (row.get("hari") or "").strip() else None
    hari_ke = HARI_KE.get(hari) if hari else tanggal.isoweekday()
    if hari_ke is None:
        raise ValueError(f"Nama hari tidak dikenal: {hari}.")
    jam_ke = int((row.get("nomor") or "0").strip() or "0")
    reset = _bool(row.get("reset_sebelum"), field_name="reset_sebelum")
    jadwal_id = f"jdw-{sesi_id}"
    jadwal = session.get(Jadwal, jadwal_id)
    if jadwal is None:
        jadwal = Jadwal(
            id=jadwal_id,
            kelas_id=kelas_id,
            hari=hari_ke,
            jam_ke=jam_ke,
            mulai=mulai_dt.time(),
            selesai=selesai_dt.time(),
            mapel=_required(row, "mapel"),
            guru_id=guru_id,
            reset_sebelum=reset,
            berlaku_dari=tanggal,
            berlaku_sampai=tanggal,
        )
        session.add(jadwal)
    else:
        jadwal.kelas_id = kelas_id
        jadwal.hari = hari_ke
        jadwal.jam_ke = jam_ke
        jadwal.mulai = mulai_dt.time()
        jadwal.selesai = selesai_dt.time()
        jadwal.mapel = _required(row, "mapel")
        jadwal.guru_id = guru_id
        jadwal.reset_sebelum = reset
        jadwal.berlaku_dari = tanggal
        jadwal.berlaku_sampai = tanggal
    sesi = session.get(Sesi, sesi_id)
    if sesi is None:
        session.add(
            Sesi(
                id=sesi_id,
                jadwal_id=jadwal_id,
                kelas_id=kelas_id,
                tanggal=tanggal,
                mulai=mulai_dt,
                selesai=selesai_dt,
                reset_sebelum=reset,
                status_sesi=StatusSesi.TERJADWAL,
            )
        )
    else:
        sesi.jadwal_id = jadwal_id
        sesi.kelas_id = kelas_id
        sesi.tanggal = tanggal
        sesi.mulai = mulai_dt
        sesi.selesai = selesai_dt
        sesi.reset_sebelum = reset


HANDLERS: dict[str, Callable[[Session, Mapping[str, str], dict[str, Any]], None]] = {
    "guru": _apply_guru,
    "kelas": _apply_kelas,
    "siswa": _apply_siswa,
    "wali": _apply_wali,
    "jadwal": _apply_jadwal,
}


def import_csv_files(session: Session, files: Mapping[str, bytes]) -> ImportResult:
    """Impor berkas yang tersedia; baris gagal dilaporkan tanpa menggagalkan semua."""

    result = ImportResult()
    state: dict[str, Any] = {}
    for name, required in FILES:
        if name not in files:
            continue
        result.diproses.setdefault(name, 0)
        try:
            rows = _read_rows(files[name], required)
        except ValueError as exc:
            result.gagal.append(ImportIssue(file=name, baris=1, pesan=str(exc)))
            continue
        handler = HANDLERS[name]
        for row_number, row in rows:
            try:
                with session.begin_nested():
                    handler(session, row, state)
            except (ValueError, KeyError, IntegrityError) as exc:
                message = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "Data melanggar aturan unik/relasi."
                )
                result.gagal.append(ImportIssue(file=name, baris=row_number, pesan=message))
            else:
                result.diproses[name] += 1
        session.commit()
    return result
