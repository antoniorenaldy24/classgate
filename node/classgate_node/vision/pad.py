"""PAD pasif (Presentation Attack Detection) untuk kualitas presentasi.

Pemilik: SC — SC-09.
Rujukan: SSOT §5.2, §6, §8.5, §9.1, §13, §15 (G-3).

Modul ini menyediakan :class:`MiniFASNetPad` di balik protokol
:class:`~classgate_node.interfaces.PresentationAttackDetector`: menerima satu
atau beberapa crop wajah (hanya di RAM) dan mengembalikan skor keaslian 0..1;
makin tinggi makin asli. Skor lintasan adalah rata-rata probabilitas kelas
asli dari tiap crop. Menurut SSOT §9.1, skor rata-rata < ``tau_pad`` memicu
``PAD_REJECT``; :meth:`MiniFASNetPad.assess` mengembalikan keputusan itu
sebagai :class:`PadResult`.

Model ONNX tidak di-commit dan hanya dimuat dari path yang diberikan pemanggil
lewat backend default ONNX Runtime CPU (SSOT §6). Backend dan preprocessing
dapat diinjeksi untuk pengujian tanpa model. Semua operasi hanya di RAM dan
modul ini tidak pernah menulis citra ke disk (INV-01).

Asumsi preprocessing default mengikuti kode rujukan MiniFASNet
(``minivision-ai/Silent-Face-Anti-Spoofing``): crop BGR di-resize ke
``input_size`` (default 80×80), dikonversi ke float32 CHW pada rentang
0..255 (``ToTensor`` upstream tidak membagi 255), lalu model mengeluarkan tiga
kelas dengan indeks 1 = wajah asli. Semua asumsi tersebut dapat dikonfigurasi
dan wajib diverifikasi terhadap berkas ONNX yang dipilih saat G-3/SC-17.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

DEFAULT_PAD_MODEL_VERSION = "minifasnet-v2"
DEFAULT_PAD_INPUT_SIZE = (80, 80)
# SSOT §13: tau_pad awal 0,70 (dikalibrasi pada SC-12).
DEFAULT_TAU_PAD = 0.70
# Indeks kelas wajah asli pada keluaran 3 kelas MiniFASNet upstream.
DEFAULT_REAL_CLASS_INDEX = 1
# Upstream `ToTensor` mengembalikan float mentah 0..255 tanpa swap kanal.
DEFAULT_PAD_PIXEL_SCALE = 1.0
DEFAULT_PAD_MEAN = (0.0, 0.0, 0.0)
DEFAULT_PAD_STD = (1.0, 1.0, 1.0)
DEFAULT_PAD_SWAP_RB = False

_EPS = 1e-12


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


def _require_int(
    name: str,
    value: object,
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} harus bilangan bulat")
    number = int(value)
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _require_input_size(name: str, value: object) -> tuple[int, int]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} harus berupa (lebar, tinggi)")
    if len(value) != 2:
        raise ValueError(f"{name} harus berupa (lebar, tinggi)")
    width = _require_int(f"{name}[0]", value[0], minimum=1)
    height = _require_int(f"{name}[1]", value[1], minimum=1)
    return width, height


def _require_triplet(name: str, value: object, *, positive: bool = False) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"{name} harus berisi tiga angka")
    numbers = tuple(
        _require_number(f"{name}[{index}]", item, minimum=None if not positive else _EPS)
        for index, item in enumerate(value)
    )
    return numbers


def _validate_model_version(model_version: object) -> str:
    if not isinstance(model_version, str) or not model_version.strip():
        raise ValueError("model_version harus berupa teks tidak kosong")
    return model_version.strip()


def _require_bgr_crop(crop: object, index: int = 0) -> np.ndarray:
    if not isinstance(crop, np.ndarray):
        raise TypeError(f"crop ke-{index} harus berupa numpy.ndarray")
    if crop.size == 0:
        raise ValueError(f"crop ke-{index} kosong")
    if crop.dtype != np.uint8:
        raise ValueError(f"crop ke-{index} harus bertipe uint8")
    if crop.ndim == 2:
        return cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    if crop.ndim == 3 and crop.shape[2] == 3:
        return crop
    raise ValueError(f"crop ke-{index} harus grayscale 2D atau BGR 3 kanal")


def _require_crops(crops: object) -> list[np.ndarray]:
    if isinstance(crops, (str, bytes, np.ndarray)) or not isinstance(crops, Sequence):
        raise TypeError("crops harus berupa urutan crop BGR 3 kanal")
    if len(crops) < 1:
        raise ValueError("crops tidak boleh kosong")
    return [_require_bgr_crop(crop, index) for index, crop in enumerate(crops)]


def _build_blob(
    crop_bgr: np.ndarray,
    *,
    input_size: tuple[int, int],
    pixel_scale: float,
    mean: tuple[float, ...],
    std: tuple[float, ...],
    swap_rb: bool,
) -> np.ndarray:
    resized = cv2.resize(crop_bgr, input_size, interpolation=cv2.INTER_LINEAR)
    if swap_rb:
        resized = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    array = resized.astype(np.float32) * np.float32(pixel_scale)
    mean_array = np.asarray(mean, dtype=np.float32).reshape(1, 1, 3)
    std_array = np.asarray(std, dtype=np.float32).reshape(1, 1, 3)
    array = (array - mean_array) / std_array
    blob = np.ascontiguousarray(array.transpose(2, 0, 1)[None, ...], dtype=np.float32)
    return blob


def preprocess_pad_crop(
    crop: object,
    *,
    input_size: tuple[int, int] = DEFAULT_PAD_INPUT_SIZE,
    pixel_scale: float = DEFAULT_PAD_PIXEL_SCALE,
    mean: tuple[float, ...] = DEFAULT_PAD_MEAN,
    std: tuple[float, ...] = DEFAULT_PAD_STD,
    swap_rb: bool = DEFAULT_PAD_SWAP_RB,
) -> np.ndarray:
    """Ubah satu crop wajah menjadi blob NCHW float32 siap inferensi PAD."""

    bgr = _require_bgr_crop(crop)
    validated_size = _require_input_size("input_size", input_size)
    validated_scale = _require_number("pixel_scale", pixel_scale, minimum=0.0)
    if validated_scale <= 0.0:
        raise ValueError("pixel_scale harus > 0")
    validated_mean = _require_triplet("mean", mean)
    validated_std = _require_triplet("std", std, positive=True)
    if not isinstance(swap_rb, bool):
        raise ValueError("swap_rb harus boolean")
    return _build_blob(
        bgr,
        input_size=validated_size,
        pixel_scale=validated_scale,
        mean=validated_mean,
        std=validated_std,
        swap_rb=swap_rb,
    )


def _real_probability(
    raw_output: object,
    *,
    real_class_index: int,
    outputs_probabilities: bool,
) -> float:
    array = np.asarray(raw_output, dtype=np.float64)
    if array.ndim == 2:
        if array.shape[0] != 1:
            raise ValueError("keluaran model PAD untuk satu crop harus berbentuk (C,) atau (1, C)")
        array = array[0]
    elif array.ndim != 1:
        raise ValueError("keluaran model PAD untuk satu crop harus berbentuk (C,) atau (1, C)")
    if array.size < 2:
        raise ValueError("keluaran model PAD harus memiliki minimal dua kelas")
    if real_class_index >= int(array.size):
        raise ValueError("real_class_index di luar jumlah kelas keluaran model PAD")
    if not np.all(np.isfinite(array)):
        raise ValueError("keluaran model PAD mengandung nilai tidak berhingga")

    if outputs_probabilities:
        if np.any(array < 0.0):
            raise ValueError("probabilitas model PAD tidak boleh negatif")
        total = float(np.sum(array))
        if total <= _EPS:
            raise ValueError("jumlah probabilitas model PAD harus > 0")
        probabilities = array / total
    else:
        shifted = array - float(np.max(array))
        exponentials = np.exp(shifted)
        probabilities = exponentials / float(np.sum(exponentials))
    return float(probabilities[real_class_index])


@dataclass(frozen=True)
class PadResult:
    """Hasil keputusan PAD untuk sekumpulan crop satu lintasan."""

    skor_pad: float
    tau_pad: float
    lolos: bool
    per_crop: tuple[float, ...]
    model_version: str

    @property
    def pad_reject(self) -> bool:
        """True bila rata-rata skor PAD < ``tau_pad`` (SSOT §9.1)."""

        return not self.lolos


class PadBackend(Protocol):
    """Backend inferensi model PAD untuk satu blob NCHW float32."""

    def infer(self, blob: np.ndarray) -> np.ndarray: ...


class OnnxRuntimePadBackend:
    """Backend PAD ONNX Runtime CPU dengan pengaturan deterministik."""

    def __init__(self, model_path: str | Path) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"berkas model PAD tidak ditemukan: {path}")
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
            raise RuntimeError(f"gagal memuat model PAD ONNX: {path}") from exc
        inputs = self._session.get_inputs()
        if not inputs:
            raise RuntimeError("model PAD ONNX tidak memiliki input")
        self._input_name = inputs[0].name
        self._output_names = [output.name for output in self._session.get_outputs()]
        if not self._output_names:
            raise RuntimeError("model PAD ONNX tidak memiliki output")

    def infer(self, blob: np.ndarray) -> np.ndarray:
        if not isinstance(blob, np.ndarray) or blob.size == 0:
            raise ValueError("blob PAD harus berupa numpy.ndarray tidak kosong")
        outputs = self._session.run(self._output_names, {self._input_name: blob})
        if not outputs:
            raise ValueError("model PAD ONNX tidak menghasilkan keluaran")
        return np.asarray(outputs[0], dtype=np.float64)


class MiniFASNetPad:
    """Implementasi `PresentationAttackDetector` dengan model MiniFASNet ONNX.

    Skor yang dikembalikan :meth:`score` adalah rata-rata probabilitas kelas
    wajah asli dari tiap crop, dalam rentang 0..1. Backend inferensi wajib
    diberikan atau dimuat dari ``model_path`` dengan ONNX Runtime CPU.
    """

    model_version = DEFAULT_PAD_MODEL_VERSION

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        backend: PadBackend | None = None,
        tau_pad: float = DEFAULT_TAU_PAD,
        input_size: tuple[int, int] = DEFAULT_PAD_INPUT_SIZE,
        real_class_index: int = DEFAULT_REAL_CLASS_INDEX,
        outputs_probabilities: bool = False,
        pixel_scale: float = DEFAULT_PAD_PIXEL_SCALE,
        mean: tuple[float, ...] = DEFAULT_PAD_MEAN,
        std: tuple[float, ...] = DEFAULT_PAD_STD,
        swap_rb: bool = DEFAULT_PAD_SWAP_RB,
        model_version: str | None = None,
    ) -> None:
        self.tau_pad = _require_number("tau_pad", tau_pad, minimum=0.0, maximum=1.0)
        self.input_size = _require_input_size("input_size", input_size)
        self.real_class_index = _require_int("real_class_index", real_class_index, minimum=0)
        if not isinstance(outputs_probabilities, bool):
            raise ValueError("outputs_probabilities harus boolean")
        self.outputs_probabilities = outputs_probabilities
        validated_scale = _require_number("pixel_scale", pixel_scale, minimum=0.0)
        if validated_scale <= 0.0:
            raise ValueError("pixel_scale harus > 0")
        self.pixel_scale = validated_scale
        self.mean = _require_triplet("mean", mean)
        self.std = _require_triplet("std", std, positive=True)
        if not isinstance(swap_rb, bool):
            raise ValueError("swap_rb harus boolean")
        self.swap_rb = swap_rb
        if model_version is not None:
            self.model_version = _validate_model_version(model_version)
        elif not isinstance(self.model_version, str) or not self.model_version.strip():
            raise ValueError("model_version harus berupa teks tidak kosong")

        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend PAD tidak diberikan")
            backend = OnnxRuntimePadBackend(model_path)
        if not hasattr(backend, "infer") or not callable(backend.infer):
            raise TypeError("backend PAD harus memiliki metode infer(blob)")
        self._backend = backend

    @classmethod
    def from_parameters(
        cls,
        parameters: Mapping[str, object],
        *,
        model_path: str | Path | None = None,
        backend: PadBackend | None = None,
        **overrides: object,
    ) -> MiniFASNetPad:
        """Buat MiniFASNetPad memakai ``tau_pad`` dan parameter SSOT §13."""

        if not isinstance(parameters, Mapping):
            raise TypeError("parameters harus berupa mapping")
        values: dict[str, object] = {
            "tau_pad": parameters.get("tau_pad", DEFAULT_TAU_PAD),
            "input_size": DEFAULT_PAD_INPUT_SIZE,
            "real_class_index": DEFAULT_REAL_CLASS_INDEX,
            "outputs_probabilities": False,
            "pixel_scale": DEFAULT_PAD_PIXEL_SCALE,
            "mean": DEFAULT_PAD_MEAN,
            "std": DEFAULT_PAD_STD,
            "swap_rb": DEFAULT_PAD_SWAP_RB,
            "model_version": None,
        }
        unknown = set(overrides) - set(values)
        if unknown:
            raise TypeError(f"parameter MiniFASNetPad tidak dikenal: {sorted(unknown)}")
        values.update(overrides)
        return cls(model_path, backend=backend, **values)  # type: ignore[arg-type]

    def _score_crops(self, crops: object) -> tuple[tuple[float, ...], float]:
        validated_crops = _require_crops(crops)
        scores: list[float] = []
        for crop in validated_crops:
            blob = _build_blob(
                crop,
                input_size=self.input_size,
                pixel_scale=self.pixel_scale,
                mean=self.mean,
                std=self.std,
                swap_rb=self.swap_rb,
            )
            raw_output = self._backend.infer(blob)
            probability = _real_probability(
                raw_output,
                real_class_index=self.real_class_index,
                outputs_probabilities=self.outputs_probabilities,
            )
            scores.append(probability)
        per_crop = tuple(scores)
        average = float(np.mean(np.asarray(per_crop, dtype=np.float64)))
        return per_crop, min(1.0, max(0.0, average))

    def assess(self, crops: Sequence[np.ndarray]) -> PadResult:
        """Nilai semua crop dan bandingkan skor rata-rata dengan ``tau_pad``."""

        per_crop, average = self._score_crops(crops)
        return PadResult(
            skor_pad=average,
            tau_pad=self.tau_pad,
            lolos=average >= self.tau_pad,
            per_crop=per_crop,
            model_version=self.model_version,
        )

    def score(self, crops: Sequence[np.ndarray]) -> float:
        """Skor keaslian rata-rata 0..1; makin tinggi makin asli."""

        _, average = self._score_crops(crops)
        return average


class FakePad:
    """PAD palsu deterministik untuk uji pipeline tanpa model atau citra asli."""

    model_version = "fake"

    def __init__(
        self,
        score_value: float = 0.9,
        *,
        callback: Callable[[Sequence[np.ndarray]], float] | None = None,
        tau_pad: float = DEFAULT_TAU_PAD,
        model_version: str | None = None,
    ) -> None:
        self.tau_pad = _require_number("tau_pad", tau_pad, minimum=0.0, maximum=1.0)
        self.score_value = _require_number("score_value", score_value, minimum=0.0, maximum=1.0)
        if callback is not None and not callable(callback):
            raise TypeError("callback FakePad harus dapat dipanggil")
        self._callback = callback
        if model_version is not None:
            self.model_version = _validate_model_version(model_version)
        self.calls: list[tuple[tuple[int, ...], ...]] = []

    def score(self, crops: Sequence[np.ndarray]) -> float:
        validated = _require_crops(crops)
        self.calls.append(tuple(tuple(int(value) for value in crop.shape) for crop in validated))
        if self._callback is not None:
            value = self._callback(validated)
            return _require_number("skor PAD", value, minimum=0.0, maximum=1.0)
        return self.score_value


__all__ = [
    "DEFAULT_PAD_INPUT_SIZE",
    "DEFAULT_PAD_MEAN",
    "DEFAULT_PAD_MODEL_VERSION",
    "DEFAULT_PAD_PIXEL_SCALE",
    "DEFAULT_PAD_STD",
    "DEFAULT_PAD_SWAP_RB",
    "DEFAULT_REAL_CLASS_INDEX",
    "DEFAULT_TAU_PAD",
    "FakePad",
    "MiniFASNetPad",
    "OnnxRuntimePadBackend",
    "PadBackend",
    "PadResult",
    "preprocess_pad_crop",
]
