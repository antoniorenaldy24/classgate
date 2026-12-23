"""Uji identitas dan sinkronisasi node ST-05, ST-07."""

from __future__ import annotations

import json
import ssl
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from classgate_common.signing import public_key_from_base64, verify_request
from classgate_common.timeutil import now_wib
from classgate_node.cli import main
from classgate_node.fakes import FakeTemplateStore
from classgate_node.identity import IdentityError, NodeIdentity, initialize, load_identity
from classgate_node.interfaces import RuntimeContext
from classgate_node.store import EventStore, NodeDatabase, StoreEmitter
from classgate_node.sync import (
    DEFERRED,
    Backoff,
    ClockMonitor,
    ConfigSync,
    HubResponse,
    NodeRuntimeContext,
    PinnedHubTransport,
    PushResult,
    SyncClient,
    SyncService,
    TransportError,
    template_delete_handler,
)
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID

NODE = "node-x1"
START = {"versi_software": "0.0.0", "alasan": "uji"}
Reply = HubResponse | Callable[[str, str, bytes | None], HubResponse]


def config_body(version: int = 1, **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "config_version": version,
        "node_id": NODE,
        "kelas": {"kelas_id": "kls-x1", "nama": "X-1"},
        "roster": [
            {"siswa_id": "sis-0101", "nama": "Siswa sis-0101", "opt_in": True},
            {"siswa_id": "sis-0102", "nama": "Siswa sis-0102", "opt_in": False},
        ],
        "guru": [],
        "jadwal": [
            {
                "sesi_id": "ses-1",
                "mulai": "2026-12-28T07:00:00.000+07:00",
                "selesai": "2026-12-28T07:45:00.000+07:00",
                "mapel": "Matematika",
                "reset_sebelum": True,
                "guru_ids": ["guru-01"],
            }
        ],
        "parameter": {
            "proc_fps": 12,
            "proc_width": 1280,
            "proc_height": 720,
            "min_face_px": 80,
            "max_yaw_deg": 25,
            "max_pitch_deg": 20,
            "min_sharpness": 0,
            "n_min": 5,
            "k_best": 3,
            "max_crops_per_track": 10,
            "tau_pad": 0.7,
            "tau_match": 0.65,
            "delta_margin": 0.05,
            "track_max_age_s": 1.0,
            "decision_timeout_s": 3.0,
            "gate_hysteresis_px": 10,
            "led_ms": 1500,
            "late_tolerance_min": 10,
            "pre_session_window_min": 15,
            "wa_send_start": "06:30",
            "wa_send_end": "17:00",
            "wa_mode": "SHADOW",
            "ess_alpha": 0.3,
            "ess_n_min": 10,
            "ess_l1": 0.1,
            "ess_l2": 0.2,
            "ess_l3": 0.35,
            "coverage_ok_pct": 90,
            "coverage_degraded_pct": 50,
            "occluded_max_mean": None,
            "occluded_max_std": None,
            "moved_min_similarity": None,
        },
        "placement_profile": {
            "versi": 2,
            "roi": [[0, 0], [1280, 0], [1280, 720], [0, 720]],
            "gate_line": [[0, 360], [1280, 360]],
            "arah_masuk": "atas_ke_bawah",
            "masker": [],
            "ref_hash": "abc123",
        },
        "camera": {"rtsp_url_ref": "env:CAMERA_RTSP_URL"},
        "commands": [],
    }
    body.update(changes)
    return body


def ok(body: object, status: int = 200) -> HubResponse:
    return HubResponse(status, json.dumps(body).encode())


class FakeHub:
    """Transport palsu; balasan diambil berurutan, yang terakhir diulang."""

    def __init__(self, *replies: Reply | Exception) -> None:
        self.replies: list[Reply | Exception] = list(replies)
        self.requests: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        self.requests.append((method, path, dict(headers), body))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply(method, path, body) if callable(reply) else reply


@pytest.fixture()
def identity(tmp_path: Path) -> NodeIdentity:
    return initialize(tmp_path / "data", NODE)


@pytest.fixture()
def store(tmp_path: Path, identity: NodeIdentity) -> Iterator[EventStore]:
    database = NodeDatabase(tmp_path / "data" / "node.db")
    yield EventStore(database, NODE, identity.private_key)
    database.close()


def fill(store: EventStore, count: int) -> None:
    for _ in range(count):
        store.append("NODE_START", START)


# --- identitas ---------------------------------------------------------------


def test_initialize_is_idempotent(tmp_path: Path, identity: NodeIdentity) -> None:
    again = initialize(tmp_path / "data", NODE)
    assert again.public_key == identity.public_key
    assert again.template_key == identity.template_key
    with pytest.raises(IdentityError, match="sudah dipakai node-x1"):
        initialize(tmp_path / "data", "node-x2")
    with pytest.raises(IdentityError, match="ID node"):
        initialize(tmp_path / "lain", "Node X1")


