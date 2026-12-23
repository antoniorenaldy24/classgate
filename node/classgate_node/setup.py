"""Pemasangan node di sekolah: tanya jawab singkat lalu pemeriksaan.

Pemilik: ST — ST-01, ST-07, ST-18. Dijalankan lewat ``sudo classgate-pasang``.
Aman diulang: Enter mempertahankan nilai yang sudah ada.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable, Mapping
from getpass import getpass
from pathlib import Path
from urllib.parse import quote, urlsplit

from .pairing import PairingError, PairResult, hub_address, pair

ENV_FILE = Path("/etc/classgate/node.env")
DATA_DIR = Path("/var/lib/classgate")
ROOT = Path("/opt/classgate")
SERVICE = "classgate-node"
RTSP_PATH = "stream1"
"""Aliran resolusi penuh Tapo C100."""


def camera_url(address: str, username: str, password: str) -> str:
    """URL RTSP; karakter khusus di sandi dikodekan sehingga aman di berkas systemd."""

    host, _, port = address.strip().partition(":")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", host) is None:
            raise ValueError(f"alamat kamera tidak valid: {host}") from None
    if not username or not password:
        raise ValueError("nama pengguna dan sandi kamera wajib diisi")
    login = f"{quote(username, safe='')}:{quote(password, safe='')}"
    return f"rtsp://{login}@{host}:{int(port or 554)}/{RTSP_PATH}"


def read_env(path: Path) -> dict[str, str]:
    """Isi berkas lingkungan; baris komentar diabaikan."""

    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())
    return {
        pair[0].strip(): pair[1].strip() for pair in pairs if len(pair) == 2 and pair[0][0] != "#"
    }


def write_env(path: Path, values: Mapping[str, str]) -> None:
    """Ganti atau tambah kunci; komentar dan kunci lain dipertahankan."""

    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(values)
    for number, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            lines[number] = f"{key}={remaining.pop(key)}"
    lines += [f"{key}={value}" for key, value in remaining.items()]
    if any("\n" in value or "\r" in value for value in values.values()):
        raise ValueError("nilai konfigurasi tidak boleh lebih dari satu baris")
    temporary = path.with_suffix(".baru")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")
    os.replace(temporary, path)


def local_address(hub_url: str) -> str:
    """IP node yang dipakai untuk mencapai hub; tidak ada paket yang dikirim."""

    parts = urlsplit(hub_url)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((parts.hostname or "", parts.port or 443))
        return str(probe.getsockname()[0])


def local_network(address: str, interfaces: str) -> str:
    """Subnet pemilik ``address`` dari keluaran ``ip -j -4 addr``."""

    for interface in json.loads(interfaces):
        for item in interface.get("addr_info", []):
            if item.get("local") == address:
                return str(ipaddress.ip_network(f"{address}/{item['prefixlen']}", strict=False))
    raise ValueError(f"subnet untuk {address} tidak ditemukan")


class Wizard:
    """Tanya jawab; semua akses ke terminal dan sistem dapat diganti di uji."""

    def __init__(
        self,
        env_file: Path = ENV_FILE,
        data_dir: Path = DATA_DIR,
        *,
        ask: Callable[[str], str] = input,
        ask_secret: Callable[[str], str] = getpass,
        connect: Callable[..., PairResult] = pair,
        address: Callable[[str], str] = local_address,
    ) -> None:
        self.env_file = env_file
        self.data_dir = data_dir
        self.ask = ask
        self.ask_secret = ask_secret
        self.connect = connect
        self.address = address

    def _ask(self, label: str, current: str = "") -> str:
        suffix = f" [{current}]" if current else ""
        return self.ask(f"{label}{suffix}: ").strip() or current

    def _pair(self, env: dict[str, str]) -> None:
        current = env.get("HUB_URL", "").removeprefix("https://")
        while True:
            hub = self._ask("Alamat hub", current)
            paired = bool(env.get("HUB_CERT_FINGERPRINT")) and hub == current
            code = self._ask("Kode pasang" + (" (Enter bila tidak berubah)" if paired else ""))
            if paired and not code:
                return
            try:
                own = self.address(hub_address(hub))
                result = self.connect(self.data_dir, hub, code, address=own)
            except (RuntimeError, OSError) as exc:
                print(f"  Gagal: {exc}")
                continue
            env["HUB_URL"], env["HUB_CERT_FINGERPRINT"] = result.hub_url, result.fingerprint
            write_env(self.env_file, {key: env[key] for key in ("HUB_URL", "HUB_CERT_FINGERPRINT")})
            print(f"  Terpasang sebagai {result.node_id} untuk kelas {result.kelas}.")
            return

    def _camera(self, env: dict[str, str]) -> None:
        known = bool(env.get("CAMERA_RTSP_URL"))
        while True:
            address = self._ask("IP kamera" + (" (Enter bila tidak berubah)" if known else ""))
            if known and not address:
                return
            username = self._ask("Nama pengguna kamera")
            password = self.ask_secret("Sandi kamera (tidak tampil saat diketik): ")
            try:
                env["CAMERA_RTSP_URL"] = camera_url(address, username, password)
                return
            except ValueError as exc:
                print(f"  Gagal: {exc}")

    def run(self) -> dict[str, str]:
        """Tanyakan semua nilai dan simpan; mengembalikan konfigurasi akhir."""

        env = read_env(self.env_file)
        self._pair(env)
        self._camera(env)
        env["FALLBACK_HOSTS"] = self.address(env["HUB_URL"])
        keys = ("HUB_URL", "HUB_CERT_FINGERPRINT", "CAMERA_RTSP_URL", "FALLBACK_HOSTS")
        write_env(self.env_file, {key: env[key] for key in keys})
        return env


def main() -> int:
    """Pasang node, buka firewall untuk LAN, mulai layanan, lalu periksa."""

    if os.name != "posix" or os.geteuid() != 0:
        print("Jalankan dengan sudo.", file=sys.stderr)
        return 1
    print("Kode pasang dibuat di hub: menu Perangkat, tombol Buat kode pasang.\n")
    try:
        env = Wizard().run()
    except (KeyboardInterrupt, EOFError):
        print("\nDibatalkan. Jalankan lagi kapan saja; yang sudah terisi tetap tersimpan.")
        return 1
    except (PairingError, ValueError, OSError) as exc:
        print(f"Gagal: {exc}", file=sys.stderr)
        return 1
    for path in (DATA_DIR, *DATA_DIR.iterdir()):
        shutil.chown(path, "classgate", "classgate")
    interfaces = subprocess.run(
        ["ip", "-j", "-4", "addr"], check=True, capture_output=True, text=True
    ).stdout
    network = local_network(env["FALLBACK_HOSTS"], interfaces)
    commands = (
        [str(ROOT / "infra" / "firewall.sh"), "node", network],
        ["systemctl", "restart", SERVICE],
    )
    for command in commands:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Gagal: {' '.join(command)}\n{result.stderr}", file=sys.stderr)
            return 1
    from .doctor import main as check

    return check(["--tunggu", "90"])


if __name__ == "__main__":
    raise SystemExit(main())
