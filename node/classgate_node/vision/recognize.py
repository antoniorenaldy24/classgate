"""Alignment, embedder, dan pencocokan 1:N wajah.

Pemilik: SC — SC-08.
Rujukan: SSOT §5.2, §8.5, §9.1, §13, §15.

Modul ini menyediakan:

- :func:`align_face` untuk menyelaraskan lima landmark ke crop 112×112
  (template ArcFace) memakai transformasi similarity deterministik.
- Tiga implementasi :class:`~classgate_node.interfaces.Recognizer` untuk
  kandidat G-2: :class:`SFaceRecognizer`,
  :class:`MobileFaceNetRecognizer`, dan :class:`IResNet50Recognizer`. Model
  ONNX tidak di-commit; :class:`~classgate_node.interfaces.Recognizer` dapat
  memakai backend default (ONNX Runtime CPU / OpenCV FaceRecognizerSF) atau
  backend injeksi untuk uji.
- :class:`FaceMatcher` untuk merata-ratakan embedding crop, menormalisasi L2,
  mencocokkan 1:N ke roster sesi aktif (skor maksimum dari k template per
  siswa), dan menerapkan aturan ``tau_match`` + ``delta_margin``.

Semua operasi hanya di RAM dan tidak menulis citra ke disk (INV-01).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from ..interfaces import Recognizer
from .quality import CropCandidate

OUTPUT_SIZE_112 = (112, 112)
DEFAULT_SFACE_MODEL_VERSION = "sface-w600k-v1"
DEFAULT_MOBILEFACENET_MODEL_VERSION = "mobilefacenet-w600k-v1"
DEFAULT_IRESNET50_MODEL_VERSION = "iresnet50-w600k-v1"
DEFAULT_FAKE_MODEL_VERSION = "fake"
DEFAULT_TAU_MATCH = 0.65
DEFAULT_DELTA_MARGIN = 0.05
_EPS = 1e-9

# Lima titik template ArcFace 112×112:
# mata kiri (kiri gambar), mata kanan, ujung hidung, mulut kiri, mulut kanan.
ARCFACE_TEMPLATE_112 = np.asarray(
    (
        (38.2946, 51.6963),
        (73.5318, 51.5014),
        (56.0252, 71.7366),
        (41.5493, 92.3655),
        (70.7299, 92.2041),
    ),
    dtype=np.float64,
)

Point = tuple[float, float]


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


def _parse_landmarks(landmarks: object) -> np.ndarray:
    if isinstance(landmarks, np.ndarray):
        points = landmarks.tolist()
    elif isinstance(landmarks, (str, bytes)) or not isinstance(landmarks, Sequence):
        raise ValueError("landmarks harus berupa urutan lima titik [x, y]")
    else:
        points = landmarks
    if len(points) != 5:
        raise ValueError("alignment membutuhkan tepat 5 landmark")
    parsed: list[Point] = []
    for item in points:
        if isinstance(item, np.ndarray):
            if item.ndim != 1:
                raise ValueError("setiap landmark harus berupa dua angka")
            item = item.tolist()
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError("setiap landmark harus berupa dua angka")
        raw_x, raw_y = item
        if isinstance(raw_x, bool) or isinstance(raw_y, bool):
            raise ValueError("landmark tidak boleh boolean")
        if not isinstance(raw_x, (int, float, np.integer, np.floating)):
            raise ValueError("koordinat landmark harus berupa angka")
        if not isinstance(raw_y, (int, float, np.integer, np.floating)):
            raise ValueError("koordinat landmark harus berupa angka")
        x, y = float(raw_x), float(raw_y)
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("koordinat landmark harus berhingga")
        parsed.append((x, y))
    return np.asarray(parsed, dtype=np.float64)


def _require_bgr_image(image: object, *, name: str = "citra") -> np.ndarray:
    if not isinstance(image, np.ndarray):
        raise TypeError(f"{name} harus berupa numpy.ndarray")
    if image.size == 0:
        raise ValueError(f"{name} kosong")
    if image.dtype != np.uint8:
        raise ValueError(f"{name} harus bertipe uint8")
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.ndim == 3 and image.shape[2] == 3:
        return image
    raise ValueError(f"{name} harus grayscale 2D atau BGR 3 kanal")


def _require_aligned_crops(aligned_crops: object) -> list[np.ndarray]:
    if isinstance(aligned_crops, (str, bytes, np.ndarray)) or not isinstance(
        aligned_crops, Sequence
    ):
        raise TypeError("aligned_crops harus berupa urutan crop 112×112 BGR")
    crops: list[np.ndarray] = []
    for index, crop in enumerate(aligned_crops):
        if not isinstance(crop, np.ndarray):
            raise TypeError(f"crop ke-{index} harus berupa numpy.ndarray")
        if crop.dtype != np.uint8:
            raise ValueError(f"crop ke-{index} harus bertipe uint8")
        if crop.shape != (112, 112, 3):
            raise ValueError(f"crop ke-{index} harus berukuran (112, 112, 3), dapat {crop.shape}")
        crops.append(crop)
    if not crops:
        raise ValueError("aligned_crops tidak boleh kosong")
    return crops


def similarity_transform(
    source_landmarks: object,
    destination_landmarks: object = ARCFACE_TEMPLATE_112,
) -> np.ndarray:
    """Hitung matriks similarity 2×3 (rotasi, skala, translasi) paling sedikit kuadrat.

    Implementasi memakai aljabar kompleks sehingga deterministik dan tidak
    bergantung pada urutan singular value decomposition.
    """

    src = _parse_landmarks(source_landmarks)
    dst = (
        ARCFACE_TEMPLATE_112
        if destination_landmarks is ARCFACE_TEMPLATE_112
        else _parse_landmarks(destination_landmarks)
    )
    z_src = src[:, 0] + 1j * src[:, 1]
    z_dst = dst[:, 0] + 1j * dst[:, 1]
    src_mean = z_src.mean()
    dst_mean = z_dst.mean()
    src_centered = z_src - src_mean
    dst_centered = z_dst - dst_mean
    denominator = float(np.sum(np.abs(src_centered) ** 2))
    if denominator <= _EPS:
        raise ValueError("landmark sumber terdegenerasi")
    scale_rotation = complex(np.sum(np.conj(src_centered) * dst_centered) / denominator)
    if abs(scale_rotation) <= _EPS:
        raise ValueError("transformasi similarity tidak dapat dihitung")
    translation = dst_mean - scale_rotation * src_mean
    a = scale_rotation.real
    b = scale_rotation.imag
    tx = translation.real
    ty = translation.imag
    return np.asarray(
        (
            (a, -b, tx),
            (b, a, ty),
        ),
        dtype=np.float64,
    )


def align_face(image: object, landmarks: object) -> np.ndarray:
    """Selaraskan wajah ke crop BGR 112×112 dari citra dan lima landmark.

    Wajah yang harus mengecil dua kali atau lebih diperkecil dulu dengan rata-rata
    area; warp bilinear langsung melewati sebagian piksel dan membuat gambar kasar.
    """

    source = _require_bgr_image(image)
    transform = similarity_transform(landmarks)
    shrink = int(1.0 / max(_EPS, float(np.hypot(transform[0, 0], transform[1, 0]))))
    height, width = source.shape[:2]
    if shrink >= 2 and min(height, width) >= shrink:
        source = cv2.resize(
            source, (width // shrink, height // shrink), interpolation=cv2.INTER_AREA
        )
        sx, sy = width / source.shape[1], height / source.shape[0]
        # Pusat piksel kecil ke koordinat gambar semula.
        back = np.array([[sx, 0.0, (sx - 1) / 2], [0.0, sy, (sy - 1) / 2], [0.0, 0.0, 1.0]])
        transform = transform @ back
    aligned = cv2.warpAffine(
        source,
        transform,
        OUTPUT_SIZE_112,
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    return np.ascontiguousarray(aligned, dtype=np.uint8)


def align_candidates(candidates: Sequence[CropCandidate]) -> list[np.ndarray]:
    """Selaraskan crop hasil QualityGate memakai landmark relatif crop-nya.

    Potongan konteks diutamakan: template ArcFace lebih lebar dari kotak wajah,
    sehingga crop rapat menghasilkan tepi hitam yang tidak dikenal model.
    """

    aligned: list[np.ndarray] = []
    for candidate in candidates:
        if not isinstance(candidate, CropCandidate):
            raise TypeError("kandidat harus berupa CropCandidate")
        if candidate.context is None:
            aligned.append(align_face(candidate.image, candidate.landmarks))
        else:
            aligned.append(align_face(candidate.context, candidate.context_landmarks))
    return aligned


class FaceEmbeddingBackend(Protocol):
    """Backend inferensi untuk satu crop teralinyemen 112×112 BGR uint8."""

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray: ...


class _OpenCVSFaceBackend:
    """Backend SFace memakai OpenCV FaceRecognizerSF (model ONNX)."""

    def __init__(self, model_path: str | Path) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"berkas model SFace tidak ditemukan: {path}")
        try:
            self._recognizer = cv2.FaceRecognizerSF.create(str(path), "")
        except cv2.error as exc:
            raise RuntimeError(f"gagal memuat model SFace: {path}") from exc

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        return np.asarray(self._recognizer.feature(aligned_crop), dtype=np.float64)


def _onnx_face_blob(crop: np.ndarray, input_size: tuple[int, int]) -> np.ndarray:
    """Preprocess standar ArcFace: RGB, skala [-1, 1], NCHW float32."""

    return cv2.dnn.blobFromImage(
        crop,
        scalefactor=1.0 / 127.5,
        size=input_size,
        mean=(127.5, 127.5, 127.5),
        swapRB=True,
        crop=False,
    )


class _OnnxRuntimeEmbeddingBackend:
    """Backend ONNX Runtime CPU untuk MobileFaceNet/IResNet (deterministik)."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        input_size: tuple[int, int] = OUTPUT_SIZE_112,
    ) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"berkas model pengenal tidak ditemukan: {path}")
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - bergantung lingkungan
            raise RuntimeError("paket onnxruntime belum terpasang") from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.log_severity_level = 3
        try:
            self._session = ort.InferenceSession(
                str(path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise RuntimeError(f"gagal memuat model ONNX: {path}") from exc
        self._input_name = self._session.get_inputs()[0].name
        self._output_names = [output.name for output in self._session.get_outputs()]
        self.input_size = input_size

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        blob = _onnx_face_blob(aligned_crop, self.input_size)
        outputs = self._session.run(self._output_names, {self._input_name: blob})
        if not outputs:
            raise ValueError("model pengenal tidak menghasilkan keluaran")
        return np.asarray(outputs[0], dtype=np.float64)


def _validate_model_version(model_version: object) -> str:
    if not isinstance(model_version, str) or not model_version.strip():
        raise ValueError("model_version harus berupa teks tidak kosong")
    return model_version.strip()


def _as_embedding_vector(raw: object) -> np.ndarray:
    array = np.asarray(raw, dtype=np.float64)
    if array.ndim == 2 and array.shape[0] == 1:
        array = array[0]
    if array.ndim != 1 or array.size == 0:
        raise ValueError("keluaran backend embedding harus berupa vektor tidak kosong")
    if not np.all(np.isfinite(array)):
        raise ValueError("keluaran backend embedding mengandung nilai tidak berhingga")
    norm = float(np.linalg.norm(array))
    if norm <= _EPS:
        raise ValueError("keluaran backend embedding bernorma nol")
    return array / norm


class _BaseFaceRecognizer:
    model_version = ""

    def __init__(
        self,
        backend: FaceEmbeddingBackend,
        *,
        model_version: str | None = None,
    ) -> None:
        self._backend = backend
        if model_version is not None:
            self.model_version = _validate_model_version(model_version)

    def embed(self, aligned_crops: Sequence[np.ndarray]) -> np.ndarray:
        """Kembalikan embedding (n, d) ter-normalisasi L2, satu baris per crop."""

        crops = _require_aligned_crops(aligned_crops)
        rows: list[np.ndarray] = []
        for crop in crops:
            raw = self._backend.embed(crop)
            rows.append(_as_embedding_vector(raw))
        return np.stack(rows, axis=0).astype(np.float32)


class SFaceRecognizer(_BaseFaceRecognizer):
    """Recognizer kandidat G-2: SFace w600k (OpenCV FaceRecognizerSF)."""

    model_version = DEFAULT_SFACE_MODEL_VERSION

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        backend: FaceEmbeddingBackend | None = None,
        model_version: str | None = None,
    ) -> None:
        validated_version = (
            _validate_model_version(model_version) if model_version is not None else None
        )
        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend SFace tidak diberikan")
            backend = _OpenCVSFaceBackend(model_path)
        super().__init__(backend, model_version=validated_version)


class MobileFaceNetRecognizer(_BaseFaceRecognizer):
    """Recognizer kandidat G-2: MobileFaceNet w600k (ONNX Runtime CPU)."""

    model_version = DEFAULT_MOBILEFACENET_MODEL_VERSION

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        backend: FaceEmbeddingBackend | None = None,
        model_version: str | None = None,
    ) -> None:
        validated_version = (
            _validate_model_version(model_version) if model_version is not None else None
        )
        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend MobileFaceNet tidak diberikan")
            backend = _OnnxRuntimeEmbeddingBackend(model_path)
        super().__init__(backend, model_version=validated_version)


