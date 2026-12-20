"""Uji SC-14: ESS job mingguan, TC-14 dan TC-15."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from classgate_common.enums import (
    Cakupan,
    KategoriIzin,
    KodeAturanAig,
    LevelEss,
    StatusHadir,
    StatusIzin,
    StatusKasus,
    StatusSesi,
    TingkatBukti,
)
from classgate_hub.ess import (
    EssJob,
    StatusKartu,
    hitung_ewma,
    hitung_n_efektif,
    hitung_y,
    minggu_iso,
    semester_untuk,
    tentukan_level,
    tentukan_status_kartu,
)
from classgate_hub.models import (
    Base,
    KasusAig,
    KehadiranSesi,
    Kelas,
    PengajuanIzin,
    Pengguna,
    Sesi,
    SinyalEss,
    Siswa,
    TindakLanjutEss,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[3]
WIB = ZoneInfo("Asia/Jakarta")


@pytest.fixture()
def session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def _seed_student(
    session: Session,
    *,
    siswa_id: str = "sis-0101",
    kelas_id: str = "kls-x1",
    nisn: str = "0099000001",
) -> None:
    if session.get(Kelas, kelas_id) is None:
        session.add(
            Kelas(
                id=kelas_id,
                nama_rombel="X-1",
                tahun_ajaran="2026/2027",
            )
        )
        session.flush()
    if session.get(Siswa, siswa_id) is None:
        session.add(
            Siswa(
                id=siswa_id,
                nisn=nisn,
                nama="Siswa Fiktif",
                kelas_id=kelas_id,
                opt_in=True,
                aktif=True,
            )
        )
        session.flush()


def _add_week_sessions(
    session: Session,
    *,
    prefix: str,
    monday: date,
    statuses: list[StatusHadir | str],
    siswa_id: str = "sis-0101",
    kelas_id: str = "kls-x1",
    cakupan: dict[int, Cakupan] | None = None,
) -> list[str]:
    session_ids: list[str] = []
    cakupan_map = cakupan or {}
    for index, status in enumerate(statuses):
        day = monday + timedelta(days=index // 5)
        slot = index % 5
        start = datetime.combine(day, time(7, 0), tzinfo=WIB) + timedelta(minutes=slot * 90)
        sesi_id = f"ses-{prefix}-{index + 1:02d}"
        session.add(
            Sesi(
                id=sesi_id,
                jadwal_id=f"jdw-{prefix}-{index + 1:02d}",
                kelas_id=kelas_id,
                tanggal=day,
                mulai=start,
                selesai=start + timedelta(minutes=60),
                reset_sebelum=False,
                status_sesi=StatusSesi.FINAL,
                cakupan=cakupan_map.get(index, Cakupan.OK),
            )
        )
        session.add(
            KehadiranSesi(
                sesi_id=sesi_id,
                siswa_id=siswa_id,
                status_hadir=StatusHadir(status),
            )
        )
        session_ids.append(sesi_id)
    session.flush()
    return session_ids


def _add_approved_leave(
    session: Session,
    *,
    siswa_id: str,
    sesi_ids: list[str],
    kategori: KategoriIzin = KategoriIzin.IZIN,
) -> PengajuanIzin:
    tanggal = [
        session.get(Sesi, sesi_id).tanggal  # type: ignore[union-attr]
        for sesi_id in sesi_ids
    ]
    leave = PengajuanIzin(
        siswa_id=siswa_id,
        kategori_izin=kategori,
        mulai=min(tanggal),
        selesai=max(tanggal),
        sesi_ids=sesi_ids,
        status_izin=StatusIzin.DISETUJUI,
        diputuskan_pada=datetime.combine(max(tanggal), time(17, 0), tzinfo=WIB),
    )
    session.add(leave)
    session.flush()
    return leave


def _seed_ess_fixture(session: Session) -> tuple[dict, dict, list[Sesi]]:
    fixtures = ROOT / "contracts" / "fixtures"
    scenario = fixtures / "scenarios" / "ess-4-minggu"
    context = json.loads((scenario / "context.json").read_text(encoding="utf-8"))
    expected = json.loads((scenario / "expected.json").read_text(encoding="utf-8"))
    roster = json.loads((fixtures / "roster.json").read_text(encoding="utf-8"))
    schedule = json.loads((fixtures / "jadwal.json").read_text(encoding="utf-8"))
    templates = {
        (datetime.fromisoformat(item["tanggal"]).isoweekday(), int(item["nomor"])): item
        for item in schedule["sesi"]
    }

    kelas = roster["kelas"]
    session.add(
        Kelas(
            id=kelas["kelas_id"],
            nama_rombel=kelas["nama"],
            tahun_ajaran=kelas["tahun_ajaran"],
            wali_kelas_id=kelas.get("wali_kelas_id"),
        )
    )
    siswa = next(item for item in roster["siswa"] if item["siswa_id"] == "sis-0101")
    session.add(
        Siswa(
            id=siswa["siswa_id"],
            nisn=siswa["nisn"],
            nama=siswa["nama"],
            kelas_id=siswa["kelas_id"],
            opt_in=bool(siswa["opt_in"]),
            aktif=True,
        )
    )

    sesi_rows: list[Sesi] = []
    tanggal_by_sesi: dict[str, date] = {}
    for item in context["sessions"]:
        bagian = item["sesi_id"].split("-")
        tanggal = datetime.strptime(bagian[1], "%Y%m%d").date()
        template = templates[(tanggal.isoweekday(), int(bagian[2]))]
        mulai = datetime.fromisoformat(template["mulai"]).replace(
            year=tanggal.year, month=tanggal.month, day=tanggal.day
        )
        selesai = datetime.fromisoformat(template["selesai"]).replace(
            year=tanggal.year, month=tanggal.month, day=tanggal.day
        )
        sesi = Sesi(
            id=item["sesi_id"],
            jadwal_id=f"jdw-{item['sesi_id']}",
            kelas_id=template["kelas_id"],
            tanggal=tanggal,
            mulai=mulai,
            selesai=selesai,
            reset_sebelum=bool(template["reset_sebelum"]),
            status_sesi=StatusSesi(item["status_sesi"]),
            cakupan=Cakupan(item["cakupan"]),
        )
        session.add(sesi)
        sesi_rows.append(sesi)
        tanggal_by_sesi[sesi.id] = tanggal
    session.flush()

    for item in expected["status_akhir"]:
        session.add(
            KehadiranSesi(
                sesi_id=item["sesi_id"],
                siswa_id=item["siswa_id"],
                status_hadir=StatusHadir(item["status_hadir"]),
                sumber_status=item.get("sumber_status"),
                aal=item.get("aal"),
            )
        )
    for item in context["leaves"]:
        dates = [tanggal_by_sesi[sesi_id] for sesi_id in item["sesi_ids"]]
        session.add(
            PengajuanIzin(
                siswa_id=item["siswa_id"],
                kategori_izin=KategoriIzin(item["kategori_izin"]),
                mulai=min(dates),
                selesai=max(dates),
                sesi_ids=item["sesi_ids"],
                status_izin=StatusIzin(item["status_izin"]),
                diputuskan_pada=datetime.fromisoformat(context["evaluated_at"]),
            )
        )
    session.commit()
    return context, expected, sesi_rows


def test_tc14_skenario_emas_ess_4_minggu(session: Session) -> None:
    """TC-14: empat minggu emas sama sampai 3 desimal dan Kartu dibuka >= L1."""

    _, expected, _ = _seed_ess_fixture(session)
    job = EssJob(session)
    for item in expected["ess"]:
        tahun, pekan = item["minggu_iso"].split("-W")
        tanggal = date.fromisocalendar(int(tahun), int(pekan), 5)
        job.run_week(tanggal)

    rows = list(session.scalars(select(SinyalEss).order_by(SinyalEss.minggu_iso)).all())
    assert len(rows) == len(expected["ess"])
    for row, expected_item in zip(rows, expected["ess"], strict=True):
        assert row.siswa_id == expected_item["siswa_id"]
        assert row.minggu_iso == expected_item["minggu_iso"]
        assert row.n_efektif == expected_item["n_efektif"]
        assert round(float(row.y), 3) == round(expected_item["y"], 3)
        assert round(float(row.skor_ewma), 3) == round(expected_item["skor_ewma"], 3)
        assert row.level_ess == LevelEss(expected_item["level_ess"])
        assert row.status_kartu == StatusKartu.DIBUKA.value
        assert row.semester == semester_untuk(date.fromisocalendar(int(tahun), int(pekan), 5))

    ids_before = {row.minggu_iso: row.id for row in rows}
    first = expected["ess"][0]
    tahun, pekan = first["minggu_iso"].split("-W")
    job.run_week(date.fromisocalendar(int(tahun), int(pekan), 5))
    rows_after = list(session.scalars(select(SinyalEss).order_by(SinyalEss.minggu_iso)).all())
    assert len(rows_after) == len(expected["ess"])
    assert {row.minggu_iso: row.id for row in rows_after} == ids_before


def test_tc15_n_efektif_6_tidak_mengubah_skor(session: Session) -> None:
    """TC-15: N_efektif < 10 tidak memperbarui skor; minggu berikutnya lanjut."""

    _seed_student(session)
    statuses_w1 = [StatusHadir.ALFA] * 4 + [StatusHadir.HADIR] * 6
    _add_week_sessions(
        session,
        prefix="w1",
        monday=date(2027, 1, 4),
        statuses=statuses_w1,
    )
    # Sepuluh sesi FINAL, empat di antaranya tainted: N_efektif = 6.
    _add_week_sessions(
        session,
        prefix="w2",
        monday=date(2027, 1, 11),
        statuses=[StatusHadir.HADIR] * 6 + [StatusHadir.ALFA] * 4,
        cakupan={6: Cakupan.DEGRADED, 7: Cakupan.DEGRADED, 8: Cakupan.DOWN, 9: Cakupan.DOWN},
    )
    _add_week_sessions(
        session,
        prefix="w3",
        monday=date(2027, 1, 18),
        statuses=[StatusHadir.HADIR] * 10,
    )
    session.commit()

    job = EssJob(session)
    job.run_week(date(2027, 1, 8))
    week1 = session.scalar(select(SinyalEss).where(SinyalEss.minggu_iso == "2027-W01"))
    assert week1 is not None
    assert week1.n_efektif == 10
    assert week1.y == Decimal("0.4000")
    assert week1.skor_ewma == Decimal("0.1200")
    assert week1.level_ess == LevelEss.L1
    assert week1.status_kartu == StatusKartu.DIBUKA.value

    job.run_week(date(2027, 1, 15))
    week2 = session.scalar(select(SinyalEss).where(SinyalEss.minggu_iso == "2027-W02"))
    assert week2 is not None
    assert week2.n_efektif == 6
    assert week2.y is None
    assert week2.skor_ewma == week1.skor_ewma
    assert week2.level_ess == LevelEss.L1
    assert week2.status_kartu == StatusKartu.DIBUKA.value

    job.run_week(date(2027, 1, 22))
    week3 = session.scalar(select(SinyalEss).where(SinyalEss.minggu_iso == "2027-W03"))
    assert week3 is not None
    assert week3.n_efektif == 10
    assert week3.y == Decimal("0.0000")
    assert round(float(week3.skor_ewma), 3) == 0.084
    assert week3.level_ess == LevelEss.L0
    assert week3.status_kartu == StatusKartu.DITUTUP.value


def test_tainted_dan_izin_disetujui_keluar_dari_n_efektif(session: Session) -> None:
    """Sesi tainted dan S/I/D disetujui keluar dari penyebut dan pembilang."""

    _seed_student(session)
    statuses = (
        [StatusHadir.ALFA] * 4
        + [StatusHadir.HADIR] * 6
        + [StatusHadir.ALFA, StatusHadir.ALFA]
        + [StatusHadir.ALFA, StatusHadir.IZIN]
    )
    cakupan = {10: Cakupan.DEGRADED, 11: Cakupan.DOWN}
    ids = _add_week_sessions(
        session,
        prefix="mix",
        monday=date(2027, 1, 11),
        statuses=statuses,
        cakupan=cakupan,
    )
    # Satu sesi tainted juga dicakup izin: tidak boleh mengurangi dua kali.
    _add_approved_leave(session, siswa_id="sis-0101", sesi_ids=[ids[10], ids[12]])
    _add_approved_leave(
        session,
        siswa_id="sis-0101",
        sesi_ids=[ids[13]],
        kategori=KategoriIzin.SAKIT,
    )
    session.commit()

    rows = EssJob(session).run_week(date(2027, 1, 15))
    assert len(rows) == 1
    row = rows[0]
    assert row.n_efektif == 10
    assert row.sesi_bermasalah == 4
    assert row.y == Decimal("0.4000")
    assert row.skor_ewma == Decimal("0.1200")
    assert row.level_ess == LevelEss.L1


def test_kartu_ditahan_aig_terbuka_lalu_dibuka_dan_ditutup(session: Session) -> None:
    """Kartu DITAHAN selama AIG TERBUKA minggu itu, lalu dibuka/ditutup."""

    _seed_student(session)
    first_week = _add_week_sessions(
        session,
        prefix="card-w1",
        monday=date(2027, 1, 11),
        statuses=[StatusHadir.ALFA] * 4 + [StatusHadir.HADIR] * 6,
    )
    session.add(
        KasusAig(
            id="kasus-uji-1",
            sesi_id=first_week[0],
            siswa_id="sis-0101",
            kode_aturan_aig=KodeAturanAig.SPOT_MISMATCH,
            tingkat_bukti=TingkatBukti.HARD,
            status_kasus=StatusKasus.TERBUKA,
            dibuka_pada=datetime(2027, 1, 12, 9, 0, tzinfo=WIB),
        )
    )
    session.commit()

    job = EssJob(session)
    held = job.run_week(date(2027, 1, 15))[0]
    assert held.level_ess == LevelEss.L1
    assert held.status_kartu == StatusKartu.DITAHAN.value
    held_id = held.id

    kasus = session.get(KasusAig, "kasus-uji-1")
    assert kasus is not None
    kasus.status_kasus = StatusKasus.DIKONFIRMASI_IZIN
    session.commit()
    reopened = job.run_week(date(2027, 1, 15))[0]
    assert reopened.id == held_id
    assert reopened.status_kartu == StatusKartu.DIBUKA.value

    _add_week_sessions(
        session,
        prefix="card-w2",
        monday=date(2027, 1, 18),
        statuses=[StatusHadir.HADIR] * 10,
    )
    session.commit()
    closed = job.run_week(date(2027, 1, 22))[0]
    assert closed.level_ess == LevelEss.L0
    assert closed.status_kartu == StatusKartu.DITUTUP.value


def test_hapus_akhir_semester_menghapus_sinyal_dan_tindak_lanjut(session: Session) -> None:
    """Job akhir semester menghapus sinyal_ess dan tindak_lanjut_ess semester itu."""

    _seed_student(session)
    siswa = session.get(Siswa, "sis-0101")
    assert siswa is not None
    user = Pengguna(
        id=uuid.uuid4(),
        username="guru-fiktif",
        nama="Guru Fiktif",
        hash_sandi="bukan-rahasia",
    )
    session.add(user)
    signal_a = SinyalEss(
        siswa_id=siswa.id,
        minggu_iso="2026-W48",
        semester="2026/2027-1",
        n_efektif=20,
        sesi_bermasalah=7,
        y=Decimal("0.3500"),
        skor_ewma=Decimal("0.1050"),
        level_ess=LevelEss.L1,
        status_kartu=StatusKartu.DIBUKA.value,
    )
    signal_b = SinyalEss(
        siswa_id=siswa.id,
        minggu_iso="2027-W02",
        semester="2026/2027-2",
        n_efektif=20,
        sesi_bermasalah=7,
        y=Decimal("0.3500"),
        skor_ewma=Decimal("0.1050"),
        level_ess=LevelEss.L1,
        status_kartu=StatusKartu.DIBUKA.value,
    )
    session.add_all([signal_a, signal_b])
    session.flush()
    session.add_all(
        [
            TindakLanjutEss(
                sinyal_id=signal_a.id,
                jenis="HUBUNGI_WALI",
                catatan="Semester lama",
                oleh=user.id,
                pada=datetime(2026, 12, 1, 9, 0, tzinfo=WIB),
            ),
            TindakLanjutEss(
                sinyal_id=signal_b.id,
                jenis="HUBUNGI_WALI",
                catatan="Semester baru",
                oleh=user.id,
                pada=datetime(2027, 1, 18, 9, 0, tzinfo=WIB),
            ),
        ]
    )
    session.commit()

    deleted = EssJob(session).delete_semester("2026/2027-1")
    assert deleted == 1
    remaining_signals = list(session.scalars(select(SinyalEss)).all())
    assert [item.semester for item in remaining_signals] == ["2026/2027-2"]
    follows = list(session.scalars(select(TindakLanjutEss)).all())
    assert [item.catatan for item in follows] == ["Semester baru"]


def test_aturan_murni_ess() -> None:
    """Ambang level, EWMA, Y, dan status kartu sesuai SSOT §9.7."""

    assert hitung_n_efektif(25, 5, 5) == 15
    assert hitung_n_efektif(5, 4, 3) == 0
    assert hitung_y(9, 6) is None
    assert hitung_y(9, 20) == Decimal("0.45")
    assert hitung_ewma(Decimal("0.45"), Decimal("0.105")) == Decimal("0.2085")
    assert tentukan_level(Decimal("0.0999")) == LevelEss.L0
    assert tentukan_level(Decimal("0.10")) == LevelEss.L1
    assert tentukan_level(Decimal("0.20")) == LevelEss.L2
    assert tentukan_level(Decimal("0.35")) == LevelEss.L3
    assert tentukan_status_kartu(LevelEss.L0, True) == StatusKartu.DITUTUP
    assert tentukan_status_kartu(LevelEss.L1, True) == StatusKartu.DITAHAN
    assert tentukan_status_kartu(LevelEss.L3, False) == StatusKartu.DIBUKA
    assert minggu_iso(date(2027, 1, 11)) == "2027-W02"
    assert semester_untuk(date(2027, 1, 11)) == "2026/2027-2"
    assert semester_untuk(date(2026, 7, 13)) == "2026/2027-1"
