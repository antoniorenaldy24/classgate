"""Registri dan pengunduh model ONNX ClassGate (SC-17).

Pemilik: SC — Hersanda Muhammad Alfarizi.
Rujukan: SSOT §6, §15, §16.6; TASKS.md SC-17.

Manifest ``models/manifest.yaml`` mencatat model kandidat beserta versi,
``model_version`` runtime, nama berkas lokal, ``sha256``, lisensi, dan sumber
unduh resmi. Bobot model tidak pernah di-commit; ``make models`` mengunduh
berkas ke ``models/`` (sudah diabaikan Git) lalu memverifikasi hash sebelum
menulis berkas akhir secara atomik.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

DEFAULT_MANIFEST = Path("models/manifest.yaml")
DEFAULT_DEST = Path("models")

_REQUIRED_FIELDS = frozenset(
    {
        "nama",
        "versi",
        "peran",
        "model_version",
        "berkas",
        "sha256",
        "lisensi",
        "sumber_unduh",
    }
)
_OPTIONAL_FIELDS = frozenset({"arsip_anggota", "sha256_arsip", "status", "catatan"})
_ALLOWED_STATUS = frozenset({"kandidat", "uji", "terkunci"})
_ALLOWED_FIELDS = _REQUIRED_FIELDS | _OPTIONAL_FIELDS
_ALLOWED_ROLES = frozenset({"detector", "recognizer", "pad"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_SIZE = 1024 * 1024


class ModelRegistryError(ValueError):
    """Manifest model tidak valid atau unduhan gagal diverifikasi."""


@dataclass(frozen=True)
class ModelEntry:
    """Satu entri model di ``models/manifest.yaml``."""

    nama: str
    versi: str
    peran: str
    model_version: str
    berkas: str
    sha256: str
    lisensi: str
    sumber_unduh: str
    arsip_anggota: str | None = None
    sha256_arsip: str | None = None
    status: str = "kandidat"
    catatan: str | None = None

    def target_path(self, dest_dir: Path = DEFAULT_DEST) -> Path:
        return dest_dir / self.berkas


@dataclass(frozen=True)
class FetchResult:
    """Hasil satu operasi unduh/verifikasi model."""

    nama: str
    berkas: str
    path: Path
    status: str
    sha256: str


Opener = Callable[[str], Any]


def _require_text(item: Mapping[str, object], key: str, index: int) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: field '{key}' harus teks tidak kosong"
        )
    return value.strip()


def _optional_text(item: Mapping[str, object], key: str, index: int) -> str | None:
    if key not in item:
        return None
    value = item[key]
    if not isinstance(value, str) or not value.strip():
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: field '{key}' harus teks tidak kosong"
        )
    return value.strip()


def _validate_sha256(value: str, field: str, index: int) -> str:
    if not _SHA256_RE.fullmatch(value):
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: '{field}' harus 64 karakter hex huruf kecil"
        )
    return value


def _validate_berkas(value: str, index: int) -> str:
    if (
        "/" in value
        or "\\" in value
        or ":" in value
        or value in {".", ".."}
        or value.startswith(".")
        or not value.endswith(".onnx")
        or len(value) <= len(".onnx")
        or Path(value).name != value
    ):
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'berkas' harus nama berkas .onnx tanpa direktori"
        )
    return value


def _validate_url(value: str, index: int) -> str:
    if any(character.isspace() for character in value):
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'sumber_unduh' tidak boleh memuat spasi"
        )
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ModelRegistryError(f"entri model ke-{index + 1}: 'sumber_unduh' tidak valid") from exc
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'sumber_unduh' harus URL HTTPS absolut"
        )
    if parsed.username is not None or parsed.password is not None:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'sumber_unduh' tidak boleh memuat kredensial"
        )
    return value


def _validate_zip_member(value: str, index: int) -> str:
    if value.startswith("/") or "\\" in value:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'arsip_anggota' harus path relatif di dalam arsip"
        )
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'arsip_anggota' harus path relatif di dalam arsip"
        )
    return value


def _validate_role(value: str, index: int) -> str:
    if value not in _ALLOWED_ROLES:
        allowed = ", ".join(sorted(_ALLOWED_ROLES))
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'peran' harus salah satu dari {allowed}"
        )
    return value


def _parse_entry(item: object, index: int) -> ModelEntry:
    if not isinstance(item, Mapping):
        raise ModelRegistryError(f"entri model ke-{index + 1}: harus berupa mapping")
    unknown = sorted(set(item) - _ALLOWED_FIELDS)
    if unknown:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: field tidak dikenal: {', '.join(unknown)}"
        )
    missing = sorted(_REQUIRED_FIELDS - set(item))
    if missing:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: field wajib hilang: {', '.join(missing)}"
        )

    nama = _require_text(item, "nama", index)
    versi = _require_text(item, "versi", index)
    peran = _validate_role(_require_text(item, "peran", index), index)
    model_version = _require_text(item, "model_version", index)
    berkas = _validate_berkas(_require_text(item, "berkas", index), index)
    sha256 = _validate_sha256(_require_text(item, "sha256", index), "sha256", index)
    lisensi = _require_text(item, "lisensi", index)
    sumber_unduh = _validate_url(_require_text(item, "sumber_unduh", index), index)

    arsip_anggota = _optional_text(item, "arsip_anggota", index)
    sha256_arsip = _optional_text(item, "sha256_arsip", index)
    if arsip_anggota is not None:
        arsip_anggota = _validate_zip_member(arsip_anggota, index)
        if sha256_arsip is None:
            raise ModelRegistryError(
                f"entri model ke-{index + 1}: 'arsip_anggota' membutuhkan 'sha256_arsip'"
            )
    if sha256_arsip is not None:
        if arsip_anggota is None:
            raise ModelRegistryError(
                f"entri model ke-{index + 1}: 'sha256_arsip' membutuhkan 'arsip_anggota'"
            )
        sha256_arsip = _validate_sha256(sha256_arsip, "sha256_arsip", index)

    status = _optional_text(item, "status", index) or "kandidat"
    if status not in _ALLOWED_STATUS:
        raise ModelRegistryError(
            f"entri model ke-{index + 1}: 'status' harus salah satu dari "
            + ", ".join(sorted(_ALLOWED_STATUS))
        )

    return ModelEntry(
        nama=nama,
        versi=versi,
        peran=peran,
        model_version=model_version,
        berkas=berkas,
        sha256=sha256,
        lisensi=lisensi,
        sumber_unduh=sumber_unduh,
        arsip_anggota=arsip_anggota,
        sha256_arsip=sha256_arsip,
        status=status,
        catatan=_optional_text(item, "catatan", index),
    )


def load_manifest(path: Path = DEFAULT_MANIFEST) -> tuple[ModelEntry, ...]:
    """Baca dan validasi ``models/manifest.yaml``."""

    text = path.read_text(encoding="utf-8")
    try:
        payload = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ModelRegistryError(f"manifest YAML tidak valid: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise ModelRegistryError("manifest harus berupa mapping dengan kunci 'models'")
    if "models" not in payload:
        raise ModelRegistryError("manifest tidak memiliki kunci 'models'")
    raw_models = payload["models"]
    if not isinstance(raw_models, Sequence) or isinstance(raw_models, (str, bytes)):
        raise ModelRegistryError("'models' harus berupa daftar")
    if not raw_models:
        raise ModelRegistryError("manifest tidak memuat model")

    entries: list[ModelEntry] = []
    seen_names: set[str] = set()
    seen_versions: set[str] = set()
    seen_files: set[str] = set()
    seen_chosen: set[tuple[str, str]] = set()
    for index, item in enumerate(raw_models):
        entry = _parse_entry(item, index)
        if entry.nama in seen_names:
            raise ModelRegistryError(f"nama model duplikat: {entry.nama}")
        if entry.model_version in seen_versions:
            raise ModelRegistryError(f"model_version duplikat: {entry.model_version}")
        if entry.berkas in seen_files:
            raise ModelRegistryError(f"berkas model duplikat: {entry.berkas}")
        if entry.status != "kandidat":
            if (entry.peran, entry.status) in seen_chosen:
                raise ModelRegistryError(f"dua model {entry.peran} berstatus {entry.status}")
            seen_chosen.add((entry.peran, entry.status))
        seen_names.add(entry.nama)
        seen_versions.add(entry.model_version)
        seen_files.add(entry.berkas)
        entries.append(entry)
    return tuple(entries)


def filter_entries(
    entries: Sequence[ModelEntry], names: Sequence[str] | None = None
) -> tuple[ModelEntry, ...]:
    """Pilih model berdasarkan nama; kosong berarti semua model."""

    if not names:
        return tuple(entries)
    selected = set(names)
    known = {entry.nama for entry in entries}
    unknown = sorted(selected - known)
    if unknown:
        raise ModelRegistryError(f"model tidak dikenal: {', '.join(unknown)}")
    return tuple(entry for entry in entries if entry.nama in selected)


def sha256_file(path: Path) -> str:
    """Hitung SHA-256 berkas dengan pembacaan bertahap."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _default_opener(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "classgate-models/1.0"})
    return urllib.request.urlopen(request, timeout=60)