class IResNet50Recognizer(_BaseFaceRecognizer):
    """Recognizer kandidat G-2: IResNet-50 w600k (ONNX Runtime CPU)."""

    model_version = DEFAULT_IRESNET50_MODEL_VERSION

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        backend: FaceEmbeddingBackend | None = None,
        model_version: str | None = None,
    ) -> None:
        validated_version = (
            _validate_model_version(model_version) if model_version is not None else None
        )
        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend IResNet-50 tidak diberikan")
            backend = _OnnxRuntimeEmbeddingBackend(model_path)
        super().__init__(backend, model_version=validated_version)


class _DeterministicFeatureBackend:
    """Backend fake deterministik dari statistik piksel crop."""

    def __init__(self, dimension: int) -> None:
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
            raise ValueError("dimension harus bilangan bulat positif")
        self.dimension = dimension

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(aligned_crop, cv2.COLOR_BGR2GRAY).astype(np.float64)
        chunks = np.array_split(gray.reshape(-1), self.dimension)
        features = np.asarray([float(chunk.mean()) for chunk in chunks], dtype=np.float64)
        bias = np.arange(1, self.dimension + 1, dtype=np.float64) * 1e-3
        return features + bias


class FakeRecognizer(_BaseFaceRecognizer):
    """Recognizer fake deterministik untuk uji pipeline tanpa model."""

    model_version = DEFAULT_FAKE_MODEL_VERSION

    def __init__(
        self,
        *,
        dimension: int = 8,
        backend: FaceEmbeddingBackend | None = None,
        model_version: str | None = None,
    ) -> None:
        if backend is None:
            backend = _DeterministicFeatureBackend(dimension)
        super().__init__(backend, model_version=model_version)


