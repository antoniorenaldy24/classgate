"""Lab uji internal J-06: relay MediaMTX untuk webcam laptop atau kamera C100.

Pemilik: ST dan SC. ID tugas: J-06. Rujukan: SSOT §15.1; TASKS.md J-06.

Sumber dipilih lewat ``.env``/lingkungan:

* ``LAB_SOURCE=webcam`` — L1, webcam laptop diteruskan ke MediaMTX;
* ``LAB_SOURCE=c100`` — L2, kamera C100 ditarik lewat RTSP lalu diteruskan
  ke MediaMTX.

Node selalu membaca satu URL relay yang sama. URL kamera dan kredensial hanya
dibaca dari lingkungan, tidak ditulis ke repo, dan disanitasi sebelum masuk
log atau pesan galat.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

SOURCE_WEBCAM = "webcam"
SOURCE_C100 = "c100"
VALID_SOURCES = (SOURCE_WEBCAM, SOURCE_C100)

DEFAULT_RTSP_PORT = 8554
DEFAULT_RTSP_PATH = "live"
DEFAULT_RTSP_HOST = "127.0.0.1"
AVFOUNDATION_FRAMERATE = "30"
AVFOUNDATION_VIDEO_SIZE = "1280x720"
C100_INPUT_TIMEOUT_US = 3_000_000
RTSP_PACKET_SIZE = 1400

_URL_RE = re.compile(r"(?:rtsps?|tcp|udp)://[^\s\"'<>]+")
_PATH_RE = re.compile(r"[A-Za-z0-9_-]+")


class LabConfigError(ValueError):
    """Konfigurasi lab tidak valid; pesan tidak memuat kredensial."""


@dataclass(frozen=True)
class LabConfig:
    """Konfigurasi relay MediaMTX yang sudah divalidasi."""

    source: str
    webcam_format: str = ""
    webcam_device: str = ""
    camera_url: str = field(default="", repr=False)
    rtsp_port: int = DEFAULT_RTSP_PORT
    rtsp_path: str = DEFAULT_RTSP_PATH
    rtsp_host: str = DEFAULT_RTSP_HOST


def repo_root() -> Path:
    """Akar repo ClassGate."""

    return Path(__file__).resolve().parents[2]


def parse_env_file(text: str) -> dict[str, str]:
    """Parse isi berkas ``.env`` sederhana (komentar, kutip, ``export``)."""

    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or any(char.isspace() for char in key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in {"'", '"'} and value[-1] == value[0]:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def merge_env(
    env_file: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Gabungkan ``.env`` dengan lingkungan; nilai lingkungan menang."""

    env_os = dict(os.environ if environ is None else environ)
    configured = env_os.get("LAB_ENV_FILE", "").strip()
    if env_file is not None:
        path = Path(env_file)
        explicit = True
    elif configured:
        path = Path(configured)
        explicit = True
    else:
        path = repo_root() / ".env"
        explicit = False
    file_values: dict[str, str] = {}
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise LabConfigError(f"tidak dapat membaca berkas env: {path}") from exc
        file_values = parse_env_file(text)
    elif explicit:
        raise LabConfigError(f"berkas env tidak ditemukan: {path}")
    return {**file_values, **env_os}


def sanitize_rtsp_url(url: str) -> str:
    """Samarkan URL RTSP; host, userinfo, query, dan fragmen tidak dicetak."""

    text = url.strip()
    try:
        parts = urlsplit(text)
        _ = parts.port
    except ValueError:
        return "<url-rtsp-tidak-valid>"
    if not parts.scheme or not parts.hostname:
        return "<url-rtsp-tidak-valid>"
    return f"{parts.scheme}://<disamarkan>"


def redact_text(text: str, secrets: Sequence[str] = ()) -> str:
    """Samarkan URL/kredensial RTSP dan URL TCP dalam log atau pesan galat."""

    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, sanitize_rtsp_url(secret))
    return _URL_RE.sub(lambda match: sanitize_rtsp_url(match.group(0)), redacted)


def _parse_port(raw: str | None) -> int:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_RTSP_PORT
    try:
        port = int(text)
    except ValueError:
        raise LabConfigError("LAB_RTSP_PORT harus bilangan bulat 1..65535") from None
    if not 1 <= port <= 65535:
        raise LabConfigError("LAB_RTSP_PORT harus bilangan bulat 1..65535")
    return port


