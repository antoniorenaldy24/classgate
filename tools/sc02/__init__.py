"""Alat SC-02: validasi label dan rekaman terenkripsi pintu tiruan L2.

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-02.
Rujukan: SSOT §17; TASKS.md SC-02.

Modul ini tidak merekam wajah secara langsung. Ia menyediakan:

* validasi ``labels.csv`` dan log serangan PAD terhadap kriteria SC-02;
* perekam RTSP yang menulis video (tanpa audio) langsung ke wadah
  terenkripsi AES-256-GCM memakai ``classgate_common.crypto``;
* utilitas pembuatan kunci, enkripsi, dan dekripsi berkas di luar repo Git.

Semua berkas berisi wajah/relawan wajib berada di luar repo dan dihapus
setelah C500.
"""

from __future__ import annotations

import contextlib
import csv
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote, urlsplit

from classgate_common.crypto import (
    KEY_BYTES,
    NONCE_BYTES,
    TAG_BYTES,
    decrypt,
    encrypt,
    generate_key,
    load_key,
    save_key,
)
from classgate_common.timeutil import format_timestamp, now_wib, parse_timestamp
from classgate_node.vision.pipeline import parse_labels_csv
from cryptography.exceptions import InvalidTag

from tools.lab import redact_text, sanitize_rtsp_url

MIN_RELAWAN = 15
MIN_LINTASAN_MASUK = 10
MIN_LINTASAN_KELUAR = 3
MIN_SERANGAN = 40
DEFAULT_CHUNK_BYTES = 1024 * 1024
MAX_RECORD_BYTES = 64 * 1024 * 1024
CONTAINER_MAGIC = b"CGSC02V1"
REQUIRED_LABEL_COLUMNS = ("waktu", "identitas", "arah", "terdaftar")
REQUIRED_ATTACK_COLUMNS = ("waktu", "identitas", "media")
ALLOWED_ATTACK_COLUMNS = ("waktu", "identitas", "media", "catatan")
IDENTITY_RE = re.compile(r"R(?:0[1-9]|[1-9][0-9])")
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_MEDIA_ALIASES = {
    "foto_cetak": "foto_cetak",
    "foto cetak": "foto_cetak",
    "cetak": "foto_cetak",
    "layar_ponsel": "layar_ponsel",
    "layar ponsel": "layar_ponsel",
    "layar_hp": "layar_ponsel",
    "layar hp": "layar_ponsel",
}


class Sc02Error(ValueError):
    """Masukan/operasi SC-02 tidak valid; pesan tidak memuat kredensial."""


@dataclass(frozen=True)
class IdentitySummary:
    """Ringkasan lintasan satu pseudonim relawan."""

    identitas: str
    terdaftar: bool
    masuk: int
    keluar: int


@dataclass(frozen=True)
class LabelReport:
    """Hasil validasi ``labels.csv`` SC-02."""

    total_rows: int
    total_masuk: int
    total_keluar: int
    identities: tuple[IdentitySummary, ...]
    registered: int
    unregistered: int
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "lulus": self.passed,
            "baris": self.total_rows,
            "masuk": self.total_masuk,
            "keluar": self.total_keluar,
            "relawan": len(self.identities),
            "terdaftar": self.registered,
            "tidak_terdaftar": self.unregistered,
            "per_identitas": [asdict(item) for item in self.identities],
            "galat": list(self.errors),
            "peringatan": list(self.warnings),
        }


@dataclass(frozen=True)
class AttackReport:
    """Hasil validasi log serangan PAD SC-02."""

    total: int
    foto_cetak: int
    layar_ponsel: int
    identities: tuple[str, ...]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "lulus": self.passed,
            "total": self.total,
            "foto_cetak": self.foto_cetak,
            "layar_ponsel": self.layar_ponsel,
            "identitas": list(self.identities),
            "galat": list(self.errors),
            "peringatan": list(self.warnings),
        }


@dataclass(frozen=True)
class StreamStats:
    """Jumlah data dan blok yang diproses wadah terenkripsi."""

    plaintext_bytes: int
    chunks: int


