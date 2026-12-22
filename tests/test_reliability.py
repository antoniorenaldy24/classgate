"""ST-17: node offline 8 jam (TC-34) dan node kelas kedua (TC-40), waktu dipercepat."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from classgate_common.timeutil import WIB, now_wib
from classgate_hub.app import create_app
from classgate_hub.integrity import check_events
from classgate_hub.models import Base, EventNode, KehadiranSesi, Sesi
from classgate_hub.settings import Settings
from classgate_node.sync import HubResponse
from sqlalchemy import func, select
from test_node_hub_sync import HubLink

from tools.sim.node_sim import HubAdmin, SimNode
from tools.sim.school import seed_school

PASSWORD = "sandi-simulasi-uji"
DAY = now_wib().date() - timedelta(days=1)


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class CrashingLink(HubLink):
    """Hub yang mati setelah menyimpan batch pertama, sebelum membalas."""

    crash = False

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        if self.crash and path.endswith("/sync/events"):
            self.crash, self.lose_reply = False, True
        return super().request(method, path, headers=headers, body=body)


class Lab:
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
            seed_school(session, classes=2, students=36, password=PASSWORD, first_day=DAY)
        self.root, self.clock = tmp_path / "node", Clock()
        self.link = CrashingLink(self.app)
        self.nodes: list[SimNode] = []

    def add_node(self, number: int) -> SimNode:
        node = SimNode(number, self.root, self.link, monotonic=self.clock)
        admin = HubAdmin(HubLink(self.app), PASSWORD)
        admin.register(node.node_id, node.kelas_id, node.identity.public_key)
        self.nodes.append(node)
        return node

    def close(self) -> None:
        for node in self.nodes:
            node.close()
        self.app.state.db_engine.dispose()


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Lab]:
    item = Lab(tmp_path)
    yield item
    item.close()


def test_eight_hours_offline_then_sync_within_three_minutes(lab: Lab) -> None:
    node = lab.add_node(1)
    node.service.tick()
    assert node.synced
    before = node.store.last_seq
    students = node.roster()
    lab.link.online = False
    start = datetime.combine(DAY, time(7), tzinfo=WIB)
    crossings = {2 * index: siswa_id for index, siswa_id in enumerate(students)}
    for minute in range(8 * 60):
        node.at = start + timedelta(minutes=minute)
        node.heartbeat()
        if minute in crossings:
            node.cross(crossings[minute])
        lab.clock.now += 60
        node.service.tick()
    node.at = None
    written = node.store.last_seq
    assert written == before + 8 * 60 + len(students)
    assert node.store.pending_count() == written - before

    lab.link.online, lab.link.crash = True, True
    recovered = lab.clock.now
    while not node.synced:
        lab.clock.now += max(node.service.tick(), 0.1)
        assert lab.clock.now - recovered <= 180
    with lab.app.state.session_factory() as session:
        assert session.scalar(select(func.count(EventNode.event_id))) == written
        assert list(check_events(session)) == []
        first = session.scalar(select(Sesi.id).order_by(Sesi.mulai).limit(1))
        present = select(func.count()).where(
            KehadiranSesi.sesi_id == first, KehadiranSesi.waktu_lintas.is_not(None)
        )
        assert session.scalar(present) > 0


def test_second_class_node_needs_only_registration(lab: Lab) -> None:
    first, second = lab.add_node(1), lab.add_node(2)
    for node in (first, second):
        node.service.tick()
        node.cross(node.roster()[0])
        node.client.push()
        assert node.synced
    assert not set(first.roster()) & set(second.roster())
