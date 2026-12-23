"""CLI lab uji internal J-06: ``python -m tools.lab`` / ``make lab-up``."""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO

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
    return parser


def _pump_lines(
    stream: TextIO,
    prefix: str,
    secrets: Sequence[str],
    lock: threading.Lock,
) -> None:
    try:
        for line in iter(stream.readline, ""):
            if not line:
                continue
            safe = redact_text(line, secrets=secrets)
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
        args=(process.stdout, prefix, secrets, lock),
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
    except OSError as exc:
        print(f"lab: gagal menulis konfigurasi MediaMTX: {exc}", file=sys.stderr)
        return 2

    secrets = (config.camera_url,) if config.source == SOURCE_C100 else ()
    lock = threading.Lock()
    print("Lab J-06 — relay MediaMTX")
    print(describe_config(config))
    print("Tekan Ctrl+C untuk berhenti.")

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
            )
            threads.append(thread)
        except OSError as exc:
            print(f"lab: gagal menjalankan MediaMTX: {exc}", file=sys.stderr)
            return 2

        while True:
            if mediamtx_process.poll() is not None:
                print(
                    f"lab: MediaMTX berhenti dengan kode {mediamtx_process.returncode}",
                    file=sys.stderr,
                )
                return 2

            if ffmpeg_process is None:
                try:
                    ffmpeg_process, thread = _spawn_logged(
                        build_ffmpeg_command(config, ffmpeg=ffmpeg_bin),
                        prefix="ffmpeg",
                        secrets=secrets,
                        lock=lock,
                    )
                    threads.append(thread)
                except OSError as exc:
                    print(f"lab: gagal menjalankan ffmpeg: {exc}", file=sys.stderr)
                    return 2
                started_at = time.monotonic()

            returncode = ffmpeg_process.poll()
            if returncode is None:
                time.sleep(0.2)
                continue

            ffmpeg_process = None
            duration = time.monotonic() - started_at
            backoff = min(backoff * 2, RESTART_MAX_S) if duration < RESTART_MIN_S else RESTART_MIN_S
            print(
                f"lab: ffmpeg berhenti dengan kode {returncode}; "
                f"mencoba lagi dalam {backoff:.0f} s",
                file=sys.stderr,
            )
            deadline = time.monotonic() + backoff
            while time.monotonic() < deadline:
                if mediamtx_process.poll() is not None:
                    break
                time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nlab: menghentikan relay.", file=sys.stderr)
        return 0
    finally:
        _stop_process(ffmpeg_process)
        _stop_process(mediamtx_process)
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
    return run_relay(config, ffmpeg_bin=ffmpeg_bin, mediamtx_bin=mediamtx_bin)


if __name__ == "__main__":
    raise SystemExit(main())
