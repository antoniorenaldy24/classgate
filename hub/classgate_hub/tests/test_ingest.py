"""Uji ST-06/ST-07: ingest event, ChainVerifier, konfigurasi, dan registrasi node."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from classgate_common.enums import (
    AlasanPnc,
    KeputusanPnc,
    Peran,
    StatusConsent,
    StatusHadir,
    StatusSesi,
)
from classgate_common.events import EventType
from classgate_common.hashing import genesis_hash, hash_event
from classgate_common.signing import (
    generate_private_key,
    public_key_base64,
    sign_event,
    sign_request,
)
from classgate_common.timeutil import WIB, format_timestamp, now_wib
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.ingest.config import build_config
from classgate_hub.ingest.effects import EventEffects
from classgate_hub.models import (
    Base,
    ConsentBiometrik,
    EventNode,
    Guru,
    Jadwal,
    KarantinaEvent,
    KehadiranSesi,
    Kelas,
    KesehatanPerangkat,
    LogAudit,
    Node,
    NotifikasiOutbox,
    ParameterSistem,
    PlacementProfile,
    Sesi,
    Siswa,
    SiswaWali,
    TemplateMeta,
    TiketKoreksi,
    WaliMurid,
)
from classgate_hub.scheduler.service import SessionScheduler
from classgate_hub.settings import Settings
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy import func, select
from ulid import ULID

ROOT = Path(__file__).resolve().parents[3]
NODE = "node-x1"
SENIN = date(2026, 12, 28)
PASSWORD = "sandi-uji-node"


@dataclass
class NodePalsu:
    """Pembuat event bertanda tangan sah."""

    node_id: str = NODE
    seq: int = 0
    prev: str = ""
    key: Any = field(default_factory=generate_private_key)

    def event(
        self,
        type_: str,
        payload: dict[str, Any],
        *,
        ts: datetime | None = None,
        suspect: bool = False,
    ) -> dict[str, Any]:
        self.seq += 1
        previous = self.prev or genesis_hash(self.node_id)
        body = {
            "event_id": str(ULID()),
            "node_id": self.node_id,
            "seq": self.seq,
            "type": type_,
            "ts": format_timestamp(ts or now_wib()),
            "payload": payload,
            "clock_suspect": suspect,
        }
        event = {**body, "prev_hash": previous, "hash": hash_event(previous, body)}
        event["sig"] = sign_event(self.key, event)
        self.prev = event["hash"]
        return event

    def start(self) -> dict[str, Any]:
        return self.event("NODE_START", {"versi_software": "0.0.0", "alasan": "uji"})

    def detected(self, siswa_id: str, at: datetime) -> dict[str, Any]:
        return self.event(
            "DETECTED",
            {
                "siswa_id": siswa_id,
                "skor_match": 0.82,
                "margin": 0.11,
                "skor_pad": 0.93,
                "waktu_lintas": format_timestamp(at),
                "track_id": self.seq,
                "model_version": "sface-v1",
            },
            ts=at,
        )

    def headers(self, path: str, *, ts: str | None = None) -> dict[str, str]:
        stamp = ts or format_timestamp(now_wib())
        return {"X-Node-Ts": stamp, "X-Node-Sig": sign_request(self.key, self.node_id, stamp, path)}


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.app = create_app(
            Settings(
                _env_file=None,
                database_url=f"sqlite:///{tmp_path / 'ingest.db'}",
                environment="test",
                log_level="CRITICAL",
                session_cookie_secure=False,
            )
        )
        Base.metadata.create_all(self.app.state.db_engine)
        self.node = NodePalsu()
        self.http = TestClient(self.app)
        with self.app.state.session_factory() as session:
            for username, roles in {
                "admin": [Peran.ADMIN_TI],
                "guru": [Peran.GURU],
            }.items():
                user = create_user(
                    session, username=username, password=PASSWORD, nama=username, roles=roles
                )
                if username == "guru":
                    session.add(Guru(id="guru-01", nama="Guru Uji", pengguna_id=user.id))
            for kelas_id in ("kls-x1", "kls-x2"):
                session.add(
                    Kelas(id=kelas_id, nama_rombel=kelas_id[4:].upper(), tahun_ajaran="2026/2027")
                )
            session.flush()
            for index in (1, 2, 3):
                siswa_id, wali_id = f"sis-010{index}", f"wali-010{index}"
                session.add(
                    Siswa(
                        id=siswa_id,
                        nisn=f"009900000{index}",
                        nama=f"Siswa {index}",
                        kelas_id="kls-x1",
                        opt_in=True,
                    )
                )
                session.add(
                    WaliMurid(
                        id=wali_id,
                        nama=f"Wali {index}",
                        no_whatsapp=f"+62800000000{index}",
                        setuju_notif_wa=True,
                    )
                )
                session.flush()
                session.add(SiswaWali(siswa_id=siswa_id, wali_id=wali_id, hubungan="IBU"))
                session.add(
                    ConsentBiometrik(
                        siswa_id=siswa_id,
                        wali_id=wali_id,
                        status_consent=StatusConsent.AKTIF if index < 3 else StatusConsent.DICABUT,
                        tgl_berlaku=date(2026, 12, 1),
                    )
                )
            session.commit()

    def login(self, username: str) -> tuple[TestClient, dict[str, str]]:
        client = TestClient(self.app)
        response = client.post(
            "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
        )
        assert response.status_code == 200
        return client, {"X-CSRF-Token": response.json()["csrf_token"]}

    def register(self) -> None:
        client, headers = self.login("admin")
        response = client.post(
            "/api/v1/admin/nodes",
            json={
                "node_id": NODE,
                "kelas_id": "kls-x1",
                "pubkey": public_key_base64(self.node.key.public_key()),
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text

    def schedule(self, day: date, start: time, end: time, *, jam_ke: int = 1) -> str:
        with self.session() as session:
            session.add(
                Jadwal(
                    id=f"jdw-{day:%d}-{jam_ke}",
                    kelas_id="kls-x1",
                    hari=day.isoweekday(),
                    jam_ke=jam_ke,
                    mulai=start,
                    selesai=end,
                    mapel="Matematika",
                    guru_id="guru-01",
                    reset_sebelum=True,
                    berlaku_dari=day - timedelta(days=30),
                    berlaku_sampai=day + timedelta(days=30),
                )
            )
            session.commit()
        return f"ses-{day:%Y%m%d}-kls-x1-{jam_ke}"

    def session(self) -> Any:
        return self.app.state.session_factory()

    def send(self, *events: dict[str, Any], node_id: str = NODE) -> Any:
        return self.http.post(
            "/api/v1/sync/events",
            json={"node_id": node_id, "events": list(events)},
            headers={"X-Node-Id": node_id},
        )

    def config(self, since: int | None = None) -> Any:
        path = f"/api/v1/nodes/{NODE}/config"
        return self.http.get(
            path, params={} if since is None else {"since": since}, headers=self.node.headers(path)
        )

    def count(self, model: Any) -> int:
        with self.session() as session:
            return int(session.scalar(select(func.count()).select_from(model)))


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[Env]:
    item = Env(tmp_path)
    item.register()
    yield item
    item.app.state.db_engine.dispose()


# --- registrasi --------------------------------------------------------------


def test_registration_is_admin_only_and_audited(env: Env) -> None:
    body = {
        "node_id": "node-x2",
        "kelas_id": "kls-x2",
        "pubkey": public_key_base64(generate_private_key().public_key()),
    }
    guru, headers = env.login("guru")
    for method, path in (
        ("GET", "/api/v1/admin/nodes"),
        ("POST", "/api/v1/admin/nodes"),
        ("POST", "/api/v1/admin/nodes/node-x1/perintah"),
        ("GET", "/api/v1/admin/karantina"),
        ("GET", "/api/v1/admin/tiket"),
    ):
        payload = {"type": "PQT_STOP"} if "perintah" in path else body
        kwargs = {"json": payload} if method == "POST" else {}
        assert guru.request(method, path, headers=headers, **kwargs).status_code == 403
        assert TestClient(env.app).request(method, path, **kwargs).status_code == 401
    admin, headers = env.login("admin")
    assert admin.post("/api/v1/admin/nodes", json=body).status_code == 403
    assert admin.post("/api/v1/admin/nodes", json=body, headers=headers).status_code == 201
    assert admin.post("/api/v1/admin/nodes", json=body, headers=headers).status_code == 409
    for change in ({"node_id": "Node X"}, {"pubkey": "bukan-kunci"}):
        reply = admin.post("/api/v1/admin/nodes", json={**body, **change}, headers=headers)
        assert reply.status_code == 422
    taken = {**body, "node_id": "node-x3"}
    assert admin.post("/api/v1/admin/nodes", json=taken, headers=headers).status_code == 409
    assert [item["node_id"] for item in admin.get("/api/v1/admin/nodes").json()] == [
        NODE,
        "node-x2",
    ]
    with env.session() as session:
        assert session.get(Kelas, "kls-x2").node_id == "node-x2"
        actions = session.scalars(select(LogAudit.aksi)).all()
        assert actions.count("NODE_DAFTAR") == 2


# --- ChainVerifier -----------------------------------------------------------


def test_batch_is_stored_and_resend_is_idempotent(env: Env) -> None:
    events = [env.node.start() for _ in range(3)]
    assert env.send(*events[:2]).json() == {"ack_seq": 2}
    reply = env.send(*events)
    assert (reply.status_code, reply.json()) == (200, {"ack_seq": 3})
    assert env.send(*events).json() == {"ack_seq": 3}
    assert env.send().json() == {"ack_seq": 3}
    assert env.count(EventNode) == 3


def test_gap_returns_expected_seq(env: Env) -> None:
    events = [env.node.start() for _ in range(4)]
    env.send(events[0])
    reply = env.send(*events[2:])
    assert (reply.status_code, reply.json()) == (409, {"expected_seq": 2})
    assert env.count(EventNode) == 1


def _resigned(env: Env, event: dict[str, Any], **changes: Any) -> dict[str, Any]:
    changed = {**event, **changes}
    body = {k: v for k, v in changed.items() if k not in {"prev_hash", "hash", "sig"}}
    changed["hash"] = hash_event(changed["prev_hash"], body)
    changed["sig"] = sign_event(env.node.key, changed)
    return changed


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("isi", "hash seq 2"),
        ("tanda_tangan", "tanda tangan seq 2"),
        ("prev_hash", "prev_hash seq 2"),
        ("skema", "skema seq 2"),
        ("node_id", "node_id seq 2"),
        ("tulis_ulang", "seq 1 sudah tercatat"),
        ("event_id", "event_id sudah dipakai"),
    ],
)
def test_tampered_batch_is_quarantined(env: Env, case: str, reason: str) -> None:
    """TC-08: satu baris diubah sebelum kirim -> karantina utuh dan tiket."""

    first, second, third = (env.node.start() for _ in range(3))
    env.send(first)
    batch = [second, third]
    if case == "isi":
        batch[0] = {**second, "payload": {**second["payload"], "alasan": "diubah"}}
    elif case == "tanda_tangan":
        batch[0] = {**second, "sig": sign_event(generate_private_key(), second)}
    elif case == "prev_hash":
        batch[0] = _resigned(env, second, prev_hash="0" * 64)
    elif case == "skema":
        batch[0] = {**second, "payload": {}}
    elif case == "node_id":
        batch[0] = _resigned(env, second, node_id="node-x9")
    elif case == "tulis_ulang":
        batch = [_resigned(env, first, payload={"versi_software": "9", "alasan": "x"}), second]
    else:
        batch[0] = _resigned(env, second, event_id=first["event_id"])
        batch[1] = _resigned(env, third, prev_hash=batch[0]["hash"])
    reply = env.send(*batch)
    assert reply.status_code == 422
    quarantine_id = reply.json()["quarantine_id"]
    assert env.send(*batch).json() == {"quarantine_id": quarantine_id}
    assert env.count(EventNode) == 1
    with env.session() as session:
        row = session.scalars(select(KarantinaEvent)).one()
        assert row.alasan.startswith(reason)
        ticket = session.scalars(select(TiketKoreksi)).one()
        assert (ticket.jenis, ticket.node_id, ticket.status) == ("INTEGRITAS", NODE, "TERBUKA")
    admin, _ = env.login("admin")
    assert admin.get("/api/v1/admin/karantina").json()[0]["jumlah_event"] == 2
    assert admin.get("/api/v1/admin/tiket").json()[0]["jenis"] == "INTEGRITAS"
    assert env.send(second, third).json() == {"ack_seq": 3}


def test_unknown_node_and_header_mismatch(env: Env) -> None:
    other = NodePalsu(node_id="node-x9")
    assert env.send(other.start(), node_id="node-x9").status_code == 401
    reply = env.http.post(
        "/api/v1/sync/events",
        json={"node_id": NODE, "events": []},
        headers={"X-Node-Id": "node-x9"},
    )
    assert reply.status_code == 400
    assert env.count(KarantinaEvent) == 0


def test_batch_over_200_is_refused(env: Env) -> None:
    assert env.send(*[env.node.start() for _ in range(201)]).status_code == 422
    assert env.count(EventNode) == 0
    assert env.count(KarantinaEvent) == 0


# --- efek event --------------------------------------------------------------


def _status(env: Env, sesi_id: str) -> dict[str, StatusHadir]:
    with env.session() as session:
        rows = session.scalars(select(KehadiranSesi).where(KehadiranSesi.sesi_id == sesi_id)).all()
        return {row.siswa_id: row.status_hadir for row in rows}


def _yesterday_session(env: Env) -> tuple[str, datetime]:
    """Sesi kemarin: belum pernah dibuat hub, seolah hub mati seharian."""

    day = now_wib().date() - timedelta(days=1)
    return env.schedule(day, time(7, 0), time(7, 45)), datetime.combine(day, time(7, 0), tzinfo=WIB)


def test_detected_updates_status_even_when_session_was_missed(env: Env) -> None:
    sesi_id, start = _yesterday_session(env)
    env.send(
        env.node.detected("sis-0101", start + timedelta(minutes=3)),
        env.node.detected("sis-0102", start + timedelta(minutes=12)),
    )
    status = _status(env, sesi_id)
    assert status["sis-0101"] == StatusHadir.HADIR
    assert status["sis-0102"] == StatusHadir.TERLAMBAT
    assert status["sis-0103"] == StatusHadir.BELUM_DIKETAHUI


def test_offline_verification_finalizes_and_evaluates_pnc(env: Env) -> None:
    """Verifikasi lokal yang baru tiba setelah sesi usai tetap memicu AIG dan PNC."""

    sesi_id, start = _yesterday_session(env)
    verify = {
        "sesi_id": sesi_id,
        "guru_id": "guru-01",
        "hitung_kepala": 2,
        "audit": [],
        "konfirmasi": [],
        "koreksi": [],
    }
    reply = env.send(
        env.node.detected("sis-0101", start + timedelta(minutes=2)),
        env.node.detected("sis-0102", start + timedelta(minutes=2)),
        env.node.event("LOCAL_VERIFY", verify, ts=start + timedelta(minutes=50)),
    )
    assert reply.json() == {"ack_seq": 3}
    with env.session() as session:
        assert session.scalar(select(LogAudit).where(LogAudit.aksi == "EVENT_EFEK_GAGAL")) is None
        assert session.get(Sesi, sesi_id).status_sesi == StatusSesi.FINAL
        outbox = session.scalars(select(NotifikasiOutbox)).one()
        assert outbox.siswa_id == "sis-0103"
        assert (outbox.keputusan_pnc, outbox.alasan_pnc) == (
            KeputusanPnc.HOLD,
            AlasanPnc.DEVICE_TAINTED,
        )
    assert _status(env, sesi_id)["sis-0103"] == StatusHadir.ALFA


def test_late_detection_after_final_cancels_notification(env: Env) -> None:
    sesi_id, start = _yesterday_session(env)
    verify = {"sesi_id": sesi_id, "guru_id": "guru-01", "hitung_kepala": 2}
    verify |= {"audit": [], "konfirmasi": [], "koreksi": []}
    env.send(
        env.node.detected("sis-0101", start),
        env.node.detected("sis-0102", start),
        env.node.event("LOCAL_VERIFY", verify, ts=start + timedelta(minutes=50)),
    )
    env.send(env.node.detected("sis-0103", start + timedelta(minutes=5)))
    assert _status(env, sesi_id)["sis-0103"] == StatusHadir.HADIR
    with env.session() as session:
        outbox = session.scalars(select(NotifikasiOutbox)).one()
        assert outbox.keputusan_pnc == KeputusanPnc.CANCELLED


def test_effects_survive_hub_crash_after_store(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hub mati setelah menyimpan event: kiriman ulang menjalankan efek yang terputus."""

    day = now_wib().date() - timedelta(days=1)
    sesi_id = env.schedule(day, time(7), time(7, 45))
    at = datetime.combine(day, time(7, 2), tzinfo=WIB)
    batch = [
        env.node.event(
            "HEARTBEAT",
            {"cpu_pct": 1.0, "ram_mb": 1.0, "disk_free_mb": 1.0, "fps": 12.0, "skew_ms": 0.0},
            ts=at,
        ),
        env.node.detected("sis-0101", at),
    ]
    with monkeypatch.context() as patch:
        patch.setattr(EventEffects, "apply", _crash)
        with pytest.raises(RuntimeError):
            env.send(*batch)
    with env.session() as session:
        assert session.get(KehadiranSesi, (sesi_id, "sis-0101")) is None
    for _ in range(2):
        assert env.send(*batch).json() == {"ack_seq": 2}
    with env.session() as session:
        assert session.get(KehadiranSesi, (sesi_id, "sis-0101")).status_hadir == StatusHadir.HADIR
        assert len(session.scalars(select(KesehatanPerangkat)).all()) == 1


