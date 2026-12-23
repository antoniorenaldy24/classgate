"""Rekap kehadiran satu kelas untuk rentang tanggal.

Pemilik: RPL — RPL-13.
Rujukan: SSOT §8.8, §9.10; C200 CLG-F-11 dan UC-10.

Hanya sesi FINAL yang dihitung, yaitu yang daftar hadirnya sudah disahkan guru.
Kolom mengikuti C200 sampai contoh jurnal mitra (IT-08) tersedia.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from classgate_common.enums import Peran, StatusHadir, StatusSesi
from classgate_common.timeutil import WIB, now_wib
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.errors import ApiError
from classgate_hub.models import Guru, Jadwal, KehadiranSesi, Kelas, Sesi, Siswa
from classgate_hub.services.audit import record_audit

MAX_DAYS: Final = 190
"""Satu semester."""
SEMUA_KELAS: Final = {Peran.KESISWAAN, Peran.KEPSEK, Peran.GURU_BK}
HARI: Final = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
KOLOM: Final = (
    (StatusHadir.HADIR, "Hadir"),
    (StatusHadir.TERLAMBAT, "Terlambat"),
    (StatusHadir.SAKIT, "Sakit"),
    (StatusHadir.IZIN, "Izin"),
    (StatusHadir.DISPENSASI, "Dispensasi"),
    (StatusHadir.ALFA, "Alfa"),
    (StatusHadir.BELUM_DIKETAHUI, "Belum tercatat"),
)


@dataclass(frozen=True)
class Counts:
    """Jumlah per kolom; total selalu sama dengan banyaknya catatan."""

    values: tuple[int, ...]

    @property
    def total(self) -> int:
        return sum(self.values)

    @property
    def percent(self) -> float | None:
        """Hadir dan terlambat terhadap catatan yang diketahui statusnya."""

        known = self.total - self.values[-1]
        return round(100 * (self.values[0] + self.values[1]) / known, 1) if known else None


@dataclass(frozen=True)
class StudentRow:
    nisn: str
    nama: str
    counts: Counts


@dataclass(frozen=True)
class SessionRow:
    tanggal: date
    jam: str
    mapel: str
    guru: str
    counts: Counts
    keterangan: str

    @property
    def hari(self) -> str:
        return HARI[self.tanggal.weekday()]


@dataclass(frozen=True)
class Report:
    kelas: str
    tahun_ajaran: str
    wali_kelas: str
    mapel: str
    """Kosong bila memuat semua mata pelajaran."""
    dari: date
    sampai: date
    dibuat: datetime
    siswa: list[StudentRow]
    sesi: list[SessionRow]
    total: Counts
    belum_final: int

    @property
    def harian(self) -> list[tuple[date, float]]:
        """Persentase hadir per tanggal untuk grafik."""

        days: dict[date, list[int]] = {}
        for row in self.sesi:
            values = days.setdefault(row.tanggal, [0] * len(KOLOM))
            for index, value in enumerate(row.counts.values):
                values[index] += value
        percents = ((day, Counts(tuple(values)).percent) for day, values in days.items())
        return [(day, value) for day, value in percents if value is not None]


def _column(status: StatusHadir) -> StatusHadir:
    return StatusHadir.BELUM_DIKETAHUI if status == StatusHadir.T1_KONFIRMASI else status


def _counts(counter: Counter[StatusHadir]) -> Counts:
    return Counts(tuple(counter[status] for status, _ in KOLOM))


def _clock(value: datetime) -> str:
    moment = value if value.tzinfo is not None else value.replace(tzinfo=WIB)
    return moment.astimezone(WIB).strftime("%H.%M")


class ReportService:
    """Menyusun rekap sesuai hak pengguna."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _guru_id(self, user: CurrentUser) -> str | None:
        return self.session.scalar(select(Guru.id).where(Guru.pengguna_id == user.id))

    def classes(self, user: CurrentUser) -> list[Kelas]:
        """Kelas yang boleh direkap pengguna."""

        query = select(Kelas).order_by(Kelas.nama_rombel)
        if not SEMUA_KELAS & set(user.roles):
            guru_id = self._guru_id(user)
            taught = select(Jadwal.kelas_id).where(Jadwal.guru_id == guru_id)
            query = query.where((Kelas.wali_kelas_id == guru_id) | Kelas.id.in_(taught))
        return list(self.session.scalars(query))

    def build(self, user: CurrentUser, kelas_id: str, dari: date, sampai: date) -> Report:
        """Rekap satu kelas; guru mapel hanya mendapat sesi yang diajarnya."""

        if sampai < dari:
            raise ApiError(
                "RENTANG_TIDAK_VALID", "Tanggal akhir mendahului tanggal awal.", status_code=422
            )
        if sampai - dari > timedelta(days=MAX_DAYS):
            raise ApiError(
                "RENTANG_TIDAK_VALID", "Rentang paling panjang satu semester.", status_code=422
            )
        kelas = next((item for item in self.classes(user) if item.id == kelas_id), None)
        if kelas is None:
            record_audit(
                self.session,
                aktor=user.id,
                aksi="LAPORAN_DITOLAK",
                objek=f"kelas:{kelas_id[:64]}",
                detail={},
            )
            self.session.commit()
            raise ApiError("FORBIDDEN", "Anda tidak berwenang merekap kelas ini.", status_code=403)
        query = (
            select(Sesi, Jadwal, Guru.nama)
            .join(Jadwal, Sesi.jadwal_id == Jadwal.id)
            .join(Guru, Jadwal.guru_id == Guru.id)
            .where(
                Sesi.kelas_id == kelas.id,
                Sesi.tanggal.between(dari, sampai),
                Sesi.status_sesi != StatusSesi.DIBATALKAN,
            )
            .order_by(Sesi.mulai)
        )
        guru_id = self._guru_id(user)
        own_only = not SEMUA_KELAS & set(user.roles) and kelas.wali_kelas_id != guru_id
        if own_only:
            query = query.where(Jadwal.guru_id == guru_id)
        sessions = self.session.execute(query).all()
        final = [row for row in sessions if row[0].status_sesi == StatusSesi.FINAL]
        now = now_wib()
        report = Report(
            kelas=kelas.nama_rombel,
            tahun_ajaran=kelas.tahun_ajaran,
            wali_kelas=self._teacher_name(kelas.wali_kelas_id),
            mapel=", ".join(sorted({jadwal.mapel for _, jadwal, _ in final})) if own_only else "",
            dari=dari,
            sampai=sampai,
            dibuat=now,
            belum_final=sum(
                row[0].status_sesi != StatusSesi.FINAL and row[0].tanggal <= now.date()
                for row in sessions
            ),
            **self._tables(final),
        )
        if not report.sesi:
            raise ApiError(
                "LAPORAN_KOSONG",
                "Tidak ada catatan kehadiran pada rentang tanggal yang dipilih.",
                status_code=404,
            )
        return report

    def _teacher_name(self, guru_id: str | None) -> str:
        guru = self.session.get(Guru, guru_id) if guru_id else None
        return guru.nama if guru else ""

    def _tables(self, final: list) -> dict:  # type: ignore[type-arg]
        ids = [sesi.id for sesi, _, _ in final]
        records = self.session.execute(
            select(KehadiranSesi.sesi_id, KehadiranSesi.status_hadir, Siswa)
            .join(Siswa, KehadiranSesi.siswa_id == Siswa.id)
            .where(KehadiranSesi.sesi_id.in_(ids))
            .order_by(Siswa.nama, Siswa.id)
        ).all()
        students: dict[str, tuple[Siswa, Counter[StatusHadir]]] = {}
        per_session: dict[str, Counter[StatusHadir]] = {}
        absent: dict[str, dict[StatusHadir, list[str]]] = {}
        for sesi_id, status, siswa in records:
            column = _column(status)
            students.setdefault(siswa.id, (siswa, Counter()))[1][column] += 1
            per_session.setdefault(sesi_id, Counter())[column] += 1
            if column != StatusHadir.HADIR:
                absent.setdefault(sesi_id, {}).setdefault(column, []).append(siswa.nama)
        total: Counter[StatusHadir] = sum(per_session.values(), Counter())
        return {
            "siswa": [
                StudentRow(siswa.nisn, siswa.nama, _counts(counter))
                for siswa, counter in students.values()
            ],
            "sesi": [
                SessionRow(
                    tanggal=sesi.tanggal,
                    jam=f"{_clock(sesi.mulai)}–{_clock(sesi.selesai)}",
                    mapel=jadwal.mapel,
                    guru=guru,
                    counts=_counts(per_session[sesi.id]),
                    keterangan="; ".join(
                        f"{label}: {', '.join(names)}"
                        for status, label in KOLOM
                        if (names := absent.get(sesi.id, {}).get(status))
                    ),
                )
                for sesi, jadwal, guru in final
                if sesi.id in per_session
            ],
            "total": _counts(total),
        }
