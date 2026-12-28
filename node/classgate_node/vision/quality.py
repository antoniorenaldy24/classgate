"""QualityGate dan pemilihan crop terbaik per lintasan.

Pemilik: SC — SC-07.
Rujukan: SSOT §5.2, §8.5, §9.1, §13.

QualityGate menilai setiap kotak wajah dari FaceDetector memakai lima titik
landmark: lebar wajah, sudut yaw/pitch, varians Laplacian, dan frontalitas.
Skor kandidat adalah ``lebar × ketajaman × frontalitas``. Hanya crop yang lolos
ambang yang disimpan di RAM, maksimal ``max_crops_per_track`` per lintasan.
Saat lintasan selesai, pemanggil memanggil :meth:`QualityGate.finalize` untuk
mendapatkan crop terbaik (paling banyak ``k_best``) atau penanda T1 bila crop
layak kurang dari ``n_min``, lalu :meth:`QualityGate.forget` untuk membuang
crop dari RAM (INV-01).

Urutan lima landmark mengikuti keluaran FaceDetector: dua titik mata
(indeks 0–1), ujung hidung (indeks 2), dan dua sudut mulut (indeks 3–4).
Urutan kiri/kanan di dalam pasangan tidak memengaruhi metrik karena keduanya
dirata-ratakan. Semua operasi hanya di RAM; modul ini tidak pernah menulis
citra ke disk.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

import cv2
import numpy as np

from ..interfaces import FaceBox, Frame

DEFAULT_MIN_FACE_PX = 80
DEFAULT_MAX_YAW_DEG = 25.0
DEFAULT_MAX_PITCH_DEG = 20.0
# SSOT §13: min_sharpness diambil dari persentil-10 data S1 (belum tersedia).
# Nilai 0.0 adalah netral sampai parameter hasil kalibrasi diberikan lewat
# ConfigSync/from_parameters, bukan ambang kalibrasi yang ditebak.
DEFAULT_MIN_SHARPNESS = 0.0
DEFAULT_N_MIN = 5
DEFAULT_K_BEST = 3
DEFAULT_MAX_CROPS_PER_TRACK = 10
CONTEXT_SCALE = 2.7
"""Lebar potongan konteks terhadap kotak wajah; MiniFASNet ``2.7_80x80`` dilatih begitu."""

Point = tuple[float, float]
_EPS = 1e-9


def _require_number(name: str, value: object, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} harus berhingga")
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _require_int(name: str, value: object, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} harus bilangan bulat")
    number = int(value)
    if number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _require_track_id(track_id: object) -> int:
    if isinstance(track_id, bool) or not isinstance(track_id, (int, np.integer)):
        raise ValueError("track_id harus bilangan bulat")
    number = int(track_id)
    if number < 0:
        raise ValueError("track_id tidak boleh negatif")
    return number


def _require_image(value: Frame | np.ndarray) -> np.ndarray:
    image = value.image if isinstance(value, Frame) else value
    if not isinstance(image, np.ndarray):
        raise TypeError("citra harus berupa numpy.ndarray atau Frame")
    if image.size == 0:
        raise ValueError("citra kosong")
    if image.dtype != np.uint8:
        raise ValueError("citra harus bertipe uint8")
    if image.ndim == 2:
        return image
    if image.ndim == 3 and image.shape[2] == 3:
        return image
    raise ValueError("citra harus grayscale 2D atau BGR 3 kanal")


def _parse_landmarks(landmarks: object) -> tuple[Point, ...] | None:
    if isinstance(landmarks, np.ndarray):
        landmarks = landmarks.tolist()
    if isinstance(landmarks, (str, bytes)) or not isinstance(landmarks, Sequence):
        return None
    if len(landmarks) != 5:
        return None
    parsed: list[Point] = []
    for item in landmarks:
        if isinstance(item, np.ndarray):
            if item.ndim != 1:
                return None
            item = item.tolist()
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            return None
        raw_x, raw_y = item
        if isinstance(raw_x, bool) or isinstance(raw_y, bool):
            return None
        if not isinstance(raw_x, (int, float, np.integer, np.floating)):
            return None
        if not isinstance(raw_y, (int, float, np.integer, np.floating)):
            return None
        x, y = float(raw_x), float(raw_y)
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        parsed.append((x, y))
    return tuple(parsed)


def _measure_pose(landmarks: Sequence[Point]) -> tuple[float, float] | None:
    """Kembalikan (yaw_deg, pitch_deg) atau None bila geometri rusak."""

    eye_a = np.asarray(landmarks[0], dtype=np.float64)
    eye_b = np.asarray(landmarks[1], dtype=np.float64)
    nose = np.asarray(landmarks[2], dtype=np.float64)
    mouth_a = np.asarray(landmarks[3], dtype=np.float64)
    mouth_b = np.asarray(landmarks[4], dtype=np.float64)

    eye_mid = (eye_a + eye_b) / 2.0
    eye_vec = eye_b - eye_a
    eye_dist = float(np.linalg.norm(eye_vec))
    mouth_mid = (mouth_a + mouth_b) / 2.0
    face_axis = mouth_mid - eye_mid
    axis_len = float(np.linalg.norm(face_axis))
    if eye_dist <= _EPS or axis_len <= _EPS:
        return None

    eye_unit = eye_vec / eye_dist
    face_unit = face_axis / axis_len

    yaw_offset = float(np.dot(nose - eye_mid, eye_unit))
    yaw_rad = math.atan2(yaw_offset, eye_dist)

    # Pada wajah frontal, ujung hidung berada di sekitar pertengahan garis
    # mata–mulut. Menunduk menggeser hidung ke arah mulut (pitch positif).
    vertical_offset = float(np.dot(nose - (eye_mid + mouth_mid) / 2.0, face_unit))
    pitch_rad = math.atan2(vertical_offset, axis_len / 2.0)

    return math.degrees(yaw_rad), math.degrees(pitch_rad)


def _frontality(angle_deg: float, limit_deg: float) -> float:
    """1 untuk wajah lurus, turun lurus sampai 0 di batas sudut.

    Cosinus hampir datar (0,91 pada 25 derajat), sehingga wajah menyamping yang tajam
    dulu memenuhi simpanan dan menahan gambar lurus yang datang belakangan.
    """

    if limit_deg <= 0.0:
        return 1.0 if angle_deg == 0.0 else 0.0
    return max(0.0, 1.0 - abs(angle_deg) / limit_deg)


def full_view(frame: Frame, box: FaceBox) -> tuple[np.ndarray, FaceBox]:
    """Gambar asli kamera beserta kotak dan landmark yang diskalakan kepadanya.

    Deteksi memakai gambar kecil agar ringan; wajah dipotong dari gambar asli agar
    detailnya tidak hilang. Tanpa gambar asli, masukan dikembalikan apa adanya.
    """

    landmarks = _parse_landmarks(box.landmarks)
    if frame.full is None or landmarks is None:
        return frame.image, box
    height, width = frame.image.shape[:2]
    sx, sy = frame.full.shape[1] / width, frame.full.shape[0] / height
    return frame.full, replace(
        box,
        x=box.x * sx,
        y=box.y * sy,
        w=box.w * sx,
        h=box.h * sy,
        landmarks=tuple((x * sx, y * sy) for x, y in landmarks),
    )


def context_crop(image: np.ndarray, box: FaceBox) -> tuple[np.ndarray, tuple[int, int]]:
    """Potong wajah beserta sekelilingnya; kembalikan salinan RAM dan titik kiri atasnya.

    Mengikuti pemotongan rujukan Silent-Face-Anti-Spoofing: 2,7 kali kotak wajah,
    digeser agar tetap di dalam gambar.
    """

    height, width = image.shape[:2]
    w, h = float(box.w), float(box.h)
    if w <= 0.0 or h <= 0.0:
        raise ValueError("kotak wajah kosong")
    scale = min((height - 1) / h, (width - 1) / w, CONTEXT_SCALE)
    half_w, half_h = w * scale / 2.0, h * scale / 2.0
    center_x = min(max(float(box.x) + w / 2.0, half_w), width - 1 - half_w)
    center_y = min(max(float(box.y) + h / 2.0, half_h), height - 1 - half_h)
    x1, y1 = max(0, int(center_x - half_w)), max(0, int(center_y - half_h))
    x2, y2 = int(center_x + half_w) + 1, int(center_y + half_h) + 1
    return image[y1:y2, x1:x2].copy(), (x1, y1)


def _laplacian_variance(crop: np.ndarray) -> float:
    gray = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    response = cv2.Laplacian(gray, cv2.CV_64F)
    variance = float(response.var())
    if not math.isfinite(variance) or variance < 0.0:
        return 0.0
    return variance


@dataclass(frozen=True)
class CropQuality:
    """Hasil penilaian satu kandidat crop wajah."""

    width_px: float
    height_px: float
    yaw_deg: float | None
    pitch_deg: float | None
    sharpness: float
    frontality: float
    score: float
    eligible: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class CropCandidate:
    """Crop wajah di RAM beserta landmark relatif terhadap crop."""

    image: np.ndarray
    landmarks: tuple[Point, ...]
    quality: CropQuality
    context: np.ndarray | None = None
    """Potongan 2,7 kali kotak wajah untuk PAD dan penyelarasan."""
    context_landmarks: tuple[Point, ...] = ()


@dataclass(frozen=True)
class QualityResult:
    """Keputusan QualityGate untuk satu lintasan yang selesai."""

    track_id: int
    crop_layak: bool
    n_layak: int
    n_min: int
    k_best: int
    selected: tuple[CropCandidate, ...] = ()

    @property
    def t1(self) -> bool:
        """True bila lintasan harus dilaporkan sebagai T1_QUALITY."""

        return not self.crop_layak

    @property
    def crops(self) -> tuple[np.ndarray, ...]:
        """Citra crop terpilih (hanya di RAM)."""

        return tuple(item.image for item in self.selected)

    @property
    def pad_crops(self) -> tuple[np.ndarray, ...]:
        """Potongan dengan konteks sekitar wajah untuk PAD (hanya di RAM)."""

        return tuple(item.image if item.context is None else item.context for item in self.selected)

    @property
    def landmarks(self) -> tuple[tuple[Point, ...], ...]:
        """Lima landmark relatif crop untuk tiap crop terpilih."""

        return tuple(item.landmarks for item in self.selected)


class QualityGate:
    """Saring crop wajah layak dan pilih ``k_best`` terbaik per lintasan."""

    def __init__(
        self,
        *,
        min_face_px: int = DEFAULT_MIN_FACE_PX,
        max_yaw_deg: float = DEFAULT_MAX_YAW_DEG,
        max_pitch_deg: float = DEFAULT_MAX_PITCH_DEG,
        min_sharpness: float = DEFAULT_MIN_SHARPNESS,
        n_min: int = DEFAULT_N_MIN,
        k_best: int = DEFAULT_K_BEST,
        max_crops_per_track: int = DEFAULT_MAX_CROPS_PER_TRACK,
    ) -> None:
        self.min_face_px = _require_int("min_face_px", min_face_px, minimum=0)
        self.max_yaw_deg = _require_number("max_yaw_deg", max_yaw_deg, minimum=0.0)
        self.max_pitch_deg = _require_number("max_pitch_deg", max_pitch_deg, minimum=0.0)
        if self.max_yaw_deg > 180.0:
            raise ValueError("max_yaw_deg harus <= 180")
        if self.max_pitch_deg > 180.0:
            raise ValueError("max_pitch_deg harus <= 180")
        self.min_sharpness = _require_number("min_sharpness", min_sharpness, minimum=0.0)
        self.n_min = _require_int("n_min", n_min, minimum=0)
        self.k_best = _require_int("k_best", k_best, minimum=1)
        self.max_crops_per_track = _require_int(
            "max_crops_per_track", max_crops_per_track, minimum=1
        )
        # track_id -> daftar (urutan_masuk, kandidat)
        self._tracks: dict[int, list[tuple[int, CropCandidate]]] = {}
        self._sequence = 0

    @classmethod
    def from_parameters(
        cls,
        parameters: Mapping[str, object],
        **overrides: object,
    ) -> QualityGate:
        """Buat QualityGate dari parameter sistem ConfigSync (SSOT §13)."""

        if not isinstance(parameters, Mapping):
            raise TypeError("parameters harus berupa mapping")
        values: dict[str, object] = {
            "min_face_px": parameters.get("min_face_px", DEFAULT_MIN_FACE_PX),
            "max_yaw_deg": parameters.get("max_yaw_deg", DEFAULT_MAX_YAW_DEG),
            "max_pitch_deg": parameters.get("max_pitch_deg", DEFAULT_MAX_PITCH_DEG),
            "min_sharpness": parameters.get("min_sharpness", DEFAULT_MIN_SHARPNESS),
            "n_min": parameters.get("n_min", DEFAULT_N_MIN),
            "k_best": parameters.get("k_best", DEFAULT_K_BEST),
            "max_crops_per_track": parameters.get(
                "max_crops_per_track", DEFAULT_MAX_CROPS_PER_TRACK
            ),
        }
        allowed = set(values)
        unknown = set(overrides) - allowed
        if unknown:
            raise TypeError(f"parameter QualityGate tidak dikenal: {sorted(unknown)}")
        values.update(overrides)
        return cls(**values)  # type: ignore[arg-type]

    @property
    def active_tracks(self) -> int:
        """Jumlah lintasan yang masih menyimpan crop di RAM."""

        return len(self._tracks)

    def stored_count(self, track_id: int) -> int:
        """Jumlah crop layak yang tersimpan untuk satu lintasan."""

        return len(self._tracks.get(_require_track_id(track_id), ()))

    def reset(self) -> None:
        """Kosongkan seluruh crop di RAM (misalnya saat profil berubah)."""

        self._tracks.clear()

    def forget(self, track_id: int) -> None:
        """Buang semua crop satu lintasan dari RAM (wajib setelah keputusan)."""

        self._tracks.pop(_require_track_id(track_id), None)

    def assess(self, image_or_frame: Frame | np.ndarray, box: FaceBox) -> CropQuality:
        """Nilai satu kotak wajah tanpa menyimpannya ke state lintasan."""

        return self._assess(*self._source(image_or_frame, box)).quality

    def observe(
        self,
        image_or_frame: Frame | np.ndarray,
        box: FaceBox,
        *,
        track_id: int,
    ) -> CropQuality:
        """Nilai satu kotak wajah dan simpan crop bila layak.

        Hanya crop yang lolos ambang yang masuk ke penyimpanan ring lintasan;
        daftar dipertahankan terurut skor tertinggi dan dibatasi
        ``max_crops_per_track``.
        """

        track = _require_track_id(track_id)
        assessment = self._assess(*self._source(image_or_frame, box))
        candidate = assessment.candidate
        if candidate is None or not candidate.quality.eligible:
            return assessment.quality

        entries = self._tracks.setdefault(track, [])
        entries.append((self._sequence, candidate))
        self._sequence += 1
        entries.sort(key=lambda item: (-item[1].quality.score, item[0]))
        if len(entries) > self.max_crops_per_track:
            del entries[self.max_crops_per_track :]
        return assessment.quality

    def finalize(self, track_id: int) -> QualityResult:
        """Tentukan T1 atau pilih ``k_best`` crop layak tanpa menghapus state."""

        track = _require_track_id(track_id)
        entries = self._tracks.get(track, [])
        n_layak = len(entries)
        crop_layak = n_layak >= self.n_min
        selected: tuple[CropCandidate, ...] = ()
        if crop_layak:
            selected = tuple(candidate for _, candidate in entries[: self.k_best])
        return QualityResult(
            track_id=track,
            crop_layak=crop_layak,
            n_layak=n_layak,
            n_min=self.n_min,
            k_best=self.k_best,
            selected=selected,
        )

    @staticmethod
    def _source(value: Frame | np.ndarray, box: FaceBox) -> tuple[np.ndarray, FaceBox]:
        """Lebar wajah diukur dalam piksel gambar asli kamera (``min_face_px``)."""

        image = _require_image(value)
        if isinstance(value, Frame) and value.full is not None and isinstance(box, FaceBox):
            image, box = full_view(value, box)
            image = _require_image(image)
        return image, box

    def _assess(self, image: np.ndarray, box: FaceBox) -> _Assessment:
        if not isinstance(box, FaceBox):
            raise TypeError("box harus berupa FaceBox")
        if any(isinstance(value, bool) for value in (box.x, box.y, box.w, box.h, box.score)):
            raise ValueError("kotak wajah harus berupa angka")
        try:
            x = float(box.x)
            y = float(box.y)
            w = float(box.w)
            h = float(box.h)
        except (TypeError, ValueError) as exc:
            raise ValueError("kotak wajah harus berupa angka") from exc
        if not all(math.isfinite(value) for value in (x, y, w, h)):
            return _invalid_assessment("kotak_tidak_valid")
        if w <= 0.0 or h <= 0.0:
            return _invalid_assessment("kotak_tidak_valid")

        height, width = image.shape[:2]
        x1 = max(0, int(math.floor(x)))
        y1 = max(0, int(math.floor(y)))
        x2 = min(width, int(math.ceil(x + w)))
        y2 = min(height, int(math.ceil(y + h)))
        if x2 <= x1 or y2 <= y1:
            return _invalid_assessment("kotak_tidak_valid")

        crop = image[y1:y2, x1:x2].copy()
        crop_w = float(x2 - x1)
        crop_h = float(y2 - y1)
        sharpness = _laplacian_variance(crop)

        landmarks = _parse_landmarks(box.landmarks)
        if landmarks is None:
            return _invalid_assessment(
                "landmark_tidak_lengkap",
                width_px=crop_w,
                height_px=crop_h,
                sharpness=sharpness,
            )

        pose = _measure_pose(landmarks)
        if pose is None:
            return _invalid_assessment(
                "geometri_landmark_tidak_valid",
                width_px=crop_w,
                height_px=crop_h,
                sharpness=sharpness,
            )
        yaw_deg, pitch_deg = pose
        frontality = _frontality(yaw_deg, self.max_yaw_deg) * _frontality(
            pitch_deg, self.max_pitch_deg
        )
        score = crop_w * sharpness * frontality

        reasons: list[str] = []
        if crop_w < self.min_face_px:
            reasons.append("lebar_wajah_kurang")
        if abs(yaw_deg) > self.max_yaw_deg:
            reasons.append("yaw_berlebih")
        if abs(pitch_deg) > self.max_pitch_deg:
            reasons.append("pitch_berlebih")
        if sharpness < self.min_sharpness:
            reasons.append("kurang_tajam")
        eligible = not reasons

        quality = CropQuality(
            width_px=crop_w,
            height_px=crop_h,
            yaw_deg=yaw_deg,
            pitch_deg=pitch_deg,
            sharpness=sharpness,
            frontality=frontality,
            score=score,
            eligible=eligible,
            reasons=tuple(reasons),
        )
        candidate: CropCandidate | None = None
        if eligible:
            relative_landmarks = tuple((point[0] - x1, point[1] - y1) for point in landmarks)
            context, (left, top) = context_crop(image, box)
            candidate = CropCandidate(
                image=crop,
                landmarks=relative_landmarks,
                quality=quality,
                context=context,
                context_landmarks=tuple((point[0] - left, point[1] - top) for point in landmarks),
            )
        return _Assessment(quality=quality, candidate=candidate)


@dataclass(frozen=True)
class _Assessment:
    quality: CropQuality
    candidate: CropCandidate | None


def _invalid_assessment(
    reason: str,
    *,
    width_px: float = 0.0,
    height_px: float = 0.0,
    sharpness: float = 0.0,
) -> _Assessment:
    quality = CropQuality(
        width_px=width_px,
        height_px=height_px,
        yaw_deg=None,
        pitch_deg=None,
        sharpness=sharpness,
        frontality=0.0,
        score=0.0,
        eligible=False,
        reasons=(reason,),
    )
    return _Assessment(quality=quality, candidate=None)


__all__ = [
    "CONTEXT_SCALE",
    "CropCandidate",
    "CropQuality",
    "DEFAULT_K_BEST",
    "DEFAULT_MAX_CROPS_PER_TRACK",
    "DEFAULT_MAX_PITCH_DEG",
    "DEFAULT_MAX_YAW_DEG",
    "DEFAULT_MIN_FACE_PX",
    "DEFAULT_MIN_SHARPNESS",
    "DEFAULT_N_MIN",
    "QualityGate",
    "QualityResult",
    "context_crop",
    "full_view",
]
