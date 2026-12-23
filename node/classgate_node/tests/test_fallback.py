"""Uji FallbackAPI ST-11: aturan simpan, login guru, dan layanan HTTPS."""

from __future__ import annotations

import re
import socket
import ssl
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from classgate_common.enums import StatusHadir, StatusSesi
from classgate_common.passwords import hash_password
from classgate_common.screen_check import problems
from classgate_common.signing import generate_private_key
from classgate_common.timeutil import WIB, format_timestamp
from classgate_node.fallback import (
    FallbackServer,
    LocalVerification,
    LoginManager,
    VerificationForm,
    VerificationRejected,
    create_fallback_app,
    ensure_certificate,
)
from classgate_node.store import EventStore, NodeDatabase, StoreEmitter
from classgate_node.sync.runtime import KEY_CLASS, KEY_NAMES, KEY_TEACHERS, NodeRuntimeContext
from classgate_node.sync.runtime import write_value as write
from fastapi.testclient import TestClient

START = datetime(2026, 12, 28, 7, 0, tzinfo=WIB)
PASSWORD = "sandi-uji-guru"
HASH = hash_password(PASSWORD)
STUDENTS = {f"sis-010{n}": n != 5 for n in range(1, 6)}  # sis-0105 tanpa kamera


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.now = START + timedelta(minutes=20)
        self.mono = 0.0
        self.database = NodeDatabase(tmp_path / "node.db")
        with self.database.transaction() as connection:
            for siswa_id, opt_in in STUDENTS.items():
                connection.execute(
                    "INSERT INTO roster VALUES (?, 'kls-x1', ?)", (siswa_id, int(opt_in))
                )
            write(connection, KEY_CLASS, {"kelas_id": "kls-x1", "nama": "X-1"}, 1)
            write(connection, KEY_NAMES, {key: f"Siswa {key[-1]}" for key in STUDENTS}, 1)
        self.runtime = NodeRuntimeContext(self.database)
        self.teachers("guru-01", "guru-02")
        self.add_session("ses-1", START, reset=True)
        self.add_session("ses-2", START + timedelta(minutes=45), reset=False)
        store = EventStore(self.database, "node-x1", generate_private_key(), clock=lambda: self.now)
        self.store = store
        self.emitter = StoreEmitter(store)
        self.verification = LocalVerification(
            self.database, self.runtime, self.emitter, now=lambda: self.now
        )
        logins = LoginManager(self.runtime, monotonic=lambda: self.mono)
        self.app = create_fallback_app(self.runtime, self.verification, logins=logins)

    def teachers(self, *ids: str) -> None:
        rows = [
            {"guru_id": key, "nama": key, "username": key, "password_hash": HASH} for key in ids
        ]
        with self.database.transaction() as connection:
            write(connection, KEY_TEACHERS, rows, 1)
        self.runtime.reload()

    def add_session(self, sesi_id: str, start: datetime, *, reset: bool) -> None:
        import json

        item = {
            "sesi_id": sesi_id,
            "mulai": format_timestamp(start),
            "selesai": format_timestamp(start + timedelta(minutes=45)),
            "mapel": "Matematika",
            "reset_sebelum": reset,
            "guru_ids": ["guru-01"],
        }
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO jadwal_cache VALUES (?, ?, ?, ?, ?)",
                (sesi_id, item["mulai"], item["selesai"], int(reset), json.dumps(item)),
            )
        self.runtime.reload()

    def detect(self, siswa_id: str, minute: int = 0) -> None:
        self.emitter.emit(
            "DETECTED",
            {
                "siswa_id": siswa_id,
                "track_id": 1,
                "skor_match": 0.9,
                "margin": 0.2,
                "skor_pad": 0.9,
                "model_version": "uji-v1",
                "waktu_lintas": format_timestamp(START + timedelta(minutes=minute)),
            },
        )

    def client(self, username: str | None = "guru-01") -> TestClient:
        client = TestClient(self.app, base_url="https://node.test", follow_redirects=False)
        if username:
            reply = client.post("/masuk", data={"username": username, "password": PASSWORD})
            assert reply.status_code == 303, reply.text
        return client


@pytest.fixture
def rig(tmp_path: Path):
    item = Rig(tmp_path)
    for siswa_id in ("sis-0101", "sis-0102", "sis-0103"):
        item.detect(siswa_id)
    yield item
    item.database.close()


