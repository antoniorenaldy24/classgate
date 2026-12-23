"""RPL-14/RPL-16: konsol Admin TI, akun awal, dan persetujuan wali murid."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest
from classgate_common.enums import Peran, StatusConsent
from classgate_common.signing import generate_private_key, public_key_base64
from classgate_common.timeutil import WIB, now_wib
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.ingest.config import build_config
from classgate_hub.ingest.parameters import system_parameters
from classgate_hub.ingest.rules import RULES
from classgate_hub.models import (
    Base,
    ConsentBiometrik,
    EventNode,
    Guru,
    Jadwal,
    KarantinaEvent,
    LogAudit,
    Node,
    Sesi,
    Siswa,
    TiketKoreksi,
    WaliMurid,
)
from classgate_hub.scheduler.service import SessionScheduler
from classgate_hub.services import console
from classgate_hub.settings import Settings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "hub" / "static" / "contoh-impor"
PASSWORD = "sandi-admin-konsol"
SENIN = date(2027, 1, 11)
FIELDS = {"wali_murid": "wali"}


class Akun:
    """Klien yang sudah masuk; setiap permintaan membawa token CSRF."""

    def __init__(self, app: FastAPI, username: str, password: str) -> None:
        self.http = TestClient(app)
        body = {"username": username, "password": password}
        reply = self.http.post("/api/v1/auth/login", json=body)
        assert reply.status_code == 200, reply.text
        self.data = reply.json()
        self.http.headers["X-CSRF-Token"] = self.data["csrf_token"]

    def post(self, path: str, body: Any = None) -> Any:
        return self.http.post(f"/api/v1/admin/{path}", json=body)

    def put(self, path: str, body: Any) -> Any:
        return self.http.put(f"/api/v1/admin/{path}", json=body)

    def impor(self, **files: str | bytes) -> dict[str, Any]:
        parts = {name: (f"{name}.csv", data, "text/csv") for name, data in files.items()}
        reply = self.http.post("/api/v1/admin/impor", files=parts)
        assert reply.status_code == 200, reply.text
        result: dict[str, Any] = reply.json()
        return result


@pytest.fixture
def app(tmp_path: Path) -> Iterator[FastAPI]:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'konsol.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
        hub_cert_fingerprint="ab" * 32,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    with app.state.session_factory() as session:
        create_user(
            session, username="admin", password=PASSWORD, nama="Admin", roles=[Peran.ADMIN_TI]
        )
    yield app
    app.state.db_engine.dispose()


@pytest.fixture
def admin(app: FastAPI) -> Akun:
    return Akun(app, "admin", PASSWORD)


@pytest.fixture
def filled(admin: Akun) -> dict[str, Any]:
    """Hub yang baru diisi dari contoh berkas yang dibagikan ke sekolah."""

    files = {FIELDS.get(p.stem, p.stem): p.read_bytes() for p in SAMPLES.glob("*.csv")}
    result = admin.impor(**files)
    assert result["gagal"] == []
    return result


def test_samples_fill_an_empty_hub(app: FastAPI, admin: Akun, filled: dict[str, Any]) -> None:
    assert {item["username"] for item in filled["akun"]} == {
        "dwi.lestari",
        "bima.prakoso",
        "bk.contoh",
        "kesiswaan.contoh",
        "kepsek.contoh",
    }
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Guru)) == 2
        assert all(session.scalars(select(Guru.pengguna_id)).all())
        assert (
            SessionScheduler().create_daily_sessions(
                session, now=now_wib().replace(year=2027, month=1, day=11, hour=5)
            )
            == 3
        )
        rows = session.scalars(select(Sesi).order_by(Sesi.mulai)).all()
        assert [row.reset_sebelum for row in rows] == [True, False, True]
        log = session.scalar(select(LogAudit).where(LogAudit.aksi == "IMPOR_DATA"))
        assert log is not None
        assert not any(item["sandi_awal"] in json.dumps(log.detail) for item in filled["akun"])
    archive = zipfile.ZipFile(io.BytesIO(admin.http.get("/admin/impor/contoh.zip").content))
    assert set(archive.namelist()) == {item.name for item in SAMPLES.glob("*.csv")}
    page = admin.http.get("/admin/perangkat").text
    assert "Kesiapan: 4 dari 6 selesai" in page


def test_initial_password_must_be_changed(app: FastAPI, filled: dict[str, Any]) -> None:
    account = next(item for item in filled["akun"] if item["username"] == "dwi.lestari")
    teacher = Akun(app, "dwi.lestari", account["sandi_awal"])
    assert teacher.data["wajib_ganti_sandi"] is True
    blocked = teacher.http.get("/api/v1/sesi/aktif")
    assert blocked.json()["error"]["code"] == "GANTI_SANDI_WAJIB"
    html = {"accept": "text/html"}
    redirect = teacher.http.get("/guru", headers=html, follow_redirects=False)
    assert redirect.headers["location"] == "/akun/sandi"
    assert teacher.http.get("/akun/sandi").status_code == 200
    body = {"sandi_lama": "salah", "sandi_baru": "sandi-baru-guru"}
    assert teacher.http.post("/api/v1/auth/sandi", json=body).status_code == 403
    body["sandi_lama"] = account["sandi_awal"]
    assert teacher.http.post("/api/v1/auth/sandi", json=body).status_code == 204
    assert teacher.http.get("/beranda", follow_redirects=False).headers["location"] == "/guru"
    assert teacher.http.get("/api/v1/sesi/aktif").status_code == 200
    anonymous = TestClient(app).get("/guru", headers=html, follow_redirects=False)
    assert anonymous.headers["location"] == "/login"


def test_reimport_keeps_passwords_and_reports_role_change(
    admin: Akun, filled: dict[str, Any]
) -> None:
    again = admin.impor(guru=(SAMPLES / "guru.csv").read_bytes())
    assert again["ok"] is True and again["akun"] == []
    changed = admin.impor(pengguna="username;nama;peran\nbk.contoh;Rani;KEPSEK\n")
    assert "layar Akun" in changed["gagal"][0]["pesan"]
    portal = admin.impor(pengguna="username,nama,peran\nx.y,Nama,WALI_MURID\n")
    assert "Peran tidak dikenal" in portal["gagal"][0]["pesan"]


def test_account_screen_changes_apply_immediately(
    app: FastAPI, admin: Akun, filled: dict[str, Any]
) -> None:
    account = next(item for item in filled["akun"] if item["username"] == "bk.contoh")
    counselor = Akun(app, "bk.contoh", account["sandi_awal"])
    user_id = counselor.data["user"]["pengguna_id"]
    reply = admin.post(f"akun/{user_id}/sandi")
    assert reply.status_code == 200
    assert counselor.http.get("/akun/sandi").status_code == 401, "sesi lama berakhir"
    counselor = Akun(app, "bk.contoh", reply.json()["sandi_awal"])
    assert admin.put(f"akun/{user_id}", {"aktif": False, "peran": ["GURU_BK"]}).status_code == 204
    assert counselor.http.get("/akun/sandi").status_code == 401
    own = admin.data["user"]["pengguna_id"]
    for body in ({"aktif": False, "peran": ["ADMIN_TI"]}, {"aktif": True, "peran": ["GURU"]}):
        assert admin.put(f"akun/{own}", body).status_code == 409
    assert admin.post(f"akun/{own}/sandi").status_code == 409
    assert "bk.contoh" in admin.http.get("/admin/akun").text


def test_weekly_schedule_replacement_and_overlap(app: FastAPI, admin: Akun, filled: Any) -> None:
    head = "kelas_id,hari,jam_ke,mulai,selesai,mapel,guru_id,berlaku_dari,berlaku_sampai\n"
    new = head + "kls-x1,senin,1,7.00,08:30,Kimia,guru-02,2027-02-01,2027-06-18\n"
    assert admin.impor(jadwal=new)["ok"] is True
    clash = head + "kls-x1,Senin,4,08:00,09:00,Seni,guru-02,2027-02-01,2027-06-18\n"
    assert "Bertabrakan" in admin.impor(jadwal=clash)["gagal"][0]["pesan"]
    with app.state.session_factory() as session:
        old = session.get(Jadwal, "jdw-kls-x1-1-1-20270104")
        assert old.berlaku_sampai == date(2027, 1, 31)
        assert session.get(Jadwal, "jdw-kls-x1-1-1-20270201").mulai == time(7)


def test_no_sessions_on_holidays(app: FastAPI, admin: Akun, filled: Any) -> None:
    admin.impor(libur="tanggal,sampai,keterangan\n2027-01-10,2027-01-12,Libur uji\n")
    moment = now_wib().replace(year=2027, month=1, day=11, hour=5)
    with app.state.session_factory() as session:
        assert SessionScheduler().create_daily_sessions(session, now=moment) == 0
        assert SessionScheduler().create_daily_sessions(session, now=moment.replace(day=18)) == 3


def pair(app: FastAPI, admin: Akun) -> None:
    key = public_key_base64(generate_private_key().public_key())
    body = {"node_id": "node-x1", "kelas_id": "kls-x1", "pubkey": key}
    assert admin.post("nodes", body).status_code == 201


def test_consent_to_deletion(app: FastAPI, admin: Akun, filled: Any) -> None:
    """RPL-16: consent dicabut menghasilkan perintah hapus untuk node."""

    pair(app, admin)
    enroll = {"type": "ENROLL_START", "args": {"siswa_id": "sis-0101"}}
    assert admin.post("nodes/node-x1/perintah", enroll).status_code == 409
    body = {"siswa_ids": ["sis-0101"], "notif_wa": {"sis-0101": True, "sis-0102": False}}
    assert admin.post("consent", body).json() == {"dicatat": 1}
    assert admin.post("consent", body).json() == {"dicatat": 0}
    assert admin.post("nodes/node-x1/perintah", enroll).status_code == 201
    with app.state.session_factory() as session:
        assert session.get(WaliMurid, "wali-0101").setuju_notif_wa is True
        assert session.get(WaliMurid, "wali-0102").setuju_notif_wa is False
        config = build_config(session, "node-x1")
        assert {s["siswa_id"]: s["opt_in"] for s in config["roster"]} == {
            "sis-0101": True,
            "sis-0102": False,
        }
    page = admin.http.get("/admin/persetujuan").text
    assert "1 dari 2 siswa setuju" in page and "CG-0101" in page
    assert admin.post("consent/sis-0101/cabut", {"alasan": " "}).status_code == 422
    reply = admin.post("consent/sis-0101/cabut", {"alasan": "Permintaan wali"})
    assert reply.json() == {"perintah_hapus": True}
    assert admin.post("consent/sis-0101/cabut", {"alasan": "Lagi"}).status_code == 409
    with app.state.session_factory() as session:
        assert session.get(Siswa, "sis-0101").opt_in is False
        consent = session.scalar(select(ConsentBiometrik))
        assert consent.status_consent == StatusConsent.DICABUT and consent.dicabut_pada
        config = build_config(session, "node-x1")
        assert config["commands"][-1]["type"] == "TEMPLATE_DELETE"
        assert config["commands"][-1]["args"]["siswa_id"] == "sis-0101"


def test_moving_class_deletes_template_on_old_node(app: FastAPI, admin: Akun, filled: Any) -> None:
    pair(app, admin)
    admin.impor(kelas="kelas_id,nama_rombel,tahun_ajaran\nkls-x2,X-2,2026/2027\n")
    row = "siswa_id,nisn,nama,kelas_id\nsis-0102,0099000002,Adi Nugroho,kls-x2\n"
    assert admin.impor(siswa=row)["ok"] is True
    with app.state.session_factory() as session:
        command = session.get(Node, "node-x1").perintah[-1]
        assert (command["type"], command["args"]["alasan"]) == ("TEMPLATE_DELETE", "Pindah kelas")


def test_activation_letters(app: FastAPI, admin: Akun, filled: Any) -> None:
    first = admin.post("kode-aktivasi", {"kelas_id": "kls-x1"}).json()
    assert [item["siswa"] for item in first] == [["Adi Nugroho"], ["Aisyah Putri Lestari"]]
    second = admin.post("kode-aktivasi", {"kelas_id": "kls-x1", "siswa_id": "sis-0102"}).json()
    portal = TestClient(app)

    def activate(code: str, username: str) -> int:
        body = {"kode": code, "username": username, "password": "sandi-wali-uji"}
        return portal.post("/api/v1/portal/auth/aktivasi", json=body).status_code

    assert activate(first[0]["kode"], "wali.adi") == 400, "lembar lama tidak berlaku"
    assert activate(second[0]["kode"].lower().replace("-", " "), "wali.adi") == 200
    assert activate(second[0]["kode"], "wali.lain") == 400, "hanya sekali pakai"
    again = admin.post("kode-aktivasi", {"kelas_id": "kls-x1"}).json()
    assert [item["kode"] is None for item in again] == [True, False]
    with app.state.session_factory() as session:
        stored = str(session.scalars(select(WaliMurid.kode_aktivasi_hash)).all())
        logged = str(session.scalars(select(LogAudit.detail)).all())
        assert again[1]["kode"] not in stored + logged


def test_parameters_are_checked_and_audited(app: FastAPI, admin: Akun) -> None:
    assert admin.put("parameter/tau_match", {"nilai": 0.71}).json()["nilai"] == 0.71
    for key, value, status in (
        ("tau_match", 1.5, 422),
        ("tau_match", None, 422),
        ("n_min", 2.5, 422),
        ("coverage_ok_pct", 40, 422),
        ("late_tolerance_min", 5, 404),
        ("wa_mode", 1, 404),
        ("occluded_max_mean", None, 200),
    ):
        assert admin.put(f"parameter/{key}", {"nilai": value}).status_code == status, key
    with app.state.session_factory() as session:
        assert system_parameters(session)["tau_match"] == 0.71
        log = session.scalar(select(LogAudit).where(LogAudit.objek == "parameter:tau_match"))
        assert (log.detail["lama"], log.detail["baru"]) == (0.65, 0.71)
    assert "0.71" in admin.http.get("/admin/parameter").text


def test_rules_stay_inside_contract() -> None:
    schema = json.loads((ROOT / "contracts/config.schema.json").read_text(encoding="utf-8"))
    text = json.dumps(schema)
    limits = next(
        node["properties"] for node in _objects(schema) if "tau_match" in node.get("properties", {})
    )
    assert text
    for key, rule in RULES.items():
        assert rule.low >= limits[key].get("minimum", rule.low), key
        assert rule.high <= limits[key].get("maximum", rule.high), key
        assert rule.whole == (limits[key]["type"] == "integer"), key
        assert rule.optional == ("null" in limits[key]["type"]), key


def _objects(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _objects(value)


def test_tickets_and_quarantine(app: FastAPI, admin: Akun, filled: Any) -> None:
    pair(app, admin)
    with app.state.session_factory() as session:
        ticket = TiketKoreksi(node_id="node-x1", jenis="PERANGKAT", isi="Kamera mati")
        other = TiketKoreksi(siswa_id="sis-0101", jenis="KOREKSI", isi="Salah catat")
        batch = KarantinaEvent(node_id="node-x1", batch=[{}, {}], alasan="hash seq 3 tidak cocok")
        session.add_all([ticket, other, batch])
        session.commit()
        ids = (ticket.id, other.id, batch.id)
    page = admin.http.get("/admin/tiket").text
    assert "Kamera mati" in page and "2 event" in page and "Salah catat" not in page
    assert admin.post(f"tiket/{ids[0]}/selesai").status_code == 204
    assert admin.post(f"tiket/{ids[1]}/selesai").status_code == 404
    assert admin.post(f"karantina/{ids[2]}/selesai").status_code == 204
    with app.state.session_factory() as session:
        assert session.get(TiketKoreksi, ids[0]).status == "SELESAI"
        assert session.get(KarantinaEvent, ids[2]).ditangani_oleh is not None
    assert "Bayangan" in admin.http.get("/admin/notifikasi").text


def _accuracy_event(
    node_id: str,
    seq: int,
    type_: str,
    ts: datetime,
    *,
    payload: dict[str, Any] | None = None,
    clock_suspect: bool = False,
    diterima_pada: datetime | None = None,
) -> EventNode:
    return EventNode(
        event_id=f"01JACCURACY{seq:08d}",
        node_id=node_id,
        seq=seq,
        type=type_,
        ts=ts,
        payload=payload or {},
        clock_suspect=clock_suspect,
        prev_hash="0" * 64,
        hash="0" * 64,
        sig=b"",
        diterima_pada=diterima_pada or ts,
    )


def test_accuracy_summary_groups_events_by_effective_day(app: FastAPI, admin: Akun) -> None:
    def at(day: int, hour: int, minute: int) -> datetime:
        return datetime(2027, 1, day, hour, minute, tzinfo=WIB)

    with app.state.session_factory() as session:
        session.add(Node(id="node-acc"))
        session.flush()
        session.add_all(
            [
                _accuracy_event(
                    "node-acc",
                    1,
                    "DETECTED",
                    at(11, 7, 0),
                    payload={
                        "waktu_lintas": "2027-01-11T07:00:00.000+07:00",
                        "siswa_id": "sis-9999",
                    },
                ),
                _accuracy_event(
                    "node-acc",
                    2,
                    "DETECTED",
                    at(12, 0, 1),
                    payload={
                        "waktu_lintas": "2027-01-11T23:59:00.000+07:00",
                        "siswa_id": "sis-8888",
                    },
                ),
                _accuracy_event(
                    "node-acc",
                    3,
                    "T1_QUALITY",
                    at(11, 7, 5),
                    payload={"waktu_lintas": "2027-01-11T07:05:00.000+07:00"},
                ),
                _accuracy_event("node-acc", 4, "T1_QUALITY", at(11, 7, 6)),
                _accuracy_event(
                    "node-acc",
                    5,
                    "PAD_REJECT",
                    at(11, 7, 7),
                    payload={"kandidat_siswa_id": "sis-7777"},
                ),
                _accuracy_event(
                    "node-acc", 6, "UNMATCHED_COUNT", at(11, 7, 10), payload={"jumlah": 3}
                ),
                _accuracy_event(
                    "node-acc",
                    7,
                    "DETECTED",
                    at(11, 23, 59),
                    payload={
                        "waktu_lintas": "2027-01-11T20:00:00.000+07:00",
                        "siswa_id": "sis-6666",
                    },
                    clock_suspect=True,
                    diterima_pada=at(12, 0, 1),
                ),
                _accuracy_event("node-acc", 8, "HEARTBEAT", at(11, 7, 11), payload={"cpu_pct": 1}),
                _accuracy_event(
                    "node-acc", 9, "UNMATCHED_COUNT", at(11, 7, 12), payload={"jumlah": -2}
                ),
                _accuracy_event("node-acc", 10, "UNMATCHED_COUNT", at(11, 7, 13)),
            ]
        )
        session.commit()
        summary = console.accuracy_summary(session)
        assert summary["ada_data"] is True
        assert [item["tanggal"] for item in summary["harian"]] == [
            date(2027, 1, 12),
            date(2027, 1, 11),
        ]
        latest, first = summary["harian"]
        assert latest["total_track"] == 1
        assert latest["tercapai"] == 1
        assert latest["capture_rate"] == pytest.approx(1.0)
        assert latest["t1_quality"] == 0
        assert latest["proporsi_t1"] == pytest.approx(0.0)
        assert (latest["detected"], latest["unmatched"], latest["pad_reject"]) == (1, 0, 0)
        assert first["total_track"] == 8
        assert first["tercapai"] == 6
        assert first["capture_rate"] == pytest.approx(0.75)
        assert first["t1_quality"] == 2
        assert first["proporsi_t1"] == pytest.approx(0.25)
        assert (first["detected"], first["unmatched"], first["pad_reject"]) == (2, 3, 1)
        total = summary["total"]
        assert total["total_track"] == 9
        assert total["tercapai"] == 7
        assert total["capture_rate"] == pytest.approx(7 / 9)
        assert total["t1_quality"] == 2
        assert total["proporsi_t1"] == pytest.approx(2 / 9)
        assert (total["detected"], total["unmatched"], total["pad_reject"]) == (3, 3, 1)
        assert "sis-9999" not in str(summary)
        assert [
            item["tanggal"] for item in console.accuracy_summary(session, days=1)["harian"]
        ] == [date(2027, 1, 12)]

    page = admin.http.get("/admin/akurasi")
    assert page.status_code == 200
    assert "Pemantauan akurasi harian" in page.text
    assert "12-01-2027" in page.text and "11-01-2027" in page.text
    assert "75,0%" in page.text and "100,0%" in page.text and "77,8%" in page.text
    assert "Tak dikenal" in page.text and "Ditolak PAD" in page.text
    for hidden in (
        "PAD_REJECT",
        "UNMATCHED_COUNT",
        "T1_QUALITY",
        "sis-9999",
        "sis-8888",
        "sis-7777",
    ):
        assert hidden not in page.text


def test_accuracy_summary_empty_and_screen_empty(app: FastAPI, admin: Akun) -> None:
    with app.state.session_factory() as session:
        summary = console.accuracy_summary(session)
    assert summary == {
        "harian": [],
        "total": {
            "total_track": 0,
            "tercapai": 0,
            "capture_rate": None,
            "t1_quality": 0,
            "proporsi_t1": None,
            "detected": 0,
            "unmatched": 0,
            "pad_reject": 0,
        },
        "ada_data": False,
    }
    page = admin.http.get("/admin/akurasi")
    assert page.status_code == 200
    assert "Belum ada event kamera untuk ringkasan akurasi." in page.text
    assert "<table" not in page.text


SCREENS = (
    "perangkat",
    "impor",
    "akun",
    "persetujuan",
    "tiket",
    "notifikasi",
    "akurasi",
    "parameter",
)


@pytest.mark.parametrize("name", SCREENS)
def test_screens_are_admin_only(app: FastAPI, admin: Akun, filled: Any, name: str) -> None:
    page = admin.http.get(f"/admin/{name}")
    assert page.status_code == 200 and 'aria-current="page"' in page.text
    account = next(item for item in filled["akun"] if item["username"] == "kepsek.contoh")
    head = Akun(app, "kepsek.contoh", account["sandi_awal"])
    body = {"sandi_lama": account["sandi_awal"], "sandi_baru": "sandi-kepsek-uji"}
    head.http.post("/api/v1/auth/sandi", json=body)
    assert head.http.get(f"/admin/{name}").status_code == 403
