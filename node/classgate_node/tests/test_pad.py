"""Uji PAD pasif MiniFASNet/FakePad (SC-09) dengan citra dan backend sintetis."""

from __future__ import annotations

import builtins
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from classgate_node.vision.pad import (
    DEFAULT_PAD_INPUT_SIZE,
    DEFAULT_PAD_MODEL_VERSION,
    DEFAULT_REAL_CLASS_INDEX,
    DEFAULT_TAU_PAD,
    FakePad,
    MiniFASNetPad,
    OnnxRuntimePadBackend,
    PadResult,
    preprocess_pad_crop,
)


def synthetic_crop(height: int = 120, width: int = 100, seed: int = 5) -> np.ndarray:
    """Crop wajah sintetis bertekstur (tanpa data siswa asli)."""

    rng = np.random.default_rng(seed)
    image = rng.integers(20, 230, size=(height, width, 3), dtype=np.uint8)
    cv2.ellipse(
        image, (width // 2, height // 2), (width // 3, height // 3), 0, 0, 360, (180, 200, 220), -1
    )
    cv2.circle(image, (width // 2 - 15, height // 2 - 10), 5, (25, 25, 30), -1)
    cv2.circle(image, (width // 2 + 15, height // 2 - 10), 5, (25, 25, 30), -1)
    return image


class RecordingPadBackend:
    def __init__(self, outputs: list[object]) -> None:
        self.outputs = [np.asarray(output, dtype=np.float64) for output in outputs]
        self.blobs: list[np.ndarray] = []
        self.index = 0

    def infer(self, blob: np.ndarray) -> np.ndarray:
        self.blobs.append(blob.copy())
        output = self.outputs[self.index % len(self.outputs)]
        self.index += 1
        return output


def softmax_real(logits: list[float], index: int = DEFAULT_REAL_CLASS_INDEX) -> float:
    array = np.asarray(logits, dtype=np.float64)
    shifted = array - float(np.max(array))
    exponentials = np.exp(shifted)
    return float(exponentials[index] / np.sum(exponentials))


def test_preprocess_pad_crop_matches_upstream_layout() -> None:
    """Blob NCHW float32 0..255 BGR, ukuran input, dan opsi preprocessing konsisten."""

    crop = synthetic_crop(height=120, width=90)
    blob = preprocess_pad_crop(crop)
    assert blob.shape == (1, 3, 80, 80)
    assert blob.dtype == np.float32
    assert blob.flags["C_CONTIGUOUS"]

    expected_resized = cv2.resize(crop, (80, 80), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    expected = np.ascontiguousarray(expected_resized.transpose(2, 0, 1)[None, ...])
    assert np.array_equal(blob, expected)
    # Rentang 0..255 (tanpa pembagian 255) dan kanal BGR tidak ditukar.
    assert float(blob.min()) >= 0.0
    assert float(blob.max()) > 100.0
    assert np.array_equal(crop, synthetic_crop(height=120, width=90))

    custom = preprocess_pad_crop(
        crop,
        input_size=(64, 48),
        pixel_scale=1.0 / 255.0,
        mean=(0.1, 0.2, 0.3),
        std=(0.5, 0.25, 0.2),
        swap_rb=True,
    )
    resized = cv2.resize(crop, (64, 48), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32)
    expected_custom = (
        rgb * np.float32(1.0 / 255.0) - np.asarray((0.1, 0.2, 0.3), dtype=np.float32)
    ) / np.asarray((0.5, 0.25, 0.2), dtype=np.float32)
    expected_custom = np.ascontiguousarray(expected_custom.transpose(2, 0, 1)[None, ...])
    assert custom.shape == (1, 3, 48, 64)
    np.testing.assert_allclose(custom, expected_custom, rtol=1e-6, atol=1e-6)

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray_blob = preprocess_pad_crop(gray)
    assert gray_blob.shape == (1, 3, 80, 80)
    np.testing.assert_allclose(gray_blob[0, 0], gray_blob[0, 1])
    np.testing.assert_allclose(gray_blob[0, 0], gray_blob[0, 2])

    for bad_crop in (
        "bukan-citra",
        np.zeros((10, 10, 3), dtype=np.float32),
        np.zeros((10, 10, 4), dtype=np.uint8),
        np.empty((0, 10, 3), dtype=np.uint8),
    ):
        with pytest.raises((TypeError, ValueError)):
            preprocess_pad_crop(bad_crop)
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, input_size=(0, 80))
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, input_size=(80, 80, 3))
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, pixel_scale=0.0)
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, pixel_scale=float("nan"))
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, std=(1.0, 0.0, 1.0))
    with pytest.raises(ValueError):
        preprocess_pad_crop(crop, swap_rb=1)  # type: ignore[arg-type]


def test_score_averages_real_class_probability_and_assess_decision() -> None:
    """Skor = rata-rata probabilitas kelas asli; lolos bila >= tau_pad."""

    crop_a = synthetic_crop(seed=1)
    crop_b = synthetic_crop(height=100, width=110, seed=2)
    crop_c = synthetic_crop(height=140, width=130, seed=3)
    outputs = [[0.0, 0.0, 0.0], [0.0, 5.0, 0.0], [5.0, 0.0, 0.0]]
    backend = RecordingPadBackend(outputs)
    pad = MiniFASNetPad(backend=backend, tau_pad=0.50)

    crops = [crop_a, crop_b, crop_c]
    expected_per_crop = tuple(softmax_real(output) for output in outputs)
    expected_average = sum(expected_per_crop) / len(expected_per_crop)
    score = pad.score(crops)
    assert score == pytest.approx(expected_average, rel=1e-12)
    assert len(backend.blobs) == 3
    for blob in backend.blobs:
        assert blob.shape == (1, 3, 80, 80)
        assert blob.dtype == np.float32

    result = pad.assess(crops)
    assert isinstance(result, PadResult)
    assert result.skor_pad == pytest.approx(score)
    assert result.per_crop == pytest.approx(expected_per_crop)
    assert result.tau_pad == pytest.approx(0.50)
    assert result.lolos is False
    assert result.pad_reject is True
    assert result.model_version == DEFAULT_PAD_MODEL_VERSION

    boundary = MiniFASNetPad(
        backend=RecordingPadBackend(outputs),
        tau_pad=expected_average,
    )
    assert boundary.assess(crops).lolos is True
    assert boundary.assess(crops).pad_reject is False
    strict = MiniFASNetPad(
        backend=RecordingPadBackend(outputs),
        tau_pad=min(1.0, expected_average + 1e-6),
    )
    assert strict.assess(crops).lolos is False

    # Probabilitas sudah tersedia (mis. softmax di dalam ONNX) dan normalisasi.
    prob_backend = RecordingPadBackend([[[0.1, 0.8, 0.1]], [1.0, 8.0, 1.0]])
    prob_pad = MiniFASNetPad(
        backend=prob_backend,
        outputs_probabilities=True,
        tau_pad=0.75,
    )
    prob_result = prob_pad.assess([crop_a, crop_b])
    assert prob_result.per_crop == pytest.approx((0.8, 0.8))
    assert prob_result.skor_pad == pytest.approx(0.8)
    assert prob_result.lolos is True

    # Indeks kelas asli dapat diubah untuk ekspor dengan urutan kelas berbeda.
    class_zero = MiniFASNetPad(
        backend=RecordingPadBackend([[0.0, 5.0, 0.0]]),
        real_class_index=0,
    )
    assert class_zero.score([crop_a]) == pytest.approx(softmax_real([0.0, 5.0, 0.0], 0))


def test_pad_validation_and_model_output_errors() -> None:
    crop = synthetic_crop()
    with pytest.raises(ValueError):
        MiniFASNetPad()
    with pytest.raises(FileNotFoundError):
        MiniFASNetPad("model-pad-yang-tidak-ada.onnx")
    with pytest.raises(FileNotFoundError):
        OnnxRuntimePadBackend("model-pad-yang-tidak-ada.onnx")

    # Validasi parameter dilakukan sebelum memuat berkas model.
    for bad_tau in (-0.1, 1.1, True, float("nan")):
        with pytest.raises(ValueError):
            MiniFASNetPad("model-tidak-ada.onnx", tau_pad=bad_tau)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", input_size=(0, 80))
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", input_size=(80,))
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", real_class_index=-1)
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", real_class_index=True)
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", outputs_probabilities=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", pixel_scale=0.0)
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", mean=(0.0, 0.0))
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", std=(1.0, -1.0, 1.0))
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", swap_rb="ya")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MiniFASNetPad("model-tidak-ada.onnx", model_version=" ")
    with pytest.raises(TypeError):
        MiniFASNetPad("model-tidak-ada.onnx", backend=object())  # type: ignore[arg-type]

    custom = MiniFASNetPad(
        backend=RecordingPadBackend([[0.0, 2.0, 0.0]]),
        input_size=(96, 112),
        model_version="minifasnet-kustom",
    )
    assert custom.model_version == "minifasnet-kustom"
    assert custom.score((crop,)) == pytest.approx(softmax_real([0.0, 2.0, 0.0]))
    assert custom.score([crop]).__class__ is float

    backend = RecordingPadBackend([[0.0, 1.0, 0.0]])
    pad = MiniFASNetPad(backend=backend)
    for bad_crops in ([], ()):
        with pytest.raises(ValueError):
            pad.score(bad_crops)
    for bad_crops in ("crop", crop, [crop, "bukan-crop"], [crop, 5]):
        with pytest.raises((TypeError, ValueError)):
            pad.score(bad_crops)  # type: ignore[arg-type]
    for bad_crop in (
        np.zeros((10, 10, 3), dtype=np.float32),
        np.zeros((10, 10, 4), dtype=np.uint8),
        np.empty((0, 10, 3), dtype=np.uint8),
    ):
        with pytest.raises(ValueError):
            pad.score([bad_crop])

    for bad_output in (
        5.0,
        np.zeros((2, 3)),
        np.zeros((1,)),
        [0.0, float("nan"), 0.0],
        [0.0, np.inf, 0.0],
    ):
        bad_pad = MiniFASNetPad(backend=RecordingPadBackend([bad_output]))
        with pytest.raises(ValueError):
            bad_pad.score([crop])

    out_of_index = MiniFASNetPad(
        backend=RecordingPadBackend([[0.0, 1.0, 0.0]]),
        real_class_index=3,
    )
    with pytest.raises(ValueError):
        out_of_index.score([crop])
    negative_probs = MiniFASNetPad(
        backend=RecordingPadBackend([[-0.1, 0.9, 0.2]]),
        outputs_probabilities=True,
    )
    with pytest.raises(ValueError):
        negative_probs.score([crop])
    zero_sum = MiniFASNetPad(
        backend=RecordingPadBackend([[0.0, 0.0, 0.0]]),
        outputs_probabilities=True,
    )
    with pytest.raises(ValueError):
        zero_sum.score([crop])


