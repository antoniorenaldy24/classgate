"""ST-01/ST-18: tanya jawab pemasangan dan pemeriksa node."""

from __future__ import annotations

import json
import stat
import sys
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from classgate_common.timeutil import now_wib
from classgate_node import doctor
from classgate_node.identity import initialize
from classgate_node.pairing import PairingError, PairResult
from classgate_node.runner import NodeSettings
from classgate_node.setup import Wizard, camera_url, local_network, read_env, write_env
from classgate_node.sync import HubResponse, TransportError

PIN = "ab" * 32
FIXED_DATE = "%a, %d %b %Y %H:%M:%S +0700"


def wizard(tmp_path: Path, answers: list[str]) -> Wizard:
    def connect(_: Path, hub: str, code: str, *, address: str) -> PairResult:
        if code == "SALAH":
            raise PairingError("Kode pasang salah")
        return PairResult("node-x1", "X-1", f"https://{hub}", PIN)

    return Wizard(
        tmp_path / "node.env",
        tmp_path / "data",
        ask=lambda _: answers.pop(0),
        ask_secret=lambda _: "s@ndi/uji",
        connect=connect,
        address=lambda _: "192.168.1.21",
    )


def test_wizard_needs_five_answers(tmp_path: Path) -> None:
    env = tmp_path / "node.env"
    env.write_text("# catatan\nHUB_URL=\nLED_URL=\n", encoding="utf-8")
    hub = "192.168.1.10"
    wizard(tmp_path, [hub, "SALAH", hub, "K7MP-2XQD-9FHN", "192.168.1.30", "kamera"]).run()
    text = env.read_text(encoding="utf-8")
    assert text.startswith("# catatan\n") and "LED_URL=\n" in text
    settings = NodeSettings.from_env(read_env(env))
    assert (settings.hub_url, settings.hub_fingerprint) == ("https://192.168.1.10", PIN)
    assert settings.camera_url == "rtsp://kamera:s%40ndi%2Fuji@192.168.1.30:554/stream1"
    assert settings.fallback_hosts == ("192.168.1.21",)
    if sys.platform != "win32":
        assert stat.S_IMODE(env.stat().st_mode) == 0o600
    # Jalankan ulang: Enter mempertahankan hub dan kamera.
    wizard(tmp_path, ["", "", ""]).run()
    assert env.read_text(encoding="utf-8") == text


@pytest.mark.parametrize("address", ["", "1.2.3.4/x", "a b", "x@y"])
def test_bad_camera_address(address: str) -> None:
    with pytest.raises(ValueError):
        camera_url(address, "kamera", "sandi")


def test_camera_password_required() -> None:
    with pytest.raises(ValueError):
        camera_url("192.168.1.30", "kamera", "")


def test_env_rejects_extra_lines(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        write_env(tmp_path / "node.env", {"LED_URL": "a\nHUB_URL=b"})


def test_local_network() -> None:
    interfaces = json.dumps([{"addr_info": [{"local": "10.20.3.7", "prefixlen": 22}]}, {}])
    assert local_network("10.20.3.7", interfaces) == "10.20.0.0/22"
    with pytest.raises(ValueError):
        local_network("10.0.0.1", interfaces)


class Hub:
    """Hub palsu dengan jam dan kesehatan yang dapat diatur."""

    def __init__(self, status: int = 200, skew: float = 0, fail: bool = False) -> None:
        self.status, self.skew, self.fail = status, skew, fail

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        if self.fail:
            raise TransportError("sidik jari sertifikat hub tidak cocok")
        moment = now_wib() - timedelta(seconds=self.skew)
        return HubResponse(self.status, b"{}", {"date": moment.strftime(FIXED_DATE)})


@pytest.mark.parametrize(
    ("hub", "expected"),
    [
        (Hub(), ["LULUS", "LULUS"]),
        (Hub(skew=30), ["LULUS", "GAGAL"]),
        (Hub(status=503), ["GAGAL"]),
        (Hub(fail=True), ["GAGAL"]),
    ],
)
def test_hub_checks(hub: Hub, expected: list[str]) -> None:
    env = {"HUB_URL": "https://hub.test", "HUB_CERT_FINGERPRINT": PIN}
    checks = doctor.check_hub(env, lambda *_: hub)
    assert [item.status for item in checks] == expected
    assert all(item.fix for item in checks if item.status == "GAGAL")


def test_unconfigured_node(tmp_path: Path) -> None:
    assert doctor.check_hub({})[0].status == "GAGAL"
    assert doctor.check_database(tmp_path)[0].status == "GAGAL"
    initialize(tmp_path, "node-x1")
    assert [item.status for item in doctor.check_database(tmp_path)] == ["GAGAL", "LULUS"]
    ready = doctor.check_readiness(tmp_path, tmp_path / "manifest.yaml")
    assert [item.status for item in ready] == ["MENUNGGU", "MENUNGGU"]


class Camera:
    """Kamera palsu: resolusi tetap dan jumlah frame terbatas."""

    def __init__(self, size: tuple[int, int], frames: int) -> None:
        self.size, self.left = size, frames

    def isOpened(self) -> bool:
        return self.left > 0

    def get(self, prop: int) -> float:
        return self.size[0] if prop == 3 else self.size[1]

    def read(self) -> tuple[bool, Any]:
        self.left -= 1
        return self.left > 0, None

    def release(self) -> None: ...


@pytest.mark.parametrize(
    ("size", "frames", "status"),
    [
        ((1920, 1080), 10**9, "LULUS"),
        ((640, 360), 10**9, "GAGAL"),
        ((1920, 1080), 3, "GAGAL"),
        ((0, 0), 0, "GAGAL"),
    ],
)
def test_camera_check(size: tuple[int, int], frames: int, status: str) -> None:
    assert doctor.check_camera("rtsp://x", 0.05, lambda _: Camera(size, frames)).status == status


def test_report_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    waiting = doctor.Check("MENUNGGU", "Model wajah", "belum", "nanti")
    assert doctor.report([waiting]) == 0
    assert doctor.report([waiting, doctor.Check("GAGAL", "Hub", "mati", "nyalakan")]) == 1
    assert "nyalakan" in capsys.readouterr().out
