"""Harness benchmark pipeline visi ClassGate (SC-01).

Pemilik: SC — Hersanda Muhammad Alfarizi.
Rujukan: SSOT §4.3, §5.2, §12, §13, §15, §15.1, §17; TASKS.md SC-01.

Harness ini menghasilkan bukti kuantitatif untuk masukan gerbang G-1..G-3
dan uji penerimaan Wi-Fi (``rtsp-soak``):

- decode sumber video/RTSP pada target 720p dan 1080p;
- detektor wajah YuNet dan SCRFD-500M;
- pengenal SFace, MobileFaceNet w600k, dan IResNet-50 w600k;
- PAD MiniFASNet;
- latensi median/p95, pemakaian CPU per vCPU, dan RAM;
- mode ``rtsp-soak``: jumlah putus, waktu pulih, dan persen frame hilang.

Semua citra hanya diproses di RAM dan tidak pernah ditulis ke disk. Laporan
hanya memuat metadata sumber yang sudah disanitasi (tanpa kredensial RTSP),
nama mesin yang diberikan operator, dan angka agregat. Model ONNX tidak
di-commit dan hanya dimuat dari path yang diberikan pemanggil.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import platform
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import cv2
import numpy as np
from classgate_common.timeutil import now_wib
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.detector import create_detector
from classgate_node.vision.pad import MiniFASNetPad
from classgate_node.vision.recognize import align_face, create_recognizer
from classgate_node.vision.source import READ_TIMEOUT_S, OpenCVFrameSource

try:
    import resource
except ImportError:  # Windows: soak tetap jalan, RSS puncak tidak tersedia
    resource = None  # type: ignore[assignment]

SCHEMA_VERSION = 1

LABEL_INTERNAL = "internal"
LABEL_PC_TU = "pc-tu"
VALID_LABELS = frozenset({LABEL_INTERNAL, LABEL_PC_TU})

MODE_FULL = "full"
MODE_SOAK = "rtsp-soak"
VALID_MODES = frozenset({MODE_FULL, MODE_SOAK})

DEFAULT_PROC_WIDTH = 1280
DEFAULT_PROC_HEIGHT = 720
DEFAULT_PROC_FPS = 12.0
DEFAULT_DECODE_FRAMES = 120
DEFAULT_MODEL_FRAMES = 30
DEFAULT_MODEL_ITERATIONS = 30
DEFAULT_WARMUP = 3
DEFAULT_BATCH_CROPS = 3
DEFAULT_MAX_CROPS = 30
DEFAULT_TIMEOUT_S = 60.0

DEFAULT_SOAK_DURATION_S = 3600.0
DEFAULT_EXPECTED_FPS = 15.0
DEFAULT_RECONNECT_INITIAL_S = 0.5
DEFAULT_RECONNECT_MAX_S = 5.0
SOAK_HEARTBEAT_S = 300.0
SOAK_GAP_S = 1.0
"""Jeda antarframe yang menandai aliran mulai macet."""
SOAK_STEADY_S = 2.0
"""Lama aliran tanpa jeda sebelum macet dianggap selesai."""
DEFAULT_CAPTURE_TIMEOUT_MS = 5000

SOAK_MAX_DISCONNECTS = 1
SOAK_MAX_RECOVERY_S = 10.0
SOAK_MAX_FRAME_LOSS_PCT = 2.0

REMOTE_PREFIXES = ("rtsp://", "rtmp://", "http://", "https://")

DETECTOR_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("yunet", "yunet"),
    ("scrfd-500m", "scrfd"),
)
RECOGNIZER_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("sface-w600k", "sface"),
    ("mobilefacenet-w600k", "mobilefacenet-w600k"),
    ("iresnet50-w600k", "iresnet-50-w600k"),
)
PAD_CANDIDATE_ID = "minifasnet"

_DETECTOR_ALIASES = {
    "yunet": "yunet",
    "yunet-face": "yunet",
    "face-yunet": "yunet",
    "scrfd": "scrfd-500m",
    "scrfd-500m": "scrfd-500m",
    "scrfd500m": "scrfd-500m",
    "scrfd-500": "scrfd-500m",
}
_RECOGNIZER_ALIASES = {
    "sface": "sface-w600k",
    "sface-w600k": "sface-w600k",
    "sface-w600k-v1": "sface-w600k",
    "mobilefacenet": "mobilefacenet-w600k",
    "mobile-face-net": "mobilefacenet-w600k",
    "mobilefacenet-w600k": "mobilefacenet-w600k",
    "mobilefacenet-w600k-v1": "mobilefacenet-w600k",
    "iresnet50": "iresnet50-w600k",
    "iresnet-50": "iresnet50-w600k",
    "iresnet50-w600k": "iresnet50-w600k",
    "iresnet-50-w600k": "iresnet50-w600k",
    "iresnet50-w600k-v1": "iresnet50-w600k",
    "iresnet-50-w600k-v1": "iresnet50-w600k",
}


class BenchmarkError(ValueError):
    """Masukan benchmark tidak valid atau pengukuran tidak dapat dilakukan."""


class Capture(Protocol):
    """Bagian kecil cv2.VideoCapture yang dipakai mode soak."""

    def isOpened(self) -> bool: ...

    def read(self) -> tuple[bool, np.ndarray | None]: ...

    def release(self) -> None: ...


class TimeFn(Protocol):
    def __call__(self) -> float: ...


def _require_int(name: str, value: object, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BenchmarkError(f"{name} harus berupa bilangan bulat")
    if value < minimum:
        raise BenchmarkError(f"{name} harus >= {minimum}")
    return value


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BenchmarkError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise BenchmarkError(f"{name} harus berhingga")
    if minimum is not None and number < minimum:
        raise BenchmarkError(f"{name} harus >= {minimum}")
    if maximum is not None and number > maximum:
        raise BenchmarkError(f"{name} harus <= {maximum}")
    return number


def _round(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def is_remote_source(source: str) -> bool:
    """True bila sumber berupa URL jaringan yang didukung OpenCV."""

    return source.lower().startswith(REMOTE_PREFIXES)


def source_kind(source: str) -> str:
    """Klasifikasi sumber: ``rtsp``, ``remote``, atau ``file``."""

    lowered = source.lower()
    if lowered.startswith("rtsp://"):
        return "rtsp"
    if lowered.startswith(REMOTE_PREFIXES):
        return "remote"
    return "file"


def sanitize_source(source: str) -> str:
    """Samarkan kredensial/query URL dan path lokal agar aman untuk laporan."""

    if not isinstance(source, str) or not source.strip():
        raise BenchmarkError("sumber tidak boleh kosong")
    raw = source.strip()
    if is_remote_source(raw):
        parsed = urlsplit(raw)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
        return f"{parsed.scheme}://{netloc}{parsed.path}"
    return f"file:{Path(raw).name}"


def resolve_source_spec(
    spec: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Ambil sumber dari literal atau ``env:NAMA_VARIABEL`` tanpa mencetak nilainya."""

    if not isinstance(spec, str) or not spec.strip():
        raise BenchmarkError("sumber tidak boleh kosong")
    raw = spec.strip()
    if not raw.startswith("env:"):
        return raw
    name = raw[4:].strip()
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise BenchmarkError("nama variabel lingkungan sumber tidak valid")
    env = os.environ if environ is None else environ
    value = env.get(name)
    if value is None or not value.strip():
        raise BenchmarkError(f"variabel lingkungan {name} belum diisi")
    return value.strip()


@dataclass(frozen=True)
class LatencyStats:
    """Ringkasan latensi per operasi dalam milidetik."""

    count: int
    median_ms: float
    p95_ms: float
    mean_ms: float
    min_ms: float
    max_ms: float


@dataclass(frozen=True)
class ResourceUsage:
    """Pemakaian CPU dan RAM selama workload diukur."""

    wall_ms: float
    cpu_time_ms: float
    cpu_pct_one_core: float
    cpu_pct_per_vcpu: float
    vcpu_count: int
    rss_before_mb: float
    rss_after_mb: float
    rss_delta_mb: float
    peak_rss_mb: float


@dataclass(frozen=True)
class WorkloadResult:
    """Hasil satu workload benchmark."""

    id: str
    category: str
    status: str
    input_data: Mapping[str, Any] = field(default_factory=dict)
    latency: LatencyStats | None = None
    resources: ResourceUsage | None = None
    metrics: Mapping[str, Any] = field(default_factory=dict)
    detail: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class SoakOutage:
    """Satu putus soak; jam WIB untuk dicocokkan dengan catatan relay."""

    started_at: str
    offset_s: float
    duration_s: float
    recovered: bool


@dataclass(frozen=True)
class SoakResult:
    """Hasil mode ``rtsp-soak`` untuk uji kestabilan stream."""

    duration_s: float
    expected_fps: float
    frames_received: int
    expected_frames: float
    lost_frames: float
    frame_loss_pct: float
    disconnect_count: int
    max_recovery_s: float
    mean_recovery_s: float | None
    recovery_times_s: tuple[float, ...]
    connection_failures: int
    unrecovered_outages: int
    thresholds: Mapping[str, float]
    passed: bool
    outages: tuple[SoakOutage, ...] = ()
    loss_while_connected_pct: float | None = None
    completed: bool = True
    first_frame_after_s: float | None = None
    received_fps: float | None = None


