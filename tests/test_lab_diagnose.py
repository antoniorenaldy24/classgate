"""Uji pencari penyebab putus relay lab J-06 tanpa kamera."""

from __future__ import annotations

import errno
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tools.lab import LabConfig
from tools.lab import __main__ as cli
from tools.lab.diagnose import (
    Cause,
    LinkQuality,
    Probe,
    RelayMonitor,
    classify,
    default_gateway,
    measure_link,
    on_battery,
    router_answers,
    tcp_probe,
)

SECRET_URL = "rtsp://rahasia:palsu@127.0.0.1:{port}/stream1"


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_monitor(causes: list[Cause]) -> tuple[RelayMonitor, Clock, list[str]]:
    clock, log = Clock(), []

    def run_now(work: Callable[[], None]) -> None:
        work()

    monitor = RelayMonitor(lambda: causes.pop(0), log.append, clock=clock, spawn=run_now)
    monitor.process_started()
    return monitor, clock, log


def advance(monitor: RelayMonitor, clock: Clock, seconds: float, frame: int = 0) -> None:
    for step in range(int(seconds * 2)):
        clock.now += 0.5
        if frame:
            monitor.feed(f"frame={frame + step}\n")
        monitor.tick()


@pytest.mark.parametrize(
    ("probe", "router", "auth", "cause"),
    [
        (Probe(True), True, False, Cause.STREAM),
        (Probe(True), True, True, Cause.AUTH),
        (Probe(False, refused=True), None, False, Cause.REFUSED),
        (Probe(False), True, False, Cause.CAMERA_GONE),
        (Probe(False), None, False, Cause.CAMERA_GONE),
        (Probe(False), False, False, Cause.NETWORK),
        (Probe(False, no_network=True), None, False, Cause.NETWORK),
    ],
)
def test_classify_names_the_broken_link(
    probe: Probe, router: bool | None, auth: bool, cause: Cause
) -> None:
    assert classify(probe, router, auth_failed=auth) is cause


def test_monitor_records_outage_cause_and_recovery() -> None:
    monitor, clock, log = make_monitor([Cause.CAMERA_GONE] * 5)
    advance(monitor, clock, 60, frame=1)
    advance(monitor, clock, 40)
    monitor.process_started()
    advance(monitor, clock, 20, frame=1)

    assert len(monitor.outages) == 1
    outage = monitor.outages[0]
    assert outage.ended is not None
    assert outage.ended - outage.started == pytest.approx(45.0)
    assert outage.cause is Cause.CAMERA_GONE
    assert [line.split()[0].rstrip(":") for line in log] == [
        "MENGALIR",
        "PUTUS",
        "PENYEBAB",
        "PULIH",
    ]
    assert "putus 1 kali" in monitor.summary()
    assert str(Cause.CAMERA_GONE) in monitor.summary()


def test_leftover_packet_does_not_split_one_outage() -> None:
    monitor, clock, _ = make_monitor([Cause.STREAM] * 5)
    advance(monitor, clock, 10, frame=1)
    advance(monitor, clock, 6)
    monitor.feed("frame=22\n")
    advance(monitor, clock, 6)
    monitor.process_started()
    advance(monitor, clock, 10, frame=1)
    assert len(monitor.outages) == 1
    assert monitor.current is None


def test_slow_first_connection_is_not_an_outage() -> None:
    monitor, clock, log = make_monitor([Cause.STREAM] * 5)
    advance(monitor, clock, 8)
    assert log[0] == "MENUNGGU frame pertama"
    advance(monitor, clock, 60, frame=1)
    assert log[-1].startswith("MENGALIR setelah menunggu")
    assert monitor.outages == []
    assert "mengalir 100.0%; putus 0 kali" in monitor.summary()


def test_camera_that_never_connects_stays_an_outage() -> None:
    monitor, clock, _ = make_monitor([Cause.CAMERA_GONE] * 20)
    advance(monitor, clock, 60)
    assert "mengalir 0.0%; putus 1 kali" in monitor.summary()
    assert str(Cause.CAMERA_GONE) in monitor.summary()


def test_monitor_blames_sleep_over_later_probe() -> None:
    monitor, clock, log = make_monitor([Cause.CAMERA_GONE] * 5)
    advance(monitor, clock, 10, frame=1)
    clock.now += 600
    monitor.tick()
    advance(monitor, clock, 8, frame=100)
    assert monitor.outages[0].cause is Cause.SLEEP
    assert any("LAPTOP TIDUR 600 s" in line for line in log)


def test_laptop_and_camera_dropping_together_points_to_the_router() -> None:
    """Urutan log 28-12-2026: laptop tanpa rute 28 s, kamera baru kembali 5 menit kemudian."""

    monitor, clock, log = make_monitor([Cause.CAMERA_GONE] * 30)
    advance(monitor, clock, 60, frame=1)
    advance(monitor, clock, 9)
    for _ in range(7):
        monitor.network_lost()
        advance(monitor, clock, 4)
    advance(monitor, clock, 290)
    monitor.process_started()
    advance(monitor, clock, 20, frame=1)
    assert monitor.outages[0].cause is Cause.SHARED
    assert [line for line in log if line.startswith("PENYEBAB")] == [
        f"PENYEBAB: {Cause.CAMERA_GONE}",
        f"PENYEBAB: {Cause.NETWORK}",
        f"PENYEBAB: {Cause.SHARED}",
    ]


