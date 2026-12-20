"""Uji RPL-06 StatusDeriver dan skenario emas J-03."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from classgate_common.enums import (
    Aal,
    KategoriIzin,
    StatusHadir,
    StatusIzin,
    StatusSesi,
    SumberStatus,
)
from classgate_hub.deriver import (
    DetectedInput,
    LeaveInput,
    OverrideInput,
    SessionInput,
    StatusDeriver,
    StudentInput,
    derive_statuses,
)
from classgate_hub.models import (
    Base,
    EventNode,
    KehadiranSesi,
    Kelas,
    KoreksiKehadiran,
    Sesi,
    Siswa,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "contracts" / "fixtures"
SCENARIOS = FIXTURES / "scenarios"


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _statuses(
    *,
    students: list[StudentInput],
    sessions: list[SessionInput],
    events: list[DetectedInput] | None = None,
    leaves: list[LeaveInput] | None = None,
    overrides: list[OverrideInput] | None = None,
) -> list:
    return derive_statuses(
        students=students,
        sessions=sessions,
        events=events or [],
        leaves=leaves or [],
        overrides=overrides or [],
    )


def _one_statuses(
    session: SessionInput,
    event_times: list[datetime],
    *,
    opt_in: bool = True,
    overrides: list[OverrideInput] | None = None,
) -> list[dict[str, str]]:
    student = StudentInput("sis-uji", "kls-uji", opt_in)
    events = [
        DetectedInput(
            event_id=f"evt-{index}",
            siswa_id="sis-uji",
            ts=when,
            waktu_lintas=when,
            skor_match=0.8,
            skor_pad=0.9,
        )
        for index, when in enumerate(event_times)
    ]
    return [
        item.to_dict()
        for item in _statuses(
            students=[student],
            sessions=[session],
            events=events,
            overrides=overrides,
        )
    ]


def _session(
    sesi_id: str,
    start: datetime,
    end: datetime,
    *,
    reset: bool = False,
    status: StatusSesi = StatusSesi.BERJALAN,
) -> SessionInput:
    return SessionInput(sesi_id, "kls-uji", start, end, reset, status)


def _load_scenario(slug: str) -> tuple[dict, dict, dict, list[StudentInput], list[SessionInput]]:
    context = json.loads((SCENARIOS / slug / "context.json").read_text(encoding="utf-8"))
    event_doc = json.loads((SCENARIOS / slug / "events.json").read_text(encoding="utf-8"))
    expected = json.loads((SCENARIOS / slug / "expected.json").read_text(encoding="utf-8"))
    roster = json.loads((FIXTURES / "roster.json").read_text(encoding="utf-8"))["siswa"]
    schedule = {
        item["sesi_id"]: item
        for item in json.loads((FIXTURES / "jadwal.json").read_text(encoding="utf-8"))["sesi"]
    }
    templates = {
        (datetime.fromisoformat(item["tanggal"]).isoweekday(), int(item["nomor"])): item
        for item in schedule.values()
    }
    students = [
        StudentInput(item["siswa_id"], item["kelas_id"], bool(item["opt_in"])) for item in roster
    ]
    sessions: list[SessionInput] = []
    for item in context["sessions"]:
        sesi_id = item["sesi_id"]
        if sesi_id in schedule:
            source = schedule[sesi_id]
            target_date = None
        else:
            parts = sesi_id.rsplit("-", 1)
            target_date = datetime.strptime(parts[0], "ses-%Y%m%d").date()
            source = templates[(target_date.isoweekday(), int(parts[1]))]
        start = datetime.fromisoformat(source["mulai"])
        end = datetime.fromisoformat(source["selesai"])
        if target_date is not None:
            start = start.replace(
                year=target_date.year, month=target_date.month, day=target_date.day
            )
            end = end.replace(
                year=target_date.year,
                month=target_date.month,
                day=target_date.day,
            )
        sessions.append(
            SessionInput(
                sesi_id=sesi_id,
                kelas_id=source["kelas_id"],
                mulai=start,
                selesai=end,
                reset_sebelum=bool(source["reset_sebelum"]),
                status_sesi=StatusSesi(item["status_sesi"]),
                terverifikasi_pada=_dt(item.get("terverifikasi_pada")),
            )
        )
    return context, event_doc, expected, students, sessions


def _scenario_events(event_doc: dict) -> list[DetectedInput]:
    events: list[DetectedInput] = []
    for item in event_doc["events"]:
        if item["type"] != "DETECTED":
            continue
        payload = item["payload"]
        events.append(
            DetectedInput(
                event_id=item["event_id"],
                siswa_id=payload["siswa_id"],
                ts=datetime.fromisoformat(item["ts"]),
                waktu_lintas=datetime.fromisoformat(payload["waktu_lintas"]),
                clock_suspect=bool(item["clock_suspect"]),
                skor_match=payload.get("skor_match"),
                skor_pad=payload.get("skor_pad"),
            )
        )
    return events


def _scenario_leaves(context: dict) -> list[LeaveInput]:
    return [
        LeaveInput(
            siswa_id=item["siswa_id"],
            kategori_izin=KategoriIzin(item["kategori_izin"]),
            status_izin=StatusIzin(item["status_izin"]),
            sesi_ids=tuple(item["sesi_ids"]),
            diputuskan_pada=_dt(item.get("diputuskan_pada")),
        )
        for item in context.get("leaves", [])
    ]


def _scenario_overrides(context: dict) -> list[OverrideInput]:
    sessions = {item["sesi_id"]: item for item in context["sessions"]}
    overrides: list[OverrideInput] = []
    for verification in context.get("verifications", []):
        at = _dt(verification.get("terverifikasi_pada"))
        if at is None:
            at = _dt(sessions.get(verification["sesi_id"], {}).get("terverifikasi_pada"))
        for siswa_id in verification.get("alfa_eksplisit", []):
            overrides.append(
                OverrideInput(
                    siswa_id=siswa_id,
                    sesi_id=verification["sesi_id"],
                    status_hadir=StatusHadir.ALFA,
                    sumber_status=SumberStatus.MANUAL,
                    aal=Aal.AAL1,
                    pada=at,
                )
            )
        for audit in verification.get("audit", []):
            if audit.get("ada") is False:
                overrides.append(
                    OverrideInput(
                        siswa_id=audit["siswa_id"],
                        sesi_id=verification["sesi_id"],
                        status_hadir=StatusHadir.BELUM_DIKETAHUI,
                        pada=at,
                    )
                )
        for confirmation in verification.get("konfirmasi", []):
            status = StatusHadir.HADIR if confirmation.get("hadir") else StatusHadir.BELUM_DIKETAHUI
            overrides.append(
                OverrideInput(
                    siswa_id=confirmation["siswa_id"],
                    sesi_id=verification["sesi_id"],
                    status_hadir=status,
                    sumber_status=SumberStatus.MANUAL if confirmation.get("hadir") else None,
                    aal=Aal.AAL1 if confirmation.get("hadir") else None,
                    pada=at,
                )
            )
        for correction in verification.get("koreksi", []):
            status = StatusHadir(correction["status_hadir"])
            overrides.append(
                OverrideInput(
                    siswa_id=correction["siswa_id"],
                    sesi_id=verification["sesi_id"],
                    status_hadir=status,
                    sumber_status=SumberStatus.MANUAL,
                    aal=Aal.AAL1 if status in {StatusHadir.HADIR, StatusHadir.TERLAMBAT} else None,
                    pada=at,
                )
            )
    return overrides


def _scenario_statuses(slug: str) -> dict[tuple[str, str], dict[str, str]]:
    context, event_doc, _, students, sessions = _load_scenario(slug)
    result = _statuses(
        students=students,
        sessions=sessions,
        events=_scenario_events(event_doc),
        leaves=_scenario_leaves(context),
        overrides=_scenario_overrides(context),
    )
    return {(item.sesi_id, item.siswa_id): item.to_dict() for item in result}


@pytest.mark.parametrize(
    "slug",
    [
        "tc21-hitung-kepala",
        "tc19-k2-inheritance",
        "tc20-k4-reset",
        "tc22-terlambat-pasca-verifikasi",
        "session-gap",
        "spot-mismatch",
        "izin-menunggu",
        "tc23-tainted-release-aal1",
        "ess-4-minggu",
    ],
)
def test_skenario_status_j03(slug: str) -> None:
    """Status akhir skenario emas cocok dengan expected.json."""

    context, _, expected, _, _ = _load_scenario(slug)
    actual = _scenario_statuses(slug)
    for item in expected["status_akhir"]:
        assert actual[(item["sesi_id"], item["siswa_id"])] == item, (
            slug,
            item["sesi_id"],
            item["siswa_id"],
        )


def test_k1_jendela_dan_terlambat() -> None:
    """K-1: jendela -15..+10 HADIR, setelah +10 TERLAMBAT."""

    start = datetime(2027, 1, 11, 7, 0).replace(tzinfo=None)
    end = start + timedelta(minutes=90)
    session = _session("ses-uji", start, end)

    assert (
        _one_statuses(session, [start - timedelta(minutes=16)])[0]["status_hadir"]
        == "BELUM_DIKETAHUI"
    )
    assert _one_statuses(session, [start - timedelta(minutes=15)])[0]["status_hadir"] == "HADIR"
    assert _one_statuses(session, [start + timedelta(minutes=10)])[0]["status_hadir"] == "HADIR"
    assert (
        _one_statuses(session, [start + timedelta(minutes=10, seconds=1)])[0]["status_hadir"]
        == "TERLAMBAT"
    )
    assert _one_statuses(session, [end - timedelta(seconds=1)])[0]["status_hadir"] == "TERLAMBAT"


def test_k2_warisan_dan_k4_reset() -> None:
    """K-2 mewariskan AAL, K-4 memutus warisan pada reset_sebelum."""

    start = datetime(2027, 1, 11, 7, 0)
    s1 = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    s2 = _session("ses-2", start + timedelta(minutes=90), start + timedelta(minutes=180))
    s3 = _session(
        "ses-3",
        start + timedelta(minutes=195),
        start + timedelta(minutes=285),
        reset=True,
    )
    student = StudentInput("sis-uji", "kls-uji", True)
    events = [
        DetectedInput(
            event_id="evt-1",
            siswa_id="sis-uji",
            ts=start + timedelta(minutes=3),
            waktu_lintas=start + timedelta(minutes=3),
        )
    ]
    result = {
        item.sesi_id: item.to_dict()
        for item in _statuses(students=[student], sessions=[s1, s2, s3], events=events)
    }
    assert result["ses-1"]["sumber_status"] == "KAMERA"
    assert result["ses-2"]["sumber_status"] == "LANJUTAN"
    assert result["ses-2"]["aal"] == "AAL2"
    assert result["ses-3"]["status_hadir"] == "BELUM_DIKETAHUI"


def test_k5_optout_tidak_dapat_kamera_dan_manual_diwariskan() -> None:
    """K-5: opt-out mengabaikan kamera; manual guru tetap diwariskan."""

    start = datetime(2027, 1, 11, 7, 0)
    s1 = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    s2 = _session("ses-2", start + timedelta(minutes=90), start + timedelta(minutes=180))
    student = StudentInput("sis-uji", "kls-uji", False)
    camera = [
        DetectedInput(
            "evt-1", "sis-uji", start + timedelta(minutes=3), start + timedelta(minutes=3)
        )
    ]
    assert (
        _statuses(students=[student], sessions=[s1], events=camera)[0].status_hadir
        == StatusHadir.BELUM_DIKETAHUI
    )

    manual = [
        OverrideInput(
            siswa_id="sis-uji",
            sesi_id="ses-1",
            status_hadir=StatusHadir.HADIR,
            sumber_status=SumberStatus.MANUAL,
            aal=Aal.AAL1,
        )
    ]
    result = {
        item.sesi_id: item.to_dict()
        for item in _statuses(
            students=[student],
            sessions=[s1, s2],
            events=camera,
            overrides=manual,
        )
    }
    assert result["ses-1"]["sumber_status"] == "MANUAL"
    assert result["ses-2"]["sumber_status"] == "LANJUTAN"
    assert result["ses-2"]["aal"] == "AAL1"


def test_k6_sumber_manusia_terbaru_menang() -> None:
    """K-6: izin dan koreksi mengalahkan kamera; yang terbaru menang."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    student = StudentInput("sis-uji", "kls-uji", True)
    camera = [
        DetectedInput(
            "evt-1", "sis-uji", start + timedelta(minutes=3), start + timedelta(minutes=3)
        )
    ]
    leave = LeaveInput(
        siswa_id="sis-uji",
        kategori_izin=KategoriIzin.IZIN,
        status_izin=StatusIzin.DISETUJUI,
        sesi_ids=("ses-1",),
        diputuskan_pada=start + timedelta(minutes=5),
    )
    override = OverrideInput(
        siswa_id="sis-uji",
        sesi_id="ses-1",
        status_hadir=StatusHadir.HADIR,
        sumber_status=SumberStatus.MANUAL,
        aal=Aal.AAL1,
        pada=start + timedelta(minutes=6),
    )
    result = _statuses(
        students=[student],
        sessions=[session],
        events=camera,
        leaves=[leave],
        overrides=[override],
    )[0]
    assert result.status_hadir == StatusHadir.HADIR
    assert result.sumber_status == SumberStatus.MANUAL

    earlier = OverrideInput(
        siswa_id="sis-uji",
        sesi_id="ses-1",
        status_hadir=StatusHadir.HADIR,
        sumber_status=SumberStatus.MANUAL,
        aal=Aal.AAL1,
        pada=start + timedelta(minutes=4),
    )
    result = _statuses(
        students=[student],
        sessions=[session],
        events=camera,
        leaves=[leave],
        overrides=[earlier],
    )[0]
    assert result.status_hadir == StatusHadir.IZIN
    assert result.sumber_status == SumberStatus.IZIN


