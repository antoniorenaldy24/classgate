"""Uji RPL-09 Modul Izin (TC-09)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from classgate_common.enums import Peran, StatusHadir, StatusIzin, StatusSesi, SumberStatus
from classgate_hub.app import create_app
from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.auth.service import create_user
from classgate_hub.deriver import StatusDeriver
from classgate_hub.leave import LeaveService
from classgate_hub.models import (
    Base,
    EventNode,
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    Node,
    PengajuanIzin,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import select

WIB = ZoneInfo("Asia/Jakarta")


@dataclass
class Env:
    app: object
    parent: TestClient
    teacher: TestClient
    parent_csrf: str
    teacher_csrf: str
    now: datetime


def make_env(tmp_path: Path) -> Env:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'leave.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
        upload_dir=str(tmp_path / "uploads"),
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
        parent = create_user(
            session,
            username="wali",
            password="rahasia-wali",
            nama="Wali Uji",
            roles=[Peran.WALI_MURID],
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
            WaliMurid(
                id="wali-1",
                pengguna_id=parent.id,
                nama="Wali Uji",
                no_whatsapp="+628000000001",
                setuju_notif_wa=True,
            )
        )
        session.add(
            Siswa(
                id="sis-0001",
                nisn="0099000001",
                nama="Siswa Uji",
                kelas_id="kls-x1",
                opt_in=True,
            )
        )
        session.flush()
        session.add(SiswaWali(siswa_id="sis-0001", wali_id="wali-1", hubungan="IBU"))
        session.commit()
    parent_client = TestClient(app)
    teacher_client = TestClient(app)
    parent_login = parent_client.post(
        "/api/v1/portal/auth/login",
        json={"username": "wali", "password": "rahasia-wali"},
    )
    teacher_login = teacher_client.post(
        "/api/v1/auth/login",
        json={"username": "guru", "password": "rahasia-guru"},
    )
    assert parent_login.status_code == 200
    assert teacher_login.status_code == 200
    return Env(
        app=app,
        parent=parent_client,
        teacher=teacher_client,
        parent_csrf=str(parent_login.json()["csrf_token"]),
        teacher_csrf=str(teacher_login.json()["csrf_token"]),
        now=datetime.now(WIB),
    )


def add_session(env: Env, *, date: datetime | None = None, final: bool = True) -> None:
    when = date or env.now
    start = when - timedelta(minutes=10)
    end = when + timedelta(minutes=40)
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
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
        session.add(Node(id="node-x1"))
        session.flush()
        session.add(
            Sesi(
                id="ses-uji",
                jadwal_id="jdw-01",
                kelas_id="kls-x1",
                tanggal=start.date(),
                mulai=start,
                selesai=end,
                reset_sebelum=True,
                status_sesi=StatusSesi.FINAL if final else StatusSesi.BERJALAN,
            )
        )
        session.add(
            EventNode(
                event_id="evt-leave",
                node_id="node-x1",
                seq=1,
                type="DETECTED",
                ts=start + timedelta(minutes=2),
                payload={
                    "siswa_id": "sis-0001",
                    "waktu_lintas": (start + timedelta(minutes=2)).isoformat(),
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


def test_parent_create_file_hash_decision_conflict_and_deriver(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_session(env)
    content = b"%PDF-1.4\nbukti izin fiktif\n"
    response = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={
            "siswa_id": "sis-0001",
            "kategori_izin": "SAKIT",
            "mulai": env.now.date().isoformat(),
            "selesai": env.now.date().isoformat(),
            "cakupan": "SEHARI",
            "catatan": "Demam",
        },
        files={"berkas": ("surat.pdf", content, "application/pdf")},
    )
    assert response.status_code == 200, response.text
    leave = response.json()
    assert leave["status_izin"] == "MENUNGGU"
    assert leave["berkas_ada"] is True
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalar(select(PengajuanIzin))
        assert row is not None
        assert row.berkas_sha256 == hashlib.sha256(content).hexdigest()
        assert row.berkas_path is not None
        path = Path(row.berkas_path)
        assert path.is_file()
        webroot = (Path(__file__).resolve().parents[2] / "static").resolve()
        assert webroot not in path.resolve().parents
    download = env.parent.get(f"/api/v1/izin/{leave['id']}/berkas")
    assert download.status_code == 200
    assert download.content == content

    decision = env.teacher.post(
        f"/api/v1/izin/{leave['id']}/keputusan",
        json={"keputusan": "DISETUJUI", "alasan": "Bukti lengkap"},
        headers={"X-CSRF-Token": env.teacher_csrf},
    )
    assert decision.status_code == 200, decision.text
    assert decision.json()["status_izin"] == "DISETUJUI"
    assert decision.json()["konflik_bukti"] is True
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalar(select(KehadiranSesi))
        assert row is not None
        assert row.status_hadir == StatusHadir.SAKIT
        assert row.sumber_status == SumberStatus.IZIN

    assert env.parent.get("/portal/izin").status_code == 200
    assert env.teacher.get("/guru/izin").status_code == 200


def test_leave_for_later_days_covers_sessions_created_afterwards(tmp_path: Path) -> None:
    """Sesi baru dibuat pagi harinya; izin yang disetujui lebih dulu tetap berlaku."""

    env = make_env(tmp_path)
    today = env.now.date()
    leave = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={
            "siswa_id": "sis-0001",
            "kategori_izin": "SAKIT",
            "mulai": today.isoformat(),
            "selesai": (today + timedelta(days=2)).isoformat(),
            "cakupan": "SEHARI",
        },
        files={"berkas": ("surat.pdf", b"%PDF-1.4 uji", "application/pdf")},
    )
    assert leave.status_code == 200, leave.text
    assert leave.json()["sesi_ids"] == []
    decision = env.teacher.post(
        f"/api/v1/izin/{leave.json()['id']}/keputusan",
        json={"keputusan": "DISETUJUI", "alasan": "Bukti lengkap"},
        headers={"X-CSRF-Token": env.teacher_csrf},
    )
    assert decision.status_code == 200, decision.text

    add_session(env, date=env.now + timedelta(days=1))
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        StatusDeriver(session).derive_for_session("ses-uji")
        session.commit()
        row = session.get(KehadiranSesi, ("ses-uji", "sis-0001"))
        assert row is not None
        assert (row.status_hadir, row.sumber_status) == (StatusHadir.SAKIT, SumberStatus.IZIN)
    page = env.parent.get("/portal/izin")
    assert 'value="ses-uji"' in page.text, "wali memilih sesi dari daftar, bukan mengetik kodenya"


def test_h2_and_file_validation_and_homeroom_bypass(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_session(env)
    base = {
        "siswa_id": "sis-0001",
        "kategori_izin": "IZIN",
        "cakupan": "SEHARI",
    }
    no_file = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={**base, "mulai": env.now.date().isoformat(), "selesai": env.now.date().isoformat()},
    )
    assert no_file.status_code == 400
    assert no_file.json()["error"]["code"] == "BERKAS_WAJIB"

    bad_file = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={**base, "mulai": env.now.date().isoformat(), "selesai": env.now.date().isoformat()},
        files={"berkas": ("bukti.exe", b"x", "application/octet-stream")},
    )
    assert bad_file.status_code == 400
    assert bad_file.json()["error"]["code"] == "FORMAT_BERKAS"

    too_big = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={**base, "mulai": env.now.date().isoformat(), "selesai": env.now.date().isoformat()},
        files={"berkas": ("besar.pdf", b"x" * (5 * 1024 * 1024 + 1), "application/pdf")},
    )
    assert too_big.status_code == 400
    assert too_big.json()["error"]["code"] == "UKURAN_BERKAS"

    old = env.now.date() - timedelta(days=10)
    late = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={**base, "mulai": old.isoformat(), "selesai": old.isoformat()},
        files={"berkas": ("surat.pdf", b"%PDF-1.4\nx", "application/pdf")},
    )
    assert late.status_code == 403
    assert late.json()["error"]["code"] == "BATAS_H2"

    on_behalf = env.teacher.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.teacher_csrf},
        data={**base, "mulai": old.isoformat(), "selesai": old.isoformat()},
    )
    assert on_behalf.status_code == 200, on_behalf.text
    assert on_behalf.json()["status_izin"] == "MENUNGGU"

    per_session = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={
            **base,
            "mulai": env.now.date().isoformat(),
            "selesai": env.now.date().isoformat(),
            "cakupan": "SESI",
            "sesi_ids": ["ses-uji"],
        },
        files={"berkas": ("surat.pdf", b"%PDF-1.4\nx", "application/pdf")},
    )
    assert per_session.status_code == 200, per_session.text
    assert per_session.json()["sesi_ids"] == ["ses-uji"]

    forbidden = env.parent.post(
        f"/api/v1/izin/{on_behalf.json()['id']}/keputusan",
        json={"keputusan": "DISETUJUI"},
        headers={"X-CSRF-Token": env.parent_csrf},
    )
    assert forbidden.status_code == 403
    no_reason = env.teacher.post(
        f"/api/v1/izin/{on_behalf.json()['id']}/keputusan",
        json={"keputusan": "DITOLAK"},
        headers={"X-CSRF-Token": env.teacher_csrf},
    )
    assert no_reason.status_code == 400


def test_pnc_recheck_hook_called(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_session(env)
    calls: list[object] = []
    # Hook diuji lewat service.decide pada data yang dibuat lewat API.
    created = env.parent.post(
        "/api/v1/izin",
        headers={"X-CSRF-Token": env.parent_csrf},
        data={
            "siswa_id": "sis-0001",
            "kategori_izin": "SAKIT",
            "mulai": env.now.date().isoformat(),
            "selesai": env.now.date().isoformat(),
            "cakupan": "SEHARI",
        },
        files={"berkas": ("surat.pdf", b"%PDF-1.4\nx", "application/pdf")},
    )
    assert created.status_code == 200
    with env.app.state.session_factory() as session:  # type: ignore[attr-defined]
        service = LeaveService(
            session,
            upload_dir=str(tmp_path / "uploads"),
            now=lambda: env.now,
            pnc_recheck=lambda _session, leave: calls.append(leave.id),
        )
        teacher_row = session.scalar(select(Guru))
        assert teacher_row is not None and teacher_row.pengguna_id is not None
        service.decide(
            CurrentUser(
                id=teacher_row.pengguna_id,
                username="guru",
                nama="Guru Uji",
                roles=(Peran.GURU, Peran.WALI_KELAS),
            ),
            created.json()["id"],
            keputusan=StatusIzin.DISETUJUI,
            alasan="ok",
        )
    assert calls