def _crash(*_: object) -> None:
    raise RuntimeError("hub mati")


def test_daily_sessions_created_by_another_request_are_kept(env: Env) -> None:
    """Dua node pertama pagi hari tidak boleh saling menggagalkan."""

    day = now_wib().date() - timedelta(days=1)
    sesi_id = env.schedule(day, time(7), time(7, 45))
    scheduler = SessionScheduler()
    moment = datetime.combine(day, time(6), tzinfo=WIB)
    with env.session() as session:
        assert scheduler.create_daily_sessions(session, moment, kelas_id="kls-lain") == 0
        assert scheduler.create_daily_sessions(session, moment) == 1
        session.commit()
    with env.session() as session:
        real = session.scalar
        session.scalar = lambda *args, **kwargs: None  # pemeriksaan lolos sebelum sesi lain commit
        assert scheduler.create_daily_sessions(session, moment) == 0
        session.scalar = real
        session.commit()
        assert [row.id for row in session.scalars(select(Sesi)).all()] == [sesi_id]


def test_failed_effect_keeps_event_and_is_audited(env: Env) -> None:
    payload = {"sesi_id": "ses-tidak-ada", "guru_id": "guru-01", "hitung_kepala": 0}
    payload |= {"audit": [], "konfirmasi": [], "koreksi": []}
    assert env.send(env.node.event("LOCAL_VERIFY", payload), env.node.start()).status_code == 200
    assert env.count(EventNode) == 2
    with env.session() as session:
        entry = session.scalars(select(LogAudit).where(LogAudit.aksi == "EVENT_EFEK_GAGAL")).one()
        assert entry.detail == {"node_id": NODE, "seq": 1, "galat": "ApiError"}