def _normalize_recognizer_name(model: str) -> str:
    if not isinstance(model, str) or not model.strip():
        raise ValueError("nama model pengenal harus berupa teks")
    return model.strip().lower().replace("_", "-")


def create_recognizer(
    model: str,
    model_path: str | Path | None = None,
    **kwargs: object,
) -> SFaceRecognizer | MobileFaceNetRecognizer | IResNet50Recognizer:
    """Pilih implementasi Recognizer G-2 lewat string nama model."""

    key = _normalize_recognizer_name(model)
    if key in {"sface", "sface-w600k", "sface-w600k-v1"}:
        return SFaceRecognizer(model_path, **kwargs)  # type: ignore[arg-type]
    if key in {
        "mobilefacenet",
        "mobile-face-net",
        "mobilefacenet-w600k",
        "mobilefacenet-w600k-v1",
    }:
        return MobileFaceNetRecognizer(model_path, **kwargs)  # type: ignore[arg-type]
    if key in {
        "iresnet50",
        "iresnet-50",
        "iresnet50-w600k",
        "iresnet-50-w600k",
        "iresnet50-w600k-v1",
        "iresnet-50-w600k-v1",
    }:
        return IResNet50Recognizer(model_path, **kwargs)  # type: ignore[arg-type]
    raise ValueError(
        "model pengenal tidak dikenal: "
        f"{model!r}; pilih 'sface', 'mobilefacenet-w600k', atau 'iresnet-50-w600k'"
    )


