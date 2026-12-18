"""Inti pelacakan ByteTrack yang di-vendor ke `vision/third_party/`.

SPDX-License-Identifier: MIT

Diadaptasi dari ByteTrack (https://github.com/ifzhang/ByteTrack),
Copyright (c) 2021 Yifu Zhang, dengan lisensi MIT. Salinan lisensi ada di
`node/classgate_node/vision/third_party/LICENSE`.

Algoritma mengikuti ByteTrack:
1. Prediksi kotak semua lintasan dengan Kalman filter laju-konstan.
2. Asosiasi pertama: deteksi skor tinggi (>= `track_thresh`) dengan seluruh
   lintasan aktif/tersimpan memakai IoU dan penugasan Hungarian.
3. Asosiasi kedua: deteksi skor rendah (< `track_thresh`, >= `low_thresh`)
   dengan lintasan yang masih aktif, untuk mempertahankan ID saat oklusi atau
   skor detektor menurun.
4. Lintasan tak cocok menjadi LOST dan dipakai lagi bila muncul sebelum
   `max_age_s`; deteksi skor tinggi yang tak cocok menjadi lintasan baru.

Modul ini sengaja hanya bergantung pada NumPy dan pustaka standar agar mudah
dipakai ulang oleh `classgate_node.vision.tracker`. Semua data berada di RAM.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

_EPS = 1e-9
_STD_WEIGHT_POSITION = 1.0 / 20.0
_STD_WEIGHT_VELOCITY = 1.0 / 160.0


def _validate_probability(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} harus berupa angka")
    result = float(value)
    if not math.isfinite(result) or not 0.0 <= result <= 1.0:
        raise ValueError(f"{name} harus di antara 0 dan 1")
    return result


def _validate_non_negative(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} harus berupa angka")
    result = float(value)
    if not math.isfinite(result) or result < 0.0:
        raise ValueError(f"{name} harus bilangan tidak negatif")
    return result


def _validate_positive(name: str, value: float) -> float:
    result = _validate_non_negative(name, value)
    if result <= 0.0:
        raise ValueError(f"{name} harus bilangan positif")
    return result


@dataclass(frozen=True)
class Detection:
    """Kotak deteksi wajah dalam koordinat piksel (x, y, lebar, tinggi)."""

    x: float
    y: float
    w: float
    h: float
    score: float

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.w, self.h, self.score)
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values):
            raise ValueError("Detection harus berisi angka")
        if not all(math.isfinite(float(value)) for value in values):
            raise ValueError("Detection tidak boleh berisi NaN atau tak berhingga")
        if self.w <= 0.0 or self.h <= 0.0:
            raise ValueError("lebar dan tinggi deteksi harus positif")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("skor deteksi harus di antara 0 dan 1")

    @property
    def center(self) -> tuple[float, float]:
        return float(self.x + self.w / 2.0), float(self.y + self.h / 2.0)


class TrackState(StrEnum):
    """Status lintasan ByteTrack."""

    TRACKED = "tracked"
    LOST = "lost"


@dataclass(frozen=True)
class Track:
    """Cuplikan lintasan aktif yang dikeluarkan tracker."""

    track_id: int
    x: float
    y: float
    w: float
    h: float
    score: float
    state: TrackState = TrackState.TRACKED
    age: int = 1
    hits: int = 1
    missed: int = 0
    first_ts: float = 0.0
    last_ts: float = 0.0

    @property
    def box(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.w, self.h

    @property
    def center(self) -> tuple[float, float]:
        return float(self.x + self.w / 2.0), float(self.y + self.h / 2.0)

    @property
    def xyxy(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.x + self.w, self.y + self.h


def iou_matrix(boxes_a: np.ndarray, boxes_b: np.ndarray) -> np.ndarray:
    """Matriks IoU untuk kotak `(x1, y1, x2, y2)` NumPy."""

    if boxes_a.size == 0 or boxes_b.size == 0:
        return np.zeros((boxes_a.shape[0], boxes_b.shape[0]), dtype=np.float64)
    xx1 = np.maximum(boxes_a[:, None, 0], boxes_b[None, :, 0])
    yy1 = np.maximum(boxes_a[:, None, 1], boxes_b[None, :, 1])
    xx2 = np.minimum(boxes_a[:, None, 2], boxes_b[None, :, 2])
    yy2 = np.minimum(boxes_a[:, None, 3], boxes_b[None, :, 3])
    inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
    area_a = (boxes_a[:, 2] - boxes_a[:, 0]) * (boxes_a[:, 3] - boxes_a[:, 1])
    area_b = (boxes_b[:, 2] - boxes_b[:, 0]) * (boxes_b[:, 3] - boxes_b[:, 1])
    union = area_a[:, None] + area_b[None, :] - inter
    return np.divide(inter, union, out=np.zeros_like(inter), where=union > 0.0)


def _hungarian(cost: np.ndarray) -> list[int]:
    """Penugasan minimum untuk matriks biaya dengan baris <= kolom.

    Implementasi klasik O(n^2 m) (potensial + augmentasi); mengembalikan
    indeks kolom untuk setiap baris.
    """

    if cost.ndim != 2:
        raise ValueError("matriks biaya harus 2D")
    rows, cols = cost.shape
    if rows == 0:
        return []
    if rows > cols:
        raise ValueError("jumlah baris harus <= jumlah kolom")
    u = [0.0] * (rows + 1)
    v = [0.0] * (cols + 1)
    p = [0] * (cols + 1)
    way = [0] * (cols + 1)
    for i in range(1, rows + 1):
        p[0] = i
        j0 = 0
        minv = [math.inf] * (cols + 1)
        used = [False] * (cols + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = math.inf
            j1 = 0
            for j in range(1, cols + 1):
                if used[j]:
                    continue
                current = float(cost[i0 - 1, j - 1]) - u[i0] - v[j]
                if current < minv[j]:
                    minv[j] = current
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(cols + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    assignment = [-1] * rows
    for j in range(1, cols + 1):
        if p[j] != 0:
            assignment[p[j] - 1] = j - 1
    return assignment


def _associate(
    track_boxes: np.ndarray,
    detection_boxes: np.ndarray,
    threshold: float,
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Asosiasi IoU dengan gerbang `1 - IoU <= threshold`.

    Mengembalikan daftar pasangan (indeks lintasan, indeks deteksi), sisa
    indeks lintasan, dan sisa indeks deteksi.
    """

    n_tracks = track_boxes.shape[0]
    n_detections = detection_boxes.shape[0]
    if n_tracks == 0 or n_detections == 0:
        return [], list(range(n_tracks)), list(range(n_detections))

    overlaps = iou_matrix(track_boxes, detection_boxes)
    distance = 1.0 - overlaps
    # Kolom dummy (satu per lintasan) berbiaya threshold: lintasan boleh
    # dibiarkan tak cocok tanpa memaksa pasangan yang melewati gerbang.
    augmented = np.full((n_tracks, n_detections + n_tracks), threshold + _EPS, dtype=np.float64)
    augmented[:, :n_detections] = distance
    assignment = _hungarian(augmented)
    matched: list[tuple[int, int]] = []
    matched_tracks: set[int] = set()
    matched_detections: set[int] = set()
    for track_index, column in enumerate(assignment):
        if 0 <= column < n_detections and distance[track_index, column] <= threshold + _EPS:
            matched.append((track_index, column))
            matched_tracks.add(track_index)
            matched_detections.add(column)
    unmatched_tracks = [i for i in range(n_tracks) if i not in matched_tracks]
    unmatched_detections = [j for j in range(n_detections) if j not in matched_detections]
    return matched, unmatched_tracks, unmatched_detections