def test_health_and_template_metadata(env: Env) -> None:
    now = now_wib()
    beat = {"cpu_pct": 41.5, "ram_mb": 812.4, "disk_free_mb": 9000, "fps": 11.8, "skew_ms": -12.0}
    enrolled = {"siswa_id": "sis-0101", "model_version": "sface-v1", "jumlah_template": 3}
    env.send(
        env.node.event(
            "CAMERA_STATUS",
            {"status": "DOWN", "sejak": format_timestamp(now), "detail": None},
            ts=now,
        ),
        env.node.event("HEARTBEAT", beat, ts=now + timedelta(seconds=1)),
        env.node.event("ENROLLED", enrolled),
        env.node.start(),
    )
    with env.session() as session:
        rows = session.scalars(select(KesehatanPerangkat).order_by(KesehatanPerangkat.id)).all()
        assert [row.status_kamera.value for row in rows] == ["DOWN", "DOWN"]
        assert (rows[1].cpu, rows[1].ram_mb, rows[1].fps) == (41.5, 812, 11.8)
        assert session.get(TemplateMeta, ("sis-0101", NODE, "sface-v1")).jumlah == 3
        assert session.get(Node, NODE).versi_software == "0.0.0"
    env.send(env.node.event("TEMPLATE_DELETED", {"siswa_id": "sis-0101", "alasan": "lulus"}))
    with env.session() as session:
        assert session.get(TemplateMeta, ("sis-0101", NODE, "sface-v1")).dihapus_pada is not None