def test_replaced_or_missing_key_is_refused(tmp_path: Path, store: EventStore) -> None:
    key = tmp_path / "data" / "node_ed25519.key"
    key.write_bytes(bytes(32))
    with pytest.raises(IdentityError, match="tidak cocok"):
        load_identity(tmp_path / "data", store.database)
    key.unlink()
    with pytest.raises(IdentityError, match="berkas kunci hilang"):
        initialize(tmp_path / "data", NODE)


def test_identity_signs_requests_and_hides_keys(identity: NodeIdentity) -> None:
    headers = identity.request_headers("/api/v1/nodes/node-x1/config")
    key = public_key_from_base64(identity.public_key)
    signature = headers["X-Node-Sig"]
    path = "/api/v1/nodes/node-x1/config"
    assert verify_request(key, NODE, headers["X-Node-Ts"], path, signature)
    assert not verify_request(key, NODE, headers["X-Node-Ts"], path + "x", signature)
    assert "key" not in repr(identity)


def test_cli_init_pubkey_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = ["--data-dir", str(tmp_path / "cli")]
    assert main([*data, "pubkey"]) == 1
    assert main([*data, "init", "--node-id", NODE]) == 0
    shown = capsys.readouterr().out
    assert main([*data, "pubkey"]) == 0
    line = capsys.readouterr().out.splitlines()[1]
    assert line in shown
    assert main([*data, "verify"]) == 0
    assert "utuh" in capsys.readouterr().out


# --- SyncClient --------------------------------------------------------------


def test_push_sends_batches_of_200(store: EventStore, identity: NodeIdentity) -> None:
    fill(store, 205)
    hub = FakeHub(
        lambda _m, _p, body: ok({"ack_seq": json.loads(body or b"")["events"][-1]["seq"]})
    )
    client = SyncClient(store, identity, hub)
    assert client.push() is PushResult.SENT
    sizes = [len(json.loads(request[3] or b"")["events"]) for request in hub.requests]
    assert sizes == [200, 5]
    assert hub.requests[0][2]["X-Node-Id"] == NODE
    assert client.push() is PushResult.IDLE


def test_conflict_realigns_outbox(store: EventStore, identity: NodeIdentity) -> None:
    fill(store, 5)
    store.mark_synced(4)
    hub = FakeHub(ok({"expected_seq": 3}, 409), ok({"ack_seq": 5}))
    assert SyncClient(store, identity, hub).push() is PushResult.SENT
    resent = json.loads(hub.requests[1][3] or b"")["events"]
    assert [event["seq"] for event in resent] == [3, 4, 5]


def test_repeated_or_impossible_conflict_stops(store: EventStore, identity: NodeIdentity) -> None:
    fill(store, 2)
    hub = FakeHub(ok({"expected_seq": 1}, 409))
    assert SyncClient(store, identity, hub).push() is PushResult.FAILED
    assert len(hub.requests) == 2
    assert SyncClient(store, identity, FakeHub(ok({"expected_seq": 9}, 409))).push() is (
        PushResult.FAILED
    )
    assert store.pending_count() == 2


@pytest.mark.parametrize(
    "reply", [ok({"ack_seq": 99}), ok({}), HubResponse(200, b"<html>"), HubResponse(502)]
)
def test_nonsense_reply_keeps_events(
    store: EventStore, identity: NodeIdentity, reply: HubResponse
) -> None:
    fill(store, 2)
    assert SyncClient(store, identity, FakeHub(reply)).push() is PushResult.FAILED
    assert store.pending_count() == 2


def test_quarantine_keeps_events(store: EventStore, identity: NodeIdentity) -> None:
    fill(store, 2)
    client = SyncClient(store, identity, FakeHub(ok({"quarantine_id": "7"}, 422)))
    assert client.push() is PushResult.QUARANTINED
    assert client.quarantine_id == "7"
    assert store.pending_count() == 2


def test_backoff_doubles_to_300() -> None:
    backoff = Backoff()
    assert [backoff.fail() for _ in range(9)] == [2, 4, 8, 16, 32, 64, 128, 256, 300]
    backoff.reset()
    assert backoff.fail() == 2


