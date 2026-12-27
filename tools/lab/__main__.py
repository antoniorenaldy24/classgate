"""CLI lab uji internal J-06: ``python -m tools.lab`` / ``make lab-up``."""

from __future__ import annotations

import argparse
import contextlib
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO

from classgate_common.timeutil import now_wib

from tools.runlog import RunLog, interrupt_on_stop_signals

from . import (
    SOURCE_C100,
    LabConfig,
    LabConfigError,
    build_ffmpeg_command,
    build_mediamtx_config,
    describe_config,
    lab_config_from_env,
    merge_env,
    redact_text,
    repo_root,
    resolve_binary,
)
from .diagnose import (
    Cause,
    RelayMonitor,
    camera_endpoint,
    classify,
    measure_link,
    on_battery,
    router_answers,
    run_text,
    tcp_probe,
)

STOP_TIMEOUT_S = 3.0
RESTART_MIN_S = 1.0
RESTART_MAX_S = 5.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.lab",
        description=(
            "Relay MediaMTX lab J-06: webcam laptop (L1) atau kamera C100 (L2) "
            "menjadi satu URL RTSP untuk node. Sumber dan URL kamera dibaca dari .env."
        ),
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="berkas .env alternatif (default: .env di akar repo)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="validasi konfigurasi dan ketersediaan ffmpeg/mediamtx tanpa menjalankan relay",
    )
    parser.add_argument(
        "--diagnosa",
        action="store_true",
        help="periksa daya, router, port kamera, dan video kamera C100 selama ±45 detik",
    )
    return parser


def _pump_lines(
    stream: TextIO,
    prefix: str,
    secrets: Sequence[str],
    lock: threading.Lock,
    consume: Callable[[str], bool] | None = None,
    log: RunLog | None = None,
) -> None:
    try:
        for line in iter(stream.readline, ""):
            if not line or (consume is not None and consume(line)):
                continue
            safe = redact_text(line, secrets=secrets)
            if log is not None:
                log.write(f"[{prefix}] {safe}")
            with lock:
                sys.stderr.write(f"[{prefix}] {safe}")
                if not safe.endswith("\n"):
                    sys.stderr.write("\n")
                sys.stderr.flush()
    finally:
        stream.close()


def _spawn_logged(
    command: Sequence[str],
    *,
    prefix: str,
    secrets: Sequence[str],
    lock: threading.Lock,
    cwd: str | os.PathLike[str] | None = None,
    consume: Callable[[str], bool] | None = None,
    log: RunLog | None = None,
) -> tuple[subprocess.Popen[str], threading.Thread]:
    process = subprocess.Popen(
        list(command),
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    thread = threading.Thread(
        target=_pump_lines,
        args=(process.stdout, prefix, secrets, lock, consume, log),
        name=f"lab-log-{prefix}",
        daemon=True,
    )
    thread.start()
    return process, thread


def _stop_process(process: subprocess.Popen[str] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=STOP_TIMEOUT_S)


def _write_mediamtx_config(config: LabConfig, runtime_dir: os.PathLike[str]) -> os.PathLike[str]:
    directory = os.fspath(runtime_dir)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "mediamtx.yml")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(build_mediamtx_config(config))
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path


def _keep_awake() -> subprocess.Popen[bytes] | None:
    """Cegah Mac tidur selama relay hidup; tidak mencegah tidur saat layar ditutup."""

    binary = shutil.which("caffeinate") if sys.platform == "darwin" else None
    if binary is None:
        return None
    with contextlib.suppress(OSError):
        return subprocess.Popen([binary, "-dimsu", "-w", str(os.getpid())])
    return None


def _new_log(kind: str, directory: os.PathLike[str] | None, config: LabConfig) -> RunLog:
    base = Path(directory) if directory is not None else repo_root() / "var" / "lab"
    log = RunLog(base.resolve() / f"{kind}-{now_wib():%Y%m%d-%H%M%S}.log")
    commit = (
        run_text(["git", "-C", str(repo_root()), "rev-parse", "--short", "HEAD"]) or "?"
    ).strip()
    log.write(f"MULAI {kind} | sumber {config.source} | commit {commit} | {platform.platform()}")
    return log