def test_laptop_only_network_loss_does_not_blame_the_camera() -> None:
    monitor, clock, _ = make_monitor([Cause.CAMERA_GONE, Cause.NETWORK])
    advance(monitor, clock, 20, frame=1)
    advance(monitor, clock, 9)
    monitor.network_lost()
    advance(monitor, clock, 9)
    monitor.process_started()
    advance(monitor, clock, 20, frame=1)
    assert monitor.outages[0].cause is Cause.NETWORK
    monitor.network_lost()
    assert len(monitor.outages) == 1


def test_probe_recognises_a_laptop_without_any_route(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_route(*_: object, **__: object) -> None:
        raise OSError(errno.ENETUNREACH, "Network is unreachable")

    monkeypatch.setattr("tools.lab.diagnose.socket.create_connection", no_route)
    assert tcp_probe("192.0.2.10", 554) == Probe(False, no_network=True)


def test_summary_reports_the_real_frame_rate() -> None:
    monitor, clock, _ = make_monitor([])
    advance(monitor, clock, 60, frame=1)
    assert "2.0 fps saat mengalir" in monitor.summary()


def test_monitor_flags_hung_ffmpeg_but_gives_new_process_time() -> None:
    monitor, clock, _ = make_monitor([Cause.STREAM] * 5)
    advance(monitor, clock, 5, frame=1)
    advance(monitor, clock, 16)
    assert monitor.hung()
    monitor.process_started()
    assert not monitor.hung()


def test_progress_lines_are_hidden_but_errors_stay_in_log() -> None:
    monitor, _, _ = make_monitor([])
    assert monitor.feed("out_time=00:00:01.000000\n")
    assert monitor.feed("progress=continue\n")
    assert not monitor.feed("[rtsp @ 0x1] method DESCRIBE failed: 401 Unauthorized\n")


def test_gateway_and_battery_parsers() -> None:
    mac = "   route to: default\n    gateway: 192.0.2.1\n"
    windows = "          0.0.0.0          0.0.0.0        192.0.2.1     192.0.2.9     35\n"
    linux = "default via 192.0.2.1 dev eth0 proto dhcp\n"
    for system, text in (("darwin", mac), ("win32", windows), ("linux", linux)):
        assert default_gateway(lambda _, text=text: text, system) == "192.0.2.1"
    assert router_answers(lambda _: None, "linux") is None
    assert router_answers(lambda c: linux if c[0] == "ip" else None, "linux") is False
    assert on_battery(lambda _: "Now drawing from 'Battery Power'", "darwin") is True
    assert on_battery(lambda _: "Now drawing from 'AC Power'", "darwin") is False
    assert on_battery(lambda _: "", "linux") is None


def test_link_quality_uses_ssot_limits() -> None:
    good = measure_link(lambda: Probe(True, latency_ms=8.0), sleep=lambda _: None)
    assert good.passed and good.p95_ms == 8.0
    results = [Probe(True, latency_ms=8.0)] * 29 + [Probe(False)]
    lossy = measure_link(lambda: results.pop(), sleep=lambda _: None)
    assert not lossy.passed and lossy.loss_pct == pytest.approx(100 / 30)


def test_diagnosis_ignores_router_that_blocks_ping(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "on_battery", lambda: None)
    monkeypatch.setattr(cli, "router_answers", lambda: False)
    monkeypatch.setattr(cli, "tcp_probe", lambda *_: Probe(True, latency_ms=5.0))
    monkeypatch.setattr(cli, "measure_link", lambda _: LinkQuality(30, 0, 5.0))
    output = "codec_name=h264\nwidth=1920\nheight=1080\nnb_read_packets=150\n"
    done = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
    real_run = subprocess.run
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda command, **kw: done if command[0] == "ffprobe" else real_run(command, **kw),
    )
    config = LabConfig(source="c100", camera_url=SECRET_URL.format(port=554))
    assert cli.run_diagnosis(config, ffprobe_bin="ffprobe", runtime_dir=tmp_path) == 0
    text = capsys.readouterr().out
    assert "h264 1920x1080, ±15 fps" in text and "Siap untuk soak" in text


def test_diagnosis_reports_unreachable_camera_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert tcp_probe("127.0.0.1", port).ok
    monkeypatch.setattr(cli, "on_battery", lambda: True)
    monkeypatch.setattr(cli, "router_answers", lambda: True)
    monkeypatch.setattr(cli, "tcp_probe", lambda *_: Probe(False))
    config = LabConfig(source="c100", camera_url=SECRET_URL.format(port=port))
    assert cli.run_diagnosis(config, ffprobe_bin="ffprobe", runtime_dir=tmp_path) == 1
    text = capsys.readouterr().out
    saved = next(tmp_path.glob("diagnosa-*.log")).read_text(encoding="utf-8")
    assert str(Cause.CAMERA_GONE) in saved and "rahasia" not in saved
    assert "colok charger" in text and str(Cause.CAMERA_GONE) in text
    assert "rahasia" not in text and "palsu" not in text and "127.0.0.1" not in text


def test_monitor_reports_heartbeat_while_healthy() -> None:
    monitor, clock, log = make_monitor([])
    advance(monitor, clock, 301, frame=1)
    assert log[-1] == "KABAR: mengalir, putus 0 kali sejauh ini"


def test_relay_refuses_to_start_without_a_writable_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocked = tmp_path / "bukan-folder"
    blocked.write_text("", encoding="utf-8")
    config = LabConfig(source="c100", camera_url=SECRET_URL.format(port=554))
    assert cli.run_relay(config, ffmpeg_bin="x", mediamtx_bin="x", runtime_dir=blocked) == 2
    assert "tidak bisa ditulis" in capsys.readouterr().err