def test_event_duplikat_urutan_acak_dan_clock_suspect() -> None:
    """Duplicate/urutan acak idempoten; clock_suspect memakai waktu terima."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    student = StudentInput("sis-uji", "kls-uji", True)
    late = DetectedInput(
        "evt-late", "sis-uji", start + timedelta(minutes=25), start + timedelta(minutes=25)
    )
    early = DetectedInput(
        "evt-early", "sis-uji", start + timedelta(minutes=3), start + timedelta(minutes=3)
    )
    one = _statuses(students=[student], sessions=[session], events=[late, early])
    two = _statuses(students=[student], sessions=[session], events=[early, late, early, late])
    assert [item.to_dict() for item in one] == [item.to_dict() for item in two]
    assert one[0].status_hadir == StatusHadir.HADIR

    suspect = DetectedInput(
        "evt-suspect",
        "sis-uji",
        ts=start + timedelta(minutes=25),
        waktu_lintas=start + timedelta(minutes=25),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=5),
    )
    result = _statuses(students=[student], sessions=[session], events=[suspect])[0]
    assert result.status_hadir == StatusHadir.HADIR


def test_lintasan_ganda_siswa_sama_idempoten() -> None:
    """Dua lintasan DETECTED siswa sama: lintasan paling awal menang, tanpa baris ganda."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    student = StudentInput("sis-uji", "kls-uji", True)
    early = DetectedInput(
        "evt-awal",
        "sis-uji",
        ts=start + timedelta(minutes=3),
        waktu_lintas=start + timedelta(minutes=3),
        skor_match=0.81,
        skor_pad=0.92,
    )
    late = DetectedInput(
        "evt-ulang",
        "sis-uji",
        ts=start + timedelta(minutes=25),
        waktu_lintas=start + timedelta(minutes=25),
        skor_match=0.83,
        skor_pad=0.94,
    )
    result = _statuses(
        students=[student],
        sessions=[session],
        events=[late, early, early, late],
    )
    assert len(result) == 1
    assert result[0].status_hadir == StatusHadir.HADIR
    assert result[0].sumber_status == SumberStatus.KAMERA
    assert result[0].event_ref == "evt-awal"
    assert result[0].waktu_lintas == start + timedelta(minutes=3)


