"""TC-29: 60 pengguna dan 30 node simulasi terhadap hub yang sedang berjalan.

Pemilik: ST — ST-17.
Rujukan: SSOT §14 (NF-02, NF-03).

Basis data diisi dulu dengan ``tools.sim.school``; lihat README. Variabel:
``SIM_PASSWORD``, ``HUB_CA`` (CA hub untuk https), ``SIM_DATA_DIR``.
"""

from __future__ import annotations

import os
import random
import tempfile
from collections.abc import Mapping
from itertools import count
from pathlib import Path

from classgate_node.sync import HubResponse, TransportError
from locust import HttpUser, between, events, task

from tools.sim.node_sim import HubAdmin, SimNode
from tools.sim.school import teacher_username

PASSWORD = os.environ["SIM_PASSWORD"]
VERIFY = os.environ.get("HUB_CA") or True
CLASSES = 30
DATA_DIR = Path(os.environ.get("SIM_DATA_DIR") or tempfile.mkdtemp(prefix="classgate-beban-"))
_teachers, _nodes = count(), count()


class Teacher(HttpUser):
    """Guru membuka dasbor dan layar Verifikasi Sesi berulang kali."""

    fixed_count = 60
    wait_time = between(2, 6)

    def on_start(self) -> None:
        self.client.verify = VERIFY
        username = teacher_username(next(_teachers) % CLASSES + 1)
        body = {"username": username, "password": PASSWORD}
        self.client.post("/api/v1/auth/login", json=body)
        self.sessions: list[str] = []

    @task(3)
    def dashboard(self) -> None:
        self.client.get("/guru", name="G-01 /guru")
        reply = self.client.get("/api/v1/sesi/aktif", name="GET sesi/aktif")
        if reply.ok:
            self.sessions = [row["sesi_id"] for row in reply.json()]

    @task(5)
    def verification(self) -> None:
        if self.sessions:
            sesi_id = random.choice(self.sessions)
            self.client.get(f"/guru/sesi/{sesi_id}", name="G-02 /guru/sesi/{id}")
            self.client.get(f"/api/v1/sesi/{sesi_id}/kehadiran", name="GET kehadiran")


class LocustTransport:
    """Kirim permintaan node lewat klien Locust supaya ikut diukur."""

    def __init__(self, user: HttpUser) -> None:
        self.user = user

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        name = "node " + ("sync/events" if path.endswith("/events") else path.split("/")[-1])
        name = name.split("?")[0]
        reply = self.user.client.request(
            method, path, headers=dict(headers), data=body, name=name, timeout=10
        )
        if reply.status_code == 0:
            raise TransportError("hub tidak terjangkau")
        return HubResponse(
            reply.status_code,
            reply.content,
            {key.lower(): value for key, value in reply.headers.items()},
        )


class Node(HttpUser):
    """Node kelas: siswa melintas, heartbeat, dorong event, tarik konfigurasi."""

    fixed_count = 30
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        self.client.verify = VERIFY
        transport = LocustTransport(self)
        self.node = SimNode(next(_nodes) % CLASSES + 1, DATA_DIR, transport)
        admin = HubAdmin(transport, PASSWORD)
        admin.register(self.node.node_id, self.node.kelas_id, self.node.identity.public_key)
        self.client.cookies.clear()
        self.node.service.tick()
        self.queue = self.node.roster()
        random.shuffle(self.queue)

    @task(4)
    def crossing(self) -> None:
        if self.queue:
            self.node.cross(self.queue.pop())
        self.node.service.tick()

    @task(1)
    def heartbeat(self) -> None:
        self.node.heartbeat()

    def on_stop(self) -> None:
        self.node.client.push()
        self.node.close()


@events.quitting.add_listener
def check(environment, **_: object) -> None:
    """NF-02 (halaman guru beserta datanya) dan NF-03 menentukan kode keluar."""

    total = environment.stats.total
    pages = [
        entry
        for entry in environment.stats.entries.values()
        if entry.name.startswith(("G-0", "GET "))
    ]
    slowest = max((entry.get_response_time_percentile(0.95) for entry in pages), default=None)
    print(f"Gagal {total.fail_ratio:.2%}; p95 halaman guru terlambat {slowest} ms")
    passed = pages and total.fail_ratio <= 0.01 and slowest <= 2000
    environment.process_exit_code = 0 if passed else 1