@pytest.mark.parametrize(("offset", "suspect"), [(0, False), (25, False), (40, True), (-40, True)])
def test_clock_monitor_marks_events(store: EventStore, offset: int, suspect: bool) -> None:
    monitor = ClockMonitor()
    date = format_datetime(datetime.now(UTC) - timedelta(seconds=offset), usegmt=True)
    monitor.observe(HubResponse(200, headers={"date": date}))
    assert monitor.skew_ms == pytest.approx(offset * 1000, abs=1500)
    StoreEmitter(store, clock_suspect=monitor.suspect).emit("NODE_START", START)
    assert store.pending()[0]["clock_suspect"] is suspect


# --- ConfigSync --------------------------------------------------------------


def make_config(
    store: EventStore, identity: NodeIdentity, hub: FakeHub, **options: Any
) -> ConfigSync:
    runtime = NodeRuntimeContext(store.database)
    return ConfigSync(store.database, identity, hub, StoreEmitter(store), runtime, **options)


def test_config_is_applied_and_survives_restart(store: EventStore, identity: NodeIdentity) -> None:
    hub = FakeHub(ok(config_body(3)), HubResponse(304))
    config = make_config(store, identity, hub)
    assert config.pull()
    assert config.pull()
    assert [request[1] for request in hub.requests] == [
        "/api/v1/nodes/node-x1/config",
        "/api/v1/nodes/node-x1/config?since=3",
    ]
    event = store.pending()[0]
    assert event["type"] == "CONFIG_APPLIED"
    assert event["payload"] == {"config_version": 3, "profil_version": 2}

    runtime: RuntimeContext = NodeRuntimeContext(store.database)
    assert runtime.param("tau_match") == 0.65
    assert runtime.placement_profile()["versi"] == 2
    session = runtime.active_session("2026-12-28T07:10:00.000+07:00")
    assert session is not None
    assert (session["sesi_id"], session["kelas_id"]) == ("ses-1", "kls-x1")
    assert runtime.active_session("2026-12-28T07:45:00.000+07:00") is None
    assert isinstance(runtime, NodeRuntimeContext)
    assert runtime.next_session("2026-12-28T06:50:00.000+07:00", 15) is not None
    assert runtime.next_session("2026-12-28T06:40:00.000+07:00", 15) is None
    with pytest.raises(KeyError):
        runtime.param("_kelas")


@pytest.mark.parametrize(
    "changes",
    [
        {"node_id": "node-x2"},
        {"parameter": {"tau_match": 0.5}},
        {"roster": [{"siswa_id": "sis-0101", "nama": "Siswa sis-0101", "opt_in": True}] * 2},
        {"placement_profile": {**config_body()["placement_profile"], "arah_masuk": "miring"}},
        {"jadwal": [{**config_body()["jadwal"][0], "selesai": "2026-12-28T06:00:00.000+07:00"}]},
    ],
)
def test_bad_config_is_rejected_whole(
    store: EventStore, identity: NodeIdentity, changes: dict[str, Any]
) -> None:
    hub = FakeHub(ok(config_body(1)), ok(config_body(2, **changes)))
    config = make_config(store, identity, hub)
    assert config.pull()
    assert not config.pull()
    assert NodeRuntimeContext(store.database).config_version == 1
    assert len(store.database.query("SELECT * FROM roster")) == 2
    assert store.pending_count() == 1


def test_commands_run_once_and_ack_is_retried(store: EventStore, identity: NodeIdentity) -> None:
    commands = [
        {
            "cmd_id": "cmd-1",
            "type": "TEMPLATE_DELETE",
            "args": {"siswa_id": "sis-0101", "alasan": "x"},
        },
        {"cmd_id": "cmd-2", "type": "RELOAD_PROFILE"},
    ]
    hub = FakeHub(
        ok(config_body(1, commands=commands)),
        TransportError("putus"),
        HubResponse(304),
        HubResponse(204),
        HubResponse(204),
        ok(config_body(2)),
    )
    templates = FakeTemplateStore()
    config = make_config(
        store, identity, hub, handlers={"TEMPLATE_DELETE": template_delete_handler(templates)}
    )
    assert not config.pull()
    assert config.pull()
    assert templates.deleted == [("sis-0101", "x")]
    acks = [request for request in hub.requests if request[1].endswith("/ack")]
    assert [json.loads(request[3] or b"")["status"] for request in acks] == [
        "SELESAI",
        "SELESAI",
        "GAGAL",
    ]
    assert config.pull()
    assert len([request for request in hub.requests if request[1].endswith("/ack")]) == 3
    assert config._results() == {}