def test_lintasan_saat_sesi_aktif_tidak_masuk_sesi_berikutnya() -> None:
    """K-1: jendela -15 menit sesi berikutnya tidak merebut lintasan saat sesi aktif."""

    start = datetime(2027, 1, 11, 7, 0)
    first = _session("ses-1", start, start + timedelta(minutes=40), reset=True)
    second = _session(
        "ses-2",
        start + timedelta(minutes=45),
        start + timedelta(minutes=85),
        reset=True,
    )
    student = StudentInput("sis-uji", "kls-uji", True)
    during_first = DetectedInput(
        "evt-1",
        "sis-uji",
        ts=start + timedelta(minutes=30),
        waktu_lintas=start + timedelta(minutes=30),
    )
    in_gap = DetectedInput(
        "evt-2",
        "sis-uji",
        ts=start + timedelta(minutes=42),
        waktu_lintas=start + timedelta(minutes=42),
    )
    result = {
        item.sesi_id: item
        for item in _statuses(
            students=[student],
            sessions=[first, second],
            events=[during_first, in_gap],
        )
    }
    assert result["ses-1"].status_hadir == StatusHadir.TERLAMBAT
    assert result["ses-1"].event_ref == "evt-1"
    assert result["ses-2"].status_hadir == StatusHadir.HADIR
    assert result["ses-2"].event_ref == "evt-2"


