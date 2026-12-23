"""Uji integrasi node-hub ST-04 s.d. ST-07 (TC-07, TC-08, TC-34 versi lokal).

Kode node dan hub asli dipakai; hanya lapisan jaringan yang diganti TestClient.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path

import numpy as np
import pytest
from classgate_common.enums import Peran, StatusConsent
from classgate_common.timeutil import format_timestamp, now_wib
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.models import (
    Base,
    ConsentBiometrik,
    EventNode,
    KarantinaEvent,
    Kelas,
    Node,
    Siswa,
    TemplateMeta,
    TiketKoreksi,
    WaliMurid,
)
from classgate_hub.settings import Settings
from classgate_node.identity import NodeIdentity, initialize
from classgate_node.store import EncryptedTemplateStore, EventStore, NodeDatabase, StoreEmitter
from classgate_node.sync import (
    ConfigSync,
    HubResponse,
    NodeRuntimeContext,
    PushResult,
    SyncClient,
    SyncService,
    TransportError,
    template_delete_handler,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

NODE = "node-x1"
PASSWORD = "sandi-uji-e2e"


class HubLink:
    """Jaringan antara node dan hub; dapat diputus atau kehilangan balasan."""

    def __init__(self, app: FastAPI) -> None:
        self.client = TestClient(app)
        self.online = True
        self.lose_reply = False

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        if not self.online:
            raise TransportError("hub mati")
        response = self.client.request(method, path, headers=dict(headers), content=body)
        if self.lose_reply:
            self.lose_reply = False
            raise TransportError("balasan hilang")
        return HubResponse(response.status_code, response.content, dict(response.headers))


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class System:
    def __init__(self, tmp_path: Path) -> None:
        settings = Settings(
            _env_file=None,
            database_url=f"sqlite:///{tmp_path / 'hub.db'}",
            environment="test",
            log_level="CRITICAL",
            session_cookie_secure=False,
        )
        self.app = create_app(settings)
        Base.metadata.create_all(self.app.state.db_engine)
        with self.app.state.session_factory() as session:
            create_user(
                session, username="admin", password=PASSWORD, nama="Admin", roles=[Peran.ADMIN_TI]
            )
            session.add(Kelas(id="kls-x1", nama_rombel="X-1", tahun_ajaran="2026/2027"))
            session.add(WaliMurid(id="wali-0101", nama="Wali Uji", no_whatsapp="+628000000001"))
            session.flush()
            session.add(
                Siswa(
                    id="sis-0101",
                    nisn="0099000001",
                    nama="Siswa Uji",
                    kelas_id="kls-x1",
                    opt_in=True,
                )
            )
            session.flush()
            session.add(
                ConsentBiometrik(
                    siswa_id="sis-0101",
                    wali_id="wali-0101",
                    status_consent=StatusConsent.AKTIF,
                    tgl_berlaku=now_wib().date(),
                )
            )
            session.commit()
        self.admin = TestClient(self.app)
        login = self.admin.post(
            "/api/v1/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        self.csrf = {"X-CSRF-Token": login.json()["csrf_token"]}

        self.identity: NodeIdentity = initialize(tmp_path / "node", NODE)
        reply = self.admin.post(
            "/api/v1/admin/nodes",
            json={"node_id": NODE, "kelas_id": "kls-x1", "pubkey": self.identity.public_key},
            headers=self.csrf,
        )
        assert reply.status_code == 201, reply.text
        self.database = NodeDatabase(tmp_path / "node" / "node.db")
        self.store = EventStore(self.database, NODE, self.identity.private_key)
        self.link = HubLink(self.app)
        self.clock = Clock()
        self.emitter = StoreEmitter(self.store)
        self.templates = EncryptedTemplateStore(
            self.database, self.identity.template_key, self.emitter
        )
        self.runtime = NodeRuntimeContext(self.database)
        self.client = SyncClient(self.store, self.identity, self.link)
        config = ConfigSync(
            self.database,
            self.identity,
            self.link,
            self.emitter,
            self.runtime,
            handlers={"TEMPLATE_DELETE": template_delete_handler(self.templates)},
        )
        self.service = SyncService(self.client, config, monotonic=self.clock)

    def beat(self) -> None:
        self.emitter.emit(
            "HEARTBEAT",
            {"cpu_pct": 40.0, "ram_mb": 800.0, "disk_free_mb": 9000.0, "fps": 12.0, "skew_ms": 0.0},
        )

    def advance(self, seconds: float, *, beat_every: float = 10.0) -> None:
        """Majukan waktu; satu event tiap ``beat_every`` detik."""

        end = self.clock.now + seconds
        while self.clock.now < end:
            self.beat()
            self.clock.now += beat_every
            self.service.tick()

    def hub_events(self) -> list[EventNode]:
        with self.app.state.session_factory() as session:
            return list(session.scalars(select(EventNode).order_by(EventNode.seq)).all())


@pytest.fixture()
def system(tmp_path: Path) -> Iterator[System]:
    item = System(tmp_path)
    yield item
    item.database.close()
    item.app.state.db_engine.dispose()


def test_tc07_hub_down_one_hour_then_everything_arrives_once(system: System) -> None:
    system.advance(60)
    before = len(system.hub_events())
    assert before > 0
    system.link.online = False
    system.advance(3600)
    assert len(system.hub_events()) == before
    assert system.store.pending_count() >= 360
    system.link.online = True
    system.advance(60)
    events = system.hub_events()
    assert [event.seq for event in events] == list(range(1, system.store.last_seq + 1))
    assert len({event.event_id for event in events}) == len(events)
    assert system.store.pending_count() == 0
    assert system.store.verify_chain().valid


def test_lost_reply_does_not_duplicate(system: System) -> None:
    for _ in range(5):
        system.beat()
    system.link.lose_reply = True
    assert system.client.push() is PushResult.FAILED
    assert len(system.hub_events()) == 5
    system.beat()
    assert system.client.push() is PushResult.SENT
    assert [event.seq for event in system.hub_events()] == [1, 2, 3, 4, 5, 6]


def test_tc08_edited_row_in_node_database_is_quarantined(system: System) -> None:
    for _ in range(3):
        system.beat()
    with system.database.transaction() as connection:
        connection.execute(
            "UPDATE event_outbox SET envelope_json = replace(envelope_json, '\"fps\":12.0',"
            " '\"fps\":99.0') WHERE seq = 2"
        )
    assert not system.store.verify_chain().valid
    assert system.client.push() is PushResult.QUARANTINED
    assert system.hub_events() == []
    with system.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KarantinaEvent)) == 1
        assert session.scalars(select(TiketKoreksi)).one().jenis == "INTEGRITAS"


def test_config_and_template_delete_command_roundtrip(system: System) -> None:
    system.service.tick()
    assert system.runtime.param("n_min") == 5
    system.templates.put("sis-0101", "sface-v1", np.ones((3, 8), dtype=np.float32))
    system.emitter.emit(
        "ENROLLED", {"siswa_id": "sis-0101", "model_version": "sface-v1", "jumlah_template": 3}
    )
    assert list(system.templates.roster_templates("kls-x1")) == ["sis-0101"]
    reply = system.admin.post(
        f"/api/v1/admin/nodes/{NODE}/perintah",
        json={"type": "TEMPLATE_DELETE", "args": {"siswa_id": "sis-0101", "alasan": "lulus"}},
        headers=system.csrf,
    )
    assert reply.status_code == 201, reply.text
    system.advance(130)
    assert system.templates.roster_templates("kls-x1") == {}
    node = system.admin.get("/api/v1/admin/nodes").json()[0]
    assert node["perintah"][0]["status"] == "SELESAI"
    with system.app.state.session_factory() as session:
        meta = session.get(TemplateMeta, ("sis-0101", NODE, "sface-v1"))
        assert meta.dihapus_pada is not None
        assert session.get(Node, NODE).last_seq == system.store.last_seq


def test_events_sent_match_contract_schema(system: System) -> None:
    from jsonschema import Draft202012Validator

    root = Path(__file__).resolve().parents[1]
    schema = json.loads((root / "contracts/event.schema.json").read_text(encoding="utf-8"))
    system.beat()
    stamp = format_timestamp(now_wib())
    system.emitter.emit("CAMERA_STATUS", {"status": "OK", "sejak": stamp, "detail": None})
    for event in system.store.pending():
        Draft202012Validator(schema).validate(event)
