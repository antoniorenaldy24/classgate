"""Kartu Dukungan ESS untuk layar W-03 (RPL-15, SSOT §9.7 dan §11.3)."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from classgate_common.enums import LevelEss, Peran, StatusHadir, StatusIzin, StatusSesi
from classgate_common.timeutil import now_wib
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.errors import ApiError
from classgate_hub.ess import StatusKartu, ke_desimal, minggu_iso, semester_untuk
from classgate_hub.ess.service import STATUS_BERMASALAH, TAINTED
from classgate_hub.models import (
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    PengajuanIzin,
    Pengguna,
    Sesi,
    SinyalEss,
    Siswa,
    TindakLanjutEss,
)
from classgate_hub.services.audit import record_audit

WIB = ZoneInfo("Asia/Jakarta")
JUMLAH_MINGGU_GRAFIK = 8
PANJANG_CATATAN_MAKS = 255
LEVEL_WALI_KELAS = frozenset({LevelEss.L1, LevelEss.L2})
LEVEL_GURU_BK = frozenset({LevelEss.L2, LevelEss.L3})


class JenisTindakLanjut(StrEnum):
    """Pilihan tindak lanjut Kartu Dukungan (C300 §8.2, W-03)."""

    SAPAAN = "SAPAAN"
    KOMUNIKASI_WALI = "KOMUNIKASI_WALI"
    KONSELING_BK = "KONSELING_BK"
    TIDAK_PERLU = "TIDAK_PERLU"


@dataclass(frozen=True)
class TindakLanjut:
    """Satu tindak lanjut beserta catatan privatnya."""

    jenis: str
    catatan: str | None
    oleh: str
    pada: datetime


@dataclass(frozen=True)
class KartuDukungan:
    """Ringkasan kartu yang sedang terbuka untuk satu siswa."""

    id: uuid.UUID
    siswa_id: str
    siswa_nama: str
    kelas_id: str
    kelas_nama: str
    minggu_iso: str
    semester: str
    skor: Decimal
    level: LevelEss
    n_efektif: int
    sesi_bermasalah: int
    tindak_lanjut: tuple[TindakLanjut, ...]


@dataclass(frozen=True)
class SkorMinggu:
    """Satu titik grafik skor; ``diperbarui`` salah bila N_efektif < 10."""

    minggu_iso: str
    senin: date
    skor: Decimal
    level: LevelEss
    n_efektif: int
    sesi_bermasalah: int
    diperbarui: bool


@dataclass(frozen=True)
class SesiPerhatian:
    """Sesi ALFA/TERLAMBAT yang ikut dihitung ESS."""

    sesi_id: str
    tanggal: date
    mulai: datetime
    mapel: str
    status_hadir: StatusHadir


@dataclass(frozen=True)
class RincianKartu:
    """Isi lengkap layar W-03."""

    kartu: KartuDukungan
    riwayat: tuple[SkorMinggu, ...]
    sesi: tuple[SesiPerhatian, ...]
    wali_kelas_pembaca: bool


@dataclass(frozen=True)
class AgregatDukungan:
    """Jumlah siswa per level tanpa identitas maupun rincian kelas."""

    per_level: dict[str, int]
    ditahan: int


def _sekarang() -> datetime:
    return now_wib()


def _wib(nilai: datetime) -> datetime:
    if nilai.tzinfo is None:
        return nilai.replace(tzinfo=WIB)
    return nilai.astimezone(WIB)


def _senin(kunci: str) -> date:
    tahun, pekan = kunci.split("-W", 1)
    return date.fromisocalendar(int(tahun), int(pekan), 1)


class KartuDukunganService:
    """Baca kartu sesuai peran dan catat tindak lanjut."""

    def __init__(self, session: Session, *, now: datetime | None = None) -> None:
        self.session = session
        self._now = now or _sekarang()
        self._semester = semester_untuk(self._now.date())

    def _kelas_wali(self, user: CurrentUser) -> set[str]:
        """Kelas yang diampu pengguna sebagai Wali Kelas."""

        if Peran.WALI_KELAS not in user.roles:
            return set()
        return set(
            self.session.scalars(
                select(Kelas.id)
                .join(Guru, Kelas.wali_kelas_id == Guru.id)
                .where(Guru.pengguna_id == user.id)
            ).all()
        )

    def _sinyal_terbaru(self) -> list[tuple[SinyalEss, Siswa, Kelas]]:
        """Sinyal minggu terakhir tiap siswa aktif pada semester berjalan."""

        terakhir = (
            select(SinyalEss.siswa_id, func.max(SinyalEss.minggu_iso).label("minggu_iso"))
            .where(SinyalEss.semester == self._semester)
            .group_by(SinyalEss.siswa_id)
            .subquery()
        )
        rows = self.session.execute(
            select(SinyalEss, Siswa, Kelas)
            .join(
                terakhir,
                and_(
                    SinyalEss.siswa_id == terakhir.c.siswa_id,
                    SinyalEss.minggu_iso == terakhir.c.minggu_iso,
                ),
            )
            .join(Siswa, SinyalEss.siswa_id == Siswa.id)
            .join(Kelas, Siswa.kelas_id == Kelas.id)
            .where(Siswa.aktif.is_(True), SinyalEss.semester == self._semester)
            .order_by(SinyalEss.skor_ewma.desc(), Siswa.nama)
        ).all()
        return [(sinyal, siswa, kelas) for sinyal, siswa, kelas in rows]

    def _terlihat(self, user: CurrentUser) -> list[tuple[SinyalEss, Siswa, Kelas]]:
        """Saring menurut peran: Wali Kelas L1-L2 kelasnya, Guru BK L2-L3."""

        kelas_wali = self._kelas_wali(user)
        guru_bk = Peran.GURU_BK in user.roles
        return [
            (sinyal, siswa, kelas)
            for sinyal, siswa, kelas in self._sinyal_terbaru()
            if (kelas.id in kelas_wali and sinyal.level_ess in LEVEL_WALI_KELAS)
            or (guru_bk and sinyal.level_ess in LEVEL_GURU_BK)
        ]

    def _tindak_lanjut(self, siswa_ids: Iterable[str]) -> dict[str, list[TindakLanjut]]:
        """Tindak lanjut semester ini per siswa, terbaru lebih dulu."""

        hasil: dict[str, list[TindakLanjut]] = {}
        ids = list(siswa_ids)
        if not ids:
            return hasil
        rows = self.session.execute(
            select(SinyalEss.siswa_id, TindakLanjutEss, Pengguna.nama)
            .join(SinyalEss, TindakLanjutEss.sinyal_id == SinyalEss.id)
            .join(Pengguna, TindakLanjutEss.oleh == Pengguna.id)
            .where(SinyalEss.siswa_id.in_(ids), SinyalEss.semester == self._semester)
            .order_by(TindakLanjutEss.pada.desc())
        ).all()
        for siswa_id, item, nama in rows:
            hasil.setdefault(siswa_id, []).append(
                TindakLanjut(
                    jenis=item.jenis, catatan=item.catatan, oleh=nama, pada=_wib(item.pada)
                )
            )
        return hasil

    def daftar(self, user: CurrentUser) -> list[KartuDukungan]:
        """Kartu DIBUKA yang boleh dilihat pengguna, skor tertinggi lebih dulu."""

        terlihat = [
            item for item in self._terlihat(user) if item[0].status_kartu == StatusKartu.DIBUKA
        ]
        tindak = self._tindak_lanjut(siswa.id for _, siswa, _ in terlihat)
        return [
            KartuDukungan(
                id=sinyal.id,
                siswa_id=siswa.id,
                siswa_nama=siswa.nama,
                kelas_id=kelas.id,
                kelas_nama=kelas.nama_rombel,
                minggu_iso=sinyal.minggu_iso,
                semester=sinyal.semester,
                skor=ke_desimal(sinyal.skor_ewma),
                level=sinyal.level_ess,
                n_efektif=sinyal.n_efektif,
                sesi_bermasalah=sinyal.sesi_bermasalah,
                tindak_lanjut=tuple(tindak.get(siswa.id, ())),
            )
            for sinyal, siswa, kelas in terlihat
        ]

    def jumlah_ditahan(self, user: CurrentUser) -> int:
        """Kartu yang belum ditayangkan karena kasus AIG masih TERBUKA."""

        return sum(
            1 for sinyal, _, _ in self._terlihat(user) if sinyal.status_kartu == StatusKartu.DITAHAN
        )

    def agregat(self) -> AgregatDukungan:
        """Agregat anonim untuk Kesiswaan dan Kepala Sekolah."""

        sinyal = [item[0] for item in self._sinyal_terbaru()]
        jumlah = Counter(
            item.level_ess.value for item in sinyal if item.status_kartu != StatusKartu.DITAHAN
        )
        return AgregatDukungan(
            per_level={level.value: jumlah.get(level.value, 0) for level in LevelEss},
            ditahan=sum(1 for item in sinyal if item.status_kartu == StatusKartu.DITAHAN),
        )

    def _kartu(self, user: CurrentUser, kartu_id: uuid.UUID) -> KartuDukungan:
        for kartu in self.daftar(user):
            if kartu.id == kartu_id:
                return kartu
        # Pesan sama untuk kartu tak ada, ditahan, dan di luar kewenangan.
        raise ApiError("KARTU_TIDAK_DITEMUKAN", "Kartu Dukungan tidak ditemukan.", status_code=404)

    def rincian(self, user: CurrentUser, kartu_id: uuid.UUID) -> RincianKartu:
        """Rincian satu kartu yang boleh dilihat pengguna."""

        kartu = self._kartu(user, kartu_id)
        akhir = _senin(kartu.minggu_iso)
        awal = akhir - timedelta(weeks=JUMLAH_MINGGU_GRAFIK - 1)
        riwayat = tuple(
            SkorMinggu(
                minggu_iso=item.minggu_iso,
                senin=_senin(item.minggu_iso),
                skor=ke_desimal(item.skor_ewma),
                level=item.level_ess,
                n_efektif=item.n_efektif,
                sesi_bermasalah=item.sesi_bermasalah,
                diperbarui=item.y is not None,
            )
            for item in self.session.scalars(
                select(SinyalEss)
                .where(
                    SinyalEss.siswa_id == kartu.siswa_id,
                    SinyalEss.semester == kartu.semester,
                    SinyalEss.minggu_iso >= minggu_iso(awal),
                    SinyalEss.minggu_iso <= kartu.minggu_iso,
                )
                .order_by(SinyalEss.minggu_iso)
            ).all()
        )
        return RincianKartu(
            kartu=kartu,
            riwayat=riwayat,
            sesi=self._sesi_perhatian(kartu, {item.minggu_iso for item in riwayat}),
            wali_kelas_pembaca=kartu.kelas_id in self._kelas_wali(user),
        )

    def _sesi_perhatian(self, kartu: KartuDukungan, minggu: set[str]) -> tuple[SesiPerhatian, ...]:
        """Sesi yang dihitung ESS: FINAL, tidak tainted, dan tanpa izin sah."""

        izin = self.session.scalars(
            select(PengajuanIzin).where(
                PengajuanIzin.siswa_id == kartu.siswa_id,
                PengajuanIzin.status_izin == StatusIzin.DISETUJUI,
            )
        ).all()

        def berizin(sesi: Sesi) -> bool:
            return any(
                sesi.id in item.sesi_ids
                if item.sesi_ids
                else item.mulai <= sesi.tanggal <= item.selesai
                for item in izin
            )

        senin = [_senin(item) for item in minggu]
        rows = self.session.execute(
            select(Sesi, KehadiranSesi.status_hadir, Jadwal.mapel)
            .join(KehadiranSesi, KehadiranSesi.sesi_id == Sesi.id)
            .outerjoin(Jadwal, Sesi.jadwal_id == Jadwal.id)
            .where(
                KehadiranSesi.siswa_id == kartu.siswa_id,
                KehadiranSesi.status_hadir.in_(STATUS_BERMASALAH),
                Sesi.kelas_id == kartu.kelas_id,
                Sesi.status_sesi == StatusSesi.FINAL,
                or_(Sesi.cakupan.is_(None), Sesi.cakupan.not_in(TAINTED)),
                Sesi.tanggal >= min(senin),
                Sesi.tanggal <= max(senin) + timedelta(days=6),
            )
            .order_by(Sesi.mulai.desc())
        ).all()
        return tuple(
            SesiPerhatian(
                sesi_id=sesi.id,
                tanggal=sesi.tanggal,
                mulai=_wib(sesi.mulai),
                mapel=mapel or "",
                status_hadir=status,
            )
            for sesi, status, mapel in rows
            if minggu_iso(sesi.tanggal) in minggu and not berizin(sesi)
        )

    def catat_tindak_lanjut(
        self,
        user: CurrentUser,
        kartu_id: uuid.UUID,
        *,
        jenis: JenisTindakLanjut,
        catatan: str | None,
    ) -> TindakLanjut:
        """Simpan tindak lanjut; catatan privat tidak pernah masuk log audit."""

        kartu = self._kartu(user, kartu_id)
        isi = (catatan or "").strip() or None
        if isi is not None and len(isi) > PANJANG_CATATAN_MAKS:
            raise ApiError(
                "CATATAN_TERLALU_PANJANG",
                f"Catatan maksimal {PANJANG_CATATAN_MAKS} karakter.",
                status_code=400,
            )
        item = TindakLanjutEss(
            sinyal_id=kartu.id, jenis=jenis.value, catatan=isi, oleh=user.id, pada=self._now
        )
        self.session.add(item)
        # Log audit bertahan 3 tahun sedangkan ESS dihapus tiap akhir semester:
        # identitas siswa, level, dan isi catatan sengaja tidak dicantumkan.
        record_audit(
            self.session,
            aktor=user.id,
            aksi="TINDAK_LANJUT_ESS",
            objek=f"sinyal_ess:{kartu.id}",
            detail={"jenis": jenis.value},
        )
        self.session.commit()
        return TindakLanjut(jenis=jenis.value, catatan=isi, oleh=user.nama, pada=self._now)
