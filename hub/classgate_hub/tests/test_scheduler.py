"""Uji RPL-05: SessionScheduler dan seluruh baris transisi."""

from __future__ import annotations

from datetime import datetime, time
from pathlib import Path

import pytest
from classgate_common.enums import Peran, StatusSesi
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.models import Base, Guru, Jadwal, Kelas, Sesi
from classgate_hub.scheduler.service import WIB, SchedulerHooks, SessionScheduler
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

DAY = datetime(2027, 1, 11, tzinfo=WIB)


@pytest.fixture()
def engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Guru(id="guru-01", nama="Guru Fiktif"))
        session.add(
            Kelas(
                id="kls-x1",
                nama_rombel="X-1",
                tahun_ajaran="2026/2027",
                wali_kelas_id="guru-01",
            )
        )
        session.add(
            Jadwal(
                id="jdw-uji",
                kelas_id="kls-x1",
                hari=1,
                jam_ke=1,
                mulai=time(7, 0),
                selesai=time(8, 30),
                mapel="Matematika",
                guru_id="guru-01",
                reset_sebelum=True,
                berlaku_dari=DAY.date(),
                berlaku_sampai=DAY.date(),
            )
        )
        session.commit()
    yield engine
    engine.dispose()


@pytest.fixture()
def session(engine) -> Session:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        yield session


class Recorder:
    def __init__(self) -> None:
        self.reminders: list[str] = []
        self.escalations: list[str] = []
        self.aig: list[str] = []
        self.pnc: list[str] = []

    def hooks(self) -> SchedulerHooks:
        return SchedulerHooks(
            on_reminder=lambda _session, sesi: self.reminders.append(sesi.id),
            on_escalation=lambda _session, sesi: self.escalations.append(sesi.id),
            on_aig=lambda _session, sesi: self.aig.append(sesi.id),
            on_pnc=lambda _session, sesi: self.pnc.append(sesi.id),
        )


def _one(session: Session) -> Sesi:
    result = session.scalar(select(Sesi))
    assert result is not None
    return result


def test_creation_transitions_reminder_escalation_and_final(session: Session) -> None:
    """Semua transisi waktu, pengingat, eskalasi, dan pemicu FINAL."""

    recorder = Recorder()
    scheduler = SessionScheduler(clock=lambda: DAY, hooks=recorder.hooks())

    assert scheduler.tick(session, now=DAY.replace(hour=4, minute=59)).created == 0
    assert scheduler.tick(session, now=DAY.replace(hour=5, minute=0)).created == 1
    sesi = _one(session)
    assert sesi.status_sesi == StatusSesi.TERJADWAL
    assert scheduler.tick(session, now=DAY.replace(hour=5, minute=0)).created == 0

    assert scheduler.tick(session, now=DAY.replace(hour=7, minute=0)).berjalan == 1
    assert _one(session).status_sesi == StatusSesi.BERJALAN
    report = scheduler.tick(session, now=DAY.replace(hour=7, minute=20))
    assert report.reminders == [sesi.id]
    assert recorder.reminders == [sesi.id]
    assert scheduler.tick(session, now=DAY.replace(hour=7, minute=21)).reminders == []

    assert scheduler.tick(session, now=DAY.replace(hour=8, minute=30)).menunggu == 1
    assert _one(session).status_sesi == StatusSesi.MENUNGGU_VERIFIKASI
    assert scheduler.tick(session, now=DAY.replace(hour=15, minute=0)).escalations == [sesi.id]
    assert recorder.escalations == [sesi.id]

    scheduler.verify_session(session, _one(session), now=DAY.replace(hour=16, minute=0))
    assert _one(session).status_sesi == StatusSesi.FINAL
    assert recorder.aig == [sesi.id]
    assert recorder.pnc == [sesi.id]


def test_verified_session_final_at_end(session: Session) -> None:
    """BERJALAN terverifikasi tetap BERJALAN lalu FINAL pada selesai."""

    recorder = Recorder()
    scheduler = SessionScheduler(hooks=recorder.hooks())
    scheduler.tick(session, now=DAY.replace(hour=5, minute=0))
    scheduler.tick(session, now=DAY.replace(hour=7, minute=0))
    sesi = _one(session)
    scheduler.verify_session(session, sesi, now=DAY.replace(hour=7, minute=10))
    assert sesi.status_sesi == StatusSesi.BERJALAN
    assert sesi.terverifikasi_pada is not None
    assert scheduler.tick(session, now=DAY.replace(hour=7, minute=20)).reminders == []
    assert recorder.reminders == []
    assert scheduler.tick(session, now=DAY.replace(hour=8, minute=30)).final == 1
    assert _one(session).status_sesi == StatusSesi.FINAL
    assert recorder.aig == ["ses-20270111-kls-x1-1"]
    assert recorder.pnc == ["ses-20270111-kls-x1-1"]