class _KalmanBoxFilter:
    """Kalman filter kotak wajah: state [cx, cy, w, h, vx, vy, vw, vh].

    Satuan waktu adalah langkah frame (`frame_rate`) seperti ByteTrack asli,
    sehingga perilaku tetap dekat dengan implementasi acuan.
    """

    def __init__(self, detection: Detection) -> None:
        cx, cy = detection.center
        height = max(float(detection.h), 1.0)
        self.mean = np.array(
            [cx, cy, float(detection.w), height, 0.0, 0.0, 0.0, 0.0], dtype=np.float64
        )
        position_std = _STD_WEIGHT_POSITION * height
        velocity_std = _STD_WEIGHT_VELOCITY * height
        self.covariance = np.diag(
            [
                position_std**2,
                position_std**2,
                position_std**2,
                position_std**2,
                velocity_std**2,
                velocity_std**2,
                velocity_std**2,
                velocity_std**2,
            ]
        )

    def predict(self, steps: float) -> None:
        if steps <= 0.0:
            return
        transition = np.eye(8, dtype=np.float64)
        for index in range(4):
            transition[index, index + 4] = steps
        height = max(float(self.mean[3]), 1.0)
        position_std = _STD_WEIGHT_POSITION * height
        velocity_std = _STD_WEIGHT_VELOCITY * height
        process = np.diag(
            [
                (position_std**2) * steps,
                (position_std**2) * steps,
                (position_std**2) * steps,
                (position_std**2) * steps,
                (velocity_std**2) * steps,
                (velocity_std**2) * steps,
                (velocity_std**2) * steps,
                (velocity_std**2) * steps,
            ]
        )
        self.mean = transition @ self.mean
        self.mean[2] = max(float(self.mean[2]), 1.0)
        self.mean[3] = max(float(self.mean[3]), 1.0)
        self.covariance = transition @ self.covariance @ transition.T + process

    def update(self, detection: Detection) -> None:
        cx, cy = detection.center
        measurement = np.array([cx, cy, float(detection.w), float(detection.h)], dtype=np.float64)
        observation = np.zeros((4, 8), dtype=np.float64)
        observation[:4, :4] = np.eye(4)
        height = max(float(self.mean[3]), 1.0)
        measurement_std = _STD_WEIGHT_POSITION * height
        noise = np.diag([measurement_std**2] * 4)
        residual_covariance = observation @ self.covariance @ observation.T + noise
        gain = self.covariance @ observation.T @ np.linalg.inv(residual_covariance)
        innovation = measurement - observation @ self.mean
        self.mean = self.mean + gain @ innovation
        identity = np.eye(8, dtype=np.float64)
        self.covariance = (identity - gain @ observation) @ self.covariance
        self.covariance = (self.covariance + self.covariance.T) / 2.0
        self.mean[2] = max(float(self.mean[2]), 1.0)
        self.mean[3] = max(float(self.mean[3]), 1.0)

    @property
    def box(self) -> tuple[float, float, float, float]:
        cx, cy, width, height = (float(value) for value in self.mean[:4])
        width = max(width, 1.0)
        height = max(height, 1.0)
        return cx - width / 2.0, cy - height / 2.0, width, height

    @property
    def xyxy(self) -> tuple[float, float, float, float]:
        x, y, width, height = self.box
        return x, y, x + width, y + height


