"""ST-12: 30 node simulasi terdaftar dan sinkron ke hub HTTP sungguhan."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from classgate_hub.app import create_app
from classgate_hub.models import Base, EventNode, Node
from classgate_hub.settings import Settings
from classgate_node.sync import PinnedHubTransport, PushResult
from sqlalchemy import func, select

from tools.sim.node_sim import HubAdmin, SimulationError, build_fleet, main, report, run_fleet
from tools.sim.school import class_code, seed_school

PASSWORD = "sandi-simulasi-uji"


class Hub:
    def __init__(self, tmp_path: Path, classes: int) -> None:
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
            seed_school(session, classes=classes, students=6, password=PASSWORD)
        with socket.create_server(("127.0.0.1", 0)) as probe:
            port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, port=port, log_config=None))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            assert self.thread.is_alive()
            time.sleep(0.01)

    def transport(self) -> PinnedHubTransport:
        return PinnedHubTransport(self.url, timeout=30)

    def count(self, column: Any) -> int:
        with self.app.state.session_factory() as session:
            return session.scalar(select(func.count(column))) or 0

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)
        self.app.state.db_engine.dispose()


@pytest.fixture
def hub(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Hub]:
    item = Hub(tmp_path, getattr(request, "param", 2))
    yield item
    item.close()


@pytest.mark.parametrize("hub", [30], indirect=True)
def test_thirty_nodes_register_and_sync(hub: Hub, tmp_path: Path) -> None:
    admin = HubAdmin(hub.transport(), PASSWORD)
    nodes = build_fleet(30, tmp_path / "node", hub.transport, admin)
    try:
        result = run_fleet(nodes, seconds=5)
        assert (result.nodes, result.synced, result.failures) == (30, 30, 0)
        # 4 siswa opt-in per kelas, status kamera, heartbeat, dan CONFIG_APPLIED.
        assert result.events == 30 * 7
        assert hub.count(EventNode.event_id) == result.events
        assert hub.count(Node.pubkey_ed25519) == 30
        assert all(node.store.verify_chain().valid for node in nodes)
    finally:
        for node in nodes:
            node.close()


def test_golden_scenario_is_shifted_and_resigned(hub: Hub, tmp_path: Path) -> None:
    [node] = build_fleet(1, tmp_path / "node", hub.transport, HubAdmin(hub.transport(), PASSWORD))
    try:
        assert node.config.pull()
        day = date(2026, 12, 21)
        assert node.play("tc19-k2-inheritance", day) == 1
        event = node.store.pending()[-1]
        assert event["ts"].startswith("2026-12-21T07:03")
        assert event["payload"]["waktu_lintas"].startswith("2026-12-21T07:03")
        assert node.client.push() is PushResult.SENT
        assert report([node]).synced == 1
        with pytest.raises(SimulationError):
            node.play("../events", day)
    finally:
        node.close()


def test_command_line_reruns_with_saved_keys(
    hub: Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SIM_PASSWORD", PASSWORD)
    args = ["--hub", hub.url, "--nodes", "2", "--seconds", "1", "--data-dir", str(tmp_path / "n")]
    assert main(args) == 0
    assert main(args) == 0
    assert "node tersinkron 2/2" in capsys.readouterr().out
    monkeypatch.setenv("SIM_PASSWORD", "salah")
    assert main(args) == 1


def test_school_refuses_non_empty_database(hub: Hub) -> None:
    with (
        hub.app.state.session_factory() as session,
        pytest.raises(ValueError, match="sudah berisi siswa"),
    ):
        seed_school(session, classes=1, password=PASSWORD)


def test_class_codes_match_fixtures() -> None:
    assert [class_code(number) for number in (1, 30, 31, 90)] == ["x1", "x30", "xi1", "xii30"]
    with pytest.raises(ValueError, match="nomor kelas"):
        class_code(0)
