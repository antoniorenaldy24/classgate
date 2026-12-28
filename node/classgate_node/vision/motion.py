"""MotionGate dan masker privasi ROI.

Pemilik: SC — SC-04.
Rujukan: SSOT §5.2, §13.

Alur pemakaian di pipeline: frame dari FrameSource diperiksa `MotionGate`
(gerakan hanya dihitung di dalam ROI); frame yang lolos dimasker dengan
`PrivacyMasker` sebelum diberikan ke FaceDetector. Semua operasi hanya di RAM.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import replace

import cv2
import numpy as np

from ..interfaces import Frame

Point = tuple[float, float]
Polygon = tuple[Point, ...]

DEFAULT_PIXEL_DELTA = 25
DEFAULT_MIN_CHANGED_RATIO = 0.002
DEFAULT_BLUR_KSIZE = 5
DEFAULT_MORPH_KSIZE = 3


def _as_point(value: object) -> Point | None:
    if isinstance(value, np.ndarray):
        if value.ndim != 1:
            return None
        value = value.tolist()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        return None
    x, y = value
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, (int, float, np.integer, np.floating)):
        return None
    if not isinstance(y, (int, float, np.integer, np.floating)):
        return None
    fx, fy = float(x), float(y)
    if not (math.isfinite(fx) and math.isfinite(fy)):
        return None
    return fx, fy


def _parse_polygon(value: object) -> Polygon:
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError("poligon harus berupa daftar titik [x, y]")
    if len(value) < 3:
        raise ValueError("poligon membutuhkan minimal 3 titik")
    points: list[Point] = []
    for item in value:
        point = _as_point(item)
        if point is None:
            raise ValueError("setiap titik poligon harus berupa dua angka berhingga")
        points.append(point)
    return tuple(points)


def normalize_polygons(value: object) -> tuple[Polygon, ...]:
    """Ubah ROI/masker dari profil menjadi tuple poligon yang tervalidasi.

    Menerima satu poligon (`[[x, y], ...]`) atau daftar poligon
    (`[[[x, y], ...], ...]`), termasuk array NumPy. Nilai kosong/None berarti
    tidak ada poligon.
    """

    if value is None:
        return ()
    if isinstance(value, np.ndarray):
        if value.size == 0:
            return ()
        value = value.tolist()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError("poligon harus berupa daftar titik [x, y]")
    if len(value) == 0:
        return ()

    # Satu poligon: semua elemen berupa titik.
    parsed = [_as_point(item) for item in value]
    if all(point is not None for point in parsed):
        polygon = tuple(point for point in parsed if point is not None)
        if len(polygon) < 3:
            raise ValueError("poligon membutuhkan minimal 3 titik")
        return (polygon,)

    # Daftar poligon: setiap elemen adalah poligon.
    return tuple(_parse_polygon(item) for item in value)


def polygon_mask(shape: tuple[int, int], polygons: Sequence[Polygon]) -> np.ndarray:
    """Buat masker biner uint8 (0/255) untuk poligon pada ukuran (tinggi, lebar)."""

    if len(shape) != 2 or shape[0] <= 0 or shape[1] <= 0:
        raise ValueError("shape citra harus (tinggi, lebar) positif")
    mask = np.zeros((shape[0], shape[1]), dtype=np.uint8)
    if not polygons:
        return mask
    points = [np.rint(np.asarray(poly, dtype=np.float64)).astype(np.int32) for poly in polygons]
    cv2.fillPoly(mask, points, 255)
    return mask


def _require_image(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray):
        raise TypeError("citra harus berupa numpy.ndarray")
    if image.size == 0:
        raise ValueError("citra kosong")
    if image.dtype != np.uint8:
        raise ValueError("citra harus bertipe uint8")
    if image.ndim == 2:
        return image
    if image.ndim == 3 and image.shape[2] == 3:
        return image
    raise ValueError("citra harus grayscale 2D atau BGR 3 kanal")


def _frame_image(frame_or_image: Frame | np.ndarray) -> np.ndarray:
    image = frame_or_image.image if isinstance(frame_or_image, Frame) else frame_or_image
    return _require_image(image)


def _to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _validate_ksize(name: str, value: int, *, allow_zero: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} harus bilangan bulat")
    if allow_zero and value == 0:
        return
    if value < 1 or value % 2 == 0:
        raise ValueError(f"{name} harus ganjil dan positif")


class MotionGate:
    """Lewati frame yang tidak ada gerakan di ROI.

    Gerakan dideteksi dari selisih frame berurutan pada citra grayscale yang
    dihaluskan, dibatasi ke masker ROI. Frame pertama (atau frame dengan ukuran
    berubah) selalu diteruskan untuk membentuk acuan.
    """

    def __init__(
        self,
        roi: object = None,
        *,
        pixel_delta: int = DEFAULT_PIXEL_DELTA,
        min_changed_ratio: float = DEFAULT_MIN_CHANGED_RATIO,
        blur_ksize: int = DEFAULT_BLUR_KSIZE,
        morph_ksize: int = DEFAULT_MORPH_KSIZE,
    ) -> None:
        if isinstance(pixel_delta, bool) or not isinstance(pixel_delta, int):
            raise ValueError("pixel_delta harus bilangan bulat")
        if not 1 <= pixel_delta <= 255:
            raise ValueError("pixel_delta harus 1..255")
        if not 0 < min_changed_ratio <= 1:
            raise ValueError("min_changed_ratio harus (0, 1]")
        _validate_ksize("blur_ksize", blur_ksize)
        _validate_ksize("morph_ksize", morph_ksize, allow_zero=True)

        self.polygons = normalize_polygons(roi)
        self.pixel_delta = pixel_delta
        self.min_changed_ratio = float(min_changed_ratio)
        self.blur_ksize = blur_ksize
        self.morph_ksize = morph_ksize

        self._previous: np.ndarray | None = None
        self._roi_cache_shape: tuple[int, int] | None = None
        self._roi_mask: np.ndarray | None = None
        self._roi_pixels = 0

    @classmethod
    def from_profile(cls, profile: Mapping[str, object], **kwargs: object) -> MotionGate:
        """Buat MotionGate dari `placement_profile` hasil ConfigSync."""

        return cls(roi=profile.get("roi"), **kwargs)

    def reset(self) -> None:
        """Kosongkan acuan gerakan (misalnya setelah profil penempatan berubah)."""

        self._previous = None

    def _prepare_roi(self, shape: tuple[int, int]) -> tuple[np.ndarray | None, int]:
        if not self.polygons:
            return None, shape[0] * shape[1]
        if self._roi_cache_shape != shape or self._roi_mask is None:
            mask = polygon_mask(shape, self.polygons)
            self._roi_cache_shape = shape
            self._roi_mask = mask
            self._roi_pixels = int(cv2.countNonZero(mask))
        return self._roi_mask, self._roi_pixels

    def should_process(self, frame_or_image: Frame | np.ndarray) -> bool:
        """Perbarui acuan dan kembalikan True bila ada gerakan di ROI."""

        image = _frame_image(frame_or_image)
        gray = _to_gray(image)
        if self.blur_ksize > 1:
            gray = cv2.GaussianBlur(gray, (self.blur_ksize, self.blur_ksize), 0)

        if self._previous is None or self._previous.shape != gray.shape:
            self._previous = gray.copy()
            return True

        diff = cv2.absdiff(gray, self._previous)
        self._previous = gray.copy()
        _, binary = cv2.threshold(diff, self.pixel_delta, 255, cv2.THRESH_BINARY)
        if self.morph_ksize > 0:
            kernel = np.ones((self.morph_ksize, self.morph_ksize), dtype=np.uint8)
            binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)

        roi_mask, total = self._prepare_roi(gray.shape[:2])
        if total <= 0:
            return False
        if roi_mask is not None:
            binary = cv2.bitwise_and(binary, roi_mask)
        changed = int(cv2.countNonZero(binary))
        return changed / total >= self.min_changed_ratio

    def filter_frames(self, frames: Iterable[Frame]) -> Iterator[Frame]:
        """Hasilkan hanya frame yang memiliki gerakan di ROI."""

        for frame in frames:
            if self.should_process(frame):
                yield frame


class PrivacyMasker:
    """Tutup area masker (misalnya jendela/latar sensitif) sebelum deteksi.

    Area poligon diisi warna solid (bawaan hitam) pada salinan citra; citra
    masukan dan metadata Frame lain tidak diubah.
    """

    def __init__(self, masker: object = None, *, fill_value: int = 0) -> None:
        if isinstance(fill_value, bool) or not isinstance(fill_value, int):
            raise ValueError("fill_value harus bilangan bulat")
        if not 0 <= fill_value <= 255:
            raise ValueError("fill_value harus 0..255")
        self.polygons = normalize_polygons(masker)
        self.fill_value = fill_value

    @classmethod
    def from_profile(cls, profile: Mapping[str, object], **kwargs: object) -> PrivacyMasker:
        """Buat PrivacyMasker dari `placement_profile` hasil ConfigSync."""

        return cls(masker=profile.get("masker"), **kwargs)

    def mask_image(self, image: np.ndarray) -> np.ndarray:
        """Kembalikan salinan citra dengan seluruh poligon masker ditutup."""

        return self._fill(image, (1.0, 1.0))

    def _fill(self, image: np.ndarray, scale: tuple[float, float]) -> np.ndarray:
        masked = _require_image(image).copy()
        if not self.polygons:
            return masked
        points = [
            np.rint(np.asarray(poly, dtype=np.float64) * scale).astype(np.int32)
            for poly in self.polygons
        ]
        if masked.ndim == 2:
            color: int | tuple[int, ...] = self.fill_value
        else:
            color = (self.fill_value,) * int(masked.shape[2])
        cv2.fillPoly(masked, points, color)
        return masked

    def apply(self, frame: Frame) -> Frame:
        """Terapkan masker pada Frame dan kembalikan Frame baru di RAM."""

        if not isinstance(frame, Frame):
            raise TypeError("apply membutuhkan Frame")
        full = frame.full
        if full is not None and self.polygons:
            # Poligon memakai piksel gambar kecil; gambar asli harus ikut tertutup.
            height, width = frame.image.shape[:2]
            full = self._fill(full, (full.shape[1] / width, full.shape[0] / height))
        return replace(frame, image=self.mask_image(frame.image), full=full)


def mask_frame(frame: Frame, masker: object) -> Frame:
    """Pintasan menerapkan daftar poligon/`placement_profile` ke satu Frame."""

    if isinstance(masker, Mapping):
        masker = masker.get("masker")
    return PrivacyMasker(masker).apply(frame)


__all__ = [
    "MotionGate",
    "PrivacyMasker",
    "Polygon",
    "mask_frame",
    "normalize_polygons",
    "polygon_mask",
]