def audited(rig: Rig, sesi_id: str = "ses-1") -> list[str]:
    return [row.siswa_id for row in rig.verification.view(sesi_id, "guru-01").siswa if row.audit]


def form(rig: Rig, count: int, sesi_id: str = "ses-1", **changes: object) -> VerificationForm:
    values: dict[str, object] = {
        "hitung_kepala": count,
        "audit": dict.fromkeys(audited(rig, sesi_id), True),
        "konfirmasi": {"sis-0105": False},
    }
    return VerificationForm(**(values | changes))  # type: ignore[arg-type]


def test_view_uses_shared_rules(rig: Rig) -> None:
    view = rig.verification.view("ses-1", "guru-01")
    assert [row.status.value for row in view.siswa] == [
        "HADIR",
        "HADIR",
        "HADIR",
        "BELUM_DIKETAHUI",
        "BELUM_DIKETAHUI",
    ]
    assert len(audited(rig)) == 2
    assert view.siswa[0].nama == "Siswa 1"
    assert view.terverifikasi_pada is None


def test_blockers_follow_ssot(rig: Rig) -> None:
    cases = [
        (form(rig, 2), "lebih kecil"),
        (form(rig, 4), "lebih besar"),
        (form(rig, 3, konfirmasi={}), "tanpa kamera"),
        (form(rig, 3, audit={}), "pemeriksaan acak"),
        (form(rig, 3, tidak_hadir=frozenset({"sis-9999"})), "bukan anggota"),
    ]
    for item, text in cases:
        with pytest.raises(VerificationRejected, match=text):
            rig.verification.verify("ses-1", "guru-01", item)
    assert not [e for e in rig.store.pending() if e["type"] == "LOCAL_VERIFY"]


def test_verify_writes_one_signed_event(rig: Rig) -> None:
    [other] = {"sis-0101", "sis-0102", "sis-0103"} - set(audited(rig))
    answers = form(
        rig,
        3,
        tidak_hadir=frozenset({other}),
        konfirmasi={"sis-0104": True, "sis-0105": False},
    )
    rig.verification.verify("ses-1", "guru-01", answers)
    [event] = [e for e in rig.store.pending() if e["type"] == "LOCAL_VERIFY"]
    payload = event["payload"]
    assert payload["guru_id"] == "guru-01"
    assert [item["siswa_id"] for item in payload["koreksi"]] == [other]
    assert {item["siswa_id"]: item["hadir"] for item in payload["konfirmasi"]} == {
        "sis-0104": True,
        "sis-0105": False,
    }
    assert rig.store.verify_chain().valid
    assert rig.verification.view("ses-1", "guru-01").terverifikasi_pada == rig.now


def test_answers_carry_to_next_session(rig: Rig) -> None:
    """K-2 dan K-5: konfirmasi guru diwariskan, siswa yang ditandai tidak hadir tidak."""

    rig.verification.verify("ses-1", "guru-01", form(rig, 4, konfirmasi={"sis-0105": True}))
    rig.now = START + timedelta(minutes=60)
    rows = {
        row.siswa_id: row.status.value for row in rig.verification.view("ses-2", "guru-01").siswa
    }
    assert rows["sis-0105"] == "HADIR"
    assert rows["sis-0104"] == "BELUM_DIKETAHUI"


def test_early_verification_needs_confirmation(rig: Rig) -> None:
    rig.now = START + timedelta(minutes=5)
    with pytest.raises(VerificationRejected, match="baru dimulai"):
        rig.verification.verify("ses-1", "guru-01", form(rig, 3))
    rig.verification.verify("ses-1", "guru-01", form(rig, 3, konfirmasi_awal=True))


def test_only_own_started_sessions_of_today(rig: Rig) -> None:
    assert [item.sesi_id for item in rig.verification.sessions("guru-01")] == ["ses-1"]
    assert rig.verification.sessions("guru-02") == []
    for guru, sesi in (("guru-02", "ses-1"), ("guru-01", "ses-2"), ("guru-01", "x")):
        with pytest.raises(KeyError):
            rig.verification.view(sesi, guru)
    rig.now += timedelta(days=1)
    assert rig.verification.sessions("guru-01") == []


# --- web ---------------------------------------------------------------------