class _TrackedObject:
    """Representasi internal lintasan (Kalman + metadata ByteTrack)."""

    def __init__(self, track_id: int, detection: Detection, timestamp: float) -> None:
        self.track_id = track_id
        self.filter = _KalmanBoxFilter(detection)
        self.score = float(detection.score)
        self.state = TrackState.TRACKED
        self.age = 1
        self.hits = 1
        self.missed = 0
        self.first_ts = timestamp
        self.last_ts = timestamp
        self.last_predict_ts = timestamp

    def predict(self, timestamp: float, frame_rate: float) -> None:
        steps = max((timestamp - self.last_predict_ts) * frame_rate, 0.0)
        self.filter.predict(steps)
        self.last_predict_ts = timestamp

    def update(self, detection: Detection, timestamp: float) -> None:
        self.filter.update(detection)
        self.score = float(detection.score)
        self.state = TrackState.TRACKED
        self.hits += 1
        self.missed = 0
        self.last_ts = timestamp

    def mark_missed(self) -> None:
        if self.state == TrackState.TRACKED:
            self.state = TrackState.LOST
        self.missed += 1

    def snapshot(self) -> Track:
        x, y, width, height = self.filter.box
        return Track(
            track_id=self.track_id,
            x=x,
            y=y,
            w=width,
            h=height,
            score=self.score,
            state=self.state,
            age=self.age,
            hits=self.hits,
            missed=self.missed,
            first_ts=self.first_ts,
            last_ts=self.last_ts,
        )