def test_deferred_command_and_handler_error(store: EventStore, identity: NodeIdentity) -> None:
    def fail(_: object) -> None:
        raise RuntimeError("kamera mati")

    commands = [
        {"cmd_id": "cmd-1", "type": "ENROLL_START", "args": {"siswa_id": "sis-0101"}},
        {"cmd_id": "cmd-2", "type": "PQT_STOP"},
    ]
    hub = FakeHub(
        ok(config_body(1, commands=commands)), HubResponse(204), HubResponse(304), HubResponse(204)
    )
    config = make_config(
        store, identity, hub, handlers={"ENROLL_START": lambda _: DEFERRED, "PQT_STOP": fail}
    )
    assert config.pull()
    assert json.loads(hub.requests[1][3] or b"") == {"status": "GAGAL", "detail": "kamera mati"}
    config.complete("cmd-1", "SELESAI")
    assert config.pull()
    assert "cmd-1/ack" in hub.requests[-1][1]


# --- SyncService -------------------------------------------------------------


class Time:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_service_schedule_backoff_and_recovery(store: EventStore, identity: NodeIdentity) -> None:
    clock = Time()
    down = True
    sent: list[int] = []

    def reply(method: str, _path: str, body: bytes | None) -> HubResponse:
        if down:
            raise TransportError("mati")
        if method == "GET":
            return ok(config_body(1))
        sent.extend(event["seq"] for event in json.loads(body or b"")["events"])
        return ok({"ack_seq": sent[-1]})

    hub = FakeHub(reply)
    service = SyncService(
        SyncClient(store, identity, hub), make_config(store, identity, hub), monotonic=clock
    )
    fill(store, 1)
    while clock.now < 3600:
        delay = service.tick()
        assert delay > 0
        clock.now += delay
        if clock.now < 3500:
            fill(store, 1)
    total = store.last_seq
    assert sent == []
    down = False
    clock.now = service.next_config
    service.tick()
    assert sent == list(range(1, store.last_seq + 1))
    assert store.last_seq == total + 1
    assert service.next_push == clock.now + 10


def test_local_verify_interrupts_wait(store: EventStore, identity: NodeIdentity) -> None:
    clock = Time()
    hub = FakeHub(
        lambda method, _p, _b: ok(config_body(1)) if method == "GET" else ok({"ack_seq": 2})
    )
    service = SyncService(
        SyncClient(store, identity, hub), make_config(store, identity, hub), monotonic=clock
    )
    fill(store, 1)
    service.tick()
    emitter = StoreEmitter(store, on_emit=service.notify)
    emitter.emit("NODE_START", START)
    service.tick()
    assert store.pending_count() == 1
    emitter.emit(
        "LOCAL_VERIFY",
        {
            "sesi_id": "s",
            "guru_id": "g",
            "hitung_kepala": 1,
            "audit": [],
            "konfirmasi": [],
            "koreksi": [],
        },
    )
    hub.replies = [ok({"ack_seq": 4})]
    service.tick()
    assert store.pending_count() == 0


def test_run_stops(store: EventStore, identity: NodeIdentity) -> None:
    hub = FakeHub(TransportError("mati"))
    service = SyncService(SyncClient(store, identity, hub), make_config(store, identity, hub))
    stop = threading.Event()
    thread = threading.Thread(target=service.run, args=(stop,))
    thread.start()
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()


# --- TLS ---------------------------------------------------------------------


@pytest.fixture()
def https_hub(tmp_path: Path) -> Iterator[tuple[str, str, list[str]]]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "hub.test")])
    now = now_wib()
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "hub.pem"
    pem.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        + certificate.public_bytes(Encoding.PEM)
    )
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            paths.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fingerprint = sha256(certificate.public_bytes(Encoding.DER)).hexdigest()
    yield f"https://127.0.0.1:{server.server_port}", fingerprint, paths
    server.shutdown()
    server.server_close()


def test_pinned_certificate(https_hub: tuple[str, str, list[str]]) -> None:
    url, fingerprint, paths = https_hub
    colon = ":".join(fingerprint[i : i + 2] for i in range(0, 64, 2)).upper()
    response = PinnedHubTransport(url, colon).request("GET", "/baik", headers={})
    assert (response.status, response.body) == (200, b"ok")
    assert "date" in response.headers
    with pytest.raises(TransportError, match="sidik jari"):
        PinnedHubTransport(url, "0" * 64).request("GET", "/rahasia", headers={})
    assert paths == ["/baik"]


def test_transport_rejects_unsafe_url() -> None:
    with pytest.raises(ValueError, match="https"):
        PinnedHubTransport("http://hub.sekolah.test")
    with pytest.raises(ValueError, match="FINGERPRINT"):
        PinnedHubTransport("https://hub.sekolah.test")
    with pytest.raises(ValueError, match="64 digit"):
        PinnedHubTransport("https://hub.sekolah.test", "abc")
    with pytest.raises(TransportError, match="tidak terjangkau"):
        PinnedHubTransport("http://127.0.0.1:9", timeout=0.5).request("GET", "/", headers={})
