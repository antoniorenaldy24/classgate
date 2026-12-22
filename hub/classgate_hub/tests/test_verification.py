"""Uji RPL-07 Verifikasi Sesi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from classgate_common.enums import Aal, Peran, StatusHadir, StatusSesi, SumberStatus
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.deriver import StatusDeriver
from classgate_hub.models import (
    Base,
    EventNode,
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    KoreksiKehadiran,
    LogAudit,
    Node,
    Sesi,
    Siswa,
)
from classgate_hub.settings import Settings
from classgate_hub.verification.local import process_local_verify
from fastapi.testclient import TestClient
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[3]
WIB = ZoneInfo("Asia/Jakarta")


@dataclass
class Env:
    client: TestClient
    app: object
    now: datetime
    csrf: str
    guru_id: str


def make_env(tmp_path: Path) -> Env:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'verification.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        user = create_user(
            session,
            username="guru",
            password="rahasia-verifikasi",
            nama="Guru Uji",
            roles=[Peran.GURU, Peran.WALI_KELAS],
        )
        session.add(Guru(id="guru-01", nama="Guru Uji", pengguna_id=user.id))
        session.add(
            Kelas(
                id="kls-x1",
                nama_rombel="X-1",
                tahun_ajaran="2026/2027",
                wali_kelas_id="guru-01",
            )
        )
        session.commit()
    client = TestClient(app)
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "guru", "password": "rahasia-verifikasi"},
    )
    assert login.status_code == 200
    return Env(
        client=client,
        app=app,
        now=datetime.now(WIB),
        csrf=str(login.json()["csrf_token"]),
        guru_id="guru-01",
    )


def add_schedule(
    env: Env,
    *,
    sesi_id: str,
    start: datetime,
    end: datetime,
    status: StatusSesi = StatusSesi.BERJALAN,
    reset: bool = True,
    jadwal_id: str = "jdw-01",
) -> None:
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        if session.get(Jadwal, jadwal_id) is None:
            session.add(
                Jadwal(
                    id=jadwal_id,
                    kelas_id="kls-x1",
                    hari=start.isoweekday(),
                    jam_ke=1,
                    mulai=start.timetz().replace(tzinfo=None),
                    selesai=end.timetz().replace(tzinfo=None),
                    mapel="Matematika",
                    guru_id="guru-01",
                    reset_sebelum=reset,
                    berlaku_dari=start.date(),
                    berlaku_sampai=start.date(),
                )
            )
        session.add(
            Sesi(
                id=sesi_id,
                jadwal_id=jadwal_id,
                kelas_id="kls-x1",
                tanggal=start.date(),
                mulai=start,
                selesai=end,
                reset_sebelum=reset,
                status_sesi=status,
            )
        )
        session.commit()


def add_students(env: Env, count: int, *, opt_in: bool = True) -> list[str]:
    ids = [f"sis-{index:04d}" for index in range(1, count + 1)]
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        for index, siswa_id in enumerate(ids, start=1):
            session.add(
                Siswa(
                    id=siswa_id,
                    nisn=f"0099{index:06d}",
                    nama=f"Siswa {index}",
                    kelas_id="kls-x1",
                    opt_in=opt_in,
                )
            )
        session.commit()
    return ids


def add_detected(
    env: Env,
    *,
    sesi_id: str,
    siswa_ids: list[str],
    when: datetime,
) -> None:
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        if session.get(Node, "node-x1") is None:
            session.add(Node(id="node-x1"))
            session.flush()
        for index, siswa_id in enumerate(siswa_ids, start=1):
            session.add(
                EventNode(
                    event_id=f"evt-{sesi_id}-{index}",
                    node_id="node-x1",
                    seq=index,
                    type="DETECTED",
                    ts=when,
                    payload={
                        "siswa_id": siswa_id,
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


def attendance(env: Env, sesi_id: str) -> dict:
    response = env.client.get(f"/api/v1/sesi/{sesi_id}/kehadiran")
    assert response.status_code == 200, response.text
    return response.json()


def save(env: Env, sesi_id: str, body: dict) -> object:
    return env.client.post(
        f"/api/v1/sesi/{sesi_id}/verifikasi",
        json=body,
        headers={"X-CSRF-Token": env.csrf},
    )


def test_tc05_t1_blocks_then_accepts_after_confirmation(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 3)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids[:2], when=start + timedelta(minutes=3))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        StatusDeriver(session).derive_for_session("ses-uji")
        row = session.get(KehadiranSesi, ("ses-uji", ids[2]))
        assert row is not None
        row.status_hadir = StatusHadir.T1_KONFIRMASI
        row.sumber_status = SumberStatus.KAMERA
        row.aal = Aal.AAL2
        session.commit()

    blocked = save(env, "ses-uji", {"hitung_kepala": 2})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "VERIFICATION_BLOCKED"

    accepted = save(
        env,
        "ses-uji",
        {"hitung_kepala": 2, "konfirmasi": [{"siswa_id": ids[2], "hadir": False}]},
    )
    assert accepted.status_code == 200, accepted.text
    data = accepted.json()
    assert data["ringkasan"]["t1"] == 0
    assert data["sesi"]["terverifikasi_pada"]
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert session.scalar(select(func.count()).select_from(KoreksiKehadiran)) >= 1
        assert session.scalar(select(func.count()).select_from(LogAudit)) >= 1
        row = session.get(KehadiranSesi, ("ses-uji", ids[2]))
        assert row is not None
        assert row.status_hadir == StatusHadir.ALFA


def test_tc06_audit_selection_is_stable_and_rejects_other_students(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 3)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids, when=start + timedelta(minutes=3))

    first = env.client.get("/api/v1/sesi/ses-uji/audit")
    assert first.status_code == 200, first.text
    selected = first.json()["audit"]
    assert len(selected) == 2
    second = env.client.get("/api/v1/sesi/ses-uji/audit?seed=acak")
    assert second.status_code == 200
    assert [item["siswa_id"] for item in second.json()["audit"]] == [
        item["siswa_id"] for item in selected
    ]
    selected_ids = {item["siswa_id"] for item in selected}
    other = next(siswa_id for siswa_id in ids if siswa_id not in selected_ids)
    rejected = save(
        env,
        "ses-uji",
        {
            "hitung_kepala": 3,
            "audit": [{"siswa_id": other, "ada": True}],
        },
    )
    assert rejected.status_code == 400
    assert rejected.json()["error"]["code"] == "AUDIT_TIDAK_VALID"


def test_audit_answers_update_aal_and_status(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 3)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids, when=start + timedelta(minutes=3))
    audit_data = env.client.get("/api/v1/sesi/ses-uji/audit").json()["audit"]
    selected = [item["siswa_id"] for item in audit_data]
    response = save(
        env,
        "ses-uji",
        {
            "hitung_kepala": 2,
            "audit": [
                {"siswa_id": selected[0], "ada": True},
                {"siswa_id": selected[1], "ada": False},
            ],
        },
    )
    assert response.status_code == 200, response.text
    rows = {item["siswa_id"]: item for item in response.json()["siswa"]}
    assert rows[selected[0]]["aal"] == "AAL3"
    assert rows[selected[1]]["status_hadir"] == "BELUM_DIKETAHUI"
    assert rows[selected[1]]["audit_ada"] is False


def test_tc21_headcount_31_vs_32_blocks(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 32)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids, when=start + timedelta(minutes=3))
    blocked = save(env, "ses-uji", {"hitung_kepala": 31})
    assert blocked.status_code == 409
    assert any("Hitung kepala" in text for text in blocked.json()["error"]["detail"]["blockers"])


def test_audit_absent_and_unrecognized_present_can_be_saved(tmp_path: Path) -> None:
    """SSOT §9.4 butir 2-3: jawaban yang dikirim layar G-02 lolos syarat simpan."""

    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    add_schedule(env, sesi_id="ses-uji", start=start, end=env.now + timedelta(minutes=40))
    ids = add_students(env, 4)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids[:3], when=start + timedelta(minutes=3))
    audit = env.client.get("/api/v1/sesi/ses-uji/audit").json()["audit"]
    answers = [{"siswa_id": item["siswa_id"], "ada": index > 0} for index, item in enumerate(audit)]
    saved = save(
        env,
        "ses-uji",
        {
            "hitung_kepala": 3,  # tiga dikenali, satu ternyata tidak ada, satu tidak dikenali
            "audit": answers,
            "konfirmasi": [{"siswa_id": ids[3], "hadir": True}],
        },
    )
    assert saved.status_code == 200, saved.text
    status = {row["siswa_id"]: row["status_hadir"] for row in saved.json()["siswa"]}
    assert status[audit[0]["siswa_id"]] == "BELUM_DIKETAHUI"
    assert status[ids[3]] == "HADIR"


def test_koreksi_and_screens(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 2)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids, when=start + timedelta(minutes=3))

    assert env.client.get("/guru").status_code == 200
    active = env.client.get("/api/v1/sesi/aktif")
    assert active.status_code == 200
    assert any(item["sesi_id"] == "ses-uji" for item in active.json())
    page = env.client.get("/guru/sesi/ses-uji")
    assert page.status_code == 200
    assert "Simpan Verifikasi Sesi" in page.text
    assert env.client.get("/login").status_code == 200
    assert env.client.get("/portal/login").status_code == 200

    corrected = env.client.post(
        "/api/v1/sesi/ses-uji/koreksi",
        json={"siswa_id": ids[0], "status_hadir": "TERLAMBAT", "alasan": "Koreksi uji"},
        headers={"X-CSRF-Token": env.csrf},
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["siswa"][0]["status_hadir"] == "TERLAMBAT"


def test_rpl08_local_verify_idempoten(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    start = env.now - timedelta(minutes=20)
    end = env.now + timedelta(minutes=40)
    add_schedule(env, sesi_id="ses-uji", start=start, end=end)
    ids = add_students(env, 2)
    add_detected(env, sesi_id="ses-uji", siswa_ids=ids, when=start + timedelta(minutes=3))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        event = EventNode(
            event_id="evt-local-1",
            node_id="node-x1",
            seq=100,
            type="LOCAL_VERIFY",
            ts=env.now,
            payload={
                "sesi_id": "ses-uji",
                "guru_id": "guru-01",
                "hitung_kepala": 2,
                "audit": [],
                "konfirmasi": [],
                "koreksi": [],
            },
            clock_suspect=False,
            prev_hash="0" * 64,
            hash="0" * 64,
            sig=b"x",
        )
        session.add(event)
        session.commit()
        first = process_local_verify(session, event)
        assert first["sesi"]["terverifikasi_pada"]
        second = process_local_verify(session, event)
        assert second["sesi"]["terverifikasi_pada"] == first["sesi"]["terverifikasi_pada"]
        assert session.scalar(select(func.count()).select_from(LogAudit)) >= 1