def test_clock_suspect_memakai_waktu_terima_dua_arah() -> None:
    """clock_suspect: waktu node diabaikan; waktu terima hub menentukan status."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session("ses-1", start, start + timedelta(minutes=90), reset=True)
    student = StudentInput("sis-uji", "kls-uji", True)
    node_lambat = DetectedInput(
        "evt-node-lambat",
        "sis-uji",
        ts=start + timedelta(minutes=25),
        waktu_lintas=start + timedelta(minutes=25),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=3),
    )
    node_cepat = DetectedInput(
        "evt-node-cepat",
        "sis-uji",
        ts=start + timedelta(minutes=3),
        waktu_lintas=start + timedelta(minutes=3),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=25),
    )
    assert (
        _statuses(students=[student], sessions=[session], events=[node_lambat])[0].status_hadir
        == StatusHadir.HADIR
    )
    assert (
        _statuses(students=[student], sessions=[session], events=[node_cepat])[0].status_hadir
        == StatusHadir.TERLAMBAT
    )


def test_clock_suspect_di_luar_jendela_sesi_waktu_terima_diabaikan() -> None:
    """clock_suspect yang diterima setelah sesi selesai tidak diatribusikan ke sesi."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session(
        "ses-1",
        start,
        start + timedelta(minutes=90),
        reset=True,
        status=StatusSesi.BERJALAN,
    )
    student = StudentInput("sis-uji", "kls-uji", True)
    event = DetectedInput(
        "evt-terlambat-batch",
        "sis-uji",
        ts=start + timedelta(minutes=5),
        waktu_lintas=start + timedelta(minutes=5),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=95),
    )
    result = _statuses(students=[student], sessions=[session], events=[event])[0]
    assert result.status_hadir == StatusHadir.BELUM_DIKETAHUI