class ByteTracker:
    """ByteTrack untuk kotak wajah.

    Parameter mengikuti ByteTrack dan SSOT §13:
    - `track_thresh` / `low_thresh`: ambang skor tinggi/rendah detektor.
    - `match_thresh`: batas jarak `1 - IoU` asosiasi pertama.
    - `second_match_thresh`: batas jarak asosiasi kedua (skor rendah).
    - `max_age_s`: lama lintasan LOST dipertahankan sebelum dihapus.
    - `frame_rate`: FPS nominal untuk prediksi Kalman bila stempel waktu
      berjarak tetap.
    """

    def __init__(
        self,
        *,
        track_thresh: float = 0.5,
        low_thresh: float = 0.1,
        match_thresh: float = 0.8,
        second_match_thresh: float = 0.5,
        max_age_s: float = 1.0,
        frame_rate: float = 12.0,
    ) -> None:
        self.track_thresh = _validate_probability("track_thresh", track_thresh)
        self.low_thresh = _validate_probability("low_thresh", low_thresh)
        if self.low_thresh > self.track_thresh:
            raise ValueError("low_thresh tidak boleh lebih besar dari track_thresh")
        self.match_thresh = _validate_probability("match_thresh", match_thresh)
        self.second_match_thresh = _validate_probability("second_match_thresh", second_match_thresh)
        self.max_age_s = _validate_non_negative("max_age_s", max_age_s)
        self.frame_rate = _validate_positive("frame_rate", frame_rate)

        self._tracks: list[_TrackedObject] = []
        self._next_id = 1
        self._last_timestamp: float | None = None

    @property
    def next_track_id(self) -> int:
        """ID berikutnya yang akan diberikan (ID tidak pernah dipakai ulang)."""

        return self._next_id

    @property
    def live_track_count(self) -> int:
        return len(self._tracks)

    def update(
        self,
        detections: Sequence[Detection],
        timestamp: float,
    ) -> list[Track]:
        """Proses satu frame dan kembalikan lintasan berstatus TRACKED."""

        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            raise ValueError("timestamp harus berupa angka detik")
        now = float(timestamp)
        if not math.isfinite(now):
            raise ValueError("timestamp harus berhingga")
        if self._last_timestamp is not None and now < self._last_timestamp:
            raise ValueError("timestamp tidak boleh mundur")

        # Buang lintasan LOST yang sudah melewati max_age_s sebelum asosiasi.
        self._tracks = [
            track
            for track in self._tracks
            if not (track.state == TrackState.LOST and now - track.last_ts > self.max_age_s)
        ]

        detections = list(detections)
        high: list[Detection] = []
        low: list[Detection] = []
        for detection in detections:
            if not isinstance(detection, Detection):
                raise TypeError("detections harus berisi Detection")
            if detection.score >= self.track_thresh:
                high.append(detection)
            elif detection.score >= self.low_thresh:
                low.append(detection)

        for track in self._tracks:
            track.predict(now, self.frame_rate)
            track.age += 1

        matched_tracks: set[int] = set()
        new_tracks: list[_TrackedObject] = []

        # Asosiasi pertama: semua lintasan (TRACKED + LOST) dengan deteksi skor tinggi.
        all_boxes = np.asarray([track.filter.xyxy for track in self._tracks], dtype=np.float64)
        high_boxes = self._boxes_xyxy(high)
        matches, _unmatched_track_indices, unmatched_high = _associate(
            all_boxes, high_boxes, self.match_thresh
        )
        for track_index, detection_index in matches:
            track = self._tracks[track_index]
            track.update(high[detection_index], now)
            matched_tracks.add(track_index)

        # Asosiasi kedua: lintasan TRACKED tersisa dengan deteksi skor rendah.
        remaining_indices = [
            index
            for index, track in enumerate(self._tracks)
            if index not in matched_tracks and track.state == TrackState.TRACKED
        ]
        if remaining_indices and low:
            remaining_boxes = np.asarray(
                [self._tracks[index].filter.xyxy for index in remaining_indices],
                dtype=np.float64,
            )
            low_boxes = self._boxes_xyxy(low)
            second_matches, _unmatched_remaining, _ = _associate(
                remaining_boxes, low_boxes, self.second_match_thresh
            )
            matched_remaining = {index for index, _ in second_matches}
            for local_track_index, detection_index in second_matches:
                track = self._tracks[remaining_indices[local_track_index]]
                track.update(low[detection_index], now)
                matched_tracks.add(remaining_indices[local_track_index])
            # Tandai lintasan yang tak cocok di asosiasi kedua.
            for local_index, track_index in enumerate(remaining_indices):
                if local_index not in matched_remaining:
                    track = self._tracks[track_index]
                    track.mark_missed()
        else:
            for track_index in remaining_indices:
                track = self._tracks[track_index]
                track.mark_missed()

        # Lintasan LOST yang tak cocok tetap LOST dan missed bertambah.
        for track_index, track in enumerate(self._tracks):
            if track_index in matched_tracks:
                continue
            if track.state == TrackState.LOST and track_index not in remaining_indices:
                track.missed += 1

        # Deteksi skor tinggi yang tak cocok menjadi lintasan baru.
        for detection_index in unmatched_high:
            detection = high[detection_index]
            track = _TrackedObject(self._next_id, detection, now)
            self._next_id += 1
            new_tracks.append(track)

        # Buang lintasan LOST yang sudah kedaluwarsa setelah pembaruan.
        surviving = [
            track
            for track in self._tracks
            if not (
                track.state == TrackState.LOST
                and (
                    now - track.last_ts > self.max_age_s
                    or (self.max_age_s == 0 and track.missed > 0)
                )
            )
        ]
        self._tracks = [*surviving, *new_tracks]
        self._last_timestamp = now

        active = [track.snapshot() for track in self._tracks if track.state == TrackState.TRACKED]
        active.sort(key=lambda track: track.track_id)
        return active

    @staticmethod
    def _boxes_xyxy(detections: Sequence[Detection]) -> np.ndarray:
        if not detections:
            return np.zeros((0, 4), dtype=np.float64)
        return np.asarray([[d.x, d.y, d.x + d.w, d.y + d.h] for d in detections], dtype=np.float64)


__all__ = [
    "ByteTracker",
    "Detection",
    "Track",
    "TrackState",
    "iou_matrix",
]