@dataclass(frozen=True)
class RecordResult:
    """Hasil satu sesi perekaman terenkripsi."""

    path: Path
    manifest_path: Path
    plaintext_bytes: int
    chunks: int
    mulai: str
    selesai: str
    returncode: int
    interrupted: bool
    stderr: str

    @property
    def ok(self) -> bool:
        return self.plaintext_bytes > 0 and (self.interrupted or self.returncode == 0)


def _parse_csv_rows(
    text: str,
    *,
    required: Sequence[str],
    allowed: Sequence[str],
    name: str,
) -> list[tuple[int, dict[str, str]]]:
    reader = csv.DictReader(text.splitlines())
    raw_fields = reader.fieldnames or []
    if not raw_fields:
        raise Sc02Error(f"{name} kosong atau tanpa header")
    fields = [str(field).strip().lower() for field in raw_fields]
    if any(not field for field in fields):
        raise Sc02Error(f"{name} memuat nama kolom kosong")
    if len(fields) != len(set(fields)):
        raise Sc02Error(f"{name} memuat kolom ganda")
    missing = [field for field in required if field not in fields]
    if missing:
        raise Sc02Error(f"{name} tidak memuat kolom: {missing}")
    unknown = sorted(set(fields) - set(allowed))
    if unknown:
        raise Sc02Error(f"{name} memuat kolom tidak dikenal: {unknown}")

    rows: list[tuple[int, dict[str, str]]] = []
    for line, raw in enumerate(reader, start=2):
        if raw is None:
            continue
        if None in raw:
            raise Sc02Error(f"baris {line}: jumlah kolom melebihi header")
        normalized: dict[str, str] = {}
        for key, value in raw.items():
            if not isinstance(key, str):
                continue
            normalized[key.strip().lower()] = value.strip() if isinstance(value, str) else ""
        if not any(normalized.values()):
            continue
        rows.append((line, normalized))
    return rows