def test_finalisasi_belum_jadi_alfa() -> None:
    """Sesi FINAL mengubah BELUM_DIKETAHUI/T1 menjadi ALFA."""

    start = datetime(2027, 1, 11, 7, 0)
    session = _session(
        "ses-1", start, start + timedelta(minutes=90), reset=True, status=StatusSesi.FINAL
    )
    student = StudentInput("sis-uji", "kls-uji", True)
    t1 = OverrideInput(
        siswa_id="sis-uji",
        sesi_id="ses-1",
        status_hadir=StatusHadir.T1_KONFIRMASI,
        sumber_status=SumberStatus.KAMERA,
    )
    result = _statuses(students=[student], sessions=[session], overrides=[t1])[0]
    assert result.status_hadir == StatusHadir.ALFA
    assert result.sumber_status is None


def test_status_deriver_penyimpanan_dan_koreksi() -> None:
    """StatusDeriver menyimpan kehadiran_sesi dan menghormati koreksi manual."""

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    start = datetime(2027, 1, 11, 7, 0)
    with Session(engine) as session:
        session.add(Kelas(id="kls-uji", nama_rombel="X-1", tahun_ajaran="2026/2027"))
        session.add(
            Siswa(
                id="sis-uji", nisn="0000000001", nama="Siswa Uji", kelas_id="kls-uji", opt_in=True
            )
        )
        session.add(
            Sesi(
                id="ses-uji",
                jadwal_id="jdw-uji",
                kelas_id="kls-uji",
                tanggal=start.date(),
                mulai=start,
                selesai=start + timedelta(minutes=90),
                reset_sebelum=True,
                status_sesi=StatusSesi.BERJALAN,
            )
        )
        payload = {
            "siswa_id": "sis-uji",
            "skor_match": 0.82,
            "margin": 0.11,
            "skor_pad": 0.93,
            "waktu_lintas": (start + timedelta(minutes=3)).isoformat(),
            "track_id": 1,
            "model_version": "sface-w600k-v1",
        }
        session.add(
            EventNode(
                event_id="evt-uji",
                node_id="node-x1",
                seq=1,
                type="DETECTED",
                ts=start + timedelta(minutes=3),
                payload=payload,
                clock_suspect=False,
                prev_hash="0" * 64,
                hash="0" * 64,
                sig=b"x",
            )
        )
        session.commit()

        derived = StatusDeriver(session).derive_for_session("ses-uji")
        assert derived[0].status_hadir == StatusHadir.HADIR
        row = session.scalar(select(KehadiranSesi))
        assert row is not None
        assert row.sumber_status == SumberStatus.KAMERA
        assert row.aal == Aal.AAL2
        assert row.event_ref == "evt-uji"

        session.add(
            KoreksiKehadiran(
                id=1,
                sesi_id="ses-uji",
                siswa_id="sis-uji",
                dari="HADIR",
                ke="ALFA",
                alasan="Salah deteksi",
                oleh=uuid.uuid4(),
            )
        )
        session.commit()
        derived = StatusDeriver(session).derive_for_session("ses-uji")
        assert derived[0].status_hadir == StatusHadir.ALFA
        session.refresh(row)
        assert row.sumber_status == SumberStatus.MANUAL
        assert row.aal == Aal.AAL1
    engine.dispose()


