"""ST-07: node baru dipasang dengan kode pendek, dan node rusak diganti."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from classgate_common.timeutil import now_wib
from classgate_hub.app import create_app
from classgate_hub.ingest.pairing import issue_code
from classgate_hub.integrity import check_audit, check_events
from classgate_hub.models import Base, Kelas, Node, Pengguna
from classgate_hub.settings import Settings
from classgate_node.identity import DATABASE_NAME, load_identity
from classgate_node.pairing import PairingError, PairResult, hub_address, pair
from classgate_node.store import EventStore, NodeDatabase
from classgate_node.sync import SyncClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_node_hub_sync import HubLink

from tools.sim.school import seed_school

PASSWORD = "sandi-simulasi-uji"
PIN = "ab" * 32
KELAS = "kls-x1"


@pytest.fixture
def hub(tmp_path: Path) -> Iterator[FastAPI]:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
        hub_cert_fingerprint=PIN,
        hub_url="192.168.1.10",
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        seed_school(session, classes=2, students=2, opt_out=0, password=PASSWORD)
    yield app
    app.state.db_engine.dispose()


def new_code(hub: FastAPI, *, replace: bool = False, age: timedelta = timedelta()) -> str:
    with hub.state.session_factory() as session:
        admin = session.scalar(select(Pengguna).where(Pengguna.username == "sim-admin"))
        moment = now_wib() - age
        return issue_code(session, KELAS, replace=replace, actor=admin.id, now=moment).kode


def connect(hub: FastAPI, folder: Path, code: str, *, seen: str = PIN) -> PairResult:
    """``seen`` adalah sidik jari yang dilihat node di jaringan."""

    link = HubLink(hub)
    return pair(
        folder,
        "192.168.1.10",
        code,
        address="192.168.1.21",
        fingerprint=lambda _: seen,
        transport=lambda *_: link,
    )


def push(hub: FastAPI, folder: Path) -> tuple[bool, int]:
    database = NodeDatabase(folder / DATABASE_NAME)
    identity = load_identity(folder, database)
    store = EventStore(database, identity.node_id, identity.private_key)
    store.append("NODE_START", {"versi_software": "0", "alasan": "uji"})
    SyncClient(store, identity, HubLink(hub)).push()
    pending = store.pending_count()
    database.close()
    return pending == 0, pending


def test_typed_code_is_enough(hub: FastAPI, tmp_path: Path) -> None:
    code = new_code(hub).lower().replace("-", " ")
    result = connect(hub, tmp_path / "a", code)
    assert (result.node_id, result.kelas) == ("node-x1", "X1")
    assert (result.hub_url, result.fingerprint) == ("https://192.168.1.10", PIN)
    assert push(hub, tmp_path / "a")[0]
    # Balasan hilang: perangkat yang sama boleh mengulang, perangkat lain tidak.
    assert connect(hub, tmp_path / "a", code).node_id == "node-x1"
    with pytest.raises(PairingError, match="sudah dipakai"):
        connect(hub, tmp_path / "b", code)


def test_wrong_expired_or_superseded_code(hub: FastAPI, tmp_path: Path) -> None:
    expired = new_code(hub, age=timedelta(hours=25))
    old = new_code(hub)
    new_code(hub)
    for code in ("AAAA-BBBB-CCCC", expired, old):
        with pytest.raises(PairingError, match="kedaluwarsa"):
            connect(hub, tmp_path / "a", code)
    with pytest.raises(PairingError, match="12 huruf"):
        connect(hub, tmp_path / "a", "ABC")


def test_impostor_between_node_and_hub_is_rejected(hub: FastAPI, tmp_path: Path) -> None:
    code = new_code(hub)
    with pytest.raises(PairingError):
        connect(hub, tmp_path / "a", code, seen="cd" * 32)
    with hub.state.session_factory() as session:
        assert session.get(Node, "node-x1").pubkey_ed25519 is None


def test_replacement_keeps_history_and_blocks_old_node(hub: FastAPI, tmp_path: Path) -> None:
    connect(hub, tmp_path / "lama", new_code(hub))
    assert push(hub, tmp_path / "lama")[0]
    code = new_code(hub, replace=True)
    assert push(hub, tmp_path / "lama")[0], "node lama bekerja sampai penggantinya terpasang"
    assert connect(hub, tmp_path / "baru", code).node_id == "node-x1-2"
    assert push(hub, tmp_path / "baru")[0]
    assert not push(hub, tmp_path / "lama")[0]
    with hub.state.session_factory() as session:
        assert session.get(Kelas, KELAS).node_id == "node-x1-2"
        assert [*check_events(session), *check_audit(session)] == []


def test_same_device_reconnects_with_its_identity(hub: FastAPI, tmp_path: Path) -> None:
    """Sertifikat hub diganti: node lama cukup memasukkan kode baru."""

    connect(hub, tmp_path / "a", new_code(hub))
    assert push(hub, tmp_path / "a")[0]
    code = new_code(hub, replace=True)
    for _ in range(2):  # aman diulang
        assert connect(hub, tmp_path / "a", code).node_id == "node-x1"
    assert push(hub, tmp_path / "a")[0]
    with hub.state.session_factory() as session:
        assert session.get(Node, "node-x1-2") is None
        assert session.get(Node, "node-x1").alamat == "192.168.1.21"


def test_admin_endpoint_shows_code_and_guards_active_node(hub: FastAPI, tmp_path: Path) -> None:
    client = TestClient(hub)
    login = {"username": "sim-admin", "password": PASSWORD}
    token = client.post("/api/v1/auth/login", json=login).json()["csrf_token"]
    headers = {"X-CSRF-Token": token}
    path = "/api/v1/admin/nodes/kode"
    assert client.post(path, json={"kelas_id": KELAS}).status_code == 403
    reply = client.post(path, json={"kelas_id": KELAS}, headers=headers)
    assert reply.status_code == 201 and reply.json()["alamat_hub"] == "192.168.1.10"
    connect(hub, tmp_path / "a", reply.json()["kode"])
    reply = client.post(path, json={"kelas_id": KELAS}, headers=headers)
    assert reply.json()["error"]["code"] == "KELAS_SUDAH_ADA_NODE"
    teacher = TestClient(hub)
    login["username"] = "sim-guru-01"
    token = teacher.post("/api/v1/auth/login", json=login).json()["csrf_token"]
    reply = teacher.post(path, json={"kelas_id": KELAS}, headers={"X-CSRF-Token": token})
    assert reply.status_code == 403


@pytest.mark.parametrize("text", ["http://1.2.3.4", "https://hub/x", "", "https://"])
def test_bad_hub_address(text: str) -> None:
    with pytest.raises(PairingError):
        hub_address(text)
