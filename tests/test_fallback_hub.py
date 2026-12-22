"""ST-11 ujung ke ujung: hub mati, guru verifikasi di node, hub hidup lagi."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from classgate_common.config import NodeConfig
from classgate_common.enums import (
    AlasanPnc,
    KategoriIzin,
    KeputusanPnc,
    Peran,
    StatusHadir,
    StatusIzin,
    StatusSesi,
)
from classgate_common.timeutil import WIB, format_timestamp, now_wib
from classgate_hub.auth.service import create_user
from classgate_hub.ingest.config import build_config
from classgate_hub.models import (
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    LogAudit,
    NotifikasiOutbox,
    PengajuanIzin,
    Sesi,
    Siswa,
    SiswaWali,
)
from classgate_hub.scheduler.service import SessionScheduler
from classgate_node.fallback import LocalVerification, LoginManager, create_fallback_app
from classgate_node.store import EventStore, StoreEmitter
from classgate_node.sync import PushResult, SyncClient
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_node_hub_sync import NODE, PASSWORD, System

DAY = now_wib().date() - timedelta(days=1)
START = datetime.combine(DAY, time(7, 0), tzinfo=WIB)


class School(System):
    """Satu kelas berisi 5 siswa; sis-0105 opt-out. Jam node ada di hari kemarin."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        with self.app.state.session_factory() as session:
            for username, roles in {
                "guru": [Peran.GURU],
                "guru-admin": [Peran.GURU, Peran.ADMIN_TI],
            }.items():
                user = create_user(
                    session, username=username, password=PASSWORD, nama=username, roles=roles
                )
                session.add(Guru(id=username, nama=username, pengguna_id=user.id))
            session.flush()
            session.get(Kelas, "kls-x1").wali_kelas_id = "guru-admin"
            for number in range(2, 6):
                session.add(
                    Siswa(
                        id=f"sis-010{number}",
                        nisn=f"009900000{number}",
                        nama=f"Siswa Uji {number}",
                        kelas_id="kls-x1",
                        opt_in=False,
                    )
                )
            session.add(
                Jadwal(
                    id="jdw-1",
                    kelas_id="kls-x1",
                    hari=DAY.isoweekday(),
                    jam_ke=1,
                    mulai=time(7, 0),
                    selesai=time(7, 45),
                    mapel="Matematika",
                    guru_id="guru",
                    reset_sebelum=True,
                    berlaku_dari=DAY,
                    berlaku_sampai=DAY,
                )
            )
            session.flush()
            session.add(SiswaWali(siswa_id="sis-0102", wali_id="wali-0101", hubungan="IBU"))
            session.commit()
            config = build_config(session, NODE, now=START - timedelta(hours=1))
        self.config = config
        self.service.config.apply(NodeConfig.model_validate(config))
        self.now = START + timedelta(minutes=20)
        store = EventStore(self.database, NODE, self.identity.private_key, clock=lambda: self.now)
        self.node_emitter = StoreEmitter(store, on_emit=self.service.notify)
        self.push = SyncClient(store, self.identity, self.link).push
        verification = LocalVerification(
            self.database, self.runtime, self.node_emitter, now=lambda: self.now
        )
        app = create_fallback_app(self.runtime, verification, logins=LoginManager(self.runtime))
        self.teacher = TestClient(app, base_url="https://node.test", follow_redirects=False)

    def detect(self, siswa_id: str, minute: int) -> None:
        moment = format_timestamp(START + timedelta(minutes=minute))
        payload = {"siswa_id": siswa_id, "track_id": 1, "skor_match": 0.9, "margin": 0.2}
        payload |= {"skor_pad": 0.9, "model_version": "uji-v1", "waktu_lintas": moment}
        self.node_emitter.emit("DETECTED", payload)

    def login(self, username: str) -> int:
        data = {"username": username, "password": PASSWORD}
        return self.teacher.post("/masuk", data=data).status_code

    def verify(self, count: int, **answers: str) -> int:
        page = self.teacher.get(f"/sesi/{self.sesi_id}").text
        csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        data = {"csrf": csrf, "hitung_kepala": str(count)}
        data |= {name: "ya" for name in re.findall(r'name="(audit:[^"]+)"', page)}
        data |= {f"hadir:sis-{key[1:]}": value for key, value in answers.items()}
        return self.teacher.post(f"/sesi/{self.sesi_id}", data=data).status_code

    def hub_tick(self) -> None:
        """Putaran penjadwal hub setiap menit."""

        with self.app.state.session_factory() as session:
            SessionScheduler(hooks=self.app.state.scheduler_hooks).tick(session)

    @property
    def sesi_id(self) -> str:
        return self.config["jadwal"][0]["sesi_id"]


