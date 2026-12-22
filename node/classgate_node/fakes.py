"""Implementasi palsu antarmuka ST untuk pengujian modul lain.

Pemilik: ST — ST-04.
Rujukan: SSOT §8.5.

Semua data hanya di RAM. Payload tetap divalidasi dengan model kontrak supaya
uji SC gagal lebih awal bila bentuk event salah.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
from classgate_common.events import PAYLOAD_MODELS, EventType
from classgate_common.timeutil import parse_timestamp


class FakeEmitter:
    """``Emitter`` yang mencatat event di daftar ``events``."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, type: str, payload: dict[str, Any]) -> str:
        clean = PAYLOAD_MODELS[EventType(type)].model_validate(payload).model_dump(mode="json")
        self.events.append((type, clean))
        return f"{len(self.events):026d}"


class FakeTemplateStore:
    """``TemplateStore`` di RAM; ``roster`` memetakan siswa ke kelas."""

    def __init__(self, roster: Mapping[str, str] | None = None) -> None:
        self.roster = dict(roster or {})
        self.templates: dict[str, np.ndarray] = {}
        self.deleted: list[tuple[str, str]] = []

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]:
        return {
            siswa_id: vectors.copy()
            for siswa_id, vectors in self.templates.items()
            if self.roster.get(siswa_id) == kelas_id
        }

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None:
        self.templates[siswa_id] = np.asarray(vectors, dtype=np.float32).copy()

    def delete(self, siswa_id: str, alasan: str) -> None:
        self.templates.pop(siswa_id, None)
        self.deleted.append((siswa_id, alasan))


class FakeIndicator:
    """``Indicator`` yang mencatat perintah lampu."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, int]] = []

    def show(self, color: str, ms: int = 1500) -> None:
        self.shown.append((color, ms))


class FakeRuntimeContext:
    """``RuntimeContext`` dari dict konfigurasi statis."""

    def __init__(
        self,
        *,
        sessions: list[dict[str, Any]] | None = None,
        params: Mapping[str, float | int | str] | None = None,
        profile: Mapping[str, Any] | None = None,
    ) -> None:
        self.sessions = sessions or []
        self.params = dict(params or {})
        self.profile = dict(profile or {})

    def active_session(self, ts: str) -> dict[str, Any] | None:
        moment = parse_timestamp(ts)
        for session in self.sessions:
            if parse_timestamp(session["mulai"]) <= moment < parse_timestamp(session["selesai"]):
                return dict(session)
        return None

    def param(self, key: str) -> float | int | str:
        return self.params[key]

    def placement_profile(self) -> dict[str, Any]:
        return dict(self.profile)


__all__ = ["FakeEmitter", "FakeIndicator", "FakeRuntimeContext", "FakeTemplateStore"]