def _parse_path(raw: str | None) -> str:
    path = (raw or "").strip() or DEFAULT_RTSP_PATH
    if not _PATH_RE.fullmatch(path):
        raise LabConfigError("LAB_RTSP_PATH hanya boleh berisi huruf, angka, _ atau -")
    return path


def _parse_host(raw: str | None) -> str:
    host = (raw or "").strip() or DEFAULT_RTSP_HOST
    if not host or any(char.isspace() for char in host) or any(c in host for c in "/@?#"):
        raise LabConfigError("LAB_RTSP_HOST tidak valid")
    return host


def _host_for_url(host: str) -> str:
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def _webcam_defaults(system: str | None) -> tuple[str, str]:
    name = (system if system is not None else sys.platform).lower()
    if name.startswith("darwin"):
        return "avfoundation", "0"
    if name.startswith("linux"):
        return "v4l2", "/dev/video0"
    raise LabConfigError(
        "webcam L1 hanya didukung di macOS/Linux; gunakan LAB_SOURCE=c100 untuk kamera RTSP"
    )


def _validate_camera_url(url: str) -> str:
    text = url.strip()
    if not text or any(char in text for char in "\r\n\x00"):
        raise LabConfigError("LAB_CAMERA_RTSP_URL wajib diisi untuk LAB_SOURCE=c100")
    try:
        parts = urlsplit(text)
    except ValueError:
        raise LabConfigError("LAB_CAMERA_RTSP_URL tidak valid") from None
    if parts.scheme.lower() not in {"rtsp", "rtsps"} or not parts.hostname:
        raise LabConfigError("LAB_CAMERA_RTSP_URL harus URL rtsp:// atau rtsps:// yang lengkap")
    return text


def lab_config_from_env(
    env: Mapping[str, str],
    *,
    system: str | None = None,
) -> LabConfig:
    """Validasi variabel lingkungan menjadi :class:`LabConfig`."""

    raw_source = env.get("LAB_SOURCE", "").strip().lower()
    if not raw_source:
        raise LabConfigError("LAB_SOURCE wajib diisi: webcam atau c100 (lihat .env.example)")
    if raw_source not in VALID_SOURCES:
        raise LabConfigError("LAB_SOURCE harus webcam atau c100")

    port = _parse_port(env.get("LAB_RTSP_PORT"))
    path = _parse_path(env.get("LAB_RTSP_PATH"))
    host = _parse_host(env.get("LAB_RTSP_HOST"))

    if raw_source == SOURCE_C100:
        camera_url = (
            env.get("LAB_CAMERA_RTSP_URL", "").strip() or env.get("CAMERA_RTSP_URL", "").strip()
        )
        if not camera_url:
            raise LabConfigError(
                "LAB_CAMERA_RTSP_URL (atau CAMERA_RTSP_URL) wajib diisi untuk LAB_SOURCE=c100"
            )
        return LabConfig(
            source=SOURCE_C100,
            camera_url=_validate_camera_url(camera_url),
            rtsp_port=port,
            rtsp_path=path,
            rtsp_host=host,
        )

    format_default, device_default = _webcam_defaults(system)
    raw_format = env.get("LAB_WEBCAM_FORMAT", "").strip().lower()
    webcam_format = raw_format or format_default
    if webcam_format not in {"avfoundation", "v4l2"}:
        raise LabConfigError("LAB_WEBCAM_FORMAT harus avfoundation atau v4l2")
    if webcam_format == "avfoundation":
        device_default = "0"
    elif webcam_format == "v4l2":
        device_default = "/dev/video0"
    device = env.get("LAB_WEBCAM_DEVICE", "").strip() or device_default
    if any(char in device for char in "\r\n\x00"):
        raise LabConfigError("LAB_WEBCAM_DEVICE tidak valid")
    return LabConfig(
        source=SOURCE_WEBCAM,
        webcam_format=webcam_format,
        webcam_device=device,
        rtsp_port=port,
        rtsp_path=path,
        rtsp_host=host,
    )


def load_lab_config(
    env_file: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    system: str | None = None,
) -> LabConfig:
    """Baca ``.env``/lingkungan lalu validasi konfigurasi lab."""

    return lab_config_from_env(merge_env(env_file, environ), system=system)