# --- konfigurasi dan perintah ------------------------------------------------


def test_config_matches_contract_and_versioning(env: Env) -> None:
    env.schedule(SENIN, time(7, 0), time(7, 45))
    config = env.config().json()
    schema = json.loads((ROOT / "contracts/config.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(config)
    assert [(item["siswa_id"], item["opt_in"]) for item in config["roster"]] == [
        ("sis-0101", True),
        ("sis-0102", True),
        ("sis-0103", False),
    ]
    assert config["placement_profile"]["versi"] == 0
    version = config["config_version"]
    assert env.config(since=version).status_code == 304
    with env.session() as session:
        session.add(ParameterSistem(kunci="tau_match", nilai=0.71))
        session.commit()
    changed = env.config(since=version).json()
    assert changed["config_version"] == version + 1
    assert changed["parameter"]["tau_match"] == 0.71


def test_schedule_covers_seven_days_with_future_session_ids(env: Env) -> None:
    sesi_id = env.schedule(SENIN, time(7, 0), time(7, 45))
    env.schedule(SENIN, time(7, 45), time(8, 30), jam_ke=2)
    now = datetime(2026, 12, 28, 4, 0, tzinfo=WIB)
    with env.session() as session:
        before = build_config(session, NODE, now=now)["jadwal"]
        assert [item["sesi_id"] for item in before] == [sesi_id, sesi_id[:-1] + "2"]
        assert before[0]["mulai"] == "2026-12-28T07:00:00.000+07:00"
        SessionScheduler().create_daily_sessions(session, now.replace(hour=5))
        session.commit()
        assert build_config(session, NODE, now=now)["jadwal"] == before
        session.get(Sesi, sesi_id).status_sesi = StatusSesi.DIBATALKAN
        session.commit()
        after = build_config(session, NODE, now=now)["jadwal"]
        assert [item["sesi_id"] for item in after] == [sesi_id[:-1] + "2"]


def test_locked_profile_wins_over_newer_draft(env: Env) -> None:
    profile = {
        "versi": 1,
        "roi": [[0, 0], [10, 0], [10, 10]],
        "gate_line": [[0, 5], [10, 5]],
        "arah_masuk": "atas_ke_bawah",
        "masker": [],
        "ref_hash": "abc",
    }
    with env.session() as session:
        session.add(PlacementProfile(node_id=NODE, versi=2, isi_json=profile, status="DRAF"))
        session.commit()
    assert env.config().json()["placement_profile"]["versi"] == 2
    with env.session() as session:
        session.add(
            PlacementProfile(
                node_id=NODE, versi=1, isi_json={"placement_profile": profile}, status="LULUS"
            )
        )
        session.commit()
    assert env.config().json()["placement_profile"]["versi"] == 1


def test_config_requires_fresh_valid_signature(env: Env) -> None:
    path = f"/api/v1/nodes/{NODE}/config"
    assert env.http.get(path).status_code == 422
    stale = format_timestamp(now_wib() - timedelta(seconds=121))
    assert env.http.get(path, headers=env.node.headers(path, ts=stale)).status_code == 401
    assert env.http.get(path, headers=env.node.headers(path + "/x")).status_code == 401
    assert env.http.get(path, headers=NodePalsu().headers(path)).status_code == 401
    unknown = "/api/v1/nodes/node-x9/config"
    assert env.http.get(unknown, headers=env.node.headers(unknown)).status_code == 401


def test_command_queue_and_ack(env: Env) -> None:
    admin, headers = env.login("admin")
    path = f"/api/v1/admin/nodes/{NODE}/perintah"

    def queue(type_: str, **args: Any) -> Any:
        return admin.post(path, json={"type": type_, "args": args}, headers=headers)

    version = env.config().json()["config_version"]
    created = queue("ENROLL_START", siswa_id="sis-0101")
    assert created.status_code == 201, created.text
    cmd_id = created.json()["cmd_id"]
    assert queue("ENROLL_START", siswa_id="sis-0103").status_code == 409
    assert queue("ENROLL_START", siswa_id="sis-9999").status_code == 404
    assert queue("TEMPLATE_DELETE", siswa_id="sis-0101").status_code == 422
    assert queue("PQT_START", skenario="S9").status_code == 422
    assert queue("HAPUS_SEMUA").status_code == 422

    config = env.config(since=version).json()
    assert config["commands"] == [
        {"cmd_id": cmd_id, "type": "ENROLL_START", "args": {"siswa_id": "sis-0101"}}
    ]
    ack = f"/api/v1/nodes/{NODE}/commands/{cmd_id}/ack"
    body = {"status": "SELESAI", "detail": None}
    assert env.http.post(ack, json=body).status_code == 422
    assert env.http.post(ack, json=body, headers=NodePalsu().headers(ack)).status_code == 401
    assert env.http.post(ack, json=body, headers=env.node.headers(ack)).status_code == 204
    late = {"status": "GAGAL", "detail": "terlambat"}
    assert env.http.post(ack, json=late, headers=env.node.headers(ack)).status_code == 204
    assert env.config().json()["commands"] == []
    assert admin.get("/api/v1/admin/nodes").json()[0]["perintah"][0]["status"] == "SELESAI"
    missing = f"/api/v1/nodes/{NODE}/commands/cmd-x/ack"
    assert env.http.post(missing, json=body, headers=env.node.headers(missing)).status_code == 404


def test_all_event_types_are_known_to_contract() -> None:
    schema = json.loads((ROOT / "contracts/event.schema.json").read_text(encoding="utf-8"))
    assert {item.value for item in EventType} == set(schema["properties"]["type"]["enum"])
