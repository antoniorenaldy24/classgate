"""Impor CSV data induk dan jadwal."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from classgate_common.codes import random_code
from classgate_common.enums import Peran, StatusSesi
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from classgate_hub.auth.service import create_user
from classgate_hub.models import (
    Guru,
    Jadwal,
    Kelas,
    Pengguna,
    PeranPengguna,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.services.consent import queue_template_delete
from classgate_hub.services.holidays import add_holidays

HARI_KE = {"Senin": 1, "Selasa": 2, "Rabu": 3, "Kamis": 4, "Jumat": 5, "Sabtu": 6, "Minggu": 7}
STAFF_ROLES = frozenset(Peran) - {Peran.SISWA, Peran.WALI_MURID}
WEEKLY_COLUMNS = (
    "kelas_id",
    "hari",
    "jam_ke",
    "mulai",
    "selesai",
    "mapel",
    "guru_id",
    "berlaku_dari",
    "berlaku_sampai",
)
FILES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("guru", ("guru_id", "nama")),
    ("pengguna", ("username", "nama", "peran")),
    ("kelas", ("kelas_id", "nama_rombel", "tahun_ajaran")),
    ("siswa", ("siswa_id", "nisn", "nama", "kelas_id")),
    ("wali", ("wali_id", "nama", "siswa_id")),
    (
        "jadwal",
        ("sesi_id", "kelas_id", "tanggal", "mulai", "selesai", "mapel", "guru_id", "reset_sebelum"),
    ),
    ("libur", ("tanggal", "keterangan")),
)


@dataclass(frozen=True)
class ImportIssue:
    """Satu baris/kondisi yang gagal diimpor."""

    file: str
    baris: int
    pesan: str


@dataclass(frozen=True)
class NewAccount:
    """Akun baru; sandi awal hanya muncul sekali di hasil impor."""

    username: str
    nama: str
    peran: tuple[str, ...]
    sandi_awal: str


@dataclass
class ImportResult:
    """Ringkasan hasil impor per jenis berkas."""

    diproses: dict[str, int] = field(default_factory=dict)
    gagal: list[ImportIssue] = field(default_factory=list)
    akun: list[NewAccount] = field(default_factory=list)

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
        raise ValueError(
            'Berkas harus berencoding UTF-8. Di Excel pilih "CSV UTF-8 (Comma delimited)".'
        ) from exc
    header = text.partition("\n")[0]
    # Excel berbahasa Indonesia menyimpan CSV dengan titik koma.
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if reader.fieldnames is None:
        raise ValueError("CSV kosong atau tanpa header.")
    if "jam_ke" in reader.fieldnames and "sesi_id" in required:
        required = WEEKLY_COLUMNS
    missing = [column for column in required if column not in reader.fieldnames]
    if missing:
        raise ValueError(f"Kolom wajib tidak ada: {', '.join(missing)}.")
    return [
        (index, dict(row))
        for index, row in enumerate(reader, start=2)
        if any((value or "").strip() for value in row.values())
    ]


def _account(session: Session, row: Mapping[str, str], state: dict[str, Any]) -> Pengguna | None:
    """Akun untuk baris ini; None bila username kosong. Sandi akun lama tidak diubah."""

    username = (row.get("username") or "").strip().lower()
    if not username:
        return None
    if re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", username) is None:
        raise ValueError(f"Username tidak valid: {username}.")
    names = [item.strip().upper() for item in re.split(r"[;,|]", _required(row, "peran"))]
    unknown = [item for item in names if item not in {role.value for role in STAFF_ROLES}]
    if unknown:
        raise ValueError(f"Peran tidak dikenal: {', '.join(unknown)}.")
    roles = sorted({Peran(item) for item in names})
    nama = _required(row, "nama")
    user = session.scalar(select(Pengguna).where(Pengguna.username == username))
    if user is not None:
        current = set(
            session.scalars(
                select(PeranPengguna.peran).where(PeranPengguna.pengguna_id == user.id)
            ).all()
        )
        if current & {Peran.SISWA, Peran.WALI_MURID}:
            raise ValueError(f"Username sudah dipakai akun portal: {username}.")
        if current != set(roles):
            raise ValueError(f"Peran {username} berbeda dari akun yang ada; ubah lewat layar Akun.")
        user.nama = nama
        return user
    password = random_code()
    user = create_user(
        session,
        username=username,
        password=password,
        nama=nama,
        roles=roles,
        wajib_ganti_sandi=True,
        commit=False,
    )
    state["akun_baru"] = NewAccount(username, nama, tuple(roles), password)
    return user


def _apply_pengguna(session: Session, row: Mapping[str, str], state: dict[str, Any]) -> None:
    _required(row, "username")
    _account(session, row, state)


def _apply_libur(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    start = date.fromisoformat(_required(row, "tanggal"))
    end = date.fromisoformat((row.get("sampai") or "").strip() or start.isoformat())
    if not start <= end <= start + timedelta(days=60):
        raise ValueError("Rentang libur harus 0 sampai 60 hari.")
    text = _required(row, "keterangan")
    add_holidays(session, {start + timedelta(days=n): text for n in range((end - start).days + 1)})


def _apply_guru(session: Session, row: Mapping[str, str], state: dict[str, Any]) -> None:
    guru_id = _required(row, "guru_id")
    guru = session.get(Guru, guru_id)
    if guru is None:
        guru = Guru(id=guru_id, nama=_required(row, "nama"))
        session.add(guru)
    guru.nama = _required(row, "nama")
    if (row.get("nip") or "").strip():
        guru.nip = row["nip"].strip()
    user = _account(session, row, state)
    if user is not None:
        guru.pengguna_id = user.id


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
    if siswa.kelas_id != kelas_id:
        # Pindah kelas: template di node kelas lama harus dihapus (SSOT §10.3).
        queue_template_delete(session, siswa, "Pindah kelas", actor=None)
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
        session.flush()  # siswa_wali merujuk baris ini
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


def _clock(value: str) -> time:
    try:
        return time.fromisoformat(value.replace(".", ":").zfill(5))
    except ValueError:
        raise ValueError(f"Jam tidak valid: {value}. Contoh: 07:00.") from None


def _apply_weekly(session: Session, row: Mapping[str, str]) -> None:
    """Satu jam pelajaran yang berulang tiap minggu selama masa berlakunya."""

    kelas_id, guru_id = _required(row, "kelas_id"), _required(row, "guru_id")
    if session.get(Kelas, kelas_id) is None:
        raise ValueError(f"Kelas tidak ditemukan: {kelas_id}.")
    if session.get(Guru, guru_id) is None:
        raise ValueError(f"Guru tidak ditemukan: {guru_id}.")
    day = HARI_KE.get(_required(row, "hari").capitalize())
    if day is None:
        raise ValueError(f"Nama hari tidak dikenal: {row['hari']}.")
    lesson = int(_required(row, "jam_ke"))
    start, end = _clock(_required(row, "mulai")), _clock(_required(row, "selesai"))
    first = date.fromisoformat(_required(row, "berlaku_dari"))
    last = date.fromisoformat(_required(row, "berlaku_sampai"))
    if start >= end or first > last:
        raise ValueError("Waktu selesai harus setelah waktu mulai.")
    jadwal_id = f"jdw-{kelas_id}-{day}-{lesson}-{first:%Y%m%d}"
    others = session.scalars(
        select(Jadwal).where(
            Jadwal.kelas_id == kelas_id,
            Jadwal.hari == day,
            Jadwal.id != jadwal_id,
            Jadwal.berlaku_dari <= last,
            Jadwal.berlaku_sampai >= first,
        )
    ).all()
    for other in others:
        if other.jam_ke == lesson and other.berlaku_dari < first:
            other.berlaku_sampai = first - timedelta(days=1)  # digantikan jadwal baru
        elif other.mulai < end and start < other.selesai:
            raise ValueError(f"Bertabrakan dengan {other.mapel} jam ke-{other.jam_ke}.")
    jadwal = session.get(Jadwal, jadwal_id)
    if jadwal is None:
        jadwal = Jadwal(id=jadwal_id, kelas_id=kelas_id, hari=day, jam_ke=lesson)
        jadwal.berlaku_dari = first
        session.add(jadwal)
    jadwal.mulai, jadwal.selesai = start, end
    jadwal.mapel = _required(row, "mapel")
    jadwal.guru_id = guru_id
    reset = (row.get("reset_sebelum") or "").strip()
    jadwal.reset_sebelum = _bool(reset, field_name="reset_sebelum") if reset else lesson == 1
    jadwal.berlaku_sampai = last


def _apply_jadwal(session: Session, row: Mapping[str, str], _: dict[str, Any]) -> None:
    if "jam_ke" in row:
        _apply_weekly(session, row)
        return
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
        session.flush()  # sesi merujuk baris ini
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
    "pengguna": _apply_pengguna,
    "libur": _apply_libur,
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
            state.pop("akun_baru", None)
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
                if "akun_baru" in state:
                    result.akun.append(state["akun_baru"])
        session.commit()
    return result