def test_unverified_at_end_of_day_never_triggers(session: Session) -> None:
    """Sesi MENUNGGU tidak menjadi FINAL dan tidak memicu AIG/PNC."""

    recorder = Recorder()
    scheduler = SessionScheduler(hooks=recorder.hooks())
    scheduler.tick(session, now=DAY.replace(hour=5, minute=0))
    scheduler.tick(session, now=DAY.replace(hour=7, minute=0))
    scheduler.tick(session, now=DAY.replace(hour=8, minute=30))
    scheduler.tick(session, now=DAY.replace(hour=23, minute=59))
    assert _one(session).status_sesi == StatusSesi.MENUNGGU_VERIFIKASI
    assert recorder.aig == []
    assert recorder.pnc == []
    next_day = datetime(2027, 1, 12, 8, 0, tzinfo=WIB)
    with pytest.raises(ValueError):
        scheduler.verify_session(session, _one(session), now=next_day)


def test_cancel_requires_reason_and_authorized_role(session: Session) -> None:
    """Pembatalan hanya TERJADWAL/BERJALAN, alasan wajib, peran dibatasi."""

    scheduler = SessionScheduler()
    scheduler.tick(session, now=DAY.replace(hour=5, minute=0))
    sesi = _one(session)
    with pytest.raises(ValueError):
        scheduler.cancel_session(session, sesi, reason=" ", roles={Peran.KESISWAAN})
    with pytest.raises(PermissionError):
        scheduler.cancel_session(session, sesi, reason="Rapat", roles={Peran.GURU})
    scheduler.cancel_session(session, sesi, reason="Rapat", roles={Peran.KESISWAAN})
    assert sesi.status_sesi == StatusSesi.DIBATALKAN
    assert sesi.alasan_pembatalan == "Rapat"
    assert scheduler.tick(session, now=DAY.replace(hour=7, minute=0)).berjalan == 0


def test_cancel_running_session(session: Session) -> None:
    """Sesi BERJALAN pun dapat dibatalkan dengan alasan."""

    scheduler = SessionScheduler()
    scheduler.tick(session, now=DAY.replace(hour=5, minute=0))
    scheduler.tick(session, now=DAY.replace(hour=7, minute=0))
    sesi = _one(session)
    scheduler.cancel_session(session, sesi, reason="Kebakaran", roles={Peran.ADMIN_TI})
    assert sesi.status_sesi == StatusSesi.DIBATALKAN


def test_fake_clock_injection(session: Session) -> None:
    """Jam palsu dapat diganti tanpa parameter now di setiap panggilan."""

    fake_now = {"value": DAY.replace(hour=5, minute=0)}
    scheduler = SessionScheduler(clock=lambda: fake_now["value"])
    assert scheduler.tick(session).created == 1
    fake_now["value"] = DAY.replace(hour=7, minute=0)
    assert scheduler.tick(session).berjalan == 1


def test_apscheduler_lifespan(tmp_path: Path) -> None:
    """Lifespan aplikasi menyalakan dan mematikan APScheduler satu instans."""

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'apscheduler.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
        scheduler_enabled=True,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with TestClient(app):
        assert app.state.scheduler.running
        assert {job.id for job in app.state.scheduler.get_jobs()} == {
            "session-tick",
            "whatsapp-dispatch",
            "retention",
            "session-create",
            "pnc-outside-hours",
            "ess-weekly",
        }
    assert not app.state.scheduler.running


def test_cancel_api(tmp_path: Path) -> None:
    """Endpoint pembatalan memakai RBAC dan CSRF."""

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'cancel.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        create_user(
            session,
            username="kesiswaan",
            password="rahasia",
            nama="Kesiswaan",
            roles=[Peran.KESISWAAN],
        )
        session.add(Guru(id="guru-01", nama="Guru Fiktif"))
        session.add(Kelas(id="kls-x1", nama_rombel="X-1", tahun_ajaran="2026/2027"))
        session.flush()
        session.add(
            Jadwal(
                id="jdw-api",
                kelas_id="kls-x1",
                hari=1,
                jam_ke=1,
                mulai=time(7, 0),
                selesai=time(8, 30),
                mapel="Matematika",
                guru_id="guru-01",
                berlaku_dari=DAY.date(),
                berlaku_sampai=DAY.date(),
            )
        )
        session.flush()
        session.add(
            Sesi(
                id="ses-api",
                jadwal_id="jdw-api",
                kelas_id="kls-x1",
                tanggal=DAY.date(),
                mulai=DAY.replace(hour=7, minute=0),
                selesai=DAY.replace(hour=8, minute=30),
                status_sesi=StatusSesi.TERJADWAL,
            )
        )
        session.commit()
    client = TestClient(app)
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "kesiswaan", "password": "rahasia"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]
    response = client.post(
        "/api/v1/sesi/ses-api/batal",
        json={"alasan": "Rapat guru"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["status_sesi"] == "DIBATALKAN"
    assert response.json()["alasan_pembatalan"] == "Rapat guru"