def run_diagnosis(
    config: LabConfig, *, ffprobe_bin: str, runtime_dir: os.PathLike[str] | None = None
) -> int:
    """Periksa rantai laptop → router → kamera sebelum soak panjang."""

    if config.source != SOURCE_C100:
        print("lab: --diagnosa hanya untuk LAB_SOURCE=c100", file=sys.stderr)
        return 2
    try:
        log = _new_log("diagnosa", runtime_dir, config)
    except OSError as exc:
        print(f"lab: catatan tidak bisa dibuat: {exc.strerror}", file=sys.stderr)
        return 2
    failed = False

    def say(text: str) -> None:
        print(text, flush=True)
        log.write(text)

    def report(ok: bool, text: str) -> None:
        nonlocal failed
        failed = failed or not ok
        say(f"[{'OK' if ok else 'GAGAL'}] {text}")

    def finish() -> int:
        say("Belum siap untuk soak panjang." if failed else "Siap untuk soak.")
        print(f"Kirim berkas ini: {log.path}")
        return 1 if failed else 0

    battery = on_battery()
    if battery is not None:
        report(not battery, "daya: " + ("baterai, colok charger dulu" if battery else "listrik"))
    router = router_answers()
    host, port = camera_endpoint(config.camera_url)
    first = tcp_probe(host, port)
    if router:
        report(True, "router menjawab")
    elif router is None or first.ok:
        say("[LEWAT] router tidak menjawab ping; diabaikan")
    else:
        report(False, "router tidak menjawab; cek Wi-Fi laptop")
    if not first.ok:
        report(False, f"kamera: {classify(first, router)}")
        return finish()
    say("Mengukur jaringan ke kamera 30 detik...")
    link = measure_link(lambda: tcp_probe(host, port))
    p95 = "-" if link.p95_ms is None else f"{link.p95_ms:.0f} ms"
    report(link.passed, f"jaringan: p95 {p95}, gagal {link.loss_pct:.0f}% (batas < 50 ms, < 1%)")
    command = [ffprobe_bin, "-v", "error", "-rtsp_transport", "tcp", "-timeout", "5000000"]
    command += ["-select_streams", "v:0", "-count_packets", "-read_intervals", "%+10"]
    command += ["-show_entries", "stream=codec_name,width,height,nb_read_packets"]
    command += ["-of", "default=nokey=0:noprint_wrappers=1", config.camera_url]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=40, check=False)
        output, error = done.stdout, done.stderr
    except (OSError, subprocess.SubprocessError):
        output, error = "", "ffprobe tidak selesai"
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    packets = int(values.get("nb_read_packets", "0") or 0)
    if packets:
        report(
            values.get("codec_name") == "h264",
            f"video: {values.get('codec_name')} {values.get('width')}x{values.get('height')}, "
            f"±{packets / 10:.0f} fps",
        )
    else:
        reason = Cause.AUTH if "401" in error else Cause.STREAM
        report(False, f"video: {reason}")
    return finish()


