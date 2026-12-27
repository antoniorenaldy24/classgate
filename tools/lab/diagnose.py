"""Pencari penyebab putus relay lab J-06: laptop, jaringan, atau kamera.

Pemilik: ST dan SC. ID tugas: J-06, SC-01. Rujukan: SSOT §4.3, §15.1.

Kamera hanya diperiksa lewat sambungan TCP ke port RTSP, karena C100 dapat
mengabaikan ping ICMP walau RTSP-nya hidup. Host dan kredensial tidak pernah
masuk pesan atau log.
"""

from __future__ import annotations

import errno
import math
import re
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

STALL_S = 3.0
"""Tanpa frame baru selama ini dicatat sebagai putus."""
HUNG_S = 15.0
"""ffmpeg yang hidup tanpa frame selama ini dijalankan ulang."""
SLEEP_GAP_S = 10.0
"""Loop 0,2 s yang terhenti selama ini berarti laptop tidur."""
RECOVERY_FRAMES = 10
"""ffmpeg mengeluarkan paket sisa saat menyerah; itu belum berarti pulih."""
HEARTBEAT_S = 300.0
"""Kabar berkala, agar log yang terpotong tetap menunjukkan sampai kapan relay hidup."""
PROBE_EVERY_S = 15.0
PROBE_TIMEOUT_S = 3.0
LINK_SAMPLES = 30
# Ambang jaringan SSOT §4.3.
LINK_P95_MS = 50.0
LINK_LOSS_PCT = 1.0

_PROGRESS_RE = re.compile(
    r"(?:frame|fps|stream_\S+|bitrate|total_size|out_time\w*|dup_frames|drop_frames|speed"
    r"|progress)=.*"
)
_FRAME_RE = re.compile(r"frame=\s*(\d+)")
Runner = Callable[[Sequence[str]], str | None]


class Cause(StrEnum):
    """Penyebab putus yang bisa dibedakan dari laptop relay."""

    SLEEP = "laptop tidur"
    NETWORK = "laptop kehilangan jaringan (router juga tidak menjawab)"
    SHARED = "laptop dan kamera sama-sama kehilangan jaringan (cek router/Wi-Fi, bukan kameranya)"
    CAMERA_GONE = "kamera tidak terjangkau (daya, Wi-Fi kamera, atau IP berubah)"
    REFUSED = "kamera hidup tetapi layanan RTSP menolak (Akun Kamera nonaktif atau kamera restart)"
    AUTH = "nama pengguna atau sandi Akun Kamera ditolak"
    STREAM = "port kamera terbuka tetapi video berhenti (sesi penuh atau sinyal lemah)"
    WEBCAM = "webcam berhenti mengirim gambar"
    UNKNOWN = "belum sempat diperiksa"


@dataclass(frozen=True)
class Probe:
    """Hasil satu sambungan TCP ke kamera."""

    ok: bool
    refused: bool = False
    no_network: bool = False
    latency_ms: float | None = None


def camera_endpoint(url: str) -> tuple[str, int]:
    """Host dan port RTSP kamera; hanya untuk membuka sambungan, bukan dicetak."""

    parts = urlsplit(url)
    return parts.hostname or "", parts.port or 554


# Laptop tidak punya rute sama sekali; angka terakhir adalah kode Windows.
_NO_NETWORK = {errno.ENETUNREACH, errno.ENETDOWN, 10050, 10051}


def tcp_probe(host: str, port: int, timeout: float = PROBE_TIMEOUT_S) -> Probe:
    """Buka lalu tutup sambungan TCP; tidak memulai sesi RTSP."""

    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return Probe(True, latency_ms=(time.perf_counter() - started) * 1000.0)
    except OSError as exc:
        return Probe(
            False,
            refused=exc.errno in {errno.ECONNREFUSED, 10061},
            no_network=exc.errno in _NO_NETWORK,
        )


