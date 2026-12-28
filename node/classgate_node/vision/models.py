"""Muat tiga model node dari ``models/manifest.yaml``.

Pemilik: ST — ST-18 (isi manifest milik SC-17).
Rujukan: SSOT §7; models/manifest.yaml.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

from classgate_node.interfaces import FaceDetector, PresentationAttackDetector, Recognizer

from .detector import create_detector
from .pad import MiniFASNetPad
from .recognize import create_recognizer

ROLES: Final = ("detector", "recognizer", "pad")
LOCKED: Final = "terkunci"
TRIAL: Final = "uji"


class ModelsUnavailable(Exception):
    """Model belum lengkap atau berkasnya tidak cocok dengan manifest."""


@dataclass(frozen=True)
class VisionModels:
    """Model yang dipakai bersama oleh pipeline dan enrolmen."""

    detector: FaceDetector
    recognizer: Recognizer
    pad: PresentationAttackDetector


def _entry_path(root: Path, entry: Mapping[str, Any]) -> Path:
    name = str(entry.get("berkas") or "")
    if not name or Path(name).name != name:
        raise ModelsUnavailable("manifest model memuat nama berkas yang tidak valid")
    path = root / name
    if not path.is_file():
        raise ModelsUnavailable(f"berkas model {name} belum ada")
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != str(entry.get("sha256") or "").lower():
        raise ModelsUnavailable(f"sha256 model {name} tidak cocok dengan manifest")
    return path


def load_models(manifest: str | Path, *, tau_pad: float, allow_trial: bool = False) -> VisionModels:
    """Muat detector, recognizer, dan PAD; ``ModelsUnavailable`` bila belum lengkap.

    Manifest memuat beberapa kandidat per peran. Node hanya memakai yang berstatus
    ``terkunci``; ``allow_trial`` (alat uji lab) juga menerima ``uji``, supaya wajah
    siswa tidak pernah didaftarkan dengan model yang masih bisa berubah.
    """

    path = Path(manifest)
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ModelsUnavailable("manifest model tidak dapat dibaca") from exc
    entries: dict[str, Mapping[str, Any]] = {}
    for entry in document.get("models") or []:
        if not isinstance(entry, Mapping) or entry.get("peran") not in ROLES:
            continue
        role, status = str(entry["peran"]), entry.get("status")
        if status != LOCKED and not (allow_trial and status == TRIAL):
            continue
        current = entries.get(role)
        if current is not None and current.get("status") == status:
            raise ModelsUnavailable(f"manifest memuat dua model {role} berstatus {status}")
        if current is None or status == LOCKED:
            entries[role] = entry
    missing = [role for role in ROLES if role not in entries]
    if missing:
        raise ModelsUnavailable("model belum dikunci di manifest: " + ", ".join(missing))
    paths = {role: _entry_path(path.parent, entry) for role, entry in entries.items()}
    try:
        return VisionModels(
            detector=create_detector(
                str(entries["detector"]["nama"]), model_path=paths["detector"]
            ),
            recognizer=create_recognizer(str(entries["recognizer"]["nama"]), paths["recognizer"]),
            pad=MiniFASNetPad(
                paths["pad"],
                tau_pad=tau_pad,
                model_version=str(
                    entries["pad"].get("model_version") or entries["pad"].get("versi") or ""
                ),
            ),
        )
    except Exception as exc:
        raise ModelsUnavailable(f"model gagal dimuat: {type(exc).__name__}") from exc


__all__ = ["ModelsUnavailable", "VisionModels", "load_models"]
