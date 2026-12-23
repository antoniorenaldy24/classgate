"""Uji RPL-10 AIG dan RPL-11 PNC."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from classgate_common.enums import (
    Aal,
    Cakupan,
    KategoriIzin,
    KodeAturanAig,
    Peran,
    StatusHadir,
    StatusIzin,
    StatusKasus,
    StatusSesi,
    SumberStatus,
    TingkatBukti,
)
from classgate_hub.aig import AigEngine
from classgate_hub.app import create_app
from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.auth.service import create_user
from classgate_hub.models import (
    Base,
    EventNode,
    Guru,
    Jadwal,
    KasusAig,
    KehadiranSesi,
    Kelas,
    Node,
    NotifikasiOutbox,
    PengajuanIzin,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.pnc import PncEngine
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient

WIB = ZoneInfo("Asia/Jakarta")


@dataclass
class Env:
    app: object
    client: TestClient
    csrf: str
    now: datetime
    teacher_id: object


def make_env(tmp_path: Path) -> Env:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'aig.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        teacher = create_user(
            session,
            username="guru",
            password="rahasia-guru",
            nama="Guru Uji",
            roles=[Peran.GURU, Peran.WALI_KELAS],
        )
        session.add(Guru(id="guru-01", nama="Guru Uji", pengguna_id=teacher.id))
        session.add(
            Kelas(
                id="kls-x1",
                nama_rombel="X-1",
                tahun_ajaran="2026/2027",
                wali_kelas_id="guru-01",
            )
        )
        session.add(
            Siswa(
                id="sis-0101",
                nisn="0099000101",
                nama="Siswa Uji",
                kelas_id="kls-x1",
                opt_in=True,
            )
        )
        session.add(
            WaliMurid(
                id="wali-0101",
                nama="Wali Uji",
                no_whatsapp="+628000000001",
                setuju_notif_wa=True,
            )
        )
        session.flush()
        session.add(SiswaWali(siswa_id="sis-0101", wali_id="wali-0101", hubungan="IBU"))
        session.commit()
    client = TestClient(app)
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "guru", "password": "rahasia-guru"},
    )
    assert login.status_code == 200, login.text
    return Env(
        app=app,
        client=client,
        csrf=str(login.json()["csrf_token"]),
        now=datetime(2027, 1, 11, 9, 0, tzinfo=WIB),
        teacher_id=login.json()["user"]["pengguna_id"],
    )


def add_session(
    env: Env,
    *,
    sesi_id: str,
    start: datetime,
    end: datetime,
    cakupan: Cakupan = Cakupan.OK,
    final: bool = True,
) -> None:
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        if session.get(Jadwal, "jdw-01") is None:
            session.add(
                Jadwal(
                    id="jdw-01",
                    kelas_id="kls-x1",
                    hari=start.isoweekday(),
                    jam_ke=1,
                    mulai=start.timetz().replace(tzinfo=None),
                    selesai=end.timetz().replace(tzinfo=None),
                    mapel="Matematika",
                    guru_id="guru-01",
                    reset_sebelum=True,
                    berlaku_dari=start.date(),
                    berlaku_sampai=start.date(),
                )
            )
        session.add(
            Sesi(
                id=sesi_id,
                jadwal_id="jdw-01",
                kelas_id="kls-x1",
                tanggal=start.date(),
                mulai=start,
                selesai=end,
                reset_sebelum=True,
                cakupan=cakupan,
                status_sesi=StatusSesi.FINAL if final else StatusSesi.BERJALAN,
            )
        )
        session.commit()


def add_detected(env: Env, *, sesi_id: str, when: datetime) -> None:
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        if session.get(Node, "node-x1") is None:
            session.add(Node(id="node-x1"))
            session.flush()
        session.add(
            EventNode(
                event_id=f"evt-{sesi_id}",
                node_id="node-x1",
                seq=1,
                type="DETECTED",
                ts=when,
                payload={
                    "siswa_id": "sis-0101",
                    "waktu_lintas": when.isoformat(),
                    "skor_match": 0.82,
                    "skor_pad": 0.93,
                },
                clock_suspect=False,
                prev_hash="0" * 64,
                hash="0" * 64,
                sig=b"x",
            )
        )
        session.commit()


def add_event(
    env: Env,
    *,
    event_id: str,
    node_id: str = "node-x1",
    seq: int = 1,
    type: str = "DETECTED",
    when: datetime,
    payload: dict | None = None,
    clock_suspect: bool = False,
    diterima_pada: datetime | None = None,
) -> None:
    if payload is None:
        payload = {
            "siswa_id": "sis-0101",
            "waktu_lintas": when.isoformat(),
            "skor_match": 0.82,
            "skor_pad": 0.93,
        }
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        if session.get(Node, node_id) is None:
            session.add(Node(id=node_id))
            session.flush()
        event = EventNode(
            event_id=event_id,
            node_id=node_id,
            seq=seq,
            type=type,
            ts=when,
            payload=payload,
            clock_suspect=clock_suspect,
            prev_hash="0" * 64,
            hash="0" * 64,
            sig=b"x",
        )
        if diterima_pada is not None:
            event.diterima_pada = diterima_pada
        session.add(event)
        session.commit()


def _outbox(env: Env) -> list[NotifikasiOutbox]:
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        return list(session.query(NotifikasiOutbox).all())


def test_session_gap_case_pnc_hold_and_resolution(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    add_session(
        env,
        sesi_id="ses-2",
        start=start + timedelta(hours=1),
        end=start + timedelta(hours=1, minutes=40),
    )
    add_detected(env, sesi_id="ses-1", when=start + timedelta(minutes=5))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        cases = AigEngine(session, now=env.now).evaluate_session("ses-2")
        assert len(cases) == 1
        assert cases[0].kode_aturan_aig == KodeAturanAig.SESSION_GAP
        assert cases[0].tingkat_bukti == TingkatBukti.STRONG
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-2")
        assert outbox[0].keputusan_pnc.value == "HOLD"
        assert outbox[0].alasan_pnc.value == "OPEN_AIG_CASE"
        case_id = cases[0].id
    page = env.client.get("/aig")
    assert page.status_code == 200
    assert "bolos" not in page.text.lower()
    detail = env.client.get(f"/aig/{case_id}")
    assert detail.status_code == 200
    response = env.client.post(
        f"/api/v1/aig/kasus/{case_id}/resolusi",
        json={"resolusi": "KOREKSI_ALAT", "catatan": "Kamera bergeser"},
        headers={"X-CSRF-Token": env.csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status_kasus"] == "KOREKSI_ALAT"
    outbox = _outbox(env)
    assert outbox[0].keputusan_pnc.value == "CANCELLED"
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.get(KehadiranSesi, ("ses-2", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.HADIR
        assert row.aal == Aal.AAL1
        assert row.sumber_status == SumberStatus.KOREKSI_AIG


def test_spot_mismatch_and_tainted_skip(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-spot", start=start, end=start + timedelta(minutes=40))
    add_session(
        env,
        sesi_id="ses-tainted",
        start=start + timedelta(hours=2),
        end=start + timedelta(hours=2, minutes=40),
        cakupan=Cakupan.DEGRADED,
    )
    add_detected(env, sesi_id="ses-spot", when=start + timedelta(minutes=5))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        from classgate_hub.deriver import StatusDeriver

        StatusDeriver(session).derive_for_session("ses-spot")
        row = session.get(KehadiranSesi, ("ses-spot", "sis-0101"))
        assert row is not None
        row.audit_acak = True
        row.audit_ada = False
        session.commit()
        spot = AigEngine(session, now=env.now).evaluate_session("ses-spot")
        assert any(item.kode_aturan_aig == KodeAturanAig.SPOT_MISMATCH for item in spot)
        tainted = AigEngine(session, now=env.now).evaluate_session("ses-tainted")
        assert not any(item.kode_aturan_aig == KodeAturanAig.SESSION_GAP for item in tainted)


def test_pnc_no_consent_and_release(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        wali = session.get(WaliMurid, "wali-0101")
        assert wali is not None
        wali.setuju_notif_wa = False
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].keputusan_pnc.value == "SKIP"
        assert outbox[0].alasan_pnc.value == "NO_CONSENT"
        wali.setuju_notif_wa = True
        session.delete(outbox[0])
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].keputusan_pnc.value == "RELEASE"
        assert outbox[0].alasan_pnc.value == "NONE"


def test_pnc_pending_leave_tainted_and_hours(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        session.add(
            PengajuanIzin(
                siswa_id="sis-0101",
                wali_id="wali-0101",
                kategori_izin=KategoriIzin.IZIN,
                mulai=start.date(),
                selesai=start.date(),
                sesi_ids=["ses-1"],
                status_izin=StatusIzin.MENUNGGU,
            )
        )
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "PENDING_LEAVE"
        session.query(PengajuanIzin).delete()
        session.delete(outbox[0])
        sesi = session.get(Sesi, "ses-1")
        assert sesi is not None
        sesi.cakupan = Cakupan.DEGRADED
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "DEVICE_TAINTED"


def test_pnc_daily_limit_and_outside_hours(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    add_session(
        env,
        sesi_id="ses-2",
        start=start + timedelta(hours=1),
        end=start + timedelta(hours=1, minutes=40),
    )
    add_session(
        env,
        sesi_id="ses-3",
        start=start + timedelta(hours=2),
        end=start + timedelta(hours=2, minutes=40),
    )
    early = env.now.replace(hour=5, minute=0)
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        outbox = PncEngine(session, now=early).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "OUTSIDE_HOURS"
        outbox = PncEngine(session, now=env.now).evaluate_outside_hours()
        assert outbox[0].keputusan_pnc.value == "RELEASE"
        second = PncEngine(session, now=env.now).evaluate_session("ses-2")
        assert second[0].keputusan_pnc.value == "RELEASE"
        third = PncEngine(session, now=env.now).evaluate_session("ses-3")
        assert third[0].keputusan_pnc.value == "RELEASE"
        rows = session.query(NotifikasiOutbox).all()
        assert len(rows) == 1


def test_pnc_tainted_explicit_alfa_releases_aal1(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(
        env,
        sesi_id="ses-1",
        start=start,
        end=start + timedelta(minutes=40),
        cakupan=Cakupan.DEGRADED,
    )
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        from classgate_hub.deriver import StatusDeriver

        StatusDeriver(session).derive_for_session("ses-1")
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        row.status_hadir = StatusHadir.ALFA
        row.sumber_status = SumberStatus.MANUAL
        row.aal = Aal.AAL1
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].keputusan_pnc.value == "RELEASE"


def test_pnc_recheck_case_cancel(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        case = KasusAig(
            id="aig-test",
            sesi_id="ses-1",
            siswa_id="sis-0101",
            kode_aturan_aig=KodeAturanAig.SESSION_GAP,
            tingkat_bukti=TingkatBukti.STRONG,
        )
        session.add(case)
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "OPEN_AIG_CASE"
        case.status_kasus = StatusKasus.KOREKSI_ALAT
        session.commit()
        result = PncEngine(session, now=env.now).recheck_case(case)
        assert result is not None
        assert result.keputusan_pnc.value == "CANCELLED"


def test_pad_alert_and_double_presence(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        session.add_all([Node(id="node-a"), Node(id="node-b")])
        session.flush()
        for node, seq in (("node-a", 1), ("node-b", 2)):
            session.add(
                EventNode(
                    event_id=f"evt-double-{node}",
                    node_id=node,
                    seq=seq,
                    type="DETECTED",
                    ts=start + timedelta(minutes=5),
                    payload={
                        "siswa_id": "sis-0101",
                        "waktu_lintas": (start + timedelta(minutes=5)).isoformat(),
                        "skor_match": 0.82,
                        "skor_pad": 0.93,
                    },
                    clock_suspect=False,
                    prev_hash="0" * 64,
                    hash="0" * 64,
                    sig=b"x",
                )
            )
        for seq in (1, 2):
            session.add(
                EventNode(
                    event_id=f"evt-pad-{seq}",
                    node_id="node-a",
                    seq=10 + seq,
                    type="PAD_REJECT",
                    ts=start + timedelta(minutes=6),
                    payload={"kandidat_siswa_id": "sis-0101"},
                    clock_suspect=False,
                    prev_hash="0" * 64,
                    hash="0" * 64,
                    sig=b"x",
                )
            )
        session.commit()
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        codes = {item.kode_aturan_aig for item in cases}
        assert KodeAturanAig.DOUBLE_PRESENCE in codes
        assert KodeAturanAig.PAD_ALERT in codes


def test_pad_reject_lalu_detected_status_dan_pad_alert(tmp_path: Path) -> None:
    """PAD_REJECT lalu DETECTED: status dari DETECTED; PAD_ALERT butuh >= 2."""

    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    pad_payload = {
        "kandidat_siswa_id": "sis-0101",
        "skor_pad": 0.22,
        "waktu_lintas": (start + timedelta(minutes=4)).isoformat(),
        "track_id": 1,
    }
    add_event(
        env,
        event_id="evt-pad-1",
        type="PAD_REJECT",
        when=start + timedelta(minutes=4),
        payload=pad_payload,
    )
    add_event(
        env,
        event_id="evt-det-1",
        seq=2,
        when=start + timedelta(minutes=5),
    )
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        assert cases == []
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.HADIR
        assert row.sumber_status == SumberStatus.KAMERA
        assert row.event_ref == "evt-det-1"

    add_event(
        env,
        event_id="evt-pad-2",
        type="PAD_REJECT",
        seq=3,
        when=start + timedelta(minutes=6),
        payload=pad_payload,
    )
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        assert [item.kode_aturan_aig for item in cases] == [KodeAturanAig.PAD_ALERT]
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.HADIR
        assert row.sumber_status == SumberStatus.KAMERA


def test_lintasan_ganda_node_sama_bukan_double_presence(tmp_path: Path) -> None:
    """Dua DETECTED siswa sama di node yang sama bukan DOUBLE_PRESENCE."""

    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    add_event(env, event_id="evt-1", node_id="node-x1", seq=1, when=start + timedelta(minutes=5))
    add_event(env, event_id="evt-2", node_id="node-x1", seq=2, when=start + timedelta(minutes=6))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        assert not any(item.kode_aturan_aig == KodeAturanAig.DOUBLE_PRESENCE for item in cases)
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.HADIR
        assert row.event_ref == "evt-1"


def test_clock_suspect_aig_memakai_waktu_terima(tmp_path: Path) -> None:
    """clock_suspect: keanggotaan sesi AIG memakai waktu terima hub."""

    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    add_event(
        env,
        event_id="evt-suspect",
        when=start + timedelta(hours=2),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=5),
    )
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        from classgate_hub.deriver import StatusDeriver

        StatusDeriver(session).derive_for_session("ses-1")
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.HADIR
        row.audit_acak = True
        row.audit_ada = False
        session.commit()
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        assert any(item.kode_aturan_aig == KodeAturanAig.SPOT_MISMATCH for item in cases)


def test_clock_suspect_double_presence_memakai_waktu_terima(tmp_path: Path) -> None:
    """clock_suspect: jendela 5 menit DOUBLE_PRESENCE memakai waktu terima hub."""

    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    add_event(env, event_id="evt-a", node_id="node-x1", seq=1, when=start + timedelta(minutes=5))
    add_event(
        env,
        event_id="evt-b",
        node_id="node-x2",
        seq=1,
        when=start + timedelta(minutes=25),
        clock_suspect=True,
        diterima_pada=start + timedelta(minutes=6),
    )
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        cases = AigEngine(session, now=env.now).evaluate_session("ses-1")
        assert any(item.kode_aturan_aig == KodeAturanAig.DOUBLE_PRESENCE for item in cases)


def test_ditutup_alfa_rechecks_pnc_release(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        case = KasusAig(
            id="aig-ditutup",
            sesi_id="ses-1",
            siswa_id="sis-0101",
            kode_aturan_aig=KodeAturanAig.SESSION_GAP,
            tingkat_bukti=TingkatBukti.STRONG,
        )
        session.add(case)
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "OPEN_AIG_CASE"
        AigEngine(session, now=env.now).resolve(
            CurrentUser(
                id=uuid.UUID(str(env.teacher_id)),
                username="guru",
                nama="Guru Uji",
                roles=(Peran.GURU, Peran.WALI_KELAS),
            ),
            case.id,
            resolusi=StatusKasus.DITUTUP_ALFA,
            catatan="Alfa terkonfirmasi",
        )
        outbox = _outbox(env)
        assert outbox[0].keputusan_pnc.value == "RELEASE"


def test_pnc_recheck_approved_leave_cancels(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        leave = PengajuanIzin(
            siswa_id="sis-0101",
            wali_id="wali-0101",
            kategori_izin=KategoriIzin.IZIN,
            mulai=start.date(),
            selesai=start.date(),
            sesi_ids=["ses-1"],
            status_izin=StatusIzin.MENUNGGU,
        )
        session.add(leave)
        session.commit()
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].alasan_pnc.value == "PENDING_LEAVE"
        leave.status_izin = StatusIzin.DISETUJUI
        session.commit()
        result = PncEngine(session, now=env.now).recheck_leave(leave)
        assert result[0].keputusan_pnc.value == "CANCELLED"


def test_pnc_recheck_verification_cancels(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        outbox = PncEngine(session, now=env.now).evaluate_session("ses-1")
        assert outbox[0].keputusan_pnc.value == "RELEASE"
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        row.status_hadir = StatusHadir.HADIR
        row.sumber_status = SumberStatus.MANUAL
        row.aal = Aal.AAL1
        session.commit()
        result = PncEngine(session, now=env.now).recheck_verification("ses-1")
        assert result[0].keputusan_pnc.value == "CANCELLED"


def test_aig_confirmed_leave_effect(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now.replace(hour=8, minute=0)
    add_session(env, sesi_id="ses-1", start=start, end=start + timedelta(minutes=40))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        case = KasusAig(
            id="aig-izin",
            sesi_id="ses-1",
            siswa_id="sis-0101",
            kode_aturan_aig=KodeAturanAig.SESSION_GAP,
            tingkat_bukti=TingkatBukti.STRONG,
        )
        session.add(case)
        session.commit()
        AigEngine(session, now=env.now).resolve(
            CurrentUser(
                id=uuid.UUID(str(env.teacher_id)),
                username="guru",
                nama="Guru Uji",
                roles=(Peran.GURU, Peran.WALI_KELAS),
            ),
            case.id,
            resolusi=StatusKasus.DIKONFIRMASI_IZIN,
            catatan="Surat izin diterima",
            status_hadir=StatusHadir.SAKIT,
        )
        row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
        assert row is not None
        assert row.status_hadir == StatusHadir.SAKIT
        assert row.sumber_status == SumberStatus.IZIN
