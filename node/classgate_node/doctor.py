"""Pemeriksaan node setelah dipasang atau saat ada keluhan.

Pemilik: ST — ST-01, ST-18. Dijalankan lewat ``sudo classgate-periksa``. Tidak
mengubah data dan tidak menyimpan gambar kamera (INV-01).
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal

from classgate_common.timeutil import now_wib

from .identity import DATABASE_NAME
from .setup import DATA_DIR, ENV_FILE, ROOT, SERVICE, read_env
from .sync import HubTransport, PinnedHubTransport, TransportError

Status = Literal["LULUS", "GAGAL", "MENUNGGU"]
MAX_SKEW_S = 2.0
"""Header ``Date`` hanya teliti satu detik; angka halusnya dari chrony."""
CAMERA_SECONDS = 5.0
MIN_FREE_GB = 10


@dataclass(frozen=True)
class Check:
    """Satu baris hasil. MENUNGGU berarti langkah berikutnya, bukan kerusakan."""

    status: Status
    name: str
    detail: str
    fix: str = ""


def check_hub(
    env: Mapping[str, str],
    transport: Callable[[str, str | None], HubTransport] = PinnedHubTransport,
    now: Callable[[], datetime] = now_wib,
) -> list[Check]:
    """Hub terjangkau, sertifikatnya cocok, dan jamnya sama."""

    try:
        reply = transport(env.get("HUB_URL", ""), env.get("HUB_CERT_FINGERPRINT")).request(
            "GET", "/healthz", headers={}
        )
    except ValueError as exc:
        return [Check("GAGAL", "Hub", str(exc), "Jalankan sudo classgate-pasang.")]
    except TransportError as exc:
        return [
            Check(
                "GAGAL",
                "Hub",
                str(exc),
                "Pastikan hub menyala dan satu jaringan. Bila sertifikat hub baru dibuat ulang, "
                "buat kode pasang baru lalu jalankan sudo classgate-pasang.",
            )
        ]
    if reply.status != 200:
        fix = "Jalankan sudo classgate-periksa di hub."
        return [Check("GAGAL", "Hub", f"hub tidak sehat ({reply.status})", fix)]
    checks = [Check("LULUS", "Hub", "terhubung, sertifikat cocok")]
    stamp = reply.headers.get("date")
    if stamp:
        skew = abs((now() - parsedate_to_datetime(stamp)).total_seconds())
        checks.append(
            Check("LULUS", "Jam", f"selisih dengan hub di bawah {MAX_SKEW_S:.0f} detik")
            if skew <= MAX_SKEW_S
            else Check(
                "GAGAL", "Jam", f"selisih {skew:.0f} detik dengan hub", "Periksa chronyc tracking."
            )
        )
    return checks


def check_database(data_dir: Path) -> list[Check]:
    """Konfigurasi hub sudah diterima dan event sudah terkirim."""

    path = data_dir / DATABASE_NAME
    if not path.exists():
        return [Check("GAGAL", "Pendaftaran", "node belum dipasang", "sudo classgate-pasang")]
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        node_id = connection.execute("SELECT node_id FROM node_meta").fetchone()[0]
        version = connection.execute("SELECT COUNT(*) FROM parameter").fetchone()[0]
        roster = connection.execute("SELECT COUNT(*) FROM roster").fetchone()[0]
        pending = connection.execute(
            "SELECT COUNT(*) FROM event_outbox WHERE synced = 0"
        ).fetchone()[0]
        templates = connection.execute("SELECT COUNT(DISTINCT siswa_id) FROM template").fetchone()[
            0
        ]
    finally:
        connection.close()
    fix = "Tunggu 1 menit, lalu lihat: journalctl -u classgate-node -n 50"
    return [
        Check(
            "LULUS",
            "Data kelas",
            f"{node_id}: {roster} siswa, {templates} siswa terdaftar wajahnya",
        )
        if version
        else Check("GAGAL", "Data kelas", "konfigurasi dari hub belum diterima", fix),
        Check("LULUS", "Sinkronisasi", f"{pending} event menunggu dikirim")
        if pending < 200
        else Check("GAGAL", "Sinkronisasi", f"{pending} event menunggu dikirim", fix),
    ]


def check_camera(url: str, seconds: float = CAMERA_SECONDS, opener: Any = None) -> Check:
    """Kamera memberi gambar 1080p; frame dibaca lalu dibuang."""

    import cv2

    from .vision.source import _open_capture

    fix = (
        "Periksa IP, akun kamera (bukan akun Tapo), dan sinyal Wi-Fi, "
        "lalu jalankan sudo classgate-pasang."
    )
    capture = (opener or _open_capture)(url)
    try:
        if not capture.isOpened():
            return Check("GAGAL", "Kamera", "tidak dapat dibuka", fix)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        capture.read()  # frame pertama menunggu keyframe
        start, frames = time.monotonic(), 0
        while time.monotonic() - start < seconds:
            if not capture.read()[0]:
                return Check("GAGAL", "Kamera", "gambar terputus saat diuji", fix)
            frames += 1
        fps = frames / max(time.monotonic() - start, 0.001)
    finally:
        capture.release()
    detail = f"{width}x{height}, {fps:.0f} fps"
    if (width, height) != (1920, 1080):
        fix = "Di aplikasi Tapo pilih kualitas video 1080p."
        return Check("GAGAL", "Kamera", detail + ", seharusnya 1920x1080", fix)
    return Check("LULUS", "Kamera", detail)


def check_local(data_dir: Path) -> list[Check]:
    """Layanan, halaman cadangan, dan ruang disk."""

    log = "journalctl -u classgate-node -n 50"
    active = subprocess.run(["systemctl", "is-active", "--quiet", SERVICE], check=False).returncode
    free = shutil.disk_usage(data_dir if data_dir.exists() else "/").free / 1024**3
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        with (
            socket.create_connection(("127.0.0.1", 8443), timeout=5) as raw,
            context.wrap_socket(raw),
        ):
            fallback = True
    except OSError:
        fallback = False
    return [
        Check("LULUS", "Layanan", "berjalan")
        if active == 0
        else Check("GAGAL", "Layanan", "tidak berjalan", log),
        Check("LULUS", "Verifikasi cadangan", "port 8443 menjawab")
        if fallback
        else Check("GAGAL", "Verifikasi cadangan", "port 8443 tidak menjawab", log),
        Check("LULUS", "Disk", f"sisa {free:.0f} GB")
        if free >= MIN_FREE_GB
        else Check("GAGAL", "Disk", f"sisa {free:.1f} GB", "Perbesar disk VM."),
    ]


def check_readiness(data_dir: Path, manifest: Path) -> list[Check]:
    """Syarat pencatatan otomatis yang baru lengkap setelah enrolmen dan PQT."""

    from .store import NodeDatabase
    from .sync import NodeRuntimeContext
    from .vision.models import ModelsUnavailable, load_models

    result = []
    try:
        load_models(manifest, tau_pad=0.5)  # ambang tidak dipakai; hanya memuat model
        result.append(Check("LULUS", "Model wajah", "lengkap"))
    except ModelsUnavailable as exc:
        result.append(Check("MENUNGGU", "Model wajah", str(exc), "Menunggu tugas SC-17."))
    if (data_dir / DATABASE_NAME).exists():
        database = NodeDatabase(data_dir / DATABASE_NAME)
        try:
            context = NodeRuntimeContext(database)
            ready = context.config_version and context.placement_profile()["versi"] > 0
        finally:
            database.close()
        result.append(
            Check("LULUS", "Posisi kamera", "profil terkunci")
            if ready
            else Check("MENUNGGU", "Posisi kamera", "belum lulus uji penempatan", "Jalankan PQT.")
        )
    return result


def report(checks: Sequence[Check]) -> int:
    """Cetak hasil; kode keluar 1 bila ada yang gagal."""

    for item in checks:
        print(f"[{item.status:^8}] {item.name}: {item.detail}")
        if item.fix and item.status != "LULUS":
            print(f"           -> {item.fix}")
    failed = sum(item.status == "GAGAL" for item in checks)
    waiting = sum(item.status == "MENUNGGU" for item in checks)
    if failed:
        print(f"\n{failed} masalah perlu diperbaiki.")
    elif waiting:
        print(f"\nNode terpasang. {waiting} langkah lagi sebelum kehadiran tercatat otomatis.")
    else:
        print("\nNode siap.")
    return 1 if failed else 0


def collect(env: Mapping[str, str], data_dir: Path) -> list[Check]:
    """Semua pemeriksaan, dari yang paling dasar."""

    checks = check_local(data_dir) + check_hub(env) + check_database(data_dir)
    url = env.get("CAMERA_RTSP_URL", "")
    checks.append(
        check_camera(url)
        if url
        else Check("GAGAL", "Kamera", "alamat belum diisi", "sudo classgate-pasang")
    )
    manifest = Path(env.get("MODEL_MANIFEST") or ROOT / "models" / "manifest.yaml")
    return checks + check_readiness(data_dir, manifest)


def main(argv: Sequence[str] | None = None) -> int:
    """Jalankan sebagai root; pemeriksaan sendiri berjalan sebagai akun layanan."""

    parser = argparse.ArgumentParser(prog="classgate-periksa")
    parser.add_argument("--tunggu", type=int, default=0, help="ulangi sampai lulus, batas detik")
    options = parser.parse_args(argv)
    if os.name != "posix" or os.geteuid() != 0:
        print("Jalankan dengan sudo.", file=sys.stderr)
        return 1
    import pwd

    env = read_env(ENV_FILE)
    account = pwd.getpwnam("classgate")
    # Berkas node.db tidak boleh menjadi milik root.
    os.initgroups("classgate", account.pw_gid)
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
    os.umask(0o077)
    deadline = time.monotonic() + options.tunggu
    print("Memeriksa node ...")
    while True:
        checks = collect(env, DATA_DIR)
        if all(item.status != "GAGAL" for item in checks) or time.monotonic() > deadline:
            return report(checks)
        time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