@pytest.fixture
def school(tmp_path: Path) -> Iterator[School]:
    item = School(tmp_path)
    yield item
    item.database.close()
    item.app.state.db_engine.dispose()


def test_only_plain_teacher_accounts_are_synced(school: School) -> None:
    assert [item["username"] for item in school.config["guru"]] == ["guru"]
    assert school.config["jadwal"][0]["guru_ids"] == ["guru", "guru-admin"]
    assert school.login("guru-admin") == 401
    assert school.login("admin") == 401


def test_hub_down_verify_locally_then_sync(school: School) -> None:
    school.detect("sis-0101", 0)
    school.link.online = False
    assert school.login("guru") == 303
    assert school.verify(2, s0102="tidak", s0103="ya", s0104="tidak", s0105="tidak") == 303
    assert school.push() is PushResult.FAILED
    with school.app.state.session_factory() as session:
        assert session.scalars(select(NotifikasiOutbox)).all() == []

    # Hub sempat memutus izin sis-0104; jawaban guru tidak boleh menimpanya.
    # Seorang siswa lain baru melintas setelah guru menyimpan.
    with school.app.state.session_factory() as session:
        session.add(
            PengajuanIzin(
                siswa_id="sis-0104",
                kategori_izin=KategoriIzin.IZIN,
                status_izin=StatusIzin.DISETUJUI,
                mulai=DAY,
                selesai=DAY,
                sesi_ids=[school.sesi_id],
                diputuskan_pada=START - timedelta(hours=1),
            )
        )
        session.commit()
    school.link.online = True
    assert school.push() is PushResult.SENT
    school.hub_tick()
    with school.app.state.session_factory() as session:
        failures = session.scalars(
            select(LogAudit).where(LogAudit.aksi == "EVENT_EFEK_GAGAL")
        ).all()
        assert [row.detail for row in failures] == []
        sesi = session.get(Sesi, school.sesi_id)
        assert sesi.status_sesi == StatusSesi.FINAL
        assert sesi.terverifikasi_pada is not None
        rows = session.scalars(select(KehadiranSesi)).all()
        assert {row.siswa_id[-1]: row.status_hadir for row in rows} == {
            "1": StatusHadir.HADIR,
            "2": StatusHadir.ALFA,
            "3": StatusHadir.HADIR,
            "4": StatusHadir.IZIN,
            "5": StatusHadir.ALFA,
        }
        [outbox] = session.scalars(select(NotifikasiOutbox)).all()
        assert outbox.siswa_id == "sis-0102"
        assert outbox.keputusan_pnc in {KeputusanPnc.HOLD, KeputusanPnc.RELEASE}
        assert outbox.alasan_pnc != AlasanPnc.UNVERIFIED


def test_crossing_after_local_verification_does_not_block(school: School) -> None:
    school.now = START + timedelta(minutes=12)
    school.link.online = False
    school.login("guru")
    answers = dict.fromkeys(("s0102", "s0103", "s0104", "s0105"), "tidak")
    assert school.verify(1, **(answers | {"s0102": "ya"})) == 303
    school.now = START + timedelta(minutes=13)
    school.detect("sis-0101", 9)
    school.link.online = True
    assert school.push() is PushResult.SENT
    school.hub_tick()
    with school.app.state.session_factory() as session:
        assert session.get(Sesi, school.sesi_id).status_sesi == StatusSesi.FINAL
