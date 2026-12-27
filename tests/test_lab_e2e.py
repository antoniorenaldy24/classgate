"""Uji relay lab dengan ffmpeg dan MediaMTX asli; kameranya tiruan.

Dilewati bila ffmpeg/MediaMTX tidak terpasang. Di CI macOS uji ini wajib jalan
(``CLASSGATE_REQUIRE_LAB_E2E=1``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.fake_rtsp_camera import FakeCamera, make_h264

ROOT = Path(__file__).resolve().parents[1]
MISSING = [name for name in ("ffmpeg", "ffprobe", "mediamtx") if shutil.which(name) is None]


def wait_for(condition: Callable[[], bool], seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.2)
    raise AssertionError(f"tidak terjadi dalam {seconds:.0f} s: {what}")


def test_lab_tools_are_installed_where_required() -> None:
    if os.environ.get("CLASSGATE_REQUIRE_LAB_E2E") == "1":
        assert not MISSING


@pytest.mark.skipif(bool(MISSING) or os.name == "nt", reason=f"butuh {MISSING} dan POSIX")
def test_logs_survive_a_closed_terminal_and_a_stopped_soak(tmp_path: Path) -> None:
    camera = FakeCamera(make_h264(tmp_path / "uji.h264"))
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    env = {
        **os.environ,
        "LAB_SOURCE": "c100",
        "LAB_CAMERA_RTSP_URL": f"rtsp://rahasia:palsu@127.0.0.1:{camera.port}/stream1",
        "LAB_RTSP_PORT": str(port),
        "CLASSGATE_RTSP_URL": f"rtsp://127.0.0.1:{port}/live",
    }
    diagnosis = subprocess.run(
        [sys.executable, "-m", "tools.lab", "--diagnosa"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert "video: h264 640x360, ±15 fps" in diagnosis.stdout, diagnosis.stdout + diagnosis.stderr

    out = tmp_path / "relay.txt"
    soak: subprocess.Popen[bytes] | None = None
    with out.open("wb") as sink:
        relay = subprocess.Popen(
            [sys.executable, "-m", "tools.lab"], cwd=ROOT, env=env, stdout=sink, stderr=sink
        )
        try:
            wait_for(lambda: b"MENGALIR" in out.read_bytes(), 40, "relay mengalir")
            found = re.search(r"Catatan: (.+)", out.read_text(encoding="utf-8"))
            assert found is not None
            relay_log = Path(found.group(1).strip())
            report = tmp_path / "soak.json"
            command = [sys.executable, "-m", "tools.benchmark", "--mode", "rtsp-soak"]
            command += ["--source", "env:CLASSGATE_RTSP_URL", "--machine", "uji", "--duration-s"]
            command += ["3600", "--out-json", str(report)]
            soak = subprocess.Popen(command, cwd=ROOT, env=env, stdout=sink, stderr=sink)
            soak_log = report.with_suffix(".log")
            wait_for(
                lambda: soak_log.exists() and "frame pertama" in soak_log.read_text("utf-8"),
                40,
                "soak menerima frame",
            )
            time.sleep(4)
            camera.frozen.set()
            wait_for(lambda: "PUTUS" in relay_log.read_text("utf-8"), 20, "relay mencatat putus")
            wait_for(lambda: "mulai putus" in soak_log.read_text("utf-8"), 40, "soak mencatat")
            camera.frozen.clear()
            wait_for(lambda: "PULIH" in relay_log.read_text("utf-8"), 40, "relay pulih")
            wait_for(lambda: "pulih setelah" in soak_log.read_text("utf-8"), 40, "soak pulih")
            soak.send_signal(signal.SIGTERM)
            time.sleep(0.1)
            soak.send_signal(signal.SIGTERM)
            soak.wait(timeout=20)
            relay.send_signal(signal.SIGHUP)
            time.sleep(0.1)
            relay.send_signal(signal.SIGTERM)
            assert relay.wait(timeout=20) == 0
        finally:
            camera.close()
            for process in (soak, relay):
                if process is not None and process.poll() is None:
                    process.kill()
            print(out.read_text(encoding="utf-8", errors="replace"))

    relay_text = relay_log.read_text(encoding="utf-8")
    soak_text = soak_log.read_text(encoding="utf-8")
    print("== catatan relay ==", relay_text, "== catatan soak ==", soak_text, sep="\n")
    assert "PENYEBAB: port kamera terbuka" in relay_text
    assert "Relay berjalan" in relay_text and "relay dihentikan" in relay_text
    assert "TERHENTI" in soak_text
    result = json.loads(report.read_text(encoding="utf-8"))["rtsp_soak"]
    assert result["completed"] is False and result["passed"] is False
    assert result["frames_received"] > 0 and result["outages"]
    recorded = re.search(r"PULIH setelah (\d+) s", relay_text)
    assert recorded is not None
    # Soak membaca lewat relay, jadi putusnya tidak boleh jauh lebih pendek.
    assert result["outages"][0]["duration_s"] >= int(recorded.group(1)) - 3
    for text in (relay_text, soak_text, diagnosis.stdout, out.read_text("utf-8", "replace")):
        assert "rahasia" not in text and "palsu" not in text