def run_text(command: Sequence[str]) -> str | None:
    """Keluaran perintah sistem, atau None bila gagal/tidak tersedia."""

    try:
        done = subprocess.run(
            list(command), capture_output=True, text=True, errors="replace", timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def default_gateway(run: Runner = run_text, system: str = sys.platform) -> str | None:
    """Alamat router dari tabel rute sistem."""

    if system.startswith("darwin"):
        text, pattern = run(["route", "-n", "get", "default"]), r"gateway:\s*(\S+)"
    elif system.startswith("win"):
        text = run(["route", "print", "-4", "0.0.0.0"])
        pattern = r"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+(?:\.\d+){3})"
    else:
        text, pattern = run(["ip", "route", "show", "default"]), r"default via (\S+)"
    match = re.search(pattern, text or "")
    return match.group(1) if match else None


def router_answers(run: Runner = run_text, system: str = sys.platform) -> bool | None:
    """True/False bila router dapat di-ping; None bila alamatnya tidak diketahui."""

    gateway = default_gateway(run, system)
    if gateway is None:
        return None
    if system.startswith("win"):
        command = ["ping", "-n", "1", "-w", "2000", gateway]
    elif system.startswith("darwin"):
        command = ["ping", "-c", "1", "-t", "2", gateway]
    else:
        command = ["ping", "-c", "1", "-W", "2", gateway]
    return run(command) is not None


def on_battery(run: Runner = run_text, system: str = sys.platform) -> bool | None:
    """True bila Mac memakai baterai; None di sistem lain."""

    if not system.startswith("darwin"):
        return None
    text = run(["pmset", "-g", "batt"])
    return None if text is None else "Battery Power" in text


def classify(probe: Probe, router_ok: bool | None, *, auth_failed: bool = False) -> Cause:
    """Terjemahkan hasil pemeriksaan menjadi satu penyebab."""

    if auth_failed:
        return Cause.AUTH
    if probe.ok:
        return Cause.STREAM
    if probe.refused:
        return Cause.REFUSED
    if probe.no_network:
        return Cause.NETWORK
    return Cause.NETWORK if router_ok is False else Cause.CAMERA_GONE


@dataclass
class Outage:
    """Satu putus relay."""

    started: float
    causes: Counter[Cause]
    ended: float | None = None
    network_lost_at: float | None = None

    @property
    def cause(self) -> Cause:
        for decisive in (Cause.SLEEP, Cause.SHARED, Cause.NETWORK):
            if self.causes[decisive]:
                return decisive
        return self.causes.most_common(1)[0][0] if self.causes else Cause.UNKNOWN


class RelayMonitor:
    """Catat kapan relay mengalir, kapan putus, dan penyebabnya.

    ``diagnose`` dipanggil di thread latar dan hanya saat putus, supaya
    pemeriksaan tidak menunda sambung ulang atau mengganggu stream sehat.
    """

    def __init__(
        self,
        diagnose: Callable[[], Cause],
        emit: Callable[[str], None],
        *,
        clock: Callable[[], float] = time.time,
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._diagnose = diagnose
        self._emit = emit
        self._clock = clock
        self._spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._lock = threading.Lock()
        now = clock()
        self._last_beat = self._started = self._last_tick = self._last_frame = (
            self._process_started
        ) = now
        self._count = self._outage_count = 0
        self._total_frames = 0
        self._next_probe = 0.0
        self._probing = False
        self._flowed = False
        self.outages: list[Outage] = []

    @property
    def current(self) -> Outage | None:
        return self.outages[-1] if self.outages and self.outages[-1].ended is None else None

    def process_started(self) -> None:
        with self._lock:
            self._count = self._outage_count = 0
            self._process_started = self._clock()

    def feed(self, line: str) -> bool:
        """Baca baris ``-progress`` ffmpeg; True bila baris itu bukan log biasa."""

        text = line.strip()
        if not _PROGRESS_RE.fullmatch(text):
            return False
        match = _FRAME_RE.fullmatch(text)
        if match:
            self._frames(int(match.group(1)))
        return True

    def _frames(self, count: int) -> None:
        with self._lock:
            if count <= self._count:
                return
            if self._flowed:
                self._total_frames += count - self._count
            self._count = count
            outage = self.current
            if outage is not None and count - self._outage_count < RECOVERY_FRAMES:
                return
            now = self._last_frame = self._clock()
            first, self._flowed = not self._flowed, True
            if outage is not None:
                outage.ended = now
            if first:
                # Menunggu sambungan pertama bukan putus; ukur sejak video mengalir.
                self.outages.clear()
                self._started = now
        if first:
            waited = "" if outage is None else f" setelah menunggu {now - outage.started:.0f} s"
            self._emit(f"MENGALIR{waited}")
        elif outage is not None:
            self._emit(f"PULIH setelah {now - outage.started:.0f} s — {outage.cause}")

    def tick(self) -> None:
        """Dipanggil tiap putaran supervisor."""

        now = self._clock()
        with self._lock:
            slept = now - self._last_tick
            self._last_tick = now
            opened = False
            if self.current is None and (now - self._last_frame >= STALL_S or slept >= SLEEP_GAP_S):
                self.outages.append(Outage(self._last_frame, Counter()))
                self._next_probe = now
                self._outage_count = self._count
                opened = True
            outage = self.current
            if outage is not None and slept >= SLEEP_GAP_S:
                outage.causes[Cause.SLEEP] += 1
            probe = outage is not None and now >= self._next_probe and not self._probing
            if probe:
                self._probing = True
                self._next_probe = now + PROBE_EVERY_S
        if opened:
            self._emit("PUTUS" if self._flowed else "MENUNGGU frame pertama")
        if slept >= SLEEP_GAP_S:
            self._emit(f"LAPTOP TIDUR {slept:.0f} s")
        if now - self._last_beat >= HEARTBEAT_S:
            self._last_beat = now
            state = "mengalir" if outage is None else "masih putus"
            self._emit(f"KABAR: {state}, putus {len(self.outages)} kali sejauh ini")
        if probe and outage is not None:
            target = outage
            self._spawn(lambda: self._probe(target))

    def _probe(self, outage: Outage) -> None:
        began = self._clock()
        try:
            cause = self._diagnose()
        finally:
            with self._lock:
                self._probing = False
        self._record(outage, cause, began)

    def network_lost(self) -> None:
        """ffmpeg melaporkan laptop tidak punya jaringan; lebih rapat dari pemeriksaan berkala."""

        outage = self.current
        if outage is not None:
            self._record(outage, Cause.NETWORK, self._clock())

    def _record(self, outage: Outage, cause: Cause, began: float) -> None:
        with self._lock:
            if outage.ended is not None:
                return
            if cause is Cause.NETWORK:
                outage.network_lost_at = self._clock()
            elif (
                cause is Cause.CAMERA_GONE
                and outage.network_lost_at is not None
                and began > outage.network_lost_at
            ):
                # Laptop sudah kembali tetapi kamera belum: gangguannya di jaringan bersama.
                cause = Cause.SHARED
            changed = not outage.causes[cause]
            outage.causes[cause] += 1
        if changed:
            self._emit(f"PENYEBAB: {cause}")

    def hung(self) -> bool:
        """True bila ffmpeg hidup tetapi tidak menghasilkan frame."""

        with self._lock:
            return self._clock() - max(self._last_frame, self._process_started) >= HUNG_S

    def summary(self) -> str:
        """Ringkasan yang aman ditempel ke kartu Trello."""

        now = self._clock()
        total = max(now - self._started, 0.001)
        lost = sum((item.ended or now) - item.started for item in self.outages)
        lines = [
            f"Relay berjalan {total / 60:.1f} menit; mengalir "
            f"{max(0.0, 100 - lost / total * 100):.1f}%; putus {len(self.outages)} kali, "
            f"total {lost:.0f} s."
        ]
        if self._total_frames and total > lost:
            lines.append(f"- rata-rata {self._total_frames / (total - lost):.1f} fps saat mengalir")
        for cause, count in Counter(item.cause for item in self.outages).most_common():
            seconds = sum(
                (item.ended or now) - item.started for item in self.outages if item.cause is cause
            )
            lines.append(f"- {cause}: {count} kali, {seconds:.0f} s")
        return "\n".join(lines)


@dataclass(frozen=True)
class LinkQuality:
    """Mutu jaringan laptop/VM → kamera dari sambungan TCP."""

    samples: int
    failed: int
    p95_ms: float | None

    @property
    def loss_pct(self) -> float:
        return self.failed / self.samples * 100.0

    @property
    def passed(self) -> bool:
        return (
            self.loss_pct < LINK_LOSS_PCT and self.p95_ms is not None and self.p95_ms < LINK_P95_MS
        )


def measure_link(
    probe: Callable[[], Probe],
    *,
    samples: int = LINK_SAMPLES,
    interval_s: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> LinkQuality:
    """Ukur latensi dan kegagalan TCP; pengganti ``ping`` untuk C100."""

    results = []
    for index in range(samples):
        if index:
            sleep(interval_s)
        results.append(probe())
    times = sorted(item.latency_ms for item in results if item.latency_ms is not None)
    p95 = times[math.ceil(0.95 * len(times)) - 1] if times else None
    return LinkQuality(samples, sum(not item.ok for item in results), p95)


__all__ = [
    "HUNG_S",
    "SLEEP_GAP_S",
    "STALL_S",
    "Cause",
    "LinkQuality",
    "Outage",
    "Probe",
    "RelayMonitor",
    "camera_endpoint",
    "classify",
    "default_gateway",
    "measure_link",
    "on_battery",
    "router_answers",
    "run_text",
    "tcp_probe",
]