def _validate_timezone(raw: str | None, *, line: int) -> None:
    if raw is None or not raw.strip():
        return
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise Sc02Error(f"baris {line}: waktu tidak valid: {text!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise Sc02Error(f"baris {line}: waktu wajib memuat zona waktu (mis. +07:00)")


def _identity_sort_key(identitas: str) -> int:
    return int(identitas[1:])


def validate_labels_csv(text: str) -> LabelReport:
    """Validasi format dan kecukupan data ``labels.csv`` SC-02.

    Kesalahan struktur (kolom, waktu, arah, nilai ``terdaftar``) melempar
    :class:`Sc02Error`. Kekurangan cakupan (jumlah relawan, lintasan, proporsi
    tidak terdaftar) dikumpulkan di ``errors`` agar bisa ditampilkan sekaligus.
    """

    if not isinstance(text, str):
        raise Sc02Error("teks labels.csv harus berupa string")
    cleaned = text.removeprefix("\ufeff")
    raw_rows = _parse_csv_rows(
        cleaned,
        required=REQUIRED_LABEL_COLUMNS,
        allowed=REQUIRED_LABEL_COLUMNS,
        name="labels.csv",
    )
    for line, row in raw_rows:
        _validate_timezone(row.get("waktu"), line=line)
        identitas = row.get("identitas", "").strip()
        if not IDENTITY_RE.fullmatch(identitas):
            raise Sc02Error(f"baris {line}: identitas harus pseudonim R01..R99, bukan nama asli")
        if row.get("arah", "").strip().lower() not in {"masuk", "keluar"}:
            raise Sc02Error(f"baris {line}: arah harus masuk atau keluar")
        if row.get("terdaftar", "").strip().lower() not in {"ya", "tidak"}:
            raise Sc02Error(f"baris {line}: terdaftar harus ya atau tidak")

    try:
        records = parse_labels_csv(cleaned)
    except (TypeError, ValueError) as exc:
        raise Sc02Error(str(exc)) from exc
    if len(records) != len(raw_rows):
        raise Sc02Error("jumlah baris labels.csv tidak konsisten")

    errors: list[str] = []
    warnings: list[str] = []
    if not records:
        errors.append("labels.csv tidak memuat data lintasan")

    seen_rows: set[tuple[str, str, str]] = set()
    for record in records:
        key = (record.waktu, record.identitas, record.arah)
        if key in seen_rows:
            errors.append(f"baris ganda: {record.waktu} {record.identitas} {record.arah}")
        seen_rows.add(key)

    if any(records[index].waktu < records[index - 1].waktu for index in range(1, len(records))):
        warnings.append("urutan waktu tidak naik; urutkan agar mudah diperiksa")

    grouped: dict[str, list[Any]] = {}
    for record in records:
        grouped.setdefault(record.identitas, []).append(record)

    identities: list[IdentitySummary] = []
    for identitas in sorted(grouped, key=_identity_sort_key):
        items = grouped[identitas]
        flags = {bool(item.terdaftar) for item in items}
        if len(flags) > 1:
            errors.append(f"{identitas}: nilai terdaftar tidak konsisten")
        terdaftar = bool(items[0].terdaftar)
        masuk = sum(1 for item in items if item.arah == "masuk")
        keluar = sum(1 for item in items if item.arah == "keluar")
        identities.append(
            IdentitySummary(
                identitas=identitas,
                terdaftar=terdaftar,
                masuk=masuk,
                keluar=keluar,
            )
        )
        if masuk < MIN_LINTASAN_MASUK:
            errors.append(f"{identitas}: lintasan masuk {masuk} < {MIN_LINTASAN_MASUK}")
        if keluar < MIN_LINTASAN_KELUAR:
            errors.append(f"{identitas}: lintasan keluar {keluar} < {MIN_LINTASAN_KELUAR}")

    total_identities = len(identities)
    registered = sum(1 for item in identities if item.terdaftar)
    unregistered = total_identities - registered
    if total_identities < MIN_RELAWAN:
        errors.append(f"jumlah relawan {total_identities} < {MIN_RELAWAN}")
    if total_identities:
        minimum_unregistered = max(1, math.ceil(total_identities / 3))
        if unregistered < minimum_unregistered:
            errors.append(
                f"relawan tidak terdaftar {unregistered} < {minimum_unregistered} (target ±1/3)"
            )
        elif unregistered > math.ceil(total_identities * 2 / 3):
            warnings.append("lebih dari 2/3 relawan ditandai tidak terdaftar; periksa kembali")

    total_masuk = sum(1 for record in records if record.arah == "masuk")
    total_keluar = sum(1 for record in records if record.arah == "keluar")
    return LabelReport(
        total_rows=len(records),
        total_masuk=total_masuk,
        total_keluar=total_keluar,
        identities=tuple(identities),
        registered=registered,
        unregistered=unregistered,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def validate_labels_file(path: str | Path) -> LabelReport:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise Sc02Error(f"tidak dapat membaca labels.csv: {path}") from exc
    return validate_labels_csv(text)


def validate_attack_csv(text: str) -> AttackReport:
    """Validasi log serangan foto cetak/layar HP SC-02 (≥ 40 percobaan)."""

    if not isinstance(text, str):
        raise Sc02Error("teks log serangan harus berupa string")
    cleaned = text.removeprefix("\ufeff")
    rows = _parse_csv_rows(
        cleaned,
        required=REQUIRED_ATTACK_COLUMNS,
        allowed=ALLOWED_ATTACK_COLUMNS,
        name="log serangan",
    )
    errors: list[str] = []
    warnings: list[str] = []
    counts = {"foto_cetak": 0, "layar_ponsel": 0}
    identities: set[str] = set()
    seen: set[tuple[str, str, str]] = set()
    for line, row in rows:
        _validate_timezone(row.get("waktu"), line=line)
        identitas = row.get("identitas", "").strip()
        if not IDENTITY_RE.fullmatch(identitas):
            raise Sc02Error(f"baris {line}: identitas harus pseudonim R01..R99, bukan nama asli")
        media_key = row.get("media", "").strip().lower()
        media = _MEDIA_ALIASES.get(media_key)
        if media is None:
            raise Sc02Error(f"baris {line}: media harus foto_cetak atau layar_ponsel")
        waktu_raw = row.get("waktu", "").strip()
        if not waktu_raw:
            raise Sc02Error(f"baris {line}: waktu wajib diisi")
        try:
            waktu = format_timestamp(parse_timestamp(waktu_raw))
        except ValueError as exc:
            raise Sc02Error(f"baris {line}: waktu tidak valid: {waktu_raw!r}") from exc
        key = (waktu, identitas, media)
        if key in seen:
            errors.append(f"baris ganda: {waktu} {identitas} {media}")
        seen.add(key)
        counts[media] += 1
        identities.add(identitas)

    total = len(rows)
    if total < MIN_SERANGAN:
        errors.append(f"jumlah serangan {total} < {MIN_SERANGAN}")
    for media, jumlah in counts.items():
        if jumlah == 0:
            errors.append(f"media serangan {media} belum diuji")
    if all(value > 0 for value in counts.values()) and min(counts.values()) < 10:
        warnings.append(
            "salah satu media serangan < 10 percobaan; seimbangkan foto cetak dan layar HP"
        )
    return AttackReport(
        total=total,
        foto_cetak=counts["foto_cetak"],
        layar_ponsel=counts["layar_ponsel"],
        identities=tuple(sorted(identities, key=_identity_sort_key)),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def validate_attack_file(path: str | Path) -> AttackReport:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise Sc02Error(f"tidak dapat membaca log serangan: {path}") from exc
    return validate_attack_csv(text)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def ensure_outside_repo(path: str | Path, label: str = "berkas") -> Path:
    """Pastikan path berada di luar repo Git dan kembalikan path absolut."""

    target = Path(path).expanduser().resolve(strict=False)
    root = repo_root().resolve()
    if target == root or root in target.parents:
        raise Sc02Error(f"{label} harus berada di luar repo Git")
    return target


def _validate_key(key: bytes) -> None:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise Sc02Error("kunci AES-256 harus 32 byte")


def _validate_chunk_bytes(chunk_bytes: int) -> int:
    maximum = MAX_RECORD_BYTES - NONCE_BYTES - TAG_BYTES
    if (
        isinstance(chunk_bytes, bool)
        or not isinstance(chunk_bytes, int)
        or not 1 <= chunk_bytes <= maximum
    ):
        raise Sc02Error("ukuran blok tidak valid")
    return chunk_bytes


def _record_aad(index: int, *, eof: bool) -> bytes:
    marker = b"EOF" if eof else b"CHUNK"
    return CONTAINER_MAGIC + marker + index.to_bytes(8, "big")


class EncryptedWriter:
    """Tulis stream ke wadah ``.cgv`` dengan AES-256-GCM per blok."""

    def __init__(
        self,
        sink: BinaryIO,
        key: bytes,
        *,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    ) -> None:
        _validate_key(key)
        self.chunk_bytes = _validate_chunk_bytes(chunk_bytes)
        self._sink = sink
        self._key = key
        self._buffer = bytearray()
        self._index = 0
        self._chunks = 0
        self._plaintext_bytes = 0
        self._finished = False
        self._sink.write(CONTAINER_MAGIC)

    @property
    def chunks(self) -> int:
        return self._chunks

    @property
    def plaintext_bytes(self) -> int:
        return self._plaintext_bytes

    def write(self, data: bytes) -> None:
        if self._finished:
            raise Sc02Error("penulis terenkripsi sudah ditutup")
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data harus berupa byte")
        if not data:
            return
        self._buffer.extend(data)
        while len(self._buffer) >= self.chunk_bytes:
            block = bytes(self._buffer[: self.chunk_bytes])
            del self._buffer[: self.chunk_bytes]
            self._emit(block, eof=False)

    def _emit(self, block: bytes, *, eof: bool) -> None:
        blob = encrypt(block, self._key, aad=_record_aad(self._index, eof=eof))
        self._sink.write(struct.pack(">I", len(blob)))
        self._sink.write(blob)
        self._index += 1
        if not eof:
            self._chunks += 1
            self._plaintext_bytes += len(block)

    def finish(self) -> None:
        if self._finished:
            return
        if self._buffer:
            block = bytes(self._buffer)
            self._buffer.clear()
            self._emit(block, eof=False)
        self._emit(b"", eof=True)
        self._sink.flush()
        self._finished = True


def encrypt_stream(
    source: BinaryIO,
    sink: BinaryIO,
    key: bytes,
    *,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> StreamStats:
    writer = EncryptedWriter(sink, key, chunk_bytes=chunk_bytes)
    while True:
        block = source.read(chunk_bytes)
        if not block:
            break
        writer.write(block)
    writer.finish()
    return StreamStats(plaintext_bytes=writer.plaintext_bytes, chunks=writer.chunks)


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    parts = bytearray()
    while len(parts) < size:
        chunk = stream.read(size - len(parts))
        if not chunk:
            break
        parts.extend(chunk)
    return bytes(parts)


def _decrypt_record(blob: bytes, key: bytes, index: int) -> bytes | None:
    try:
        return decrypt(blob, key, aad=_record_aad(index, eof=False))
    except InvalidTag:
        pass
    try:
        eof_plain = decrypt(blob, key, aad=_record_aad(index, eof=True))
    except InvalidTag as exc:
        raise Sc02Error("gagal mendekripsi: kunci salah atau berkas rusak/diubah") from exc
    if eof_plain != b"":
        raise Sc02Error("penanda akhir terenkripsi tidak valid")
    return None


def decrypt_stream(
    source: BinaryIO,
    sink: BinaryIO,
    key: bytes,
) -> StreamStats:
    _validate_key(key)
    magic = _read_exact(source, len(CONTAINER_MAGIC))
    if magic != CONTAINER_MAGIC:
        raise Sc02Error("bukan berkas rekaman .cgv SC-02")
    index = 0
    total = 0
    while True:
        header = _read_exact(source, 4)
        if not header:
            raise Sc02Error("berkas terpotong: penanda akhir tidak ditemukan")
        if len(header) != 4:
            raise Sc02Error("berkas terpotong pada header blok")
        (length,) = struct.unpack(">I", header)
        if length < NONCE_BYTES + TAG_BYTES or length > MAX_RECORD_BYTES:
            raise Sc02Error("panjang blok terenkripsi tidak valid")
        blob = _read_exact(source, length)
        if len(blob) != length:
            raise Sc02Error("berkas terpotong pada isi blok")
        plaintext = _decrypt_record(blob, key, index)
        if plaintext is None:
            break
        sink.write(plaintext)
        total += len(plaintext)
        index += 1
    if source.read(1):
        raise Sc02Error("berkas memuat data setelah penanda akhir")
    return StreamStats(plaintext_bytes=total, chunks=index)


def _make_temp(parent: Path, prefix: str) -> Path:
    descriptor, name = tempfile.mkstemp(dir=parent, prefix=prefix)
    os.close(descriptor)
    return Path(name)


def create_key_file(path: str | Path, *, overwrite: bool = False) -> Path:
    target = ensure_outside_repo(path, "berkas kunci")
    if target.exists() and not overwrite:
        raise Sc02Error("berkas kunci sudah ada; jangan menimpa kunci yang dipakai rekaman")
    if target.is_dir():
        raise Sc02Error("path kunci adalah direktori")
    save_key(target, generate_key())
    return target


def load_sc02_key(path: str | Path) -> bytes:
    target = ensure_outside_repo(path, "berkas kunci")
    try:
        return load_key(target)
    except (OSError, ValueError) as exc:
        raise Sc02Error("kunci tidak ditemukan atau bukan 32 byte") from exc


def encrypt_file(
    in_path: str | Path,
    out_path: str | Path,
    key: bytes,
    *,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    overwrite: bool = False,
) -> StreamStats:
    source_path = ensure_outside_repo(in_path, "berkas masukan")
    target_path = ensure_outside_repo(out_path, "berkas terenkripsi")
    if not source_path.is_file():
        raise Sc02Error("berkas masukan tidak ditemukan")
    if target_path.exists() and not overwrite:
        raise Sc02Error("berkas tujuan sudah ada; gunakan --force untuk menimpa")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _make_temp(target_path.parent, f".{target_path.name}.tmp-")
    try:
        with source_path.open("rb") as source, temp_path.open("wb") as sink:
            stats = encrypt_stream(source, sink, key, chunk_bytes=chunk_bytes)
        os.replace(temp_path, target_path)
    except BaseException:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        raise
    return stats


def decrypt_file(
    in_path: str | Path,
    out_path: str | Path,
    key: bytes,
    *,
    overwrite: bool = False,
) -> StreamStats:
    source_path = ensure_outside_repo(in_path, "berkas terenkripsi")
    target_path = ensure_outside_repo(out_path, "berkas plaintext")
    if not source_path.is_file():
        raise Sc02Error("berkas terenkripsi tidak ditemukan")
    if target_path.exists() and not overwrite:
        raise Sc02Error("berkas tujuan sudah ada; gunakan --force untuk menimpa")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _make_temp(target_path.parent, f".{target_path.name}.tmp-")
    try:
        with source_path.open("rb") as source, temp_path.open("wb") as sink:
            stats = decrypt_stream(source, sink, key)
        os.replace(temp_path, target_path)
    except BaseException:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        raise
    return stats


def resolve_rtsp_source(
    spec: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Ambil URL RTSP dari literal atau ``env:NAMA`` tanpa mencetak nilainya."""

    if not isinstance(spec, str) or not spec.strip():
        raise Sc02Error("sumber RTSP wajib diisi")
    raw = spec.strip()
    if raw.startswith("env:"):
        name = raw[4:].strip()
        if not ENV_NAME_RE.fullmatch(name):
            raise Sc02Error("nama variabel lingkungan sumber tidak valid")
        env = os.environ if environ is None else environ
        value = env.get(name)
        if value is None or not value.strip():
            raise Sc02Error(f"variabel lingkungan {name} belum diisi")
        raw = value.strip()
    if any(char in raw for char in "\r\n\x00"):
        raise Sc02Error("sumber RTSP tidak valid")
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError as exc:
        raise Sc02Error("sumber RTSP tidak valid") from exc
    if parts.scheme.lower() not in {"rtsp", "rtsps"} or not parts.hostname:
        raise Sc02Error("sumber harus URL rtsp:// atau rtsps://")
    return raw


def build_record_command(
    source: str,
    *,
    ffmpeg: str = "ffmpeg",
    duration_s: float | None = None,
) -> list[str]:
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-rtsp_transport",
        "tcp",
        "-i",
        source,
    ]
    if duration_s is not None:
        if (
            isinstance(duration_s, bool)
            or not isinstance(duration_s, (int, float))
            or not math.isfinite(duration_s)
            or duration_s <= 0
        ):
            raise Sc02Error("durasi harus angka > 0")
        command.extend(["-t", f"{float(duration_s):.3f}"])
    command.extend(["-map", "0:v:0", "-an", "-c:v", "copy", "-f", "mpegts", "pipe:1"])
    return command


def _source_secrets(source: str) -> tuple[str, ...]:
    parts = urlsplit(source)
    values = [source]
    for item in (parts.username, parts.password):
        if item:
            values.append(item)
            values.append(unquote(item))
    return tuple(dict.fromkeys(value for value in values if value))


def _drain_stderr(
    stream: BinaryIO | None,
    lines: list[str],
    secrets: Sequence[str],
) -> None:
    if stream is None:
        return
    try:
        for raw in iter(stream.readline, b""):
            if not raw:
                continue
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
            lines.append(redact_text(text.rstrip("\n"), secrets=secrets))
    finally:
        stream.close()


def _process_read(stream: BinaryIO, size: int) -> bytes:
    read1 = getattr(stream, "read1", None)
    if callable(read1):
        data: bytes = read1(size)
        return data
    return stream.read(size)


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3.0)


def _write_manifest(path: Path, payload: Mapping[str, object]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
    finally:
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)


def record_rtsp_encrypted(
    source_spec: str,
    out_path: str | Path,
    key: bytes,
    *,
    ffmpeg: str = "ffmpeg",
    duration_s: float | None = None,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    catatan: str = "",
    overwrite: bool = False,
    environ: Mapping[str, str] | None = None,
    spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
) -> RecordResult:
    """Rekam RTSP tanpa audio langsung ke wadah ``.cgv`` terenkripsi."""

    _validate_key(key)
    _validate_chunk_bytes(chunk_bytes)
    source = resolve_rtsp_source(source_spec, environ=environ)
    target = ensure_outside_repo(out_path, "rekaman terenkripsi")
    manifest_path = ensure_outside_repo(
        Path(f"{target}.json"),
        "manifest rekaman",
    )
    if target.exists() and not overwrite:
        raise Sc02Error("berkas rekaman sudah ada; gunakan --force untuk menimpa")
    if manifest_path.exists() and not overwrite:
        raise Sc02Error("manifest rekaman sudah ada; gunakan --force untuk menimpa")
    target.parent.mkdir(parents=True, exist_ok=True)

    command = build_record_command(source, ffmpeg=ffmpeg, duration_s=duration_s)
    mulai = format_timestamp(now_wib())
    process = spawn(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stderr_lines: list[str] = []
    stderr_thread = threading.Thread(
        target=_drain_stderr,
        args=(process.stderr, stderr_lines, _source_secrets(source)),
        daemon=True,
    )
    stderr_thread.start()

    temp_path = _make_temp(target.parent, f".{target.name}.tmp-")
    interrupted = False
    stats = StreamStats(plaintext_bytes=0, chunks=0)
    writer_error: BaseException | None = None
    try:
        assert process.stdout is not None
        with temp_path.open("wb") as sink:
            writer = EncryptedWriter(sink, key, chunk_bytes=chunk_bytes)
            try:
                while True:
                    chunk = _process_read(process.stdout, chunk_bytes)
                    if not chunk:
                        break
                    writer.write(chunk)
            except KeyboardInterrupt:
                interrupted = True
                _stop_process(process)
            writer.finish()
            stats = StreamStats(
                plaintext_bytes=writer.plaintext_bytes,
                chunks=writer.chunks,
            )
    except BaseException as exc:
        writer_error = exc
        if process.poll() is None:
            _stop_process(process)
    finally:
        stderr_thread.join(timeout=2.0)

    if writer_error is not None:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        if isinstance(writer_error, (Sc02Error, OSError)):
            raise writer_error
        raise Sc02Error("perekaman gagal") from writer_error

    if interrupted:
        returncode = process.returncode if process.returncode is not None else process.poll()
    else:
        try:
            returncode = process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            _stop_process(process)
            returncode = process.returncode if process.returncode is not None else process.poll()
    if returncode is None:
        returncode = -1
    selesai = format_timestamp(now_wib())
    diagnostic = "\n".join(line for line in stderr_lines if line).strip()

    if stats.plaintext_bytes == 0:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        detail = f": {diagnostic}" if diagnostic else ""
        raise Sc02Error(f"ffmpeg tidak menghasilkan data video{detail}")

    os.replace(temp_path, target)
    manifest = {
        "versi": 1,
        "rekaman": target.name,
        "mulai": mulai,
        "selesai": selesai,
        "sumber": sanitize_rtsp_url(source),
        "format": "mpegts",
        "catatan": catatan.strip(),
        "verifikasi_manusia": "belum",
    }
    _write_manifest(manifest_path, manifest)
    return RecordResult(
        path=target,
        manifest_path=manifest_path,
        plaintext_bytes=stats.plaintext_bytes,
        chunks=stats.chunks,
        mulai=mulai,
        selesai=selesai,
        returncode=int(returncode),
        interrupted=interrupted,
        stderr=diagnostic,
    )


__all__ = [
    "ALLOWED_ATTACK_COLUMNS",
    "CONTAINER_MAGIC",
    "DEFAULT_CHUNK_BYTES",
    "IDENTITY_RE",
    "MAX_RECORD_BYTES",
    "MIN_LINTASAN_KELUAR",
    "MIN_LINTASAN_MASUK",
    "MIN_RELAWAN",
    "MIN_SERANGAN",
    "REQUIRED_ATTACK_COLUMNS",
    "REQUIRED_LABEL_COLUMNS",
    "AttackReport",
    "EncryptedWriter",
    "IdentitySummary",
    "LabelReport",
    "RecordResult",
    "Sc02Error",
    "StreamStats",
    "build_record_command",
    "create_key_file",
    "decrypt_file",
    "decrypt_stream",
    "encrypt_file",
    "encrypt_stream",
    "ensure_outside_repo",
    "load_sc02_key",
    "record_rtsp_encrypted",
    "repo_root",
    "resolve_rtsp_source",
    "validate_attack_csv",
    "validate_attack_file",
    "validate_labels_csv",
    "validate_labels_file",
]