def run_relay(
    config: LabConfig,
    *,
    ffmpeg_bin: str,
    mediamtx_bin: str,
    runtime_dir: os.PathLike[str] | None = None,
) -> int:
    """Jalankan MediaMTX dan ffmpeg sampai Ctrl+C; kredensial tidak dicetak."""

    directory = runtime_dir if runtime_dir is not None else repo_root() / "var" / "lab"
    try:
        config_path = _write_mediamtx_config(config, directory)
        log = _new_log("relay", directory, config)
    except OSError as exc:
        print(f"lab: folder {directory} tidak bisa ditulis: {exc.strerror}", file=sys.stderr)
        return 2

    secrets = (config.camera_url,) if config.source == SOURCE_C100 else ()
    lock = threading.Lock()
    print("Lab J-06 — relay MediaMTX")
    print(describe_config(config))
    print("Tekan Ctrl+C untuk berhenti.")

    auth_failed = threading.Event()
    host, port = camera_endpoint(config.camera_url)

    # Sebagian router mengabaikan ping; hanya percaya bila pernah menjawab.
    router_seen = threading.Event()

    def check_router() -> bool | None:
        answered = router_answers()
        if answered:
            router_seen.set()
        # Alamat router yang hilang setelah pernah ada berarti laptop kehilangan jaringan.
        return bool(answered) if router_seen.is_set() else None

    def diagnose() -> Cause:
        if config.source != SOURCE_C100:
            return Cause.WEBCAM
        probe = tcp_probe(host, port)
        router = None if probe.refused else check_router()
        return classify(probe, router, auth_failed=auth_failed.is_set())

    def emit(text: str) -> None:
        log.write(text)
        # Terminal yang sudah ditutup tidak boleh menggagalkan catatan.
        with lock, contextlib.suppress(OSError):
            print(f"lab: {now_wib():%H:%M:%S} {text}", file=sys.stderr, flush=True)

    monitor = RelayMonitor(diagnose, emit)
    timestamps_noted = threading.Event()

    def consume(line: str) -> bool:
        if "401 Unauthorized" in line:
            auth_failed.set()
        if "Network is unreachable" in line:
            monitor.network_lost()
        if "Non-monotonic DTS" in line:
            # C100 mengirim ini tiap detik; tanpa disaring, 80% catatan berisi baris ini.
            if not timestamps_noted.is_set():
                timestamps_noted.set()
                emit("cap waktu kamera tidak urut; baris serupa disembunyikan")
            return True
        return monitor.feed(line)

    print(f"Catatan: {log.path}", flush=True)
    if config.source == SOURCE_C100:
        threading.Thread(target=check_router, daemon=True).start()
        if on_battery():
            emit("Mac memakai baterai; colok charger dan jangan tutup layar")
    awake = _keep_awake()

    mediamtx_process: subprocess.Popen[str] | None = None
    ffmpeg_process: subprocess.Popen[str] | None = None
    threads: list[threading.Thread] = []
    backoff = RESTART_MIN_S
    try:
        try:
            mediamtx_process, thread = _spawn_logged(
                [mediamtx_bin, os.fspath(config_path)],
                prefix="mediamtx",
                secrets=secrets,
                lock=lock,
                cwd=directory,
                log=log,
            )
            threads.append(thread)
        except OSError as exc:
            print(f"lab: gagal menjalankan MediaMTX: {exc}", file=sys.stderr)
            return 2

        while True:
            if mediamtx_process.poll() is not None:
                emit(f"MediaMTX berhenti dengan kode {mediamtx_process.returncode}")
                return 2

            monitor.tick()
            if ffmpeg_process is None:
                command = build_ffmpeg_command(config, ffmpeg=ffmpeg_bin)
                monitor.process_started()
                auth_failed.clear()
                command[1:1] = ["-progress", "pipe:1", "-stats_period", "1"]
                try:
                    ffmpeg_process, thread = _spawn_logged(
                        command,
                        prefix="ffmpeg",
                        secrets=secrets,
                        lock=lock,
                        consume=consume,
                        log=log,
                    )
                    threads.append(thread)
                except OSError as exc:
                    print(f"lab: gagal menjalankan ffmpeg: {exc}", file=sys.stderr)
                    return 2
                started_at = time.monotonic()

            returncode = ffmpeg_process.poll()
            if returncode is None:
                # Webcam bisa lama menunggu izin macOS; jangan dimatikan selagi menunggu.
                if config.source == SOURCE_C100 and monitor.hung():
                    emit("ffmpeg hidup tanpa video; dijalankan ulang")
                    _stop_process(ffmpeg_process)
                    continue
                time.sleep(0.2)
                continue

            ffmpeg_process = None
            duration = time.monotonic() - started_at
            backoff = min(backoff * 2, RESTART_MAX_S) if duration < RESTART_MIN_S else RESTART_MIN_S
            emit(f"ffmpeg berhenti dengan kode {returncode}; mencoba lagi dalam {backoff:.0f} s")
            deadline = time.monotonic() + backoff
            while time.monotonic() < deadline:
                if mediamtx_process.poll() is not None:
                    break
                monitor.tick()
                time.sleep(0.1)
    except KeyboardInterrupt:
        emit("relay dihentikan")
        return 0
    finally:
        _stop_process(ffmpeg_process)
        _stop_process(mediamtx_process)
        if awake is not None:
            awake.terminate()
        emit(monitor.summary())
        with contextlib.suppress(OSError):
            print(f"Kirim berkas ini: {log.path}", flush=True)
        for thread in threads:
            thread.join(timeout=0.5)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    system: str | None = None,
    which: Callable[[str], str | None] | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    resolver = shutil.which if which is None else which
    try:
        env = merge_env(None if args.env_file is None else os.fspath(args.env_file), environ)
        config = lab_config_from_env(env, system=system)
        if args.diagnosa:
            return run_diagnosis(
                config,
                ffprobe_bin=resolve_binary(env, "LAB_FFPROBE_BIN", "ffprobe", which=resolver),
            )
        ffmpeg_bin = resolve_binary(env, "LAB_FFMPEG_BIN", "ffmpeg", which=resolver)
        mediamtx_bin = resolve_binary(env, "LAB_MEDIAMTX_BIN", "mediamtx", which=resolver)
    except LabConfigError as exc:
        print(f"lab: {exc}", file=sys.stderr)
        return 2

    if args.check:
        print(describe_config(config))
        print(f"ffmpeg: {ffmpeg_bin}")
        print(f"mediamtx: {mediamtx_bin}")
        return 0
    interrupt_on_stop_signals()
    return run_relay(config, ffmpeg_bin=ffmpeg_bin, mediamtx_bin=mediamtx_bin)


if __name__ == "__main__":
    raise SystemExit(main())