def _new_temp_path(dest_dir: Path, prefix: str) -> Path:
    fd, raw_path = tempfile.mkstemp(prefix=f".{prefix}.", suffix=".tmp", dir=dest_dir)
    os.close(fd)
    return Path(raw_path)


def _copy_response(response: Any, target: Path) -> str:
    digest = hashlib.sha256()
    try:
        with target.open("wb") as handle:
            while chunk := response.read(_CHUNK_SIZE):
                digest.update(chunk)
                handle.write(chunk)
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()
    return digest.hexdigest()


def _download_to_temp(url: str, target: Path, opener: Opener) -> str:
    response = opener(url)
    return _copy_response(response, target)


def _materialize(entry: ModelEntry, dest_temp: Path, opener: Opener) -> None:
    if entry.arsip_anggota is None:
        actual = _download_to_temp(entry.sumber_unduh, dest_temp, opener)
        if actual != entry.sha256:
            raise ModelRegistryError(
                f"sha256 tidak cocok untuk {entry.nama}: "
                f"diharapkan {entry.sha256}, didapat {actual}"
            )
        return

    archive_temp = _new_temp_path(dest_temp.parent, f"{entry.berkas}.arsip")
    try:
        archive_digest = _download_to_temp(entry.sumber_unduh, archive_temp, opener)
        if archive_digest != entry.sha256_arsip:
            raise ModelRegistryError(
                f"sha256 arsip tidak cocok untuk {entry.nama}: "
                f"diharapkan {entry.sha256_arsip}, didapat {archive_digest}"
            )
        try:
            with zipfile.ZipFile(archive_temp) as archive:
                try:
                    info = archive.getinfo(entry.arsip_anggota)
                except KeyError as exc:
                    raise ModelRegistryError(
                        f"anggota arsip '{entry.arsip_anggota}' tidak ditemukan untuk {entry.nama}"
                    ) from exc
                if info.is_dir():
                    raise ModelRegistryError(
                        f"anggota arsip '{entry.arsip_anggota}' untuk {entry.nama} adalah direktori"
                    )
                with archive.open(info) as member, dest_temp.open("wb") as out:
                    digest = hashlib.sha256()
                    while chunk := member.read(_CHUNK_SIZE):
                        digest.update(chunk)
                        out.write(chunk)
        except zipfile.BadZipFile as exc:
            raise ModelRegistryError(f"arsip model {entry.nama} rusak atau bukan zip") from exc
        actual = digest.hexdigest()
        if actual != entry.sha256:
            raise ModelRegistryError(
                f"sha256 tidak cocok untuk {entry.nama}: "
                f"diharapkan {entry.sha256}, didapat {actual}"
            )
    finally:
        archive_temp.unlink(missing_ok=True)


