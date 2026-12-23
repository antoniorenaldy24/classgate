"""N node simulasi bertanda tangan sah terhadap hub yang sedang berjalan.

Pemilik: ST — ST-12.
Rujukan: SSOT §8, §10.3; TASKS.md ST-12.

Penyimpanan, tanda tangan, dan sinkronisasi memakai kode node yang asli; hanya
kamera yang diganti event buatan. Dua mode:

* acak  : siswa opt-in tiap kelas melintas selama ``--seconds``;
* emas  : ``--scenario`` memutar ``contracts/fixtures/scenarios`` di node pertama.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import random
import re
import statistics
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from classgate_common.timeutil import WIB, format_timestamp, now_wib, parse_timestamp
from classgate_node.identity import DATABASE_NAME, IdentityError, initialize, load_identity
from classgate_node.store import EncryptedTemplateStore, EventStore, NodeDatabase, StoreEmitter
from classgate_node.sync import (
    ConfigSync,
    HubResponse,
    HubTransport,
    NodeRuntimeContext,
    PinnedHubTransport,
    PushResult,
    SyncClient,
    SyncService,
    TransportError,
    template_delete_handler,
)

from .school import ADMIN, class_code

SCENARIOS: Final = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "scenarios"
TIMESTAMP: Final = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
HEARTBEAT_S: Final = 60.0


class SimulationError(Exception):
    """Simulasi tidak dapat dilanjutkan."""


@dataclass
class TimedTransport:
    """Catat lama setiap permintaan ke hub."""

    inner: HubTransport
    seconds: list[float] = field(default_factory=list)
    failures: int = 0

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        begin = time.perf_counter()
        try:
            response = self.inner.request(method, path, headers=headers, body=body)
        except TransportError:
            self.failures += 1
            raise
        self.seconds.append(time.perf_counter() - begin)
        return response


class HubAdmin:
    """Masuk sebagai Admin TI untuk mendaftarkan kunci publik node."""

    def __init__(self, transport: HubTransport, password: str, username: str = ADMIN) -> None:
        self._transport = transport
        self._headers = {"Content-Type": "application/json"}
        reply = self._post("/api/v1/auth/login", {"username": username, "password": password})
        if reply.status != 200:
            raise SimulationError(f"masuk sebagai {username} ditolak hub ({reply.status})")
        self._headers["Cookie"] = reply.headers["set-cookie"].split(";")[0]
        self._headers["X-CSRF-Token"] = json.loads(reply.body)["csrf_token"]

    def _post(self, path: str, body: dict[str, Any]) -> HubResponse:
        return self._transport.request(
            "POST", path, headers=self._headers, body=json.dumps(body).encode()
        )

    def register(self, node_id: str, kelas_id: str, pubkey: str) -> None:
        """Daftarkan node; node yang sudah terdaftar dengan kunci ini diterima."""

        body = {"node_id": node_id, "kelas_id": kelas_id, "pubkey": pubkey}
        reply = self._post("/api/v1/admin/nodes", body)
        if reply.status not in {201, 409}:
            raise SimulationError(f"pendaftaran {node_id} ditolak hub ({reply.status})")


class SimNode:
    """Satu node lengkap tanpa kamera."""

    def __init__(
        self,
        number: int,
        root: Path,
        transport: HubTransport,
        *,
        seed: int = 0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        code = class_code(number)
        self.node_id, self.kelas_id = f"node-{code}", f"kls-{code}"
        self.random = random.Random(f"{seed}:{self.node_id}")
        self.transport = TimedTransport(transport)
        self.at: datetime | None = None
        directory = root / self.node_id
        with contextlib.suppress(IdentityError):  # sudah ada dari simulasi sebelumnya
            initialize(directory, self.node_id)
        self.database = NodeDatabase(directory / DATABASE_NAME)
        self.identity = load_identity(directory, self.database)
        self.store = EventStore(
            self.database,
            self.node_id,
            self.identity.private_key,
            clock=lambda: self.at or now_wib(),
        )
        self.emitter = StoreEmitter(self.store)
        templates = EncryptedTemplateStore(self.database, self.identity.template_key, self.emitter)
        self.runtime = NodeRuntimeContext(self.database)
        self.config = ConfigSync(
            self.database,
            self.identity,
            self.transport,
            self.emitter,
            self.runtime,
            handlers={"TEMPLATE_DELETE": template_delete_handler(templates)},
        )
        self.client = SyncClient(self.store, self.identity, self.transport)
        self.service = SyncService(self.client, self.config, monotonic=monotonic)

    @property
    def synced(self) -> bool:
        """True bila konfigurasi diterima dan tidak ada event tertunda."""

        return self.runtime.config_version is not None and self.store.pending_count() == 0

    def roster(self) -> list[str]:
        """Siswa yang boleh dikenali kamera."""

        rows = self.database.query("SELECT siswa_id FROM roster WHERE opt_in = 1 ORDER BY siswa_id")
        return [str(row["siswa_id"]) for row in rows]

    def cross(self, siswa_id: str) -> None:
        """Satu siswa melintas dan dikenali."""

        self.emitter.emit(
            "DETECTED",
            {
                "siswa_id": siswa_id,
                "track_id": self.random.randrange(1, 100_000),
                "skor_match": round(self.random.uniform(0.7, 0.95), 3),
                "margin": round(self.random.uniform(0.06, 0.3), 3),
                "skor_pad": round(self.random.uniform(0.8, 0.99), 3),
                "model_version": "simulasi-v1",
                "waktu_lintas": format_timestamp(self.at or now_wib()),
            },
        )

    def heartbeat(self) -> None:
        """Kondisi node yang sehat."""

        metrics = {"cpu_pct": 35.0, "ram_mb": 2048.0, "disk_free_mb": 50_000.0}
        self.emitter.emit("HEARTBEAT", metrics | {"fps": 12.0, "skew_ms": 0.0})

    def play(self, scenario: str, day: date) -> int:
        """Putar event emas dengan tanda tangan node ini, digeser ke tanggal ``day``."""

        path = SCENARIOS / scenario / "events.json"
        if path.parent.parent != SCENARIOS or not path.is_file():
            raise SimulationError(f"skenario {scenario} tidak ada")
        events = json.loads(path.read_text(encoding="utf-8"))["events"]
        first = parse_timestamp(events[0]["ts"]).astimezone(WIB).date()
        shift = day - first
        try:
            for event in events:
                self.at = parse_timestamp(event["ts"]) + shift
                self.emitter.emit(event["type"], _shifted(event["payload"], shift))
        finally:
            self.at = None
        return len(events)

    def run(self, seconds: float, stop: threading.Event) -> None:
        """Mode acak: semua siswa opt-in melintas sekali, tersebar merata."""

        begin = time.monotonic()
        self.emitter.emit("CAMERA_STATUS", _camera_ok())
        # Node nyata tidak menyala serempak; sebar tarikan pertama dalam 2 s.
        stop.wait(self.random.uniform(0, min(2.0, seconds / 10)))
        self.service.tick()
        plan = sorted((self.random.uniform(0, seconds * 0.8), item) for item in self.roster())
        next_beat = 0.0
        while (elapsed := time.monotonic() - begin) < seconds and not stop.is_set():
            if elapsed >= next_beat:
                self.heartbeat()
                next_beat += HEARTBEAT_S
            while plan and plan[0][0] <= elapsed:
                self.cross(plan.pop(0)[1])
            delay = self.service.tick()
            stop.wait(min(delay, 0.25))
        self.client.push()

    def close(self) -> None:
        """Tutup basis data."""

        self.database.close()


def _camera_ok() -> dict[str, Any]:
    return {"status": "OK", "sejak": format_timestamp(now_wib()), "detail": "simulasi"}


def _shifted(value: Any, shift: timedelta) -> Any:
    if isinstance(value, dict):
        return {key: _shifted(item, shift) for key, item in value.items()}
    if isinstance(value, list):
        return [_shifted(item, shift) for item in value]
    if isinstance(value, str) and TIMESTAMP.match(value):
        return format_timestamp(parse_timestamp(value) + shift)
    return value


@dataclass(frozen=True)
class FleetReport:
    """Ringkasan satu simulasi."""

    nodes: int
    synced: int
    events: int
    requests: int
    failures: int
    p50_ms: float
    p95_ms: float
    max_ms: float

    def __str__(self) -> str:
        return (
            f"node tersinkron {self.synced}/{self.nodes} | event {self.events} |"
            f" permintaan {self.requests}, gagal {self.failures} |"
            f" p50 {self.p50_ms:.0f} ms, p95 {self.p95_ms:.0f} ms, maks {self.max_ms:.0f} ms"
        )


def report(nodes: Sequence[SimNode]) -> FleetReport:
    """Hitung ringkasan dari semua node."""

    times = sorted(value * 1000 for node in nodes for value in node.transport.seconds)
    p95 = statistics.quantiles(times, n=20, method="inclusive")[-1] if len(times) > 1 else 0.0
    return FleetReport(
        nodes=len(nodes),
        synced=sum(1 for node in nodes if node.synced),
        events=sum(node.store.last_seq for node in nodes),
        requests=len(times),
        failures=sum(node.transport.failures for node in nodes),
        p50_ms=statistics.median(times) if times else 0.0,
        p95_ms=p95,
        max_ms=times[-1] if times else 0.0,
    )


def build_fleet(
    count: int,
    root: Path,
    transport: Callable[[], HubTransport],
    admin: HubAdmin,
    *,
    seed: int = 0,
) -> list[SimNode]:
    """Buat ``count`` node dan daftarkan kuncinya di hub."""

    nodes = [SimNode(number, root, transport(), seed=seed) for number in range(1, count + 1)]
    for node in nodes:
        admin.register(node.node_id, node.kelas_id, node.identity.public_key)
    return nodes


def run_fleet(nodes: Sequence[SimNode], seconds: float) -> FleetReport:
    """Jalankan semua node bersamaan, satu thread per node."""

    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        jobs = [pool.submit(node.run, seconds, stop) for node in nodes]
        try:
            for job in jobs:
                job.result()
        except BaseException:
            stop.set()
            raise
    return report(nodes)


def main(argv: Sequence[str] | None = None) -> int:
    """Kode keluar 0 hanya bila semua node tersinkron."""

    parser = argparse.ArgumentParser(prog="python -m tools.sim.node_sim", description=__doc__)
    parser.add_argument("--hub", default="http://127.0.0.1:8000")
    parser.add_argument("--fingerprint", help="SHA-256 sertifikat hub; wajib untuk https")
    parser.add_argument("--nodes", type=int, default=30)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--data-dir", type=Path, default=Path("var/sim"))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--scenario", help="nama folder di contracts/fixtures/scenarios")
    parser.add_argument("--date", type=date.fromisoformat, help="tanggal skenario; bawaan hari ini")
    options = parser.parse_args(argv)
    logging.basicConfig(level="WARNING", format="%(levelname)s %(name)s: %(message)s")
    password = os.environ.get("SIM_PASSWORD")
    if not password:
        parser.error("isi SIM_PASSWORD dengan sandi akun sim-admin")

    def transport() -> HubTransport:
        return PinnedHubTransport(options.hub, options.fingerprint)

    nodes: list[SimNode] = []
    try:
        admin = HubAdmin(transport(), password)
        count = 1 if options.scenario else options.nodes
        nodes = build_fleet(count, options.data_dir, transport, admin, seed=options.seed)
        print(f"{len(nodes)} node terdaftar di hub")
        if options.scenario:
            nodes[0].config.pull()
            nodes[0].play(options.scenario, options.date or now_wib().date())
            if nodes[0].client.push() is not PushResult.SENT:
                raise SimulationError("hub tidak menerima event skenario")
            result = report(nodes)
        else:
            result = run_fleet(nodes, options.seconds)
    except (SimulationError, TransportError) as exc:
        print(f"Gagal: {exc}")
        return 1
    finally:
        for node in nodes:
            node.close()
    print(result)
    return 0 if result.synced == result.nodes else 1


if __name__ == "__main__":
    raise SystemExit(main())