def test_pages_require_login(rig: Rig) -> None:
    client = rig.client(None)
    for path in ("/", "/sesi/ses-1"):
        assert client.get(path).headers["location"] == "/masuk"
    for path in ("/keluar", "/sesi/ses-1"):
        assert client.post(path, data={"csrf": ""}).headers["location"] == "/masuk"
    assert client.get("/masuk").status_code == 200
    assert client.get("/openapi.json").status_code == 404


def test_full_flow_through_forms(rig: Rig) -> None:
    client = rig.client()
    assert "Matematika" in client.get("/").text
    page = client.get("/sesi/ses-1")
    assert "Siswa 5" in page.text and "sis-9" not in page.text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    data = {"csrf": csrf, "hitung_kepala": "9", "hadir:sis-0105": "tidak"}
    data |= {f"audit:{siswa_id}": "ya" for siswa_id in audited(rig)}
    blocked = client.post("/sesi/ses-1", data=data)
    assert blocked.status_code == 409
    assert "lebih besar" in blocked.text and 'value="9"' in blocked.text
    assert client.post("/sesi/ses-1", data=data | {"hitung_kepala": "-1"}).status_code == 409
    assert client.post("/sesi/ses-1", data=data | {"csrf": "salah"}).status_code == 403
    assert client.post("/sesi/ses-1", data=data | {"hitung_kepala": "3"}).status_code == 303
    assert "Tersimpan pukul 07.20" in client.get("/").text
    assert client.post("/keluar", data={"csrf": csrf}).status_code == 303
    assert client.get("/").status_code == 303


def test_screens_are_accessible(rig: Rig) -> None:
    """RPL-18: layar cadangan memakai aturan yang sama dengan layar hub."""

    codes = {code.value for code in (*StatusHadir, *StatusSesi)}
    client = rig.client()
    pages = [rig.client(None).get("/masuk"), client.get("/"), client.get("/sesi/ses-1")]
    pages.append(client.get("/sesi/tidak-ada"))
    csrf = re.search(r'name="csrf" value="([^"]+)"', pages[2].text)[1]
    pages.append(client.post("/sesi/ses-1", data={"csrf": csrf, "hitung_kepala": "9"}))
    assert [page.status_code for page in pages] == [200, 200, 200, 404, 409]
    assert [problems(page.text, codes=codes) for page in pages] == [[]] * 5


def test_other_teacher_cannot_open_session(rig: Rig) -> None:
    client = rig.client("guru-02")
    csrf = re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)[1]
    assert client.get("/sesi/ses-1").status_code == 404
    data = {"csrf": csrf, "hitung_kepala": "3"}
    assert client.post("/sesi/ses-1", data=data).status_code == 404


def test_lock_after_five_failures(rig: Rig) -> None:
    client = rig.client(None)
    for _ in range(5):
        wrong = {"username": "guru-01", "password": "salah"}
        assert client.post("/masuk", data=wrong).status_code == 401
    right = {"username": "guru-01", "password": PASSWORD}
    assert client.post("/masuk", data=right).status_code == 401
    rig.mono += 15 * 60 + 1
    assert client.post("/masuk", data=right).status_code == 303


def test_session_ends_on_expiry_or_revoked_account(rig: Rig) -> None:
    client = rig.client()
    rig.mono += 29 * 60
    assert client.get("/").status_code == 200
    rig.mono += 31 * 60
    assert client.get("/").status_code == 303
    client = rig.client()
    rig.teachers("guru-02")
    assert client.get("/").status_code == 303


def test_headers_and_body_limit(rig: Rig) -> None:
    client = rig.client()
    headers = client.get("/").headers
    assert headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert client.post("/masuk", content=b"x" * 70_000).status_code == 413


def test_https_server(rig: Rig, tmp_path: Path) -> None:
    certificate, key = ensure_certificate(tmp_path, ["192.0.2.10", "node-x1.lan"])
    again = ensure_certificate(tmp_path)
    assert again == (certificate, key)
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    server = FallbackServer(rig.app, certificate, key, host="127.0.0.1", port=port)
    server.start()
    try:
        deadline = time.monotonic() + 10
        while not server.ready:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        context = ssl.create_default_context(cafile=str(certificate))
        with urllib.request.urlopen(f"https://127.0.0.1:{port}/healthz", context=context) as reply:
            assert reply.read() == b'{"ok":true}'
    finally:
        server.stop()