def fetch_models(
    entries: Sequence[ModelEntry],
    dest_dir: Path = DEFAULT_DEST,
    *,
    force: bool = False,
    opener: Opener | None = None,
) -> list[FetchResult]:
    """Unduh semua model ke ``dest_dir`` dan verifikasi SHA-256.

    Berkas yang sudah ada dan cocok dilewati kecuali ``force=True``. Berkas
    ditulis ke berkas sementara di direktori tujuan lalu dipindahkan atomik
    setelah hash cocok; kegagalan tidak meninggalkan berkas parsial.
    """

    dest_dir.mkdir(parents=True, exist_ok=True)
    active_opener = opener if opener is not None else _default_opener
    results: list[FetchResult] = []
    for entry in entries:
        target = entry.target_path(dest_dir)
        if target.exists() and not target.is_file():
            raise ModelRegistryError(f"tujuan model bukan berkas biasa: {target}")
        if not force and target.is_file() and sha256_file(target) == entry.sha256:
            results.append(
                FetchResult(
                    nama=entry.nama,
                    berkas=entry.berkas,
                    path=target,
                    status="sudah-ada",
                    sha256=entry.sha256,
                )
            )
            continue

        temp_path = _new_temp_path(dest_dir, entry.berkas)
        try:
            _materialize(entry, temp_path, active_opener)
            os.chmod(temp_path, 0o644)
            os.replace(temp_path, target)
        finally:
            temp_path.unlink(missing_ok=True)
        results.append(
            FetchResult(
                nama=entry.nama,
                berkas=entry.berkas,
                path=target,
                status="diunduh",
                sha256=entry.sha256,
            )
        )
    return results