def test_status_deriver_abaikan_pad_reject_dan_pakai_waktu_terima() -> None:
    """PAD_REJECT lalu DETECTED clock_suspect: status dari DETECTED memakai waktu hub."""

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    start = datetime(2027, 1, 11, 7, 0)
    with Session(engine) as session:
        session.add(Kelas(id="kls-uji", nama_rombel="X-1", tahun_ajaran="2026/2027"))
        session.add(
            Siswa(
                id="sis-uji",
                nisn="0000000001",
                nama="Siswa Uji",
                kelas_id="kls-uji",
                opt_in=True,
            )
        )
        session.add(
            Sesi(
                id="ses-uji",
                jadwal_id="jdw-uji",
                kelas_id="kls-uji",
                tanggal=start.date(),
                mulai=start,
                selesai=start + timedelta(minutes=90),
                reset_sebelum=True,
                status_sesi=StatusSesi.BERJALAN,
            )
        )
        session.add(
            EventNode(
                event_id="evt-pad",
                node_id="node-x1",
                seq=1,
                type="PAD_REJECT",
                ts=start + timedelta(minutes=4),
                payload={
                    "kandidat_siswa_id": "sis-uji",
                    "skor_pad": 0.22,
                    "waktu_lintas": (start + timedelta(minutes=4)).isoformat(),
                    "track_id": 1,
                },
                clock_suspect=False,
                prev_hash="0" * 64,
                hash="0" * 64,
                sig=b"x",
            )
        )
        session.add(
            EventNode(
                event_id="evt-det",
                node_id="node-x1",
                seq=2,
                type="DETECTED",
                ts=start + timedelta(minutes=25),
                payload={
                    "siswa_id": "sis-uji",
                    "skor_match": 0.82,
                    "margin": 0.11,
                    "skor_pad": 0.93,
                    "waktu_lintas": (start + timedelta(minutes=25)).isoformat(),
                    "track_id": 2,
                    "model_version": "sface-w600k-v1",
                },
                clock_suspect=True,
                diterima_pada=start + timedelta(minutes=3),
                prev_hash="0" * 64,
                hash="0" * 64,
                sig=b"x",
            )
        )
        session.commit()

        derived = StatusDeriver(session).derive_for_session("ses-uji")
        assert len(derived) == 1
        assert derived[0].status_hadir == StatusHadir.HADIR
        assert derived[0].sumber_status == SumberStatus.KAMERA
        assert derived[0].event_ref == "evt-det"
        row = session.get(KehadiranSesi, ("ses-uji", "sis-uji"))
        assert row is not None
        assert row.event_ref == "evt-det"
    engine.dispose()
