"""Penanganan perintah ``PQT_START``/``PQT_STOP`` di node (SC-13).

Node runner penuh (ST-18) belum tersedia; modul ini menyediakan pengendali
mandiri yang dapat dipanggil dispatcher ConfigSync nanti. Sesi PQT hanya
menyimpan ringkasan observasi di RAM (tanpa citra) dan menghasilkan metrik
lewat :func:`classgate_node.pqt.metrics.evaluate_scenario`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..vision.decide import TrackDecision
from .metrics import evaluate_pqt, evaluate_scenario
from .types import (
    COMMAND_PQT_START,
    COMMAND_PQT_STOP,
    PadAttempt,
    PqtError,
    PqtEvaluation,
    Scenario,
    ScenarioResult,
    TrackObservation,
    normalize_scenario,
)


@dataclass(frozen=True)
class PqtCommand:
    """Perintah ConfigSync PQT yang sudah divalidasi."""

    tipe: str
    skenario: Scenario | None = None
    args: Mapping[str, object] = field(default_factory=dict)


def parse_pqt_command(command: object) -> PqtCommand:
    """Validasi dan parse perintah ``PQT_START`` atau ``PQT_STOP``."""

    if not isinstance(command, Mapping):
        raise TypeError("perintah harus berupa mapping")
    command_type = command.get("type")
    if not isinstance(command_type, str) or not command_type.strip():
        raise PqtError("perintah harus memiliki type berupa teks")
    tipe = command_type.strip()
    if tipe not in {COMMAND_PQT_START, COMMAND_PQT_STOP}:
        raise PqtError(f"perintah bukan PQT_START/PQT_STOP: {command_type!r}")
    raw_args = command.get("args")
    if tipe == COMMAND_PQT_START:
        if not isinstance(raw_args, Mapping):
            raise PqtError("perintah PQT_START harus memiliki args berupa mapping")
        allowed = {"skenario"}
        extra = set(raw_args) - allowed
        if extra:
            raise PqtError(f"args PQT_START memuat kunci tidak dikenal: {sorted(extra)}")
        if "skenario" not in raw_args:
            raise PqtError("perintah PQT_START harus memuat args.skenario")
        scenario = normalize_scenario(raw_args["skenario"])
        return PqtCommand(tipe=tipe, skenario=scenario, args=dict(raw_args))
    if raw_args is None:
        return PqtCommand(tipe=tipe, args={})
    if not isinstance(raw_args, Mapping):
        raise PqtError("args PQT_STOP harus berupa mapping atau tidak ada")
    return PqtCommand(tipe=tipe, args=dict(raw_args))


class PqtSession:
    """Satu sesi pengumpulan observasi untuk satu skenario PQT."""

    def __init__(self, skenario: Scenario | str) -> None:
        self.skenario = normalize_scenario(skenario)
        self._tracks: list[TrackObservation] = []
        self._pad_attempts: list[PadAttempt] = []
        self._result: ScenarioResult | None = None
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def jumlah_track(self) -> int:
        return len(self._tracks)

    @property
    def jumlah_percobaan_pad(self) -> int:
        return len(self._pad_attempts)

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("sesi PQT sudah selesai")

    def observe_track(self, observation: TrackObservation) -> None:
        """Tambahkan satu ringkasan lintasan ke sesi aktif."""

        self._ensure_open()
        if not isinstance(observation, TrackObservation):
            raise TypeError("observation harus berupa TrackObservation")
        if self.skenario is Scenario.S7:
            raise PqtError("S7 hanya menerima observasi PAD (observe_pad), bukan track")
        self._tracks.append(observation)
        self._result = None

    def observe_pad(self, attempt: PadAttempt) -> None:
        """Tambahkan satu percobaan PAD (hanya skenario S7)."""

        self._ensure_open()
        if self.skenario is not Scenario.S7:
            raise PqtError("observasi PAD hanya berlaku untuk skenario S7")
        if not isinstance(attempt, PadAttempt):
            raise TypeError("attempt harus berupa PadAttempt")
        self._pad_attempts.append(attempt)
        self._result = None

    def result(self) -> ScenarioResult:
        """Hitung hasil sesi saat ini tanpa menutup sesi."""

        if self._result is None:
            self._result = evaluate_scenario(
                self.skenario,
                tracks=tuple(self._tracks),
                pad_attempts=tuple(self._pad_attempts),
            )
        return self._result

    def finish(self) -> ScenarioResult:
        """Tutup sesi dan kembalikan hasil akhirnya."""

        self._ensure_open()
        result = self.result()
        self._closed = True
        return result


class PqtMode:
    """Pengendali perintah PQT untuk node; menyimpan hasil per skenario di RAM."""

    def __init__(self) -> None:
        self._session: PqtSession | None = None
        self._results: dict[Scenario, ScenarioResult] = {}
        self._history: list[ScenarioResult] = []

    @property
    def active(self) -> Scenario | None:
        return self._session.skenario if self._session is not None else None

    @property
    def session(self) -> PqtSession | None:
        return self._session

    @property
    def results(self) -> Mapping[Scenario, ScenarioResult]:
        return dict(self._results)

    @property
    def history(self) -> tuple[ScenarioResult, ...]:
        return tuple(self._history)

    def begin(self, command: object) -> PqtSession:
        """Proses ``PQT_START {skenario}`` dan buka sesi baru."""

        parsed = parse_pqt_command(command)
        if parsed.tipe != COMMAND_PQT_START or parsed.skenario is None:
            raise PqtError(f"perintah bukan {COMMAND_PQT_START}")
        if self._session is not None:
            raise PqtError(f"sesi PQT sedang aktif untuk {self._session.skenario.value}")
        self._session = PqtSession(parsed.skenario)
        return self._session

    def stop(self, command: object) -> ScenarioResult | None:
        """Proses ``PQT_STOP``; kembalikan hasil sesi atau None bila tidak aktif."""

        parsed = parse_pqt_command(command)
        if parsed.tipe != COMMAND_PQT_STOP:
            raise PqtError(f"perintah bukan {COMMAND_PQT_STOP}")
        if self._session is None:
            return None
        result = self._session.finish()
        self._results[result.skenario] = result
        self._history.append(result)
        self._session = None
        return result

    def handle_command(self, command: object) -> ScenarioResult | None:
        """Tangani satu perintah ConfigSync PQT (start mengembalikan None)."""

        parsed = parse_pqt_command(command)
        if parsed.tipe == COMMAND_PQT_START:
            self.begin(command)
            return None
        return self.stop(command)

    def _active_session(self) -> PqtSession:
        if self._session is None:
            raise PqtError("tidak ada sesi PQT aktif")
        return self._session

    def observe_track(self, observation: TrackObservation) -> None:
        self._active_session().observe_track(observation)

    def observe_decision(
        self,
        decision: TrackDecision,
        *,
        identitas_label: str | None = None,
        terdaftar: bool | None = None,
        salah_identitas: bool | None = None,
        lebar_wajah_px: float | None = None,
        latensi_keputusan_s: float | None = None,
        kondisi: str | None = None,
        arah: str = "masuk",
    ) -> TrackObservation:
        """Catat satu keputusan pipeline sebagai observasi PQT."""

        observation = TrackObservation.from_track_decision(
            decision,
            identitas_label=identitas_label,
            terdaftar=terdaftar,
            salah_identitas=salah_identitas,
            lebar_wajah_px=lebar_wajah_px,
            latensi_keputusan_s=latensi_keputusan_s,
            kondisi=kondisi,
            arah=arah,
        )
        self.observe_track(observation)
        return observation

    def observe_pad(self, attempt: PadAttempt) -> None:
        self._active_session().observe_pad(attempt)

    def evaluation(self) -> PqtEvaluation:
        """Evaluasi gabungan hasil terakhir tiap skenario yang sudah dihentikan."""

        return evaluate_pqt(self._results)


__all__ = [
    "PqtCommand",
    "PqtMode",
    "PqtSession",
    "parse_pqt_command",
]
