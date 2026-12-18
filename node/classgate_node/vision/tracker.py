"""Tracker ByteTrack dan GateLine.

Pemilik: SC — SC-06.
Rujukan: SSOT §5.2, §8.5, §9.1, §13.

`ByteTracker` membungkus inti ByteTrack yang di-vendor di
`vision/third_party/bytetrack.py` (lisensi MIT ada di folder tersebut) dan
menerima `FaceBox` dari FaceDetector. `GateLine` menentukan lintasan yang
melintasi garis pintu ke arah masuk dari `placement_profile`, dengan histeresis
`gate_hysteresis_px` agar goyangan kotak di sekitar garis tidak dihitung
sebagai lintasan masuk.

Semua operasi hanya di RAM dan tidak menulis citra ke disk.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from classgate_common.timeutil import parse_timestamp

from ..interfaces import FaceBox
from .third_party.bytetrack import (
    ByteTracker as _VendoredByteTracker,
)
from .third_party.bytetrack import (
    Detection,
    Track,
    TrackState,
)

DEFAULT_TRACK_THRESH = 0.5
DEFAULT_LOW_THRESH = 0.1
DEFAULT_MATCH_THRESH = 0.8
DEFAULT_SECOND_MATCH_THRESH = 0.5
DEFAULT_MAX_AGE_S = 1.0
DEFAULT_FRAME_RATE = 12.0
DEFAULT_GATE_HYSTERESIS_PX = 10.0

Point = tuple[float, float]

_DIRECTION_ALIASES: dict[str, str] = {
    "atas_ke_bawah": "atas_ke_bawah",
    "top_to_bottom": "atas_ke_bawah",
    "bawah_ke_atas": "bawah_ke_atas",
    "bottom_to_top": "bawah_ke_atas",
    "kiri_ke_kanan": "kiri_ke_kanan",
    "left_to_right": "kiri_ke_kanan",
    "kanan_ke_kiri": "kanan_ke_kiri",
    "right_to_left": "kanan_ke_kiri",
}
_INWARD_VECTORS: dict[str, tuple[float, float]] = {
    "atas_ke_bawah": (0.0, 1.0),
    "bawah_ke_atas": (0.0, -1.0),
    "kiri_ke_kanan": (1.0, 0.0),
    "kanan_ke_kiri": (-1.0, 0.0),
}


def _coerce_timestamp(value: object, *, name: str = "ts") -> float:
    if isinstance(value, str):
        try:
            return parse_timestamp(value).timestamp()
        except ValueError as exc:
            raise ValueError(f"{name} tidak valid: {value!r}") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise TypeError(f"{name} harus berupa detik atau string ISO 8601")
    seconds = float(value)
    if not math.isfinite(seconds):
        raise ValueError(f"{name} harus berhingga")
    return seconds


def _optional_timestamp(value: object) -> float | None:
    if value is None:
        return None
    return _coerce_timestamp(value)


def _coerce_detection(value: FaceBox | Detection) -> Detection:
    if isinstance(value, Detection):
        return value
    if isinstance(value, FaceBox) or all(
        hasattr(value, attribute) for attribute in ("x", "y", "w", "h", "score")
    ):
        try:
            x = float(value.x)
            y = float(value.y)
            w = float(value.w)
            h = float(value.h)
            score = float(value.score)
        except (TypeError, ValueError) as exc:
            raise ValueError("deteksi harus memiliki x, y, w, h, score berupa angka") from exc
        return Detection(x=x, y=y, w=w, h=h, score=score)
    raise TypeError("detections harus berisi FaceBox atau Detection")


class ByteTracker:
    """Pelacak ByteTrack yang menerima `FaceBox` dan stempel waktu frame.

    `update()` mengembalikan lintasan berstatus TRACKED dalam urutan
    `track_id`. ID tidak pernah dipakai ulang; lintasan yang hilang sementara
    dapat kembali dengan ID sama selama belum melewati `max_age_s`.
    """

    def __init__(
        self,
        *,
        track_thresh: float = DEFAULT_TRACK_THRESH,
        low_thresh: float = DEFAULT_LOW_THRESH,
        match_thresh: float = DEFAULT_MATCH_THRESH,
        second_match_thresh: float = DEFAULT_SECOND_MATCH_THRESH,
        max_age_s: float = DEFAULT_MAX_AGE_S,
        frame_rate: float = DEFAULT_FRAME_RATE,
    ) -> None:
        self._impl = _VendoredByteTracker(
            track_thresh=track_thresh,
            low_thresh=low_thresh,
            match_thresh=match_thresh,
            second_match_thresh=second_match_thresh,
            max_age_s=max_age_s,
            frame_rate=frame_rate,
        )
        self.track_thresh = self._impl.track_thresh
        self.low_thresh = self._impl.low_thresh
        self.match_thresh = self._impl.match_thresh
        self.second_match_thresh = self._impl.second_match_thresh
        self.max_age_s = self._impl.max_age_s
        self.frame_rate = self._impl.frame_rate
        self._last_ts: float | None = None

    @classmethod
    def from_parameters(
        cls,
        parameters: Mapping[str, object],
        **overrides: object,
    ) -> ByteTracker:
        """Buat tracker dari parameter sistem ConfigSync (`proc_fps`, `track_max_age_s`)."""

        if not isinstance(parameters, Mapping):
            raise TypeError("parameters harus berupa mapping")
        fps_value = parameters.get("proc_fps", DEFAULT_FRAME_RATE)
        age_value = parameters.get("track_max_age_s", DEFAULT_MAX_AGE_S)
        if isinstance(fps_value, bool) or not isinstance(fps_value, (int, float)):
            raise ValueError("proc_fps harus berupa angka")
        if isinstance(age_value, bool) or not isinstance(age_value, (int, float)):
            raise ValueError("track_max_age_s harus berupa angka")
        options: dict[str, object] = {
            "frame_rate": float(fps_value),
            "max_age_s": float(age_value),
        }
        options.update(overrides)
        return cls(**options)  # type: ignore[arg-type]

    @property
    def next_track_id(self) -> int:
        return self._impl.next_track_id

    @property
    def live_track_count(self) -> int:
        return self._impl.live_track_count

    def update(
        self,
        detections: Sequence[FaceBox | Detection],
        *,
        ts: float | str | None = None,
    ) -> list[Track]:
        """Perbarui lintasan dengan deteksi satu frame.

        `ts` boleh berupa detik numerik atau string ISO 8601 (misalnya
        `Frame.ts`). Bila `ts` None, waktu maju sebesar `1 / frame_rate` dari
        pembaruan sebelumnya.
        """

        if isinstance(detections, (str, bytes)):
            raise TypeError("detections harus berupa urutan FaceBox/Detection")
        normalized = [_coerce_detection(detection) for detection in detections]
        if ts is None:
            now = 0.0 if self._last_ts is None else self._last_ts + 1.0 / self.frame_rate
        else:
            now = _coerce_timestamp(ts)
        result = self._impl.update(normalized, now)
        self._last_ts = now
        return result


Tracker = ByteTracker


class GateSide(StrEnum):
    """Sisi lintasan terhadap gate line."""

    UNKNOWN = "unknown"
    OUTSIDE = "outside"
    INSIDE = "inside"


@dataclass(frozen=True)
class GateCrossing:
    """Kejadian lintasan melintasi gate line ke arah masuk."""

    track_id: int
    ts: float | None
    frame_index: int | None
    point: Point
    signed_distance: float
    direction: str = "masuk"


def _parse_point(value: object, *, label: str = "titik") -> Point:
    if isinstance(value, np.ndarray):
        if value.ndim != 1:
            raise ValueError(f"{label} harus berupa dua angka [x, y]")
        value = value.tolist()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        raise ValueError(f"{label} harus berupa dua angka [x, y]")
    raw_x, raw_y = value
    for item in (raw_x, raw_y):
        if isinstance(item, bool) or not isinstance(item, (int, float, np.integer, np.floating)):
            raise ValueError(f"{label} harus berupa dua angka berhingga")
    x, y = float(raw_x), float(raw_y)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"{label} harus berupa dua angka berhingga")
    return x, y


def _parse_gate_line(value: object) -> tuple[Point, Point]:
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        raise ValueError("gate_line harus berupa dua titik [[x1, y1], [x2, y2]]")
    return (
        _parse_point(value[0], label="titik pertama gate_line"),
        _parse_point(value[1], label="titik kedua gate_line"),
    )


def _normalize_direction(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("arah_masuk harus berupa teks yang tidak kosong")
    key = "_".join(value.strip().lower().replace("-", "_").split())
    canonical = _DIRECTION_ALIASES.get(key)
    if canonical is None:
        raise ValueError(f"arah_masuk tidak dikenal: {value!r}")
    return canonical


class GateLine:
    """Garis pintu virtual dengan arah masuk dan histeresis.

    Sektor positif `signed_distance` adalah sisi tujuan arah masuk
    (`arah_masuk`). Lintasan dihitung masuk hanya bila berpindah dari sisi luar
    ke sisi dalam, melewati pita histeresis `±gate_hysteresis_px`:

    - Sisi luar -> dalam hanya terjadi saat jarak bertanda >= +histeresis.
    - Sisi dalam -> luar hanya terjadi saat jarak bertanda <= -histeresis.
    - Di dalam pita, sisi sebelumnya dipertahankan.

    Lintasan yang pertama kali terlihat sudah di sisi dalam tidak dihitung
    masuk; ia harus terlihat di sisi luar lalu menyeberang ke dalam. Gerakan
    ke arah keluar tidak pernah mengembalikan `GateCrossing`.
    """

    def __init__(
        self,
        gate_line: object,
        arah_masuk: str,
        *,
        gate_hysteresis_px: float = DEFAULT_GATE_HYSTERESIS_PX,
    ) -> None:
        first, second = _parse_gate_line(gate_line)
        if isinstance(gate_hysteresis_px, bool) or not isinstance(
            gate_hysteresis_px, (int, float, np.integer, np.floating)
        ):
            raise ValueError("gate_hysteresis_px harus berupa angka tidak negatif")
        hysteresis = float(gate_hysteresis_px)
        if not math.isfinite(hysteresis) or hysteresis < 0.0:
            raise ValueError("gate_hysteresis_px harus berupa angka tidak negatif")

        direction = _normalize_direction(arah_masuk)
        point_a = np.asarray(first, dtype=np.float64)
        point_b = np.asarray(second, dtype=np.float64)
        delta = point_b - point_a
        length = float(np.linalg.norm(delta))
        if length <= 1e-9:
            raise ValueError("gate_line membutuhkan dua titik yang berbeda")
        normal = np.asarray((delta[1], -delta[0]), dtype=np.float64) / length
        inward = np.asarray(_INWARD_VECTORS[direction], dtype=np.float64)
        alignment = float(np.dot(normal, inward))
        if abs(alignment) <= 1e-9:
            raise ValueError("arah_masuk tidak sesuai dengan orientasi gate_line")
        if alignment < 0.0:
            normal = -normal

        self.gate_line = (first, second)
        self.arah_masuk = direction
        self.hysteresis_px = hysteresis
        self._point_a = point_a
        self._normal = normal
        self._sides: dict[int, GateSide] = {}

    @classmethod
    def from_profile(
        cls,
        profile: Mapping[str, object],
        *,
        gate_hysteresis_px: float = DEFAULT_GATE_HYSTERESIS_PX,
    ) -> GateLine:
        """Buat GateLine dari `placement_profile` hasil ConfigSync."""

        if not isinstance(profile, Mapping):
            raise TypeError("profile harus berupa mapping")
        if "gate_line" not in profile:
            raise ValueError("placement_profile tidak memuat gate_line")
        if "arah_masuk" not in profile:
            raise ValueError("placement_profile tidak memuat arah_masuk")
        return cls(
            profile["gate_line"],
            profile["arah_masuk"],  # type: ignore[arg-type]
            gate_hysteresis_px=gate_hysteresis_px,
        )

    def signed_distance(self, point: object) -> float:
        """Jarak bertanda ke gate line; positif berarti sisi masuk."""

        parsed = _parse_point(point)
        return float(np.dot(np.asarray(parsed) - self._point_a, self._normal))

    def side_of(self, track_id: int) -> GateSide:
        return self._sides.get(track_id, GateSide.UNKNOWN)

    def forget(self, track_id: int) -> None:
        """Hapus status sisi satu lintasan (misalnya setelah lintasan selesai)."""

        if isinstance(track_id, bool) or not isinstance(track_id, int):
            raise ValueError("track_id harus bilangan bulat")
        self._sides.pop(track_id, None)

    def reset(self) -> None:
        """Lupakan semua status sisi lintasan (misalnya setelah profil berubah)."""

        self._sides.clear()

    def observe(
        self,
        track_id: int,
        point: object,
        *,
        ts: float | str | int | None = None,
        frame_index: int | None = None,
    ) -> GateCrossing | None:
        """Amati satu posisi lintasan dan kembalikan `GateCrossing` bila masuk."""

        if isinstance(track_id, bool) or not isinstance(track_id, int):
            raise ValueError("track_id harus bilangan bulat")
        if isinstance(frame_index, bool) or (
            frame_index is not None and not isinstance(frame_index, int)
        ):
            raise ValueError("frame_index harus bilangan bulat atau None")
        parsed = _parse_point(point)
        distance = float(np.dot(np.asarray(parsed) - self._point_a, self._normal))
        timestamp = _optional_timestamp(ts)

        if self.hysteresis_px == 0.0:
            is_inside = distance >= 0.0
            is_outside = distance < 0.0
        else:
            is_inside = distance >= self.hysteresis_px
            is_outside = distance <= -self.hysteresis_px

        previous = self._sides.get(track_id, GateSide.UNKNOWN)
        crossing: GateCrossing | None = None
        if previous == GateSide.OUTSIDE:
            if is_inside:
                self._sides[track_id] = GateSide.INSIDE
                crossing = GateCrossing(
                    track_id=track_id,
                    ts=timestamp,
                    frame_index=frame_index,
                    point=parsed,
                    signed_distance=distance,
                )
        elif previous == GateSide.INSIDE:
            if is_outside:
                self._sides[track_id] = GateSide.OUTSIDE
        elif is_inside:
            self._sides[track_id] = GateSide.INSIDE
        elif is_outside:
            self._sides[track_id] = GateSide.OUTSIDE
        return crossing

    def update(
        self,
        track: Track,
        *,
        frame_index: int | None = None,
    ) -> GateCrossing | None:
        """Amati lintasan hasil `ByteTracker.update()` pada frame saat ini."""

        if not isinstance(track, Track):
            raise TypeError("track harus berupa Track")
        return self.observe(
            track.track_id,
            track.center,
            ts=track.last_ts,
            frame_index=frame_index,
        )


__all__ = [
    "ByteTracker",
    "DEFAULT_FRAME_RATE",
    "DEFAULT_GATE_HYSTERESIS_PX",
    "DEFAULT_LOW_THRESH",
    "DEFAULT_MATCH_THRESH",
    "DEFAULT_MAX_AGE_S",
    "DEFAULT_SECOND_MATCH_THRESH",
    "DEFAULT_TRACK_THRESH",
    "Detection",
    "GateCrossing",
    "GateLine",
    "GateSide",
    "Track",
    "TrackState",
    "Tracker",
]