@dataclass(frozen=True)
class BenchmarkSettings:
    """Parameter workload benchmark."""

    proc_width: int = DEFAULT_PROC_WIDTH
    proc_height: int = DEFAULT_PROC_HEIGHT
    proc_fps: float = DEFAULT_PROC_FPS
    decode_frames: int = DEFAULT_DECODE_FRAMES
    model_frames: int = DEFAULT_MODEL_FRAMES
    model_iterations: int = DEFAULT_MODEL_ITERATIONS
    warmup: int = DEFAULT_WARMUP
    batch_crops: int = DEFAULT_BATCH_CROPS
    max_crops: int = DEFAULT_MAX_CROPS

    def __post_init__(self) -> None:
        _require_int("proc_width", self.proc_width, minimum=1)
        _require_int("proc_height", self.proc_height, minimum=1)
        _require_number("proc_fps", self.proc_fps, minimum=0.001)
        _require_int("decode_frames", self.decode_frames, minimum=1)
        _require_int("model_frames", self.model_frames, minimum=1)
        _require_int("model_iterations", self.model_iterations, minimum=1)
        _require_int("warmup", self.warmup, minimum=0)
        _require_int("batch_crops", self.batch_crops, minimum=1)
        _require_int("max_crops", self.max_crops, minimum=1)


@dataclass(frozen=True)
class BenchmarkReport:
    """Laporan benchmark yang siap ditulis sebagai JSON dan Markdown."""

    generated_at: str
    tanggal: str
    label: str
    machine: str
    mode: str
    source_kind: str
    source: str
    environment: Mapping[str, Any]
    parameters: Mapping[str, Any]
    decode: Mapping[str, WorkloadResult]
    detectors: Mapping[str, WorkloadResult]
    recognizers: Mapping[str, WorkloadResult]
    pad: WorkloadResult | None
    soak: SoakResult | None
    warnings: tuple[str, ...]
    verification: str = "belum"


def latency_stats(samples_ms: Sequence[float]) -> LatencyStats:
    """Hitung median, p95 (nearest-rank), rata-rata, minimum, dan maksimum."""

    if isinstance(samples_ms, (str, bytes)) or not isinstance(samples_ms, Sequence):
        raise BenchmarkError("sampel latensi harus berupa urutan angka")
    values: list[float] = []
    for index, sample in enumerate(samples_ms):
        value = _require_number(f"sampel[{index}]", sample, minimum=0.0)
        values.append(value)
    if not values:
        raise BenchmarkError("sampel latensi tidak boleh kosong")
    ordered = sorted(values)
    rank = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return LatencyStats(
        count=len(values),
        median_ms=_round(statistics.median(values)),
        p95_ms=_round(ordered[rank]),
        mean_ms=_round(statistics.fmean(values)),
        min_ms=_round(ordered[0]),
        max_ms=_round(ordered[-1]),
    )


def _read_proc_memory_mb() -> tuple[float, float] | None:
    status = Path("/proc/self/status")
    if not status.is_file():
        return None
    try:
        text = status.read_text(encoding="ascii", errors="ignore")
    except OSError:
        return None
    values: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith(("VmRSS:", "VmHWM:")):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    values[parts[0].rstrip(":")] = float(parts[1]) / 1024.0
                except ValueError:
                    continue
    if "VmRSS" not in values:
        return None
    rss = values["VmRSS"]
    return rss, values.get("VmHWM", rss)


def _peak_rss_mb() -> float:
    if resource is None:
        return 0.0
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = 1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0
    return float(usage) / divisor


def process_memory_mb() -> tuple[float, float]:
    """Kembalikan ``(RSS saat ini MB, puncak RSS MB)`` proses."""

    proc = _read_proc_memory_mb()
    if proc is not None:
        return proc
    peak = _peak_rss_mb()
    return peak, peak


def _vcpu_count() -> int:
    try:
        count = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        count = os.cpu_count() or 1
    return max(1, int(count))


def collect_environment(*, vcpu_count: int | None = None) -> dict[str, Any]:
    """Metadata lingkungan yang aman di-commit (tanpa hostname/rahasia)."""

    vcpus = (
        _vcpu_count() if vcpu_count is None else _require_int("vcpu_count", vcpu_count, minimum=1)
    )
    return {
        "vcpu_count": vcpus,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "opencv": cv2.__version__,
        "numpy": np.__version__,
    }


def _resource_usage(
    *,
    wall_s: float,
    cpu_s: float,
    memory_before: tuple[float, float],
    memory_after: tuple[float, float],
    vcpu_count: int,
) -> ResourceUsage:
    wall = max(0.0, float(wall_s))
    cpu = max(0.0, float(cpu_s))
    cpu_one_core = (cpu / wall * 100.0) if wall > 0.0 else 0.0
    rss_before = float(memory_before[0])
    peak_before = float(memory_before[1])
    rss_after = float(memory_after[0])
    peak_after = float(memory_after[1])
    return ResourceUsage(
        wall_ms=_round(wall * 1000.0),
        cpu_time_ms=_round(cpu * 1000.0),
        cpu_pct_one_core=_round(cpu_one_core),
        cpu_pct_per_vcpu=_round(cpu_one_core / vcpu_count),
        vcpu_count=vcpu_count,
        rss_before_mb=_round(rss_before),
        rss_after_mb=_round(rss_after),
        rss_delta_mb=_round(max(0.0, rss_after - rss_before)),
        peak_rss_mb=_round(max(peak_before, peak_after)),
    )


def measure_operations(
    operation: Callable[[int], object],
    *,
    iterations: int,
    warmup: int = 0,
    time_fn: Callable[[], float] = time.perf_counter,
    cpu_fn: Callable[[], float] = time.process_time,
    memory_fn: Callable[[], tuple[float, float]] = process_memory_mb,
    vcpu_count: int | None = None,
) -> tuple[LatencyStats, ResourceUsage]:
    """Ukur latensi per operasi dan pemakaian CPU/RAM setelah warmup.

    ``operation`` menerima indeks panggilan global; panggilan ``0..warmup-1``
    tidak masuk statistik. ``cpu_pct_per_vcpu`` = waktu CPU / (wall × vCPU) × 100.
    """

    if not callable(operation):
        raise TypeError("operation harus dapat dipanggil")
    measured = _require_int("iterations", iterations, minimum=1)
    warm = _require_int("warmup", warmup, minimum=0)
    vcpus = (
        _require_int("vcpu_count", vcpu_count, minimum=1)
        if vcpu_count is not None
        else _vcpu_count()
    )
    for index in range(warm):
        operation(index)

    memory_before = memory_fn()
    cpu_start = cpu_fn()
    wall_start = time_fn()
    latencies: list[float] = []
    for offset in range(measured):
        started = time_fn()
        operation(warm + offset)
        finished = time_fn()
        elapsed_ms = (finished - started) * 1000.0
        if not math.isfinite(elapsed_ms) or elapsed_ms < 0.0:
            raise BenchmarkError("latensi tidak valid (negatif atau tidak berhingga)")
        latencies.append(elapsed_ms)
    wall_end = time_fn()
    cpu_end = cpu_fn()
    memory_after = memory_fn()
    return latency_stats(latencies), _resource_usage(
        wall_s=wall_end - wall_start,
        cpu_s=cpu_end - cpu_start,
        memory_before=memory_before,
        memory_after=memory_after,
        vcpu_count=vcpus,
    )


def _arm_timeout(
    source: object,
    timeout_s: float | None,
) -> tuple[threading.Timer | None, threading.Event]:
    expired = threading.Event()
    if timeout_s is None:
        return None, expired
    timeout = _require_number("timeout_s", timeout_s, minimum=0.001)

    def _expire() -> None:
        expired.set()
        close = getattr(source, "close", None)
        if callable(close):
            with contextlib.suppress(Exception):
                close()

    timer = threading.Timer(timeout, _expire)
    timer.daemon = True
    timer.start()
    return timer, expired


def _close_source(source: object) -> None:
    close = getattr(source, "close", None)
    if callable(close):
        close()


