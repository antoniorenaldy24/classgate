"""Uji runner ST-18: watchdog, alasan DEGRADED, enrolmen, dan bangkit dari kill -9."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from classgate_common.config import NodeConfig
from classgate_common.timeutil import format_timestamp, now_wib
from classgate_node import runner
from classgate_node.identity import DATABASE_NAME, initialize
from classgate_node.interfaces import Frame
from classgate_node.runner import (
    ConfigurationError,
    EnrollJob,
    NodeService,
    NodeSettings,
    PipelineStuck,
    VisionWorker,
)
from classgate_node.store import EventStore, NodeDatabase
from classgate_node.sync import TransportError
from classgate_node.vision.models import ModelsUnavailable, load_models
from test_sync import NODE, config_body


class OfflineHub:
    def request(self, *_: object, **__: object) -> object:
        raise TransportError("hub mati")


class ListSource:
    """Kirim frame selama ``feeding``; berhenti saat ditutup."""

    def __init__(self) -> None:
        self.closed = threading.Event()
        self.feeding = threading.Event()
        self.feeding.set()

    def frames(self) -> Iterator[Frame]:
        index = 0
        while not self.closed.wait(0.002):
            if self.feeding.is_set():
                yield Frame(np.zeros((8, 8, 3), np.uint8), format_timestamp(now_wib()), index, 0)
                index += 1

    def close(self) -> None:
        self.closed.set()


class StubPipeline:
    def __init__(self, fail: bool = False) -> None:
        self.active_tracks: tuple[object, ...] = ()
        self.frames = 0
        self.finished = False
        self.fail = fail

    def process_frame(self, frame: Frame) -> None:
        self.frames += 1
        if self.fail:
            raise RuntimeError("galat uji")

    def finish(self) -> None:
        self.finished = True


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def wait_for(check: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "waktu tunggu habis"
        time.sleep(0.005)


def make_service(tmp_path: Path, **options: object) -> NodeService:
    initialize(tmp_path, NODE)
    settings = NodeSettings(
        data_dir=tmp_path,
        hub_url="http://127.0.0.1:1",
        camera_url="rtsp://uji",
        model_manifest=tmp_path / "manifest.yaml",
    )
    values: dict[str, object] = {
        "transport": OfflineHub(),
        "source_factory": ListSource,
        "fallback_port": None,
    }
    return NodeService(settings, **(values | options))  # type: ignore[arg-type]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[NodeService]:
    clock = Clock()
    item = make_service(tmp_path, monotonic=clock)
    item.clock = clock  # type: ignore[attr-defined]
    yield item
    item.close()


def profile(version: int) -> dict[str, object]:
    return config_body()["placement_profile"] | {"versi": version}


# --- alasan pencatatan mati --------------------------------------------------


def test_reports_degraded_until_profile_and_models_exist(service: NodeService) -> None:
    assert service._build_pipeline() is None
    assert "konfigurasi hub" in str(service.health._fault)
    service.config.apply(NodeConfig.model_validate(config_body(placement_profile=profile(0))))
    assert service._build_pipeline() is None
    assert "profil penempatan" in str(service.health._fault)
    service.config.apply(NodeConfig.model_validate(config_body(2, placement_profile=profile(1))))
    assert service._build_pipeline() is None
    assert "manifest" in str(service.health._fault)


def test_fault_reaches_health_event(service: NodeService) -> None:
    service._start_worker()
    wait_for(lambda: service.health.seconds_since_frame() is not None and service.health._fault)
    service.health.tick()
    events = [e["payload"] for e in service.store.pending() if e["type"] == "CAMERA_STATUS"]
    assert events[-1]["status"] == "DEGRADED"
    assert "konfigurasi hub" in events[-1]["detail"]


# --- watchdog ----------------------------------------------------------------


def test_restarts_after_30_s_without_frames(service: NodeService) -> None:
    sources: list[ListSource] = []

    def factory() -> ListSource:
        sources.append(ListSource())
        return sources[-1]

    service._source_factory = factory
    pipelines: list[StubPipeline] = []
    service._build_pipeline = lambda: pipelines.append(StubPipeline()) or pipelines[-1]  # type: ignore
    service._start_worker()
    wait_for(lambda: pipelines and pipelines[0].frames)
    sources[0].feeding.clear()
    time.sleep(0.02)
    clock = service.clock  # type: ignore[attr-defined]
    clock.now += 29
    service.supervise()
    assert service.restarts == 0
    clock.now += 1
    service.supervise()
    assert service.restarts == 1
    assert sources[0].closed.is_set() and pipelines[0].finished
    wait_for(lambda: len(pipelines) == 2 and pipelines[1].frames)


def test_crashed_pipeline_restarts_and_is_not_reported_ok(service: NodeService) -> None:
    made: list[StubPipeline] = []
    service._build_pipeline = lambda: made.append(StubPipeline(fail=not made)) or made[-1]  # type: ignore
    service._start_worker()
    wait_for(lambda: not service.worker.alive)  # type: ignore[union-attr]
    assert "galat" in str(service.health._fault)
    service.supervise()
    assert service.restarts == 0
    service.clock.now += 5  # type: ignore[attr-defined]
    service.supervise()
    assert service.restarts == 1
    wait_for(lambda: len(made) == 2 and made[1].frames)


def test_stuck_camera_thread_ends_the_process(
    service: NodeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "STUCK_S", 0.01)
    stuck = SimpleNamespace(alive=True, last_frame=0.0, stop=lambda timeout: False)
    service.worker = stuck  # type: ignore[assignment]
    with pytest.raises(PipelineStuck):
        service.supervise()


def test_config_change_rebuilds_pipeline_between_tracks(service: NodeService) -> None:
    made: list[StubPipeline] = []
    service._build_pipeline = lambda: made.append(StubPipeline()) or made[-1]  # type: ignore
    service._start_worker()
    wait_for(lambda: made and made[0].frames)
    made[0].active_tracks = (object(),)
    service.config.apply(NodeConfig.model_validate(config_body()))
    time.sleep(0.05)
    assert len(made) == 1
    made[0].active_tracks = ()
    wait_for(lambda: len(made) == 2)
    assert made[0].finished


# --- enrolmen ----------------------------------------------------------------


def _worker(session: object) -> tuple[VisionWorker, list[tuple[str, str, str | None]]]:
    done: list[tuple[str, str, str | None]] = []
    health = SimpleNamespace(observe=lambda frame: None, set_fault=lambda reason: None)
    worker = VisionWorker(
        source=ListSource(),
        health=health,  # type: ignore[arg-type]
        build_pipeline=StubPipeline,
        on_enrolled=lambda *result: done.append(result),
    )
    worker.start()
    assert worker.enroll(EnrollJob("cmd-1", session, time.monotonic() + 0.05))  # type: ignore[arg-type]
    return worker, done


def test_enrollment_success_and_timeout() -> None:
    success = SimpleNamespace(enrolled=True, missing_poses=(), weak_poses=())
    worker, done = _worker(SimpleNamespace(process_frame=lambda frame: success))
    wait_for(lambda: done)
    assert done == [("cmd-1", "SELESAI", None)]
    assert worker.stop(5)

    success.weak_poses = (SimpleNamespace(value="frontal"),)
    worker, done = _worker(SimpleNamespace(process_frame=lambda frame: success))
    wait_for(lambda: done)
    assert done[0][1] == "SELESAI" and "frontal" in str(done[0][2])
    assert worker.stop(5)

    failed = SimpleNamespace(enrolled=False, missing_poses=(SimpleNamespace(value="KIRI"),))
    session = SimpleNamespace(process_frame=lambda frame: None, finish=lambda: failed)
    worker, done = _worker(session)
    wait_for(lambda: done)
    assert done[0][1] == "GAGAL" and "KIRI" in str(done[0][2])
    assert worker.stop(5)


def test_enrollment_is_answered_when_camera_stops() -> None:
    session = SimpleNamespace(process_frame=lambda frame: None)
    worker, done = _worker(session)
    assert worker.stop(5)
    wait_for(lambda: done)
    assert done[0][1] == "GAGAL"
    assert not worker.enroll(EnrollJob("cmd-2", session, 0.0))  # type: ignore[arg-type]


# --- model dan pengaturan ----------------------------------------------------


def test_model_files_must_match_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.yaml"

    def attempt(text: str) -> str:
        manifest.write_text(text, encoding="utf-8")
        with pytest.raises(ModelsUnavailable) as caught:
            load_models(manifest, tau_pad=0.7)
        return str(caught.value)

    assert "detector, recognizer, pad" in attempt("models: []")
    digest = hashlib.sha256(b"isi").hexdigest()

    def rows(detector: str, sha: str = digest, status: str = "terkunci") -> str:
        names = {"detector": detector, "recognizer": "r.onnx", "pad": "p.onnx"}
        return "models:\n" + "".join(
            f"  - {{nama: x, versi: v1, peran: {role}, status: {status}, berkas: '{name}',"
            f" sha256: '{sha}'}}\n"
            for role, name in names.items()
        )

    # Model yang belum dikunci tidak boleh dipakai untuk mendaftarkan wajah siswa.
    for status in ("kandidat", "uji"):
        assert "belum dikunci" in attempt(rows("d.onnx", status=status))
    double = rows("d.onnx") + rows("e.onnx").removeprefix("models:\n")
    assert "dua model detector" in attempt(double)
    assert "tidak valid" in attempt(rows("../d.onnx"))
    assert "belum ada" in attempt(rows("d.onnx"))
    for name in ("d.onnx", "r.onnx", "p.onnx"):
        (tmp_path / name).write_bytes(b"isi")
    assert "tidak cocok" in attempt(rows("d.onnx", "0" * 64))
    assert "gagal dimuat" in attempt(rows("d.onnx"))


def test_settings_hide_secrets_and_validate(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="CAMERA_RTSP_URL"):
        NodeSettings.from_env({"HUB_URL": "https://hub"})
    env = {"HUB_URL": "http://hub.lan", "CAMERA_RTSP_URL": "rtsp://u:rahasia@cam"}
    settings = NodeSettings.from_env(env | {"NODE_DATA_DIR": str(tmp_path), "LED_TOKEN": "token-x"})
    assert "rahasia" not in repr(settings) and "token-x" not in repr(settings)
    with pytest.raises(ConfigurationError, match="init"):
        NodeService(settings)
    initialize(tmp_path, NODE)
    with pytest.raises(ConfigurationError, match="https"):
        NodeService(settings)


# --- TC-41 -------------------------------------------------------------------


def _events(path: Path, kind: str) -> int:
    database = NodeDatabase(path / DATABASE_NAME)
    try:
        rows = database.query("SELECT envelope_json FROM event_outbox")
        return sum(1 for row in rows if json.loads(row["envelope_json"])["type"] == kind)
    finally:
        database.close()


def _can_open(path: Path) -> bool:
    try:
        NodeDatabase(path).close()
    except sqlite3.OperationalError:
        return False
    return True


def test_process_recovers_after_kill(tmp_path: Path) -> None:
    """Proses dibunuh paksa, dimulai lagi ≤ 10 s (ditambah RestartSec 5 s), rantai utuh."""

    identity = initialize(tmp_path, NODE)
    env = os.environ | {
        "NODE_DATA_DIR": str(tmp_path),
        "HUB_URL": "http://127.0.0.1:1",
        "CAMERA_RTSP_URL": str(tmp_path / "tidak-ada.mp4"),
        "FALLBACK_HOSTS": "",
    }
    for run in (1, 2):
        begin = time.monotonic()
        process = subprocess.Popen(
            [sys.executable, "-m", "classgate_node.main"], env=env, stderr=subprocess.DEVNULL
        )
        try:
            wait_for(lambda run=run: _events(tmp_path, "NODE_START") == run, 30)
            assert process.poll() is None
            if run == 2:
                assert time.monotonic() - begin < 10
        finally:
            process.kill()
            process.wait()
    if sys.platform == "win32":
        # python.exe di venv hanya peluncur; proses anaknya melepas berkas sedikit kemudian.
        wait_for(lambda: _can_open(tmp_path / DATABASE_NAME), 5)
    database = NodeDatabase(tmp_path / DATABASE_NAME)
    try:
        assert EventStore(database, NODE, identity.private_key).verify_chain().valid
    finally:
        database.close()