def test_tau_pad_from_ssot_parameters_and_fake_pad() -> None:
    backend = RecordingPadBackend([[0.0, 3.0, 0.0]])
    default = MiniFASNetPad.from_parameters({}, backend=backend)
    assert default.tau_pad == pytest.approx(DEFAULT_TAU_PAD)
    assert default.tau_pad == pytest.approx(0.70)
    assert default.input_size == DEFAULT_PAD_INPUT_SIZE
    assert default.real_class_index == DEFAULT_REAL_CLASS_INDEX
    assert default.outputs_probabilities is False

    custom = MiniFASNetPad.from_parameters(
        {"tau_pad": 0.8},
        backend=backend,
        input_size=(112, 112),
        real_class_index=0,
    )
    assert custom.tau_pad == pytest.approx(0.8)
    assert custom.input_size == (112, 112)
    assert custom.real_class_index == 0

    overridden = MiniFASNetPad.from_parameters({"tau_pad": 0.8}, backend=backend, tau_pad=0.75)
    assert overridden.tau_pad == pytest.approx(0.75)
    with pytest.raises(TypeError):
        MiniFASNetPad.from_parameters("bukan-mapping", backend=backend)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        MiniFASNetPad.from_parameters({}, backend=backend, tidak_ada=1)
    with pytest.raises(ValueError):
        MiniFASNetPad.from_parameters({"tau_pad": True}, backend=backend)

    crop = synthetic_crop()
    crop_b = synthetic_crop(height=100, width=90, seed=9)
    fake = FakePad(score_value=0.92)
    assert fake.model_version == "fake"
    assert fake.tau_pad == pytest.approx(DEFAULT_TAU_PAD)
    assert fake.score([crop, crop_b]) == pytest.approx(0.92)
    assert fake.calls == [((120, 100, 3), (100, 90, 3))]
    assert fake.score((crop,)) == pytest.approx(0.92)
    assert fake.calls[-1] == ((120, 100, 3),)

    seen: list[int] = []

    def callback(crops: object) -> float:
        seen.append(len(crops))  # type: ignore[arg-type]
        return 0.4

    fake_cb = FakePad(callback=callback, tau_pad=0.5, model_version="fake-cb")
    assert fake_cb.score([crop, crop_b]) == pytest.approx(0.4)
    assert seen == [2]
    assert fake_cb.model_version == "fake-cb"
    with pytest.raises(ValueError):
        FakePad(score_value=1.2)
    with pytest.raises(ValueError):
        FakePad(score_value=float("nan"))
    with pytest.raises(ValueError):
        FakePad(tau_pad=-0.1)
    with pytest.raises(TypeError):
        FakePad(callback="bukan-fungsi")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        FakePad(callback=lambda crops: 1.5).score([crop])
    with pytest.raises(ValueError):
        FakePad(callback=lambda crops: float("nan")).score([crop])
    with pytest.raises(ValueError):
        fake_cb.score([])


