"""Job ESS mingguan: N_efektif, EWMA, level, dan Kartu Dukungan (SSOT §9.7)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from classgate_common.enums import (
    Cakupan,
    KategoriIzin,
    LevelEss,
    StatusHadir,
    StatusIzin,
    StatusKasus,
    StatusSesi,
)
from classgate_common.timeutil import now_wib
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from classgate_hub.ess.models import StatusKartu
from classgate_hub.ess.rules import (
    bulatkan_skor,
    hitung_ewma,
    hitung_n_efektif,
    hitung_y,
    ke_desimal,
    tentukan_level,
    tentukan_status_kartu,
)
from classgate_hub.models import (
    KasusAig,
    KehadiranSesi,
    PengajuanIzin,
    Sesi,
    SinyalEss,
    Siswa,
    TindakLanjutEss,
)

WIB = ZoneInfo("Asia/Jakarta")
TAINTED = frozenset({Cakupan.DEGRADED, Cakupan.DOWN})
STATUS_IZIN_SAH = frozenset({StatusHadir.SAKIT, StatusHadir.IZIN, StatusHadir.DISPENSASI})
STATUS_BERMASALAH = frozenset({StatusHadir.ALFA, StatusHadir.TERLAMBAT})


def _lokal(nilai: datetime) -> datetime:
    if nilai.tzinfo is None:
        return nilai.replace(tzinfo=WIB)
    return nilai.astimezone(WIB)


def minggu_iso(tanggal: date) -> str:
    """Kunci minggu ISO, misalnya ``2027-W02``."""

    iso = tanggal.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def rentang_minggu(tanggal: date) -> tuple[date, date]:
    """Senin dan Minggu untuk minggu ISO tanggal tersebut."""

    iso = tanggal.isocalendar()
    senin = date.fromisocalendar(iso.year, iso.week, 1)
    return senin, senin + timedelta(days=6)


def semester_untuk(tanggal: date) -> str:
    """Semester akademik: Jul–Des = -1, Jan–Jun = -2."""

    if tanggal.month >= 7:
        return f"{tanggal.year}/{tanggal.year + 1}-1"
    return f"{tanggal.year - 1}/{tanggal.year}-2"


def _urutan_minggu(kunci: str) -> tuple[int, int] | None:
    try:
        tahun, pekan = kunci.split("-W", 1)
        return int(tahun), int(pekan)
    except (AttributeError, ValueError):
        return None


def _tanggal_target(tanggal: date | datetime | str | None, fallback: date) -> date:
    if tanggal is None:
        return fallback
    if isinstance(tanggal, datetime):
        return _lokal(tanggal).date()
    if isinstance(tanggal, date):
        return tanggal
    teks = tanggal.strip()
    if "-W" in teks:
        try:
            tahun, pekan = teks.split("-W", 1)
            return date.fromisocalendar(int(tahun), int(pekan), 1)
        except ValueError as exc:
            raise ValueError(f"Minggu ISO tidak valid: {tanggal}") from exc
    try:
        return date.fromisoformat(teks)
    except ValueError as exc:
        raise ValueError(f"Tanggal tidak valid: {tanggal}") from exc


class EssJob:
    """Hitung dan simpan sinyal ESS mingguan untuk semua siswa aktif."""

    def __init__(self, session: Session, *, now: datetime | None = None) -> None:
        self.session = session
        self._now = _lokal(now) if now is not None else now_wib()

    def _sesi_minggu(
        self,
        *,
        monday: date,
        sunday: date,
        class_ids: set[str],
    ) -> list[Sesi]:
        if not class_ids:
            return []
        return list(
            self.session.scalars(
                select(Sesi)
                .where(
                    Sesi.kelas_id.in_(class_ids),
                    Sesi.tanggal >= monday,
                    Sesi.tanggal <= sunday,
                    Sesi.status_sesi == StatusSesi.FINAL,
                )
                .order_by(Sesi.mulai, Sesi.id)
            ).all()
        )

    def _izin_disetujui(
        self,
        student_ids: list[str],
    ) -> dict[str, list[PengajuanIzin]]:
        result: dict[str, list[PengajuanIzin]] = defaultdict(list)
        if not student_ids:
            return result
        leaves = self.session.scalars(
            select(PengajuanIzin).where(
                PengajuanIzin.siswa_id.in_(student_ids),
                PengajuanIzin.status_izin == StatusIzin.DISETUJUI,
                PengajuanIzin.kategori_izin.in_(list(KategoriIzin)),
            )
        ).all()
        for leave in leaves:
            result[leave.siswa_id].append(leave)
        return result

    def _aig_terbuka_minggu(
        self,
        *,
        student_ids: list[str],
        monday: date,
        sunday: date,
        sesi_minggu: dict[str, Sesi],
    ) -> set[str]:
        if not student_ids:
            return set()
        cases = list(
            self.session.scalars(
                select(KasusAig).where(
                    KasusAig.siswa_id.in_(student_ids),
                    KasusAig.status_kasus == StatusKasus.TERBUKA,
                )
            ).all()
        )
        sesi_kasus = {case.sesi_id for case in cases if case.sesi_id is not None}
        missing = {sesi_id for sesi_id in sesi_kasus if sesi_id not in sesi_minggu}
        sesi_tambahan: dict[str, Sesi] = {}
        if missing:
            sesi_tambahan = {
                sesi.id: sesi
                for sesi in self.session.scalars(select(Sesi).where(Sesi.id.in_(missing))).all()
            }
        hasil: set[str] = set()
        for case in cases:
            if case.siswa_id is None:
                continue
            if case.dibuka_pada is not None:
                dibuka = _lokal(case.dibuka_pada).date()
                if monday <= dibuka <= sunday:
                    hasil.add(case.siswa_id)
                    continue
            if case.sesi_id is not None:
                sesi = sesi_minggu.get(case.sesi_id) or sesi_tambahan.get(case.sesi_id)
                if sesi is not None and monday <= sesi.tanggal <= sunday:
                    hasil.add(case.siswa_id)
        return hasil

    def run_week(
        self,
        tanggal: date | datetime | str | None = None,
        *,
        semester: str | None = None,
    ) -> list[SinyalEss]:
        """Jalankan ESS untuk minggu ISO yang memuat ``tanggal`` (idempoten)."""

        target = _tanggal_target(tanggal, self._now.date())
        monday, sunday = rentang_minggu(target)
        kunci_minggu = minggu_iso(target)
        nilai_semester = semester or semester_untuk(target)

        students = list(
            self.session.scalars(
                select(Siswa).where(Siswa.aktif.is_(True)).order_by(Siswa.id)
            ).all()
        )
        if not students:
            return []
        student_ids = [student.id for student in students]
        class_ids = {student.kelas_id for student in students}

        sesi_list = self._sesi_minggu(
            monday=monday,
            sunday=sunday,
            class_ids=class_ids,
        )
        sesi_by_class: dict[str, list[Sesi]] = defaultdict(list)
        sesi_minggu: dict[str, Sesi] = {}
        for sesi in sesi_list:
            sesi_by_class[sesi.kelas_id].append(sesi)
            sesi_minggu[sesi.id] = sesi
        sesi_ids = list(sesi_minggu)

        status_by_student: dict[str, dict[str, KehadiranSesi]] = defaultdict(dict)
        if sesi_ids:
            rows = self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id.in_(sesi_ids),
                    KehadiranSesi.siswa_id.in_(student_ids),
                )
            ).all()
            for row in rows:
                status_by_student[row.siswa_id][row.sesi_id] = row

        izin_by_student = self._izin_disetujui(student_ids)
        aig_terbuka = self._aig_terbuka_minggu(
            student_ids=student_ids,
            monday=monday,
            sunday=sunday,
            sesi_minggu=sesi_minggu,
        )

        sinyal_list = list(
            self.session.scalars(select(SinyalEss).where(SinyalEss.siswa_id.in_(student_ids))).all()
        )
        sinyal_by_student: dict[str, list[SinyalEss]] = defaultdict(list)
        sinyal_minggu_ini: dict[str, SinyalEss] = {}
        for sinyal in sinyal_list:
            sinyal_by_student[sinyal.siswa_id].append(sinyal)
            if sinyal.minggu_iso == kunci_minggu:
                sinyal_minggu_ini[sinyal.siswa_id] = sinyal

        urutan_target = _urutan_minggu(kunci_minggu)
        hasil: list[SinyalEss] = []

        for student in students:
            sesi_siswa = sesi_by_class.get(student.kelas_id, [])
            id_siswa = {sesi.id for sesi in sesi_siswa}
            id_tainted = {sesi.id for sesi in sesi_siswa if sesi.cakupan in TAINTED}

            id_izin: set[str] = set()
            for leave in izin_by_student.get(student.id, []):
                if leave.sesi_ids:
                    id_izin.update(str(sesi_id) for sesi_id in leave.sesi_ids)
                else:
                    id_izin.update(
                        sesi.id
                        for sesi in sesi_siswa
                        if leave.mulai <= sesi.tanggal <= leave.selesai
                    )
            status_siswa = status_by_student.get(student.id, {})
            id_izin.update(
                sesi_id
                for sesi_id in id_siswa
                if sesi_id in status_siswa and status_siswa[sesi_id].status_hadir in STATUS_IZIN_SAH
            )
            id_izin &= id_siswa

            id_efektif = id_siswa - id_tainted - id_izin
            n_efektif = hitung_n_efektif(
                len(id_siswa),
                len(id_tainted),
                len(id_izin - id_tainted),
            )
            sesi_bermasalah = sum(
                1
                for sesi_id in id_efektif
                if sesi_id in status_siswa
                and status_siswa[sesi_id].status_hadir in STATUS_BERMASALAH
            )
            y = hitung_y(sesi_bermasalah, n_efektif)

            skor_sebelumnya = Decimal("0")
            urutan_sebelumnya: tuple[int, int] | None = None
            for sinyal in sinyal_by_student.get(student.id, []):
                if sinyal.minggu_iso == kunci_minggu:
                    continue
                if sinyal.semester != nilai_semester:
                    continue
                urutan = _urutan_minggu(sinyal.minggu_iso)
                if urutan_target is None or urutan is None or urutan >= urutan_target:
                    continue
                if urutan_sebelumnya is None or urutan > urutan_sebelumnya:
                    urutan_sebelumnya = urutan
                    skor_sebelumnya = ke_desimal(sinyal.skor_ewma)

            skor_baru = skor_sebelumnya if y is None else hitung_ewma(y, skor_sebelumnya)
            level = tentukan_level(skor_baru)
            status_kartu = tentukan_status_kartu(level, student.id in aig_terbuka)

            sinyal = sinyal_minggu_ini.get(student.id)
            if sinyal is None:
                sinyal = SinyalEss(
                    siswa_id=student.id,
                    minggu_iso=kunci_minggu,
                    semester=nilai_semester,
                    n_efektif=n_efektif,
                    sesi_bermasalah=sesi_bermasalah,
                    y=None,
                    skor_ewma=Decimal("0"),
                    level_ess=LevelEss.L0,
                    status_kartu=StatusKartu.DITUTUP.value,
                )
                self.session.add(sinyal)
                sinyal_minggu_ini[student.id] = sinyal
            else:
                sinyal.semester = nilai_semester

            sinyal.n_efektif = n_efektif
            sinyal.sesi_bermasalah = sesi_bermasalah
            sinyal.y = bulatkan_skor(y) if y is not None else None
            sinyal.skor_ewma = bulatkan_skor(skor_baru)
            sinyal.level_ess = level
            sinyal.status_kartu = status_kartu.value
            hasil.append(sinyal)

        self.session.commit()
        return hasil

    def delete_semester(self, semester: str) -> int:
        """Hapus sinyal ESS dan tindak lanjut semester; kembalikan jumlah sinyal."""

        sinyal_ids = list(
            self.session.scalars(select(SinyalEss.id).where(SinyalEss.semester == semester)).all()
        )
        if not sinyal_ids:
            return 0
        self.session.execute(
            delete(TindakLanjutEss).where(TindakLanjutEss.sinyal_id.in_(sinyal_ids))
        )
        result = self.session.execute(delete(SinyalEss).where(SinyalEss.id.in_(sinyal_ids)))
        self.session.commit()
        return int(result.rowcount or 0)
