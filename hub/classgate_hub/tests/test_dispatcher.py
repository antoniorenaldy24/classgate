"""Uji dispatcher WhatsApp dan webhook ST-13 (TC-26, bagian TC-12/13)."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from classgate_common.enums import KeputusanPnc, StatusHadir, StatusKirim, SumberStatus
from classgate_hub.dispatcher import Dispatcher, run_dispatcher
from classgate_hub.dispatcher.graph import GraphApiClient, normalize_phone
from classgate_hub.models import KehadiranSesi, NotifikasiOutbox, Sesi, WaliMurid
from classgate_hub.pnc import PncEngine
from classgate_hub.settings import Settings
from sqlalchemy import select
from test_aig_pnc import Env, add_session, make_env

PORTAL = "https://portal.example.test"
URL = "/api/v1/webhooks/whatsapp"
SECRET = "rahasia-uji"


class Meta:
    """Graph API palsu; ``reply`` menentukan jawaban tiap permintaan."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: Callable[[httpx.Request], httpx.Response] = self.accept
        self.client = GraphApiClient(
            token="token-uji",
            phone_number_id="100",
            version="v24.0",
            transport=httpx.MockTransport(self._handle),
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)

    def accept(self, _: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"messages": [{"id": f"wamid.{len(self.requests)}"}]})


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.env: Env = make_env(tmp_path)
        self.meta = Meta()
        self.add("ses-1", 8)

    def add(self, sesi_id: str, hour: int) -> None:
        start = self.env.now.replace(hour=hour, minute=0)
        add_session(self.env, sesi_id=sesi_id, start=start, end=start + timedelta(minutes=40))
        with self.session() as session:
            PncEngine(session, now=self.env.now).evaluate_session(sesi_id)

    def session(self):
        return self.env.app.state.session_factory()

    def run(self, now: datetime | None = None, *, live: bool = True) -> int:
        with self.session() as session:
            client = self.meta.client if live else None
            return Dispatcher(
                session, client, portal_url=PORTAL, now=now or self.env.now
            ).run_once()

    def row(self) -> NotifikasiOutbox:
        with self.session() as session:
            return session.scalars(select(NotifikasiOutbox)).one()


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def test_shadow_is_default_and_makes_no_request(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-26: mode bawaan tidak membuka koneksi keluar sama sekali."""

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("ada permintaan HTTP pada mode SHADOW")

    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(PncEngine, "within_hours", lambda _: True)
    settings = Settings(_env_file=None, environment="test")
    assert settings.notify_mode == "SHADOW"
    assert run_dispatcher(rig.env.app.state.session_factory, settings) == 1
    row = rig.row()
    assert (row.keputusan_pnc, row.status_kirim) == (KeputusanPnc.RELEASE, StatusKirim.SHADOW)
    assert run_dispatcher(rig.env.app.state.session_factory, settings) == 0


def test_live_without_credentials_refuses(rig: Rig) -> None:
    settings = Settings(_env_file=None, environment="test", notify_mode="LIVE")
    with pytest.raises(RuntimeError, match="LIVE"):
        run_dispatcher(rig.env.app.state.session_factory, settings)
    assert rig.row().status_kirim == StatusKirim.MENUNGGU


def test_live_sends_template_once(rig: Rig) -> None:
    assert rig.run() == 1
    assert rig.run(rig.env.now + timedelta(hours=1)) == 0
    [request] = rig.meta.requests
    assert request.url == "https://graph.facebook.com/v24.0/100/messages"
    body = json.loads(request.content)
    assert body["to"] == "628000000001"
    assert body["template"]["name"] == "classgate_alfa_v1"
    texts = [item["text"] for item in body["template"]["components"][0]["parameters"]]
    assert texts == ["Siswa Uji", "11-01-2027", "08.00 Matematika", PORTAL]
    row = rig.row()
    assert (row.status_kirim, row.wa_message_id) == (StatusKirim.TERKIRIM, "wamid.1")


def test_retries_after_1_5_15_minutes_then_fails(rig: Rig) -> None:
    rig.meta.reply = lambda _: httpx.Response(500)
    now = rig.env.now
    sent_at = []
    for minute in range(0, 40):
        if rig.run(now + timedelta(minutes=minute)):
            sent_at.append(minute)
    assert sent_at == [0, 1, 6, 21]
    row = rig.row()
    assert (row.status_kirim, row.jumlah_retry) == (StatusKirim.GAGAL, 3)
    assert row.isi_pesan


@pytest.mark.parametrize("kind", ["timeout", "gateway", "tanpa_id"])
def test_unknown_result_is_never_resent(rig: Rig, kind: str) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if kind == "timeout":
            raise httpx.ReadTimeout("uji", request=request)
        return httpx.Response(504 if kind == "gateway" else 200, json={})

    rig.meta.reply = reply
    rig.run()
    rig.meta.reply = rig.meta.accept
    rig.run(rig.env.now + timedelta(hours=1))
    assert len(rig.meta.requests) == 1
    assert rig.row().status_kirim == StatusKirim.GAGAL


def test_connection_failure_is_retried(rig: Rig) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("uji", request=request)

    rig.meta.reply = refuse
    rig.run()
    rig.meta.reply = rig.meta.accept
    rig.run(rig.env.now + timedelta(minutes=1))
    assert rig.row().status_kirim == StatusKirim.TERKIRIM


def test_crash_during_send_is_not_resent(rig: Rig) -> None:
    def crash(_: httpx.Request) -> httpx.Response:
        raise KeyboardInterrupt

    rig.meta.reply = crash
    with pytest.raises(KeyboardInterrupt):
        rig.run()
    rig.meta.reply = rig.meta.accept
    assert rig.run(rig.env.now + timedelta(minutes=1)) == 0
    rig.run(rig.env.now + timedelta(minutes=6))
    assert len(rig.meta.requests) == 1
    assert rig.row().status_kirim == StatusKirim.GAGAL


@pytest.mark.parametrize("hour", [5, 17, 23])
def test_outside_hours_is_held_then_reevaluated(rig: Rig, hour: int) -> None:
    later = rig.env.now.replace(hour=hour)
    rig.run(later)
    assert rig.meta.requests == []
    row = rig.row()
    assert (row.keputusan_pnc, row.alasan_pnc.value) == (KeputusanPnc.HOLD, "OUTSIDE_HOURS")
    morning = (rig.env.now + timedelta(days=1)).replace(hour=6, minute=30)
    with rig.session() as session:
        PncEngine(session, now=morning).evaluate_outside_hours()
    rig.run(morning)
    assert rig.row().status_kirim == StatusKirim.TERKIRIM


def test_consent_withdrawn_before_send(rig: Rig) -> None:
    with rig.session() as session:
        session.get(WaliMurid, "wali-0101").setuju_notif_wa = False
        session.commit()
    rig.run()
    assert rig.meta.requests == []
    assert rig.row().alasan_pnc.value == "NO_CONSENT"


def test_rechecks_never_cause_second_message(rig: Rig) -> None:
    """INV-07: evaluasi ulang, koreksi bolak-balik, dan sesi berikutnya."""

    rig.run()
    for status in (StatusHadir.ALFA, StatusHadir.HADIR, StatusHadir.ALFA):
        with rig.session() as session:
            row = session.get(KehadiranSesi, ("ses-1", "sis-0101"))
            row.status_hadir, row.sumber_status = status, SumberStatus.MANUAL
            session.commit()
            PncEngine(session, now=rig.env.now).recheck_verification("ses-1")
        rig.run()
    rig.add("ses-2", 9)
    rig.run()
    assert len(rig.meta.requests) == 1
    assert rig.row().status_kirim == StatusKirim.TERKIRIM


def test_recheck_keeps_unsent_release(rig: Rig) -> None:
    for _ in range(2):
        with rig.session() as session:
            PncEngine(session, now=rig.env.now).recheck_verification("ses-1")
        assert rig.row().keputusan_pnc == KeputusanPnc.RELEASE
    with rig.session() as session:
        assert session.get(Sesi, "ses-1") is not None


def test_normalize_phone() -> None:
    assert normalize_phone("+62 800-0000-001") == "628000000001"
    assert normalize_phone("08000000001") == "628000000001"
    for bad in (None, "", "abc", "123", "+62800000000100000"):
        assert normalize_phone(bad) is None


def _status(message_id: str, status: str) -> bytes:
    value = {"statuses": [{"id": message_id, "status": status}]}
    return json.dumps({"entry": [{"changes": [{"value": value}]}]}).encode()


def _post(rig: Rig, body: bytes, secret: str = SECRET) -> httpx.Response:
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return rig.env.client.post(
        URL, content=body, headers={"X-Hub-Signature-256": f"sha256={signature}"}
    )


@pytest.fixture
def hooked(rig: Rig) -> Rig:
    settings = Settings(
        _env_file=None, whatsapp_app_secret=SECRET, whatsapp_verify_token="token-tantangan"
    )
    rig.env.app.state.settings = settings
    rig.run()
    return rig


def test_webhook_updates_status_forward_only(hooked: Rig) -> None:
    expected = {
        "sent": StatusKirim.TERKIRIM,
        "delivered": StatusKirim.DITERIMA,
        "read": StatusKirim.DIBACA,
    }
    for status, stored in expected.items():
        assert _post(hooked, _status("wamid.1", status)).status_code == 200
        assert hooked.row().status_kirim == stored
    for late in ("delivered", "failed", "sent", "tidak-dikenal"):
        assert _post(hooked, _status("wamid.1", late)).json() == {"diperbarui": 0}
    assert hooked.row().status_kirim == StatusKirim.DIBACA


def test_webhook_failed_and_unknown_message(hooked: Rig) -> None:
    assert _post(hooked, _status("wamid.lain", "failed")).json() == {"diperbarui": 0}
    assert _post(hooked, _status("wamid.1", "failed")).json() == {"diperbarui": 1}
    assert hooked.row().status_kirim == StatusKirim.GAGAL
    for odd in (b"[]", b'{"entry": 1}', b'{"entry": [{"changes": [{"value": null}]}]}'):
        assert _post(hooked, odd).json() == {"diperbarui": 0}
    assert _post(hooked, b"bukan json").status_code == 400


def test_webhook_rejects_bad_signature(hooked: Rig) -> None:
    body = _status("wamid.1", "read")
    assert _post(hooked, body, secret="salah").status_code == 401
    assert hooked.env.client.post(URL, content=body).status_code == 401
    hooked.env.app.state.settings = Settings(_env_file=None)
    assert _post(hooked, body, secret="").status_code == 401
    assert hooked.row().status_kirim == StatusKirim.TERKIRIM


def test_webhook_challenge(hooked: Rig) -> None:
    query = {
        "hub.mode": "subscribe",
        "hub.verify_token": "token-tantangan",
        "hub.challenge": "12345",
    }
    ok = hooked.env.client.get(URL, params=query)
    assert (ok.status_code, ok.text) == (200, "12345")
    wrong = hooked.env.client.get(URL, params=query | {"hub.verify_token": "salah"})
    assert wrong.status_code == 403