def public_rtsp_url(config: LabConfig) -> str:
    """URL relay yang dipakai node (tanpa kredensial)."""

    host = _host_for_url(config.rtsp_host)
    return f"rtsp://{host}:{config.rtsp_port}/{config.rtsp_path}"


def describe_config(config: LabConfig) -> str:
    """Ringkasan konfigurasi yang aman dicetak ke terminal/log."""

    lines = [f"sumber: {config.source}"]
    if config.source == SOURCE_WEBCAM:
        lines.append(f"webcam: {config.webcam_format}:{config.webcam_device}")
    else:
        lines.append(f"kamera: {sanitize_rtsp_url(config.camera_url)}")
    lines.append(f"url_node: {public_rtsp_url(config)}")
    return "\n".join(lines)


def build_mediamtx_config(config: LabConfig) -> str:
    """Konfigurasi MediaMTX tanpa URL/kredensial kamera."""

    return (
        "\n".join(
            [
                "logLevel: info",
                "api: no",
                "metrics: no",
                "pprof: no",
                "playback: no",
                "ui: no",
                "rtmp: no",
                "hls: no",
                "webrtc: no",
                "srt: no",
                "moq: no",
                "rtsp: yes",
                f"rtspAddress: :{config.rtsp_port}",
                "rtspTransports: [tcp]",
                "paths:",
                f"  {config.rtsp_path}: {{}}",
            ]
        )
        + "\n"
    )


def build_ffmpeg_command(config: LabConfig, *, ffmpeg: str = "ffmpeg") -> list[str]:
    """Argumen ffmpeg untuk mengambil sumber lalu menerbitkannya ke MediaMTX."""

    command = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin"]
    if config.source == SOURCE_WEBCAM:
        command += ["-f", config.webcam_format]
        if config.webcam_format == "avfoundation":
            command += [
                "-framerate",
                AVFOUNDATION_FRAMERATE,
                "-video_size",
                AVFOUNDATION_VIDEO_SIZE,
            ]
        command += ["-i", config.webcam_device]
    elif config.source == SOURCE_C100:
        command += [
            "-rtsp_transport",
            "tcp",
            "-timeout",
            str(C100_INPUT_TIMEOUT_US),
            "-i",
            config.camera_url,
        ]
    else:  # pragma: no cover - LabConfig hanya dibuat lewat validasi
        raise LabConfigError(f"sumber tidak dikenal: {config.source}")

    command += ["-map", "0:v:0", "-an"]
    if config.source == SOURCE_C100:
        command += ["-c:v", "copy"]
    else:
        command += [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            # Bawaan x264 hanya 1 keyframe per 250 frame; pembaca baru menunggu ±12 s.
            "-g",
            AVFOUNDATION_FRAMERATE,
            "-pix_fmt",
            "yuv420p",
        ]
    publish_url = f"rtsp://127.0.0.1:{config.rtsp_port}/{config.rtsp_path}"
    command += [
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        "-pkt_size",
        str(RTSP_PACKET_SIZE),
        publish_url,
    ]
    return command


def resolve_binary(
    env: Mapping[str, str],
    env_key: str,
    default_name: str,
    *,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """Cari executable dari ``env_key`` atau PATH tanpa mencetak nilai rahasia."""

    configured = env.get(env_key, "").strip()
    name = configured or default_name
    resolved = which(name)
    if not resolved:
        if configured:
            raise LabConfigError(f"{env_key} tidak dapat dijalankan: {configured}")
        raise LabConfigError(f"{default_name} tidak ditemukan di PATH; pasang atau set {env_key}")
    return resolved


__all__ = [
    "C100_INPUT_TIMEOUT_US",
    "DEFAULT_RTSP_HOST",
    "DEFAULT_RTSP_PATH",
    "DEFAULT_RTSP_PORT",
    "RTSP_PACKET_SIZE",
    "SOURCE_C100",
    "SOURCE_WEBCAM",
    "VALID_SOURCES",
    "LabConfig",
    "LabConfigError",
    "build_ffmpeg_command",
    "build_mediamtx_config",
    "describe_config",
    "lab_config_from_env",
    "load_lab_config",
    "merge_env",
    "parse_env_file",
    "public_rtsp_url",
    "redact_text",
    "repo_root",
    "resolve_binary",
    "sanitize_rtsp_url",
]