def benchmark_decode(
    source: str,
    *,
    width: int,
    height: int,
    max_frames: int = DEFAULT_DECODE_FRAMES,
    warmup: int = DEFAULT_WARMUP,
    workload_id: str | None = None,
    source_factory: Callable[..., Any] = OpenCVFrameSource,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    time_fn: Callable[[], float] = time.perf_counter,
    cpu_fn: Callable[[], float] = time.process_time,
    memory_fn: Callable[[], tuple[float, float]] = process_memory_mb,
    vcpu_count: int | None = None,
) -> WorkloadResult:
    """Ukur latensi baca+decode+resize per frame dari berkas atau RTSP."""

    target_w = _require_int("width", width, minimum=1)
    target_h = _require_int("height", height, minimum=1)
    frame_limit = _require_int("max_frames", max_frames, minimum=1)
    warm = _require_int("warmup", warmup, minimum=0)
    vcpus = (
        _require_int("vcpu_count", vcpu_count, minimum=1)
        if vcpu_count is not None
        else _vcpu_count()
    )
    kind = source_kind(source)
    safe_source = sanitize_source(source)
    identifier = workload_id or f"decode-{target_w}x{target_h}"
    input_data = {
        "kind": kind,
        "source": safe_source,
        "target_width": target_w,
        "target_height": target_h,
    }

    frame_source: Any = None
    timer: threading.Timer | None = None
    expired = threading.Event()
    latencies: list[float] = []
    wall_s = 0.0
    cpu_s = 0.0
    memory_before = (0.0, 0.0)
    memory_after = (0.0, 0.0)
    try:
        try:
            frame_source = source_factory(
                source,
                proc_width=target_w,
                proc_height=target_h,
                # Decode benchmark tidak boleh membuang frame karena throttle fps.
                proc_fps=1_000_000.0,
            )
            timer, expired = _arm_timeout(frame_source, timeout_s)
            iterator = frame_source.frames()
            for _ in range(warm):
                try:
                    next(iterator)
                except StopIteration:
                    break

            memory_before = memory_fn()
            cpu_start = cpu_fn()
            wall_start = time_fn()
            while len(latencies) < frame_limit:
                started = time_fn()
                try:
                    frame = next(iterator)
                except StopIteration:
                    break
                finished = time_fn()
                elapsed_ms = (finished - started) * 1000.0
                if not math.isfinite(elapsed_ms) or elapsed_ms < 0.0:
                    raise BenchmarkError("latensi decode tidak valid")
                latencies.append(elapsed_ms)
                del frame
            wall_end = time_fn()
            cpu_end = cpu_fn()
            memory_after = memory_fn()
            wall_s = wall_end - wall_start
            cpu_s = cpu_end - cpu_start
        except FileNotFoundError as exc:
            raise BenchmarkError(f"sumber video tidak dapat dibuka: {safe_source}") from exc
        except OSError as exc:
            raise BenchmarkError(f"sumber video gagal dibaca: {safe_source}") from exc
        finally:
            if timer is not None:
                timer.cancel()
            if frame_source is not None:
                _close_source(frame_source)
    except Exception:
        raise

    if not latencies:
        if expired.is_set():
            raise BenchmarkError(f"waktu habis membaca frame dari {safe_source}")
        raise BenchmarkError(
            f"tidak ada frame terukur dari {safe_source}; "
            "sumber kosong atau terlalu pendek untuk warmup"
        )
    warnings: list[str] = []
    if len(latencies) < frame_limit:
        warnings.append(
            f"hanya {len(latencies)} dari {frame_limit} frame terukur; sumber berakhir lebih awal"
        )
    if expired.is_set():
        warnings.append("batas waktu decode tercapai sebelum semua frame terukur")

    latency = latency_stats(latencies)
    resources = _resource_usage(
        wall_s=wall_s,
        cpu_s=cpu_s,
        memory_before=memory_before,
        memory_after=memory_after,
        vcpu_count=vcpus,
    )
    metrics: dict[str, Any] = {
        "frames_measured": len(latencies),
        "frames_requested": frame_limit,
        "target_width": target_w,
        "target_height": target_h,
        "throughput_fps": (_round(len(latencies) / wall_s, 3) if wall_s > 0.0 else 0.0),
    }
    return WorkloadResult(
        id=identifier,
        category="decode",
        status="ok",
        input_data=input_data,
        latency=latency,
        resources=resources,
        metrics=metrics,
        warnings=tuple(warnings),
    )


