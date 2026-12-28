"""TrackDecider: keputusan per lintasan sesuai SSOT §9.1.

Pemilik: SC — SC-10.
Rujukan: SSOT §5.2, §8.4, §8.5, §9.1, §13.

Modul ini mengubah satu lintasan yang sudah selesai menjadi event dan lampu
indikator dengan urutan pemeriksaan sesuai SSOT §9.1:

1. crop layak < ``n_min`` -> ``T1_QUALITY`` (lampu kuning ``Y``),
2. skor PAD rata-rata < ``tau_pad`` -> ``PAD_REJECT`` (lampu merah ``R``),
3. cocok dengan roster (``tau_match`` + ``delta_margin``) -> ``DETECTED``
   (lampu hijau ``G``),
4. selain itu -> dihitung ke ``UNMATCHED_COUNT`` per jendela 5 menit tanpa
   lampu.

Lintasan yang tidak melintasi gate line ke arah masuk tidak pernah sampai ke
modul ini. Semua citra hanya berada di RAM; modul ini tidak menulis berkas.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import numpy as np
from classgate_common.timeutil import WIB, format_timestamp, parse_timestamp

from ..interfaces import (
    Emitter,
    Indicator,
    PresentationAttackDetector,
    Recognizer,
)
from .quality import QualityResult
from .recognize import FaceMatcher, MatchResult, align_candidates

DEFAULT_LED_MS = 1500
DEFAULT_TAU_PAD = 0.70
DEFAULT_UNMATCHED_WINDOW_S = 300.0

LAMP_DETECTED = "G"
LAMP_T1_QUALITY = "Y"
LAMP_PAD_REJECT = "R"

EVENT_DETECTED = "DETECTED"
EVENT_T1_QUALITY = "T1_QUALITY"
EVENT_PAD_REJECT = "PAD_REJECT"
EVENT_UNMATCHED_COUNT = "UNMATCHED_COUNT"


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} harus berhingga")
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{name} harus <= {maximum}")
    return number


def _require_int(name: str, value: object, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} harus bilangan bulat")
    number = int(value)
    if number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _normalize_timestamp(value: object, *, name: str = "waktu_lintas") -> tuple[str, float]:
    if not isinstance(value, str):
        raise TypeError(f"{name} harus berupa string ISO 8601")
    try:
        parsed = parse_timestamp(value)
    except ValueError as exc:
        raise ValueError(f"{name} tidak valid: {value!r}") from exc
    return format_timestamp(parsed), parsed.timestamp()


def _format_epoch(epoch_seconds: float) -> str:
    return format_timestamp(datetime.fromtimestamp(epoch_seconds, tz=WIB))


class DecisionKind(StrEnum):
    """Jenis keputusan satu lintasan."""

    DETECTED = "DETECTED"
    T1_QUALITY = "T1_QUALITY"
    PAD_REJECT = "PAD_REJECT"
    UNMATCHED = "UNMATCHED"
    IGNORED = "IGNORED"


@dataclass(frozen=True)
class TrackDecision:
    """Hasil keputusan satu lintasan beserta event yang dikirim (bila ada)."""

    track_id: int
    kind: DecisionKind
    event_type: str | None
    event_id: str | None
    payload: dict[str, object] | None
    lamp_color: str | None
    lamp_ms: int
    waktu_lintas: str | None = None
    siswa_id: str | None = None
    skor_pad: float | None = None
    skor_match: float | None = None
    margin: float | None = None


class TrackDecider:
    """Terapkan aturan keputusan SSOT §9.1 dan ringkas ``UNMATCHED_COUNT``."""

    def __init__(
        self,
        *,
        emitter: Emitter,
        indicator: Indicator,
        recognizer: Recognizer,
        pad: PresentationAttackDetector,
        matcher: FaceMatcher,
        tau_pad: float = DEFAULT_TAU_PAD,
        led_ms: int = DEFAULT_LED_MS,
        unmatched_window_s: float = DEFAULT_UNMATCHED_WINDOW_S,
    ) -> None:
        if not hasattr(emitter, "emit") or not callable(emitter.emit):
            raise TypeError("emitter harus memiliki metode emit(type, payload)")
        if not hasattr(indicator, "show") or not callable(indicator.show):
            raise TypeError("indicator harus memiliki metode show(color, ms)")
        if not hasattr(recognizer, "embed") or not callable(recognizer.embed):
            raise TypeError("recognizer harus memiliki metode embed()")
        if (
            not isinstance(getattr(recognizer, "model_version", None), str)
            or not str(recognizer.model_version).strip()
        ):
            raise ValueError("recognizer.model_version harus berupa teks tidak kosong")
        if not hasattr(pad, "score") or not callable(pad.score):
            raise TypeError("pad harus memiliki metode score(crops)")
        if not hasattr(matcher, "match_crops") or not callable(matcher.match_crops):
            raise TypeError("matcher harus berupa FaceMatcher dengan match_crops()")

        self.emitter = emitter
        self.indicator = indicator
        self.recognizer = recognizer
        self.pad = pad
        self.matcher = matcher
        self.tau_pad = _require_number("tau_pad", tau_pad, minimum=0.0, maximum=1.0)
        self.led_ms = _require_int("led_ms", led_ms, minimum=0)
        self.unmatched_window_s = _require_number(
            "unmatched_window_s", unmatched_window_s, minimum=1.0
        )
        # epoch awal jendela -> jumlah lintasan tak cocok
        self._unmatched_windows: dict[int, int] = {}
        self.unmatched_events_emitted = 0
        self.indicator_errors = 0

    @classmethod
    def from_parameters(
        cls,
        parameters: Mapping[str, object],
        *,
        emitter: Emitter,
        indicator: Indicator,
        recognizer: Recognizer,
        pad: PresentationAttackDetector,
        matcher: FaceMatcher,
        **overrides: object,
    ) -> TrackDecider:
        """Buat TrackDecider dari parameter sistem ConfigSync (SSOT §13)."""

        if not isinstance(parameters, Mapping):
            raise TypeError("parameters harus berupa mapping")
        values: dict[str, object] = {
            "tau_pad": parameters.get("tau_pad", DEFAULT_TAU_PAD),
            "led_ms": parameters.get("led_ms", DEFAULT_LED_MS),
        }
        unknown = set(overrides) - set(values)
        if unknown:
            raise TypeError(f"parameter TrackDecider tidak dikenal: {sorted(unknown)}")
        values.update(overrides)
        return cls(
            emitter=emitter,
            indicator=indicator,
            recognizer=recognizer,
            pad=pad,
            matcher=matcher,
            tau_pad=values["tau_pad"],  # type: ignore[arg-type]
            led_ms=values["led_ms"],  # type: ignore[arg-type]
        )

    @property
    def pending_unmatched(self) -> int:
        """Jumlah lintasan tak cocok yang belum diringkas menjadi event."""

        return sum(self._unmatched_windows.values())

    @property
    def pending_unmatched_windows(self) -> tuple[tuple[str, str, int], ...]:
        """Daftar (jendela_mulai, jendela_akhir, jumlah) yang belum dikirim."""

        return tuple(
            (
                _format_epoch(float(start)),
                _format_epoch(float(start) + self.unmatched_window_s),
                count,
            )
            for start, count in sorted(self._unmatched_windows.items())
        )

    def _window_key(self, epoch_seconds: float) -> int:
        size = self.unmatched_window_s
        return int(math.floor(epoch_seconds / size) * size)

    def _emit_unmatched_window(self, start: int, count: int) -> str:
        payload: dict[str, object] = {
            "jumlah": int(count),
            "jendela_mulai": _format_epoch(float(start)),
            "jendela_akhir": _format_epoch(float(start) + self.unmatched_window_s),
        }
        event_id = self.emitter.emit(EVENT_UNMATCHED_COUNT, payload)
        self.unmatched_events_emitted += 1
        return event_id

    def tick(self, ts: str) -> list[str]:
        """Kirim ringkasan jendela yang sudah berakhir pada atau sebelum ``ts``."""

        _, epoch_seconds = _normalize_timestamp(ts, name="ts")
        emitted: list[str] = []
        for start in sorted(list(self._unmatched_windows)):
            if float(start) + self.unmatched_window_s <= epoch_seconds:
                count = self._unmatched_windows.pop(start)
                emitted.append(self._emit_unmatched_window(start, count))
        return emitted

    def flush_unmatched(self) -> list[str]:
        """Kirim seluruh ringkasan ``UNMATCHED_COUNT`` yang masih tertunda."""

        emitted: list[str] = []
        for start in sorted(list(self._unmatched_windows)):
            count = self._unmatched_windows.pop(start)
            emitted.append(self._emit_unmatched_window(start, count))
        return emitted

    def _add_unmatched(self, epoch_seconds: float) -> None:
        key = self._window_key(epoch_seconds)
        self._unmatched_windows[key] = self._unmatched_windows.get(key, 0) + 1

    def _emit(self, event_type: str, payload: dict[str, object]) -> str:
        return self.emitter.emit(event_type, payload)

    def _show_lamp(self, color: str) -> None:
        try:
            self.indicator.show(color, self.led_ms)
        except Exception:
            # Kontrak Indicator: galat tidak boleh menghentikan pipeline.
            self.indicator_errors += 1

    def _score_pad(self, crops: Sequence[np.ndarray]) -> float:
        raw = self.pad.score(crops)
        return _require_number("skor_pad", raw, minimum=0.0, maximum=1.0)

    def _match(
        self,
        quality: QualityResult,
        roster: Mapping[str, np.ndarray],
    ) -> MatchResult:
        aligned = align_candidates(quality.selected)
        return self.matcher.match_crops(self.recognizer, aligned, roster)

    def would_detect(
        self, quality: QualityResult, roster: Mapping[str, np.ndarray]
    ) -> tuple[bool, bool]:
        """(cocok dan asli, PAD menolak) tanpa event atau lampu, untuk keputusan dini."""

        if quality.t1 or not quality.selected or not roster:
            return False, False
        if self._score_pad(quality.pad_crops) < self.tau_pad:
            return False, True
        return self._match(quality, roster).matched, False

    def decide(
        self,
        track_id: int,
        crossing_ts: str,
        quality: QualityResult,
        roster: Mapping[str, np.ndarray],
    ) -> TrackDecision:
        """Putuskan satu lintasan yang melintas dan sudah berakhir.

        ``roster`` adalah template siswa opt-in pada sesi aktif (atau sesi
        berikutnya dalam jendela pra-sesi) untuk kelas node ini.
        """

        track = _require_int("track_id", track_id, minimum=0)
        if not isinstance(quality, QualityResult):
            raise TypeError("quality harus berupa QualityResult")
        if quality.track_id != track:
            raise ValueError("track_id quality tidak cocok dengan track_id keputusan")
        if not isinstance(roster, Mapping):
            raise TypeError("roster harus berupa mapping siswa_id -> template")
        waktu_lintas, epoch_seconds = _normalize_timestamp(crossing_ts)
        self.tick(waktu_lintas)

        if quality.t1 or not quality.selected:
            payload: dict[str, object] = {
                "waktu_lintas": waktu_lintas,
                "crop_layak": bool(quality.crop_layak and quality.selected),
                "track_id": track,
            }
            event_id = self._emit(EVENT_T1_QUALITY, payload)
            self._show_lamp(LAMP_T1_QUALITY)
            return TrackDecision(
                track_id=track,
                kind=DecisionKind.T1_QUALITY,
                event_type=EVENT_T1_QUALITY,
                event_id=event_id,
                payload=payload,
                lamp_color=LAMP_T1_QUALITY,
                lamp_ms=self.led_ms,
                waktu_lintas=waktu_lintas,
            )

        # Pencocokan dihitung sebelum PAD agar PAD_REJECT dapat mengisi
        # kandidat_siswa_id untuk keperluan audit (PAD_ALERT). Urutan keputusan
        # tetap mengikuti SSOT §9.1: PAD diperiksa sebelum DETECTED.
        match = self._match(quality, roster)
        skor_pad = self._score_pad(quality.pad_crops)

        if skor_pad < self.tau_pad:
            kandidat = match.siswa_id
            payload = {
                "kandidat_siswa_id": kandidat,
                "skor_pad": skor_pad,
                "waktu_lintas": waktu_lintas,
                "track_id": track,
            }
            event_id = self._emit(EVENT_PAD_REJECT, payload)
            self._show_lamp(LAMP_PAD_REJECT)
            return TrackDecision(
                track_id=track,
                kind=DecisionKind.PAD_REJECT,
                event_type=EVENT_PAD_REJECT,
                event_id=event_id,
                payload=payload,
                lamp_color=LAMP_PAD_REJECT,
                lamp_ms=self.led_ms,
                waktu_lintas=waktu_lintas,
                siswa_id=kandidat,
                skor_pad=skor_pad,
                skor_match=match.skor_match,
                margin=match.margin,
            )

        if not match.matched:
            self._add_unmatched(epoch_seconds)
            return TrackDecision(
                track_id=track,
                kind=DecisionKind.UNMATCHED,
                event_type=None,
                event_id=None,
                payload=None,
                lamp_color=None,
                lamp_ms=0,
                waktu_lintas=waktu_lintas,
                siswa_id=None,
                skor_pad=skor_pad,
                skor_match=match.skor_match,
                margin=match.margin,
            )

        assert match.siswa_id is not None
        model_version = str(self.recognizer.model_version).strip()
        payload = {
            "siswa_id": match.siswa_id,
            "skor_match": match.skor_match,
            "margin": match.margin,
            "skor_pad": skor_pad,
            "waktu_lintas": waktu_lintas,
            "track_id": track,
            "model_version": model_version,
        }
        event_id = self._emit(EVENT_DETECTED, payload)
        self._show_lamp(LAMP_DETECTED)
        return TrackDecision(
            track_id=track,
            kind=DecisionKind.DETECTED,
            event_type=EVENT_DETECTED,
            event_id=event_id,
            payload=payload,
            lamp_color=LAMP_DETECTED,
            lamp_ms=self.led_ms,
            waktu_lintas=waktu_lintas,
            siswa_id=match.siswa_id,
            skor_pad=skor_pad,
            skor_match=match.skor_match,
            margin=match.margin,
        )


__all__ = [
    "DEFAULT_LED_MS",
    "DEFAULT_TAU_PAD",
    "DEFAULT_UNMATCHED_WINDOW_S",
    "DecisionKind",
    "EVENT_DETECTED",
    "EVENT_PAD_REJECT",
    "EVENT_T1_QUALITY",
    "EVENT_UNMATCHED_COUNT",
    "LAMP_DETECTED",
    "LAMP_PAD_REJECT",
    "LAMP_T1_QUALITY",
    "TrackDecider",
    "TrackDecision",
]