def aggregate_embeddings(embeddings: object) -> np.ndarray:
    """Rata-ratakan embedding per crop lalu normalisasi L2 menjadi satu vektor."""

    array = np.asarray(embeddings, dtype=np.float64)
    if array.ndim != 2 or array.shape[0] < 1 or array.shape[1] < 1:
        raise ValueError("embeddings harus berbentuk (n, d) dengan n, d >= 1")
    if not np.all(np.isfinite(array)):
        raise ValueError("embeddings mengandung nilai tidak berhingga")
    mean = array.mean(axis=0)
    norm = float(np.linalg.norm(mean))
    if norm <= _EPS:
        raise ValueError("rata-rata embedding bernorma nol")
    return mean / norm


@dataclass(frozen=True)
class MatchResult:
    """Hasil keputusan pencocokan satu lintasan terhadap roster."""

    matched: bool
    top1_siswa_id: str | None
    top2_siswa_id: str | None
    skor_match: float
    margin: float
    peringkat: tuple[tuple[str, float], ...] = ()

    @property
    def siswa_id(self) -> str | None:
        """Siswa yang cocok (hanya bila ``matched`` True)."""

        return self.top1_siswa_id if self.matched else None


class FaceMatcher:
    """Pencocok 1:N dengan rata-rata embedding, skor maks k template, dan margin."""

    def __init__(
        self,
        *,
        tau_match: float = DEFAULT_TAU_MATCH,
        delta_margin: float = DEFAULT_DELTA_MARGIN,
    ) -> None:
        self.tau_match = _require_number("tau_match", tau_match, minimum=0.0, maximum=1.0)
        self.delta_margin = _require_number("delta_margin", delta_margin, minimum=0.0, maximum=1.0)

    @classmethod
    def from_parameters(
        cls,
        parameters: Mapping[str, object],
        **overrides: object,
    ) -> FaceMatcher:
        """Buat FaceMatcher dari parameter sistem ConfigSync."""

        if not isinstance(parameters, Mapping):
            raise TypeError("parameters harus berupa mapping")
        values: dict[str, object] = {
            "tau_match": parameters.get("tau_match", DEFAULT_TAU_MATCH),
            "delta_margin": parameters.get("delta_margin", DEFAULT_DELTA_MARGIN),
        }
        unknown = set(overrides) - set(values)
        if unknown:
            raise TypeError(f"parameter FaceMatcher tidak dikenal: {sorted(unknown)}")
        values.update(overrides)
        return cls(**values)  # type: ignore[arg-type]

    def _normalize_query(self, embedding: object) -> np.ndarray:
        try:
            array = np.asarray(embedding, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise ValueError("embedding harus berupa vektor angka") from exc
        if array.ndim == 2 and array.shape[0] == 1:
            array = array[0]
        if array.ndim != 1 or array.size == 0:
            raise ValueError("embedding harus berupa vektor 1D tidak kosong")
        if not np.all(np.isfinite(array)):
            raise ValueError("embedding mengandung nilai tidak berhingga")
        norm = float(np.linalg.norm(array))
        if norm <= _EPS:
            raise ValueError("embedding bernorma nol")
        return array / norm

    def match_embedding(
        self,
        embedding: object,
        roster: Mapping[str, np.ndarray],
    ) -> MatchResult:
        """Cocokkan satu embedding query ke roster ``siswa_id -> (k, d)``."""

        query = self._normalize_query(embedding)
        if not isinstance(roster, Mapping):
            raise TypeError("roster harus berupa mapping siswa_id -> template")
        dimension = int(query.shape[0])
        scores: list[tuple[str, float]] = []
        for siswa_id, raw_templates in roster.items():
            if not isinstance(siswa_id, str) or not siswa_id.strip():
                raise ValueError("siswa_id roster harus berupa teks tidak kosong")
            try:
                templates = np.asarray(raw_templates, dtype=np.float64)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"template siswa {siswa_id!r} bukan array angka") from exc
            if templates.ndim == 1:
                templates = templates.reshape(1, -1)
            if templates.ndim != 2 or templates.shape[0] < 1:
                raise ValueError(f"template siswa {siswa_id!r} harus berbentuk (k, d)")
            if templates.shape[1] != dimension:
                raise ValueError(
                    f"dimensi template siswa {siswa_id!r} ({templates.shape[1]}) "
                    f"tidak cocok dengan embedding ({dimension})"
                )
            if not np.all(np.isfinite(templates)):
                raise ValueError(f"template siswa {siswa_id!r} mengandung nilai tidak berhingga")
            norms = np.linalg.norm(templates, axis=1)
            if np.any(norms <= _EPS):
                raise ValueError(f"template siswa {siswa_id!r} mengandung vektor bernorma nol")
            unit_templates = templates / norms[:, None]
            similarities = unit_templates @ query
            score = float(np.max(similarities))
            score = min(1.0, max(0.0, score))
            scores.append((siswa_id, score))

        if not scores:
            return MatchResult(
                matched=False,
                top1_siswa_id=None,
                top2_siswa_id=None,
                skor_match=0.0,
                margin=0.0,
                peringkat=(),
            )

        scores.sort(key=lambda item: (-item[1], item[0]))
        ranking = tuple(scores)
        top1_id, top1_score = ranking[0]
        top2_id = ranking[1][0] if len(ranking) > 1 else None
        top2_score = ranking[1][1] if len(ranking) > 1 else 0.0
        margin = min(1.0, max(0.0, top1_score - top2_score))
        matched = top1_score >= self.tau_match and margin >= self.delta_margin
        return MatchResult(
            matched=matched,
            top1_siswa_id=top1_id,
            top2_siswa_id=top2_id,
            skor_match=top1_score,
            margin=margin,
            peringkat=ranking,
        )

    def match_crops(
        self,
        recognizer: Recognizer,
        aligned_crops: Sequence[np.ndarray],
        roster: Mapping[str, np.ndarray],
    ) -> MatchResult:
        """Embed semua crop, rata-ratakan + normalisasi L2, lalu cocokkan ke roster."""

        if not hasattr(recognizer, "embed") or not callable(recognizer.embed):
            raise TypeError("recognizer harus memiliki metode embed()")
        embeddings = recognizer.embed(aligned_crops)
        query = aggregate_embeddings(embeddings)
        return self.match_embedding(query, roster)


Matcher = FaceMatcher


__all__ = [
    "ARCFACE_TEMPLATE_112",
    "DEFAULT_DELTA_MARGIN",
    "DEFAULT_FAKE_MODEL_VERSION",
    "DEFAULT_IRESNET50_MODEL_VERSION",
    "DEFAULT_MOBILEFACENET_MODEL_VERSION",
    "DEFAULT_SFACE_MODEL_VERSION",
    "DEFAULT_TAU_MATCH",
    "FaceEmbeddingBackend",
    "FaceMatcher",
    "FakeRecognizer",
    "IResNet50Recognizer",
    "MatchResult",
    "Matcher",
    "MobileFaceNetRecognizer",
    "OUTPUT_SIZE_112",
    "SFaceRecognizer",
    "aggregate_embeddings",
    "align_candidates",
    "align_face",
    "create_recognizer",
    "similarity_transform",
]