def collect_frames(
    source: str,
    *,
    count: int,
    width: int = DEFAULT_PROC_WIDTH,
    height: int = DEFAULT_PROC_HEIGHT,
    proc_fps: float = DEFAULT_PROC_FPS,
    source_factory: Callable[..., Any] = OpenCVFrameSource,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> list[Frame]:
    """Kumpulkan frame ke RAM untuk benchmark model (tidak pernah ke disk)."""

    frame_limit = _require_int("count", count, minimum=1)
    target_w = _require_int("width", width, minimum=1)
    target_h = _require_int("height", height, minimum=1)
    fps = _require_number("proc_fps", proc_fps, minimum=0.001)
    safe_source = sanitize_source(source)
    # Berkas tidak boleh di-throttle oleh jam dinding; RTSP memakai fps proses.
    source_fps = fps if is_remote_source(source) else 1_000_000.0
    frame_source: Any = None
    timer: threading.Timer | None = None
    expired = threading.Event()
    frames: list[Frame] = []
    try:
        try:
            frame_source = source_factory(
                source,
                proc_width=target_w,
                proc_height=target_h,
                proc_fps=source_fps,
            )
            timer, expired = _arm_timeout(frame_source, timeout_s)
            for frame in frame_source.frames():
                frames.append(frame)
                if len(frames) >= frame_limit:
                    break
        except FileNotFoundError as exc:
            raise BenchmarkError(f"sumber video tidak dapat dibuka: {safe_source}") from exc
        except OSError as exc:
            raise BenchmarkError(f"sumber video gagal dibaca: {safe_source}") from exc
        finally:
            if timer is not None:
                timer.cancel()
            if frame_source is not None:
                _close_source(frame_source)
    except Exception:
        raise
    if not frames:
        if expired.is_set():
            raise BenchmarkError(f"waktu habis mengambil frame dari {safe_source}")
        raise BenchmarkError(f"tidak ada frame yang dapat dikumpulkan dari {safe_source}")
    return frames


def extract_aligned_crops(
    frames: Sequence[Frame],
    detector: Any,
    *,
    max_crops: int = DEFAULT_MAX_CROPS,
) -> list[np.ndarray]:
    """Ambil crop wajah teralinyemen 112×112 di RAM untuk benchmark pengenal/PAD."""

    limit = _require_int("max_crops", max_crops, minimum=1)
    if not callable(getattr(detector, "detect", None)):
        raise TypeError("detektor harus memiliki metode detect()")
    crops: list[np.ndarray] = []
    for frame in frames:
        boxes: Sequence[FaceBox] = detector.detect(frame)
        for box in boxes:
            if len(box.landmarks) != 5:
                continue
            try:
                aligned = align_face(frame.image, box.landmarks)
            except (TypeError, ValueError):
                continue
            crops.append(aligned)
            if len(crops) >= limit:
                return crops
    return crops


def _detector_metrics(detector: Any) -> str:
    version = getattr(detector, "model_version", "tidak-diketahui")
    return str(version)


def _recognizer_metrics(recognizer: Any) -> str:
    version = getattr(recognizer, "model_version", "tidak-diketahui")
    return str(version)


def _pad_metrics(pad: Any) -> str:
    version = getattr(pad, "model_version", "tidak-diketahui")
    return str(version)


def benchmark_detector(
    candidate_id: str,
    detector: Any,
    frames: Sequence[Frame],
    *,
    iterations: int = DEFAULT_MODEL_ITERATIONS,
    warmup: int = DEFAULT_WARMUP,
    time_fn: Callable[[], float] = time.perf_counter,
    cpu_fn: Callable[[], float] = time.process_time,
    memory_fn: Callable[[], tuple[float, float]] = process_memory_mb,
    vcpu_count: int | None = None,
) -> WorkloadResult:
    """Benchmark satu detektor pada frame yang sudah ada di RAM."""

    if not frames:
        raise BenchmarkError("benchmark detektor membutuhkan minimal satu frame")
    if not callable(getattr(detector, "detect", None)):
        raise TypeError("detektor harus memiliki metode detect()")
    measured = _require_int("iterations", iterations, minimum=1)
    warm = _require_int("warmup", warmup, minimum=0)
    face_counts: list[int] = []

    def operation(index: int) -> object:
        boxes = detector.detect(frames[index % len(frames)])
        count = len(boxes)
        if index >= warm:
            face_counts.append(count)
        return boxes

    latency, resources = measure_operations(
        operation,
        iterations=measured,
        warmup=warm,
        time_fn=time_fn,
        cpu_fn=cpu_fn,
        memory_fn=memory_fn,
        vcpu_count=vcpu_count,
    )
    total_faces = sum(face_counts)
    return WorkloadResult(
        id=candidate_id,
        category="detector",
        status="ok",
        input_data={"frames": len(frames), "iterations": measured, "warmup": warm},
        latency=latency,
        resources=resources,
        metrics={
            "model_version": _detector_metrics(detector),
            "faces_detected_total": total_faces,
            "calls_with_face": sum(1 for count in face_counts if count > 0),
            "mean_faces_per_call": (_round(total_faces / len(face_counts)) if face_counts else 0.0),
        },
    )


def _batch_crops(
    crops: Sequence[np.ndarray],
    *,
    batch_index: int,
    batch_size: int,
) -> list[np.ndarray]:
    start = batch_index * batch_size
    return [crops[(start + offset) % len(crops)] for offset in range(batch_size)]


def benchmark_recognizer(
    candidate_id: str,
    recognizer: Any,
    crops: Sequence[np.ndarray],
    *,
    batch_crops: int = DEFAULT_BATCH_CROPS,
    iterations: int = DEFAULT_MODEL_ITERATIONS,
    warmup: int = DEFAULT_WARMUP,
    time_fn: Callable[[], float] = time.perf_counter,
    cpu_fn: Callable[[], float] = time.process_time,
    memory_fn: Callable[[], tuple[float, float]] = process_memory_mb,
    vcpu_count: int | None = None,
) -> WorkloadResult:
    """Benchmark pengenal untuk batch crop (default 3 crop per panggilan)."""

    if not crops:
        raise BenchmarkError("benchmark pengenal membutuhkan minimal satu crop")
    if not callable(getattr(recognizer, "embed", None)):
        raise TypeError("pengenal harus memiliki metode embed()")
    batch = _require_int("batch_crops", batch_crops, minimum=1)
    measured = _require_int("iterations", iterations, minimum=1)
    warm = _require_int("warmup", warmup, minimum=0)
    dimensions: list[int] = []

    def operation(index: int) -> object:
        selected = _batch_crops(crops, batch_index=index, batch_size=batch)
        raw = recognizer.embed(selected)
        array = np.asarray(raw)
        if array.ndim != 2 or array.shape[1] < 1:
            raise BenchmarkError("keluaran pengenal harus berbentuk (n, d)")
        if index >= warm:
            dimensions.append(int(array.shape[1]))
        return raw

    latency, resources = measure_operations(
        operation,
        iterations=measured,
        warmup=warm,
        time_fn=time_fn,
        cpu_fn=cpu_fn,
        memory_fn=memory_fn,
        vcpu_count=vcpu_count,
    )
    return WorkloadResult(
        id=candidate_id,
        category="recognizer",
        status="ok",
        input_data={
            "crops": len(crops),
            "batch_crops": batch,
            "iterations": measured,
            "warmup": warm,
        },
        latency=latency,
        resources=resources,
        metrics={
            "model_version": _recognizer_metrics(recognizer),
            "batch_crops": batch,
            "embedding_dim": dimensions[0] if dimensions else None,
            "latency_scope": f"embed {batch} crop per panggilan",
        },
    )


def benchmark_pad(
    pad: Any,
    crops: Sequence[np.ndarray],
    *,
    candidate_id: str = PAD_CANDIDATE_ID,
    batch_crops: int = DEFAULT_BATCH_CROPS,
    iterations: int = DEFAULT_MODEL_ITERATIONS,
    warmup: int = DEFAULT_WARMUP,
    time_fn: Callable[[], float] = time.perf_counter,
    cpu_fn: Callable[[], float] = time.process_time,
    memory_fn: Callable[[], tuple[float, float]] = process_memory_mb,
    vcpu_count: int | None = None,
) -> WorkloadResult:
    """Benchmark PAD untuk batch crop (default 3 crop per panggilan)."""

    if not crops:
        raise BenchmarkError("benchmark PAD membutuhkan minimal satu crop")
    if not callable(getattr(pad, "score", None)):
        raise TypeError("PAD harus memiliki metode score()")
    batch = _require_int("batch_crops", batch_crops, minimum=1)
    measured = _require_int("iterations", iterations, minimum=1)
    warm = _require_int("warmup", warmup, minimum=0)
    scores: list[float] = []

    def operation(index: int) -> object:
        selected = _batch_crops(crops, batch_index=index, batch_size=batch)
        raw_score = pad.score(selected)
        score = _require_number("skor PAD", raw_score, minimum=0.0, maximum=1.0)
        if index >= warm:
            scores.append(score)
        return score

    latency, resources = measure_operations(
        operation,
        iterations=measured,
        warmup=warm,
        time_fn=time_fn,
        cpu_fn=cpu_fn,
        memory_fn=memory_fn,
        vcpu_count=vcpu_count,
    )
    return WorkloadResult(
        id=candidate_id,
        category="pad",
        status="ok",
        input_data={
            "crops": len(crops),
            "batch_crops": batch,
            "iterations": measured,
            "warmup": warm,
        },
        latency=latency,
        resources=resources,
        metrics={
            "model_version": _pad_metrics(pad),
            "batch_crops": batch,
            "score_min": _round(min(scores)) if scores else None,
            "score_max": _round(max(scores)) if scores else None,
            "score_mean": _round(statistics.fmean(scores)) if scores else None,
            "latency_scope": f"score {batch} crop per panggilan",
        },
    )


def skipped_workload(
    workload_id: str,
    category: str,
    detail: str,
    *,
    input_data: Mapping[str, Any] | None = None,
) -> WorkloadResult:
    """Workload yang tidak dijalankan karena model/input belum tersedia."""

    return WorkloadResult(
        id=workload_id,
        category=category,
        status="skipped",
        input_data=dict(input_data or {}),
        detail=detail,
    )


def _normalize_candidate_map(
    raw: Mapping[str, str | Path] | None,
    aliases: Mapping[str, str],
    label: str,
) -> dict[str, Path]:
    normalized: dict[str, Path] = {}
    if raw is None:
        return normalized
    if not isinstance(raw, Mapping):
        raise BenchmarkError(f"{label} harus berupa mapping")
    for key, value in raw.items():
        if value is None:
            continue
        canonical_key = key.strip().lower().replace("_", "-") if isinstance(key, str) else ""
        canonical = aliases.get(canonical_key)
        if canonical is None:
            raise BenchmarkError(f"kandidat {label} tidak dikenal: {key!r}")
        if canonical in normalized:
            raise BenchmarkError(f"kandidat {label} ganda: {canonical}")
        normalized[canonical] = Path(value)
    return normalized


def _load_validated_path(label: str, candidate: str, path: Path) -> Path:
    if not path.is_file():
        raise BenchmarkError(f"berkas model {label} {candidate} tidak ditemukan: {path}")
    return path


def run_full_benchmark(
    *,
    source: str,
    label: str,
    machine: str,
    source_720: str | None = None,
    source_1080: str | None = None,
    detector_paths: Mapping[str, str | Path] | None = None,
    recognizer_paths: Mapping[str, str | Path] | None = None,
    pad_path: str | Path | None = None,
    settings: BenchmarkSettings | None = None,
    source_factory: Callable[..., Any] = OpenCVFrameSource,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    vcpu_count: int | None = None,
    generated_at: str | None = None,
    tanggal: str | None = None,
) -> BenchmarkReport:
    """Jalankan benchmark lengkap (decode, model opsional, laporan)."""

    active = settings or BenchmarkSettings()
    validate_label(label)
    machine_name = validate_machine(machine)
    resolved_source = resolve_source_spec(source)
    src_720 = resolve_source_spec(source_720) if source_720 is not None else resolved_source
    src_1080 = resolve_source_spec(source_1080) if source_1080 is not None else resolved_source
    source = resolved_source

    decode = {
        "720p": benchmark_decode(
            src_720,
            width=1280,
            height=720,
            max_frames=active.decode_frames,
            warmup=active.warmup,
            workload_id="decode-720p",
            source_factory=source_factory,
            timeout_s=timeout_s,
            vcpu_count=vcpu_count,
        ),
        "1080p": benchmark_decode(
            src_1080,
            width=1920,
            height=1080,
            max_frames=active.decode_frames,
            warmup=active.warmup,
            workload_id="decode-1080p",
            source_factory=source_factory,
            timeout_s=timeout_s,
            vcpu_count=vcpu_count,
        ),
    }

    detector_map = _normalize_candidate_map(detector_paths, _DETECTOR_ALIASES, "detektor")
    recognizer_map = _normalize_candidate_map(recognizer_paths, _RECOGNIZER_ALIASES, "pengenal")
    pad_file = Path(pad_path) if pad_path is not None else None
    any_model = bool(detector_map or recognizer_map or pad_file is not None)
    warnings: list[str] = []
    if src_720 == src_1080:
        warnings.append(
            "Decode 720p dan 1080p memakai sumber yang sama; selisih mencakup "
            "resize/pemrosesan, bukan perbandingan stream kamera."
        )

    detectors: dict[str, WorkloadResult] = {}
    recognizers: dict[str, WorkloadResult] = {}
    pad_result: WorkloadResult | None = None

    if not any_model:
        warnings.append(
            "Tidak ada path model yang diberikan; workload detektor, pengenal, dan PAD dilewati."
        )
        for candidate_id, _ in DETECTOR_CANDIDATES:
            detectors[candidate_id] = skipped_workload(
                candidate_id, "detector", "model_path tidak diberikan"
            )
        for candidate_id, _ in RECOGNIZER_CANDIDATES:
            recognizers[candidate_id] = skipped_workload(
                candidate_id, "recognizer", "model_path tidak diberikan"
            )
        pad_result = skipped_workload(PAD_CANDIDATE_ID, "pad", "model_path tidak diberikan")
    else:
        frames = collect_frames(
            source,
            count=active.model_frames,
            width=active.proc_width,
            height=active.proc_height,
            proc_fps=active.proc_fps,
            source_factory=source_factory,
            timeout_s=timeout_s,
        )
        loaded_detectors: dict[str, Any] = {}
        for candidate_id, factory_name in DETECTOR_CANDIDATES:
            path = detector_map.get(candidate_id)
            if path is None:
                detectors[candidate_id] = skipped_workload(
                    candidate_id, "detector", "model_path tidak diberikan"
                )
                continue
            _load_validated_path("detektor", candidate_id, path)
            try:
                detector = create_detector(factory_name, model_path=path)
                detector_result = benchmark_detector(
                    candidate_id,
                    detector,
                    frames,
                    iterations=active.model_iterations,
                    warmup=active.warmup,
                    vcpu_count=vcpu_count,
                )
            except BenchmarkError:
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                raise BenchmarkError(f"gagal menjalankan detektor {candidate_id}: {exc}") from exc
            loaded_detectors[candidate_id] = detector
            detectors[candidate_id] = detector_result

        needs_crops = bool(recognizer_map or pad_file is not None)
        if not needs_crops:
            for candidate_id, _ in RECOGNIZER_CANDIDATES:
                recognizers[candidate_id] = skipped_workload(
                    candidate_id, "recognizer", "model_path tidak diberikan"
                )
            pad_result = skipped_workload(PAD_CANDIDATE_ID, "pad", "model_path tidak diberikan")
        else:
            crop_detector = loaded_detectors.get("yunet") or loaded_detectors.get("scrfd-500m")
            if crop_detector is None:
                detail = "membutuhkan model detektor (YuNet atau SCRFD) untuk mengambil crop wajah"
                warnings.append(f"Pengenal/PAD dilewati: {detail}.")
                for candidate_id, _ in RECOGNIZER_CANDIDATES:
                    recognizers[candidate_id] = skipped_workload(candidate_id, "recognizer", detail)
                pad_result = skipped_workload(PAD_CANDIDATE_ID, "pad", detail)
            else:
                crops = extract_aligned_crops(frames, crop_detector, max_crops=active.max_crops)
                if not crops:
                    detail = "tidak ada wajah terdeteksi pada frame uji"
                    warnings.append(f"Pengenal/PAD dilewati: {detail}.")
                    for candidate_id, _ in RECOGNIZER_CANDIDATES:
                        recognizers[candidate_id] = skipped_workload(
                            candidate_id, "recognizer", detail
                        )
                    pad_result = skipped_workload(PAD_CANDIDATE_ID, "pad", detail)
                else:
                    for candidate_id, factory_name in RECOGNIZER_CANDIDATES:
                        path = recognizer_map.get(candidate_id)
                        if path is None:
                            recognizers[candidate_id] = skipped_workload(
                                candidate_id, "recognizer", "model_path tidak diberikan"
                            )
                            continue
                        _load_validated_path("pengenal", candidate_id, path)
                        try:
                            recognizer = create_recognizer(factory_name, model_path=path)
                            recognizers[candidate_id] = benchmark_recognizer(
                                candidate_id,
                                recognizer,
                                crops,
                                batch_crops=active.batch_crops,
                                iterations=active.model_iterations,
                                warmup=active.warmup,
                                vcpu_count=vcpu_count,
                            )
                        except BenchmarkError:
                            raise
                        except (OSError, RuntimeError, ValueError) as exc:
                            raise BenchmarkError(
                                f"gagal menjalankan pengenal {candidate_id}: {exc}"
                            ) from exc

                    if pad_file is None:
                        pad_result = skipped_workload(
                            PAD_CANDIDATE_ID, "pad", "model_path tidak diberikan"
                        )
                    else:
                        _load_validated_path("PAD", PAD_CANDIDATE_ID, pad_file)
                        try:
                            pad = MiniFASNetPad(model_path=pad_file)
                            pad_result = benchmark_pad(
                                pad,
                                crops,
                                batch_crops=active.batch_crops,
                                iterations=active.model_iterations,
                                warmup=active.warmup,
                                vcpu_count=vcpu_count,
                            )
                        except BenchmarkError:
                            raise
                        except (OSError, RuntimeError, ValueError) as exc:
                            raise BenchmarkError(f"gagal menjalankan PAD: {exc}") from exc

        if any(
            result.status == "skipped"
            for result in (
                *detectors.values(),
                *recognizers.values(),
                *([pad_result] if pad_result is not None else []),
            )
        ):
            warnings.append("Sebagian workload model dilewati; lihat status tiap kandidat.")

    environment = collect_environment(vcpu_count=vcpu_count)
    parameters = {
        "proc_width": active.proc_width,
        "proc_height": active.proc_height,
        "proc_fps": active.proc_fps,
        "decode_frames": active.decode_frames,
        "model_frames": active.model_frames,
        "model_iterations": active.model_iterations,
        "warmup": active.warmup,
        "batch_crops": active.batch_crops,
        "max_crops": active.max_crops,
    }
    return build_report(
        label=label,
        machine=machine_name,
        mode=MODE_FULL,
        source_kind=source_kind(source),
        source=sanitize_source(source),
        environment=environment,
        parameters=parameters,
        decode=decode,
        detectors=detectors,
        recognizers=recognizers,
        pad=pad_result,
        soak=None,
        warnings=tuple(dict.fromkeys(warnings)),
        generated_at=generated_at,
        tanggal=tanggal,
    )


def _default_soak_capture(source: str) -> Capture:
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    props = [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
        DEFAULT_CAPTURE_TIMEOUT_MS,
        cv2.CAP_PROP_READ_TIMEOUT_MSEC,
        DEFAULT_CAPTURE_TIMEOUT_MS,
    ]
    return cv2.VideoCapture(source, cv2.CAP_FFMPEG, props)


def evaluate_soak(
    *,
    duration_s: float,
    expected_fps: float,
    frames_received: int,
    disconnect_count: int,
    recovery_times_s: Sequence[float] = (),
    connection_failures: int = 0,
    unrecovered_outages: int = 0,
    unrecovered_durations_s: Sequence[float] = (),
) -> SoakResult:
    """Hitung metrik soak dan bandingkan dengan ambang SSOT §4.3."""

    duration = _require_number("duration_s", duration_s, minimum=0.001)
    fps = _require_number("expected_fps", expected_fps, minimum=0.001)
    received = _require_int("frames_received", frames_received, minimum=0)
    disconnects = _require_int("disconnect_count", disconnect_count, minimum=0)
    failures = _require_int("connection_failures", connection_failures, minimum=0)
    unrecovered = _require_int("unrecovered_outages", unrecovered_outages, minimum=0)

    def _times(name: str, values: Sequence[float]) -> list[float]:
        result: list[float] = []
        for index, value in enumerate(values):
            result.append(_require_number(f"{name}[{index}]", value, minimum=0.0))
        return result

    recoveries = _times("recovery_times_s", recovery_times_s)
    unrecovered_durations = _times("unrecovered_durations_s", unrecovered_durations_s)
    expected_frames = duration * fps
    lost_frames = max(0.0, expected_frames - received)
    frame_loss_pct = (lost_frames / expected_frames * 100.0) if expected_frames > 0 else 0.0
    all_outages = recoveries + unrecovered_durations
    max_recovery = max(all_outages) if all_outages else 0.0
    mean_recovery = statistics.fmean(recoveries) if recoveries else None
    passed = (
        disconnects <= SOAK_MAX_DISCONNECTS
        and max_recovery <= SOAK_MAX_RECOVERY_S
        and frame_loss_pct <= SOAK_MAX_FRAME_LOSS_PCT
        and unrecovered == 0
    )
    return SoakResult(
        duration_s=_round(duration),
        expected_fps=_round(fps),
        frames_received=received,
        expected_frames=_round(expected_frames),
        lost_frames=_round(lost_frames),
        frame_loss_pct=_round(frame_loss_pct),
        disconnect_count=disconnects,
        max_recovery_s=_round(max_recovery),
        mean_recovery_s=_round(mean_recovery) if mean_recovery is not None else None,
        recovery_times_s=tuple(_round(value) for value in recoveries),
        connection_failures=failures,
        unrecovered_outages=unrecovered,
        thresholds={
            "max_disconnects": float(SOAK_MAX_DISCONNECTS),
            "max_recovery_s": float(SOAK_MAX_RECOVERY_S),
            "max_frame_loss_pct": float(SOAK_MAX_FRAME_LOSS_PCT),
        },
        passed=passed,
    )


def run_rtsp_soak(
    source: str,
    *,
    duration_s: float = DEFAULT_SOAK_DURATION_S,
    expected_fps: float = DEFAULT_EXPECTED_FPS,
    reconnect_initial_s: float = DEFAULT_RECONNECT_INITIAL_S,
    reconnect_max_s: float = DEFAULT_RECONNECT_MAX_S,
    capture_factory: Callable[[str], Capture] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    on_event: Callable[[str], None] | None = None,
) -> SoakResult:
    """Jalankan mode ``rtsp-soak``: hitung putus, waktu pulih, frame hilang.

    Putus dihitung saat stream yang sudah pernah mengalir gagal dibaca atau
    terputus; kegagalan menyambung ulang tidak menambah hitungan putus baru.
    Waktu pulih diukur dari frame baik terakhir sebelum putus sampai frame
    pertama setelah tersambung kembali (konservatif). Bila stream tidak pernah
    mengalir sama sekali, hasil dianggap satu putus yang belum pulih. Pembacaan
    yang mencapai batas waktu dihitung putus walau OpenCV masih mengembalikan
    sisa frame lama, sama seperti pembaca di node. Ctrl+C mengakhiri uji lebih
    awal: hasil sampai saat itu dikembalikan dengan ``completed=False`` dan tidak
    pernah lulus.
    """

    resolved_source = resolve_source_spec(source)
    if not resolved_source.lower().startswith("rtsp://"):
        raise BenchmarkError("mode rtsp-soak membutuhkan URL RTSP (rtsp://...)")
    duration = _require_number("duration_s", duration_s, minimum=0.001)
    fps = _require_number("expected_fps", expected_fps, minimum=0.001)
    initial = _require_number("reconnect_initial_s", reconnect_initial_s, minimum=0.001)
    maximum = _require_number("reconnect_max_s", reconnect_max_s, minimum=initial)
    factory = capture_factory or _default_soak_capture
    source = resolved_source

    start = monotonic()
    end = start + duration
    frames_received = 0
    disconnect_count = 0
    connection_failures = 0
    recovery_times: list[float] = []
    unrecovered_durations: list[float] = []
    backoff = initial
    last_frame_at: float | None = None
    outage_started: float | None = None
    in_outage = False
    capture: Capture | None = None
    started_wib = now_wib()
    first_frame_at: float | None = None
    outages: list[SoakOutage] = []

    # Relay dan dekoder masih mengeluarkan sisa frame di tengah macet. Awal putus
    # adalah frame terakhir sebelum jeda pertama, bukan sisa frame terakhir.
    flow_ended_at: float | None = None
    steady_since = start
    completed = True
    next_beat = start + SOAK_HEARTBEAT_S

    def notify(text: str) -> None:
        if on_event is not None:
            on_event(text)

    def wib_at(moment: float) -> str:
        return (started_wib + timedelta(seconds=moment - start)).strftime("%H:%M:%S")

    def close_outage(began: float, ended: float, *, recovered: bool) -> None:
        offset = began - start
        clock = wib_at(began)
        outages.append(SoakOutage(clock, _round(offset), _round(ended - began), recovered))
        state = "pulih" if recovered else "belum pulih"
        notify(f"putus {clock} WIB, {state} setelah {ended - began:.1f} s")

    try:
        while True:
            now = monotonic()
            if now >= end:
                break
            if now >= next_beat:
                next_beat += SOAK_HEARTBEAT_S
                notify(
                    f"menit {(now - start) / 60:.0f}: {frames_received} frame, "
                    f"putus {disconnect_count} kali"
                )
            if capture is None:
                try:
                    candidate = factory(source)
                    opened = bool(candidate.isOpened())
                except Exception:
                    candidate = None
                    opened = False
                if not opened:
                    if candidate is not None:
                        with contextlib.suppress(Exception):
                            candidate.release()
                    connection_failures += 1
                    remaining = end - monotonic()
                    if remaining <= 0.0:
                        break
                    sleep(min(backoff, remaining))
                    backoff = min(backoff * 2.0, maximum)
                    continue
                capture = candidate
            read_started = monotonic()
            try:
                ok, image = capture.read()
            except Exception:
                ok, image = False, None
            now = monotonic()
            if ok and image is not None and now - read_started < READ_TIMEOUT_S:
                if first_frame_at is None:
                    first_frame_at = now
                    notify("frame pertama diterima")
                    # Menunggu sambungan pertama bukan putus; dilaporkan terpisah.
                    in_outage = False
                    outage_started = None
                    steady_since = now
                if in_outage:
                    outage_end = now
                    started_at = outage_started if outage_started is not None else start
                    recovery_times.append(max(0.0, outage_end - started_at))
                    close_outage(started_at, outage_end, recovered=True)
                    in_outage = False
                    outage_started = None
                    flow_ended_at = None
                    steady_since = now
                elif last_frame_at is not None and now - last_frame_at >= SOAK_GAP_S:
                    if flow_ended_at is None:
                        flow_ended_at = last_frame_at
                    steady_since = now
                elif now - steady_since >= SOAK_STEADY_S:
                    flow_ended_at = None
                frames_received += 1
                last_frame_at = now
                backoff = initial
                del image
                continue

            with contextlib.suppress(Exception):
                capture.release()
            capture = None
            failure_at = monotonic()
            connection_failures += 1
            if not in_outage:
                in_outage = True
                if flow_ended_at is not None:
                    outage_started = flow_ended_at
                else:
                    outage_started = last_frame_at if last_frame_at is not None else failure_at
                if frames_received > 0:
                    disconnect_count += 1
                    notify(f"mulai putus {wib_at(outage_started)} WIB")
            remaining = end - failure_at
            if remaining <= 0.0:
                break
            sleep(min(backoff, remaining))
            backoff = min(backoff * 2.0, maximum)
    except KeyboardInterrupt:
        completed = False
    finally:
        if capture is not None:
            with contextlib.suppress(Exception):
                capture.release()

    finished_at = min(monotonic(), end)
    if not completed:
        duration = max(finished_at - start, 0.001)
        notify(f"dihentikan pada menit {duration / 60:.1f}")
    unrecovered_outages = 0
    if frames_received == 0:
        disconnect_count = 1
        unrecovered_outages = 1
        unrecovered_durations.append(duration)
    elif in_outage:
        unrecovered_outages = 1
        started_at = outage_started if outage_started is not None else start
        unrecovered_durations.append(max(0.0, finished_at - started_at))
        close_outage(started_at, max(finished_at, started_at), recovered=False)

    result = evaluate_soak(
        duration_s=duration,
        expected_fps=fps,
        frames_received=frames_received,
        disconnect_count=disconnect_count,
        recovery_times_s=recovery_times,
        connection_failures=connection_failures,
        unrecovered_outages=unrecovered_outages,
        unrecovered_durations_s=unrecovered_durations,
    )
    connected_loss: float | None = None
    received_fps: float | None = None
    if first_frame_at is not None:
        connected = duration - (first_frame_at - start) - sum(o.duration_s for o in outages)
        if connected > 0.0:
            received_fps = _round(frames_received / connected)
            connected_loss = _round(max(0.0, 1.0 - frames_received / (connected * fps)) * 100.0)
    return replace(
        result,
        outages=tuple(outages),
        loss_while_connected_pct=connected_loss,
        completed=completed,
        first_frame_after_s=None if first_frame_at is None else _round(first_frame_at - start),
        received_fps=received_fps,
        passed=result.passed and completed,
    )


def run_soak_benchmark(
    *,
    source: str,
    label: str,
    machine: str,
    duration_s: float = DEFAULT_SOAK_DURATION_S,
    expected_fps: float = DEFAULT_EXPECTED_FPS,
    reconnect_initial_s: float = DEFAULT_RECONNECT_INITIAL_S,
    reconnect_max_s: float = DEFAULT_RECONNECT_MAX_S,
    capture_factory: Callable[[str], Capture] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    vcpu_count: int | None = None,
    generated_at: str | None = None,
    tanggal: str | None = None,
    on_event: Callable[[str], None] | None = None,
) -> BenchmarkReport:
    """Jalankan mode ``rtsp-soak`` lalu bungkus hasilnya menjadi laporan."""

    resolved = resolve_source_spec(source)
    soak = run_rtsp_soak(
        resolved,
        duration_s=duration_s,
        expected_fps=expected_fps,
        reconnect_initial_s=reconnect_initial_s,
        reconnect_max_s=reconnect_max_s,
        capture_factory=capture_factory,
        monotonic=monotonic,
        sleep=sleep,
        on_event=on_event,
    )
    warnings: list[str] = []
    if not soak.passed:
        warnings.append("Mode rtsp-soak belum memenuhi ambang SSOT §4.3.")
    if not soak.completed:
        warnings.append("Uji dihentikan sebelum durasi penuh; angka hanya sampai saat itu.")
    return build_report(
        label=label,
        machine=machine,
        mode=MODE_SOAK,
        source_kind=source_kind(resolved),
        source=sanitize_source(resolved),
        environment=collect_environment(vcpu_count=vcpu_count),
        parameters={
            "duration_s": _round(_require_number("duration_s", duration_s, minimum=0.001)),
            "expected_fps": _round(_require_number("expected_fps", expected_fps, minimum=0.001)),
            "reconnect_initial_s": _round(
                _require_number("reconnect_initial_s", reconnect_initial_s, minimum=0.001)
            ),
            "reconnect_max_s": _round(
                _require_number("reconnect_max_s", reconnect_max_s, minimum=0.001)
            ),
        },
        warnings=tuple(warnings),
        soak=soak,
        generated_at=generated_at,
        tanggal=tanggal,
    )


def validate_label(label: str) -> str:
    if not isinstance(label, str) or label not in VALID_LABELS:
        raise BenchmarkError(f"label harus salah satu dari {sorted(VALID_LABELS)}, dapat {label!r}")
    return label


def validate_machine(machine: str) -> str:
    if not isinstance(machine, str) or not machine.strip():
        raise BenchmarkError("machine wajib berupa teks tidak kosong")
    return machine.strip()


def build_report(
    *,
    label: str,
    machine: str,
    mode: str,
    source_kind: str,
    source: str,
    environment: Mapping[str, Any],
    parameters: Mapping[str, Any],
    decode: Mapping[str, WorkloadResult] | None = None,
    detectors: Mapping[str, WorkloadResult] | None = None,
    recognizers: Mapping[str, WorkloadResult] | None = None,
    pad: WorkloadResult | None = None,
    soak: SoakResult | None = None,
    warnings: Sequence[str] = (),
    generated_at: str | None = None,
    tanggal: str | None = None,
) -> BenchmarkReport:
    """Susun laporan benchmark yang tervalidasi."""

    valid_label = validate_label(label)
    valid_machine = validate_machine(machine)
    if mode not in VALID_MODES:
        raise BenchmarkError(f"mode harus salah satu dari {sorted(VALID_MODES)}")
    if not isinstance(source_kind, str) or not source_kind.strip():
        raise BenchmarkError("source_kind wajib diisi")
    if not isinstance(source, str) or not source.strip():
        raise BenchmarkError("sumber laporan wajib diisi")
    if mode == MODE_SOAK and soak is None:
        raise BenchmarkError("mode rtsp-soak membutuhkan hasil soak")
    now = now_wib()
    stamp = generated_at or datetime.now(UTC).isoformat(timespec="seconds")
    date_label = tanggal or now.date().isoformat()
    warning_list = [str(item).strip() for item in warnings if str(item).strip()]
    return BenchmarkReport(
        generated_at=stamp,
        tanggal=date_label,
        label=valid_label,
        machine=valid_machine,
        mode=mode,
        source_kind=source_kind.strip(),
        source=source.strip(),
        environment=dict(environment),
        parameters=dict(parameters),
        decode=dict(decode or {}),
        detectors=dict(detectors or {}),
        recognizers=dict(recognizers or {}),
        pad=pad,
        soak=soak,
        warnings=tuple(warning_list),
    )


def _workload_to_dict(result: WorkloadResult) -> dict[str, Any]:
    return {
        "id": result.id,
        "category": result.category,
        "status": result.status,
        "detail": result.detail,
        "input": dict(result.input_data),
        "latency": asdict(result.latency) if result.latency is not None else None,
        "resources": (asdict(result.resources) if result.resources is not None else None),
        "metrics": dict(result.metrics),
        "warnings": list(result.warnings),
    }


def _soak_to_dict(result: SoakResult) -> dict[str, Any]:
    return {
        "duration_s": result.duration_s,
        "expected_fps": result.expected_fps,
        "frames_received": result.frames_received,
        "expected_frames": result.expected_frames,
        "lost_frames": result.lost_frames,
        "frame_loss_pct": result.frame_loss_pct,
        "disconnect_count": result.disconnect_count,
        "max_recovery_s": result.max_recovery_s,
        "mean_recovery_s": result.mean_recovery_s,
        "recovery_times_s": list(result.recovery_times_s),
        "connection_failures": result.connection_failures,
        "unrecovered_outages": result.unrecovered_outages,
        "thresholds": dict(result.thresholds),
        "passed": result.passed,
        "outages": [asdict(item) for item in result.outages],
        "loss_while_connected_pct": result.loss_while_connected_pct,
        "completed": result.completed,
        "first_frame_after_s": result.first_frame_after_s,
        "received_fps": result.received_fps,
    }


def report_to_dict(report: BenchmarkReport) -> dict[str, Any]:
    """Ubah laporan menjadi objek JSON yang stabil dan aman dibagikan."""

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": report.generated_at,
        "tanggal": report.tanggal,
        "label": report.label,
        "machine": report.machine,
        "mode": report.mode,
        "source": {"kind": report.source_kind, "sanitized": report.source},
        "environment": dict(report.environment),
        "parameters": dict(report.parameters),
        "decode": {key: _workload_to_dict(value) for key, value in report.decode.items()},
        "detectors": {key: _workload_to_dict(value) for key, value in report.detectors.items()},
        "recognizers": {key: _workload_to_dict(value) for key, value in report.recognizers.items()},
        "pad": _workload_to_dict(report.pad) if report.pad is not None else None,
        "rtsp_soak": _soak_to_dict(report.soak) if report.soak is not None else None,
        "warnings": list(report.warnings),
        "verification": report.verification,
    }