def test_pad_never_writes_to_disk_or_mutates_crops_inv01(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INV-01: score/assess tidak memanggil cv2.imwrite atau open dan tidak mengubah crop."""

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("PAD tidak boleh menulis berkas/citra ke disk")

    monkeypatch.setattr(cv2, "imwrite", forbidden)
    monkeypatch.setattr(builtins, "open", forbidden)

    crop_a = synthetic_crop(seed=21)
    crop_b = synthetic_crop(height=110, width=95, seed=22)
    before_a = crop_a.copy()
    before_b = crop_b.copy()
    pad = MiniFASNetPad(
        backend=RecordingPadBackend([[0.0, 3.0, 0.0], [0.0, 0.5, 0.0]]),
        tau_pad=0.6,
    )
    first = pad.assess([crop_a, crop_b])
    second = pad.score([crop_a, crop_b])
    assert first.skor_pad == pytest.approx(second)
    assert 0.0 <= second <= 1.0

    fake = FakePad(score_value=0.85)
    assert fake.score([crop_a]) == pytest.approx(0.85)
    assert np.array_equal(crop_a, before_a)
    assert np.array_equal(crop_b, before_b)


DETERMINISM_SCRIPT = r"""
import hashlib
import json

import numpy as np

from classgate_node.vision.pad import MiniFASNetPad, preprocess_pad_crop


class StatsBackend:
    def infer(self, blob):
        return np.asarray(
            [float(blob.mean()), float(blob.std()), float(blob[0, 0, 0, 0])],
            dtype=np.float64,
        )


rng = np.random.default_rng(77)
crop_a = rng.integers(0, 256, size=(120, 100, 3), dtype=np.uint8)
crop_b = rng.integers(0, 256, size=(96, 88, 3), dtype=np.uint8)
pad = MiniFASNetPad(backend=StatsBackend(), tau_pad=0.70)
result = pad.assess([crop_a, crop_b])
blob = preprocess_pad_crop(crop_a)
payload = {
    "skor_pad": result.skor_pad,
    "per_crop": list(result.per_crop),
    "lolos": result.lolos,
    "tau_pad": result.tau_pad,
    "model_version": result.model_version,
    "blob_sha256": hashlib.sha256(blob.tobytes()).hexdigest(),
}
print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
"""


def test_pad_deterministic_across_processes() -> None:
    """Preprocessing dan skor PAD identik antar-proses dengan hash seed berbeda."""

    root = Path(__file__).resolve().parents[3]
    outputs: list[str] = []
    for hash_seed in ("1", "4242"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = hash_seed
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(
            [sys.executable, "-c", DETERMINISM_SCRIPT],
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert completed.returncode == 0, completed.stderr
        outputs.append(completed.stdout.strip())
    assert outputs[0] == outputs[1]
    parsed = json.loads(outputs[0])
    assert math.isfinite(parsed["skor_pad"])
    assert 0.0 <= parsed["skor_pad"] <= 1.0
    assert len(parsed["per_crop"]) == 2
    assert parsed["model_version"] == DEFAULT_PAD_MODEL_VERSION