def _fmt(value: object, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return str(value)


def _result_label(result: WorkloadResult) -> str:
    if result.status == "ok":
        return "ok"
    if result.detail:
        return f"{result.status}: {result.detail}"
    return result.status


def _latency_cells(result: WorkloadResult) -> tuple[str, str, str]:
    if result.latency is None:
        return "—", "—", "—"
    return (
        _fmt(result.latency.median_ms),
        _fmt(result.latency.p95_ms),
        str(result.latency.count),
    )


def _resource_cells(result: WorkloadResult) -> tuple[str, str, str, str]:
    if result.resources is None:
        return "—", "—", "—", "—"
    return (
        _fmt(result.resources.cpu_pct_per_vcpu),
        _fmt(result.resources.cpu_pct_one_core),
        _fmt(result.resources.peak_rss_mb),
        _fmt(result.resources.rss_delta_mb),
    )


def _label_note(label: str) -> str:
    if label == LABEL_INTERNAL:
        return (
            "> **Label: internal.** Hasil pengukuran internal/laptop, "
            "**bukan laporan PC TU**. Jangan dipakai untuk keputusan G-1, G-2, atau G-3."
        )
    return (
        "> **Label: pc-tu.** Hanya sah sebagai masukan G-1..G-3 bila dijalankan "
        "di `vm-node-x1` (PC TU) dan diverifikasi manusia."
    )


def _render_decode_table(results: Mapping[str, WorkloadResult]) -> list[str]:
    lines = [
        "## 1. Decode 720p vs 1080p",
        "",
        "| Kunci | Status | Sumber | Target | Frame | Median (ms) | p95 (ms) "
        "| CPU % vCPU | CPU % 1 core | RSS puncak (MB) | ΔRSS (MB) | Throughput (fps) |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, result in results.items():
        median, p95, count = _latency_cells(result)
        cpu_vcpu, cpu_core, peak, delta = _resource_cells(result)
        input_data = result.input_data
        target = f"{input_data.get('target_width', '—')}×{input_data.get('target_height', '—')}"
        lines.append(
            f"| {key} | {_result_label(result)} | {input_data.get('source', '—')} "
            f"| {target} | {count} | {median} | {p95} | {cpu_vcpu} | {cpu_core} "
            f"| {peak} | {delta} | {_fmt(result.metrics.get('throughput_fps'))} |"
        )
    if not results:
        lines.append("| — | dilewati | — | — | — | — | — | — | — | — | — | — |")
    return lines


def _render_detector_table(results: Mapping[str, WorkloadResult]) -> list[str]:
    lines = [
        "## 2. Detektor wajah (G-1)",
        "",
        "| Kandidat | Status | model_version | Panggilan | Median (ms) | p95 (ms) "
        "| CPU % vCPU | RSS puncak (MB) | Wajah total |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, result in results.items():
        median, p95, count = _latency_cells(result)
        cpu_vcpu, _, peak, _ = _resource_cells(result)
        lines.append(
            f"| {key} | {_result_label(result)} "
            f"| {result.metrics.get('model_version', '—')} | {count} | {median} "
            f"| {p95} | {cpu_vcpu} | {peak} "
            f"| {_fmt(result.metrics.get('faces_detected_total'))} |"
        )
    if not results:
        lines.append("| — | dilewati | — | — | — | — | — | — | — |")
    return lines


def _render_recognizer_table(results: Mapping[str, WorkloadResult]) -> list[str]:
    lines = [
        "## 3. Pengenal wajah (G-2)",
        "",
        "Latensi diukur per panggilan `embed` untuk batch crop (default 3 crop).",
        "",
        "| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) "
        "| p95 (ms) | CPU % vCPU | RSS puncak (MB) | Dimensi embedding |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, result in results.items():
        median, p95, count = _latency_cells(result)
        cpu_vcpu, _, peak, _ = _resource_cells(result)
        lines.append(
            f"| {key} | {_result_label(result)} "
            f"| {result.metrics.get('model_version', '—')} "
            f"| {_fmt(result.metrics.get('batch_crops'))} | {count} | {median} "
            f"| {p95} | {cpu_vcpu} | {peak} "
            f"| {_fmt(result.metrics.get('embedding_dim'))} |"
        )
    if not results:
        lines.append("| — | dilewati | — | — | — | — | — | — | — | — |")
    return lines


def _render_pad_table(result: WorkloadResult | None) -> list[str]:
    lines = [
        "## 4. PAD pasif (G-3)",
        "",
        "| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) "
        "| p95 (ms) | CPU % vCPU | RSS puncak (MB) | Skor rata-rata |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    if result is None:
        lines.append("| — | dilewati | — | — | — | — | — | — | — | — |")
        return lines
    median, p95, count = _latency_cells(result)
    cpu_vcpu, _, peak, _ = _resource_cells(result)
    lines.append(
        f"| {result.id} | {_result_label(result)} "
        f"| {result.metrics.get('model_version', '—')} "
        f"| {_fmt(result.metrics.get('batch_crops'))} | {count} | {median} | {p95} "
        f"| {cpu_vcpu} | {peak} | {_fmt(result.metrics.get('score_mean'))} |"
    )
    return lines


def _render_soak(result: SoakResult | None) -> list[str]:
    lines = ["## 5. Mode `rtsp-soak`", ""]
    if result is None:
        lines.append("Mode ini tidak dijalankan pada laporan ini.")
        return lines
    status = "LULUS ambang" if result.passed else "BELUM LULUS ambang"
    thresholds = result.thresholds
    lines.extend(
        [
            f"Status ambang SSOT §4.3: **{status}**.",
            "",
            "| Metrik | Nilai | Ambang lulus |",
            "|---|---:|---:|",
            f"| Selesai penuh | {'ya' if result.completed else 'tidak, dihentikan'} | ya |",
            f"| Durasi | {_fmt(result.duration_s)} s | 3600 s untuk uji sekolah |",
            f"| FPS yang diharapkan | {_fmt(result.expected_fps)} | — |",
            f"| Frame diterima | {result.frames_received} | — |",
            f"| Frame diharapkan | {_fmt(result.expected_frames)} | — |",
            f"| Frame hilang | {_fmt(result.lost_frames)} ({_fmt(result.frame_loss_pct)}%) "
            f"| ≤ {_fmt(thresholds.get('max_frame_loss_pct'))}% |",
            f"| Jumlah putus | {result.disconnect_count} "
            f"| ≤ {_fmt(thresholds.get('max_disconnects'))} |",
            f"| Waktu pulih maksimum | {_fmt(result.max_recovery_s)} s "
            f"| ≤ {_fmt(thresholds.get('max_recovery_s'))} s |",
            f"| Rata-rata waktu pulih | {_fmt(result.mean_recovery_s)} s | — |",
            f"| Putus belum pulih | {result.unrecovered_outages} | 0 |",
            f"| Kegagalan koneksi/retry | {result.connection_failures} | — |",
            f"| Frame hilang saat tersambung | {_fmt(result.loss_while_connected_pct)}% | — |",
            f"| FPS diterima saat tersambung | {_fmt(result.received_fps)} | — |",
            f"| Frame pertama setelah | {_fmt(result.first_frame_after_s)} s | — |",
            "",
        ]
    )
    if result.recovery_times_s:
        lines.append(
            "Waktu pulih tiap kejadian (detik): "
            + ", ".join(_fmt(value) for value in result.recovery_times_s)
        )
        lines.append("")
    if result.outages:
        lines.extend(["| Mulai putus (WIB) | Lama (s) | Pulih |", "|---|---:|---|"])
        lines.extend(
            f"| {item.started_at} | {_fmt(item.duration_s)} "
            f"| {'ya' if item.recovered else 'tidak'} |"
            for item in result.outages
        )
        lines.append("")
    lines.append(
        "Putus dihitung saat stream yang sudah mengalir gagal dibaca. Waktu pulih "
        "diukur dari frame baik terakhir sebelum putus sampai frame pertama setelah "
        "tersambung kembali (konservatif)."
    )
    return lines


def render_markdown(report: BenchmarkReport) -> str:
    """Render laporan benchmark sebagai Markdown untuk `reports/`."""

    lines = [
        "# Laporan Benchmark Pipeline (SC-01)",
        "",
        _label_note(report.label),
        "",
        "## Metadata",
        "",
        "| Kunci | Nilai |",
        "|---|---|",
        f"| Tanggal (WIB) | {report.tanggal} |",
        f"| Dibuat | {report.generated_at} |",
        f"| Label | `{report.label}` |",
        f"| Mesin | {report.machine} |",
        f"| Mode | `{report.mode}` |",
        f"| Sumber | `{report.source_kind}` — {report.source} |",
        f"| vCPU | {report.environment.get('vcpu_count', '—')} |",
        f"| Python | {report.environment.get('python', '—')} |",
        f"| Platform | {report.environment.get('platform', '—')} |",
        f"| OpenCV / NumPy | {report.environment.get('opencv', '—')} / "
        f"{report.environment.get('numpy', '—')} |",
        f"| Verifikasi manusia | {report.verification} |",
        "",
        "## Parameter",
        "",
        "| Parameter | Nilai |",
        "|---|---:|",
    ]
    for key, value in report.parameters.items():
        lines.append(f"| `{key}` | {_fmt(value)} |")

    lines.extend([""])
    lines.extend(_render_decode_table(report.decode))
    lines.extend([""])
    lines.extend(_render_detector_table(report.detectors))
    lines.extend([""])
    lines.extend(_render_recognizer_table(report.recognizers))
    lines.extend([""])
    lines.extend(_render_pad_table(report.pad))
    lines.extend([""])
    lines.extend(_render_soak(report.soak))
    lines.extend(["", "## Peringatan", ""])
    if report.warnings:
        lines.extend(f"- {warning}" for warning in report.warnings)
    else:
        lines.append("- Tidak ada peringatan.")
    for result in (
        *report.decode.values(),
        *report.detectors.values(),
        *report.recognizers.values(),
        *([report.pad] if report.pad is not None else []),
    ):
        for warning in result.warnings:
            lines.append(f"- {result.id}: {warning}")

    lines.extend(
        [
            "",
            "## Catatan gerbang dan batasan",
            "",
            "- **G-1 detektor**: recall wajah ≥ 80 px ≥ 98% pada rekaman uji dan "
            "CPU pipeline ≤ 50% vCPU VM. Benchmark ini mengukur latensi/CPU/RAM; "
            "recall berlabel dihitung dari data uji berlabel.",
            "- **G-2 pengenal**: 3 crop + PAD ≤ 1,5 s/siswa dan FRR ≤ 5% pada "
            "FMR < 1%. Benchmark ini mengukur latensi batch 3 crop; FRR/FMR "
            "memerlukan data berlabel dan kalibrasi.",
            "- **G-3 PAD**: APCER ≤ 5% dan BPCER ≤ 5% pada ≥ 40 serangan + data "
            "asli. Benchmark ini mengukur latensi/CPU/RAM; akurasi serangan tidak "
            "diukur di sini.",
            "- Keputusan G-1..G-3 **hanya** memakai laporan PC TU (`label: pc-tu`) "
            "yang dijalankan di `vm-node-x1`; laporan `internal` bukan pengganti.",
            "- Hasil uji internal L1/L2 tidak boleh diklaim sebagai akurasi atau "
            "latensi final sekolah (SSOT §15.1).",
            "- Semua citra hanya di RAM; laporan ini tidak memuat citra wajah, "
            "kredensial RTSP, nama siswa/guru, atau data pribadi. Kredensial "
            "sumber telah disanitasi.",
            "",
            "## Verifikasi manusia",
            "",
            "Belum — isi setelah operator memeriksa mesin, perintah, dan laporan.",
            "",
        ]
    )
    return "\n".join(lines)


def default_report_paths(
    machine: str,
    *,
    tanggal: str | None = None,
    directory: str | Path = "reports",
) -> tuple[Path, Path]:
    """Path bawaan ``reports/benchmark-<tanggal>-<mesin>[-<n>].json/.md``.

    Laporan yang sudah ada tidak pernah ditimpa; run berikutnya diberi nomor.
    """

    valid_machine = validate_machine(machine)
    slug = re.sub(r"[^a-z0-9]+", "-", valid_machine.lower()).strip("-")
    if not slug:
        raise BenchmarkError("nama mesin tidak menghasilkan slug berkas yang valid")
    date_label = tanggal or now_wib().date().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_label):
        raise BenchmarkError("tanggal harus berformat YYYY-MM-DD")
    name = f"benchmark-{date_label}-{slug[:40]}"
    run = 1
    while True:
        base = Path(directory) / (name if run == 1 else f"{name}-{run}")
        paths = base.with_suffix(".json"), base.with_suffix(".md")
        if not any(path.exists() for path in paths):
            return paths
        run += 1


def write_report_json(report: BenchmarkReport, path: str | Path) -> Path:
    """Tulis laporan JSON; direktori induk dibuat bila belum ada."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination


def write_report_markdown(report: BenchmarkReport, path: str | Path) -> Path:
    """Tulis ringkasan Markdown; direktori induk dibuat bila belum ada."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_markdown(report), encoding="utf-8")
    return destination


__all__ = [
    "BenchmarkError",
    "BenchmarkReport",
    "BenchmarkSettings",
    "Capture",
    "DEFAULT_BATCH_CROPS",
    "DEFAULT_CAPTURE_TIMEOUT_MS",
    "DEFAULT_DECODE_FRAMES",
    "DEFAULT_EXPECTED_FPS",
    "DEFAULT_MAX_CROPS",
    "DEFAULT_MODEL_FRAMES",
    "DEFAULT_MODEL_ITERATIONS",
    "DEFAULT_PROC_FPS",
    "DEFAULT_PROC_HEIGHT",
    "DEFAULT_PROC_WIDTH",
    "DEFAULT_RECONNECT_INITIAL_S",
    "DEFAULT_RECONNECT_MAX_S",
    "DEFAULT_SOAK_DURATION_S",
    "DEFAULT_TIMEOUT_S",
    "DEFAULT_WARMUP",
    "DETECTOR_CANDIDATES",
    "LABEL_INTERNAL",
    "LABEL_PC_TU",
    "LatencyStats",
    "MODE_FULL",
    "MODE_SOAK",
    "PAD_CANDIDATE_ID",
    "RECOGNIZER_CANDIDATES",
    "ResourceUsage",
    "SCHEMA_VERSION",
    "SOAK_MAX_DISCONNECTS",
    "SOAK_MAX_FRAME_LOSS_PCT",
    "SOAK_MAX_RECOVERY_S",
    "SoakOutage",
    "SoakResult",
    "WorkloadResult",
    "benchmark_decode",
    "benchmark_detector",
    "benchmark_pad",
    "benchmark_recognizer",
    "build_report",
    "collect_environment",
    "collect_frames",
    "default_report_paths",
    "evaluate_soak",
    "extract_aligned_crops",
    "is_remote_source",
    "latency_stats",
    "measure_operations",
    "process_memory_mb",
    "render_markdown",
    "report_to_dict",
    "resolve_source_spec",
    "run_full_benchmark",
    "run_rtsp_soak",
    "run_soak_benchmark",
    "sanitize_source",
    "skipped_workload",
    "source_kind",
    "validate_label",
    "validate_machine",
    "write_report_json",
    "write_report_markdown",
]
