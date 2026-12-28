"""Uji alignment, dua/tiga recognizer, dan matcher (SC-08) tanpa model asli."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox
from classgate_node.vision.quality import QualityGate
from classgate_node.vision.recognize import (
    ARCFACE_TEMPLATE_112,
    DEFAULT_DELTA_MARGIN,
    DEFAULT_IRESNET50_MODEL_VERSION,
    DEFAULT_MOBILEFACENET_MODEL_VERSION,
    DEFAULT_SFACE_MODEL_VERSION,
    DEFAULT_TAU_MATCH,
    FaceMatcher,
    FakeRecognizer,
    IResNet50Recognizer,
    Matcher,
    MatchResult,
    MobileFaceNetRecognizer,
    SFaceRecognizer,
    aggregate_embeddings,
    align_candidates,
    align_face,
    create_recognizer,
    similarity_transform,
)


def source_landmarks(
    scale: float = 2.0,
    angle_deg: float = 10.0,
    tx: float = 90.0,
    ty: float = 40.0,
) -> np.ndarray:
    """Landmark sumber sintetis dari transformasi similarity template 112×112."""

    angle = math.radians(angle_deg)
    rotation = np.asarray(
        ((math.cos(angle), -math.sin(angle)), (math.sin(angle), math.cos(angle))),
        dtype=np.float64,
    )
    return ARCFACE_TEMPLATE_112 @ rotation.T * scale + np.asarray((tx, ty))


def source_image_with_landmark_markers() -> tuple[np.ndarray, np.ndarray]:
    landmarks = source_landmarks()
    image = np.full((320, 320, 3), 20, dtype=np.uint8)
    for index, (x, y) in enumerate(landmarks):
        color = (220, 220, 40 + index * 40)
        cv2.circle(image, (int(round(x)), int(round(y))), 14, color, -1)
    # Sedikit tekstur deterministik agar crop tidak seragam.
    for offset in range(0, 320, 16):
        cv2.line(image, (0, offset), (319, offset), (45, 45, 45), 1)
    return image, landmarks


def aligned_crop(value: int = 120) -> np.ndarray:
    image = np.full((112, 112, 3), value, dtype=np.uint8)
    image[::4, ::4] = min(255, value + 30)
    return image


class RecordingEmbeddingBackend:
    def __init__(self, vectors: list[np.ndarray]) -> None:
        self.vectors = [np.asarray(vector, dtype=np.float64) for vector in vectors]
        self.calls: list[np.ndarray] = []
        self.index = 0

    def embed(self, aligned_crop_image: np.ndarray) -> np.ndarray:
        self.calls.append(aligned_crop_image.copy())
        vector = self.vectors[min(self.index, len(self.vectors) - 1)]
        self.index += 1
        return vector.reshape(1, -1)


def test_align_face_maps_five_landmarks_to_112_template() -> None:
    """Similarity transform deterministik dan landmark pindah ke posisi template."""

    landmarks = source_landmarks()
    transform = similarity_transform(landmarks)
    assert transform.shape == (2, 3)
    mapped = landmarks @ transform[:, :2].T + transform[:, 2]
    np.testing.assert_allclose(mapped, ARCFACE_TEMPLATE_112, atol=1e-8)

    image, _ = source_image_with_landmark_markers()
    aligned = align_face(image, landmarks)
    assert aligned.shape == (112, 112, 3)
    assert aligned.dtype == np.uint8
    # Setiap penanda sumber harus tampak di sekitar landmark template hasil warp.
    for x, y in ARCFACE_TEMPLATE_112:
        cx, cy = int(round(x)), int(round(y))
        patch = aligned[max(0, cy - 5) : cy + 6, max(0, cx - 5) : cx + 6]
        assert int(patch.max()) > 80

    again = align_face(image, landmarks)
    assert np.array_equal(aligned, again)
    # Citra grayscale diterima dan dikonversi ke BGR 112×112.
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    aligned_gray = align_face(gray, landmarks)
    assert aligned_gray.shape == (112, 112, 3)


def test_align_face_validation() -> None:
    image, landmarks = source_image_with_landmark_markers()
    with pytest.raises(TypeError):
        align_face("bukan-citra", landmarks)
    with pytest.raises(ValueError):
        align_face(np.zeros((10, 10, 3), dtype=np.float32), landmarks)
    with pytest.raises(ValueError):
        align_face(np.zeros((10, 10), dtype=np.uint8), landmarks[:4])
    bad = landmarks.copy()
    bad[0, 0] = np.nan
    with pytest.raises(ValueError):
        align_face(image, bad)
    with pytest.raises(ValueError):
        align_face(image, [(1.0, 2.0)] * 5)
    with pytest.raises(ValueError):
        similarity_transform("bukan-landmark")
    with pytest.raises(ValueError):
        align_face(image, ((True, 1.0),) + tuple(landmarks[1:]))


def test_recognizers_three_candidates_normalize_and_factory() -> None:
    """Tiga kandidat G-2: output (n,d) L2-normal, urutan crop, dan pemilihan model."""

    crop_a = aligned_crop(100)
    crop_b = aligned_crop(180)
    classes = [SFaceRecognizer, MobileFaceNetRecognizer, IResNet50Recognizer]
    expected_versions = [
        DEFAULT_SFACE_MODEL_VERSION,
        DEFAULT_MOBILEFACENET_MODEL_VERSION,
        DEFAULT_IRESNET50_MODEL_VERSION,
    ]
    for cls, version in zip(classes, expected_versions, strict=True):
        backend = RecordingEmbeddingBackend([np.asarray((3.0, 4.0)), np.asarray((0.0, 5.0))])
        recognizer = cls(backend=backend)
        assert recognizer.model_version == version
        embeddings = recognizer.embed([crop_a, crop_b])
        assert embeddings.shape == (2, 2)
        assert embeddings.dtype == np.float32
        np.testing.assert_allclose(embeddings[0], (0.6, 0.8), rtol=1e-6)
        np.testing.assert_allclose(embeddings[1], (0.0, 1.0), rtol=1e-6)
        np.testing.assert_allclose(np.linalg.norm(embeddings, axis=1), (1.0, 1.0))
        assert len(backend.calls) == 2
        assert np.array_equal(backend.calls[0], crop_a)
        assert np.array_equal(backend.calls[1], crop_b)

    custom = SFaceRecognizer(
        backend=RecordingEmbeddingBackend([np.asarray((1.0, 0.0))]),
        model_version="sface-kustom",
    )
    assert custom.model_version == "sface-kustom"
    assert SFaceRecognizer.model_version == DEFAULT_SFACE_MODEL_VERSION

    sface_backend = RecordingEmbeddingBackend([np.asarray((1.0, 0.0))])
    mobile_backend = RecordingEmbeddingBackend([np.asarray((1.0, 0.0))])
    ir_backend = RecordingEmbeddingBackend([np.asarray((1.0, 0.0))])
    assert isinstance(create_recognizer("sface", backend=sface_backend), SFaceRecognizer)
    assert isinstance(create_recognizer("SFace-W600K", backend=sface_backend), SFaceRecognizer)
    assert isinstance(
        create_recognizer("mobilefacenet-w600k", backend=mobile_backend),
        MobileFaceNetRecognizer,
    )
    assert isinstance(
        create_recognizer("iresnet-50-w600k", backend=ir_backend),
        IResNet50Recognizer,
    )
    with pytest.raises(ValueError):
        create_recognizer("model-tidak-dikenal")
    with pytest.raises(ValueError):
        create_recognizer("")


def test_recognizer_validation_and_missing_model_files() -> None:
    for cls in (SFaceRecognizer, MobileFaceNetRecognizer, IResNet50Recognizer):
        with pytest.raises(ValueError):
            cls()
        with pytest.raises(FileNotFoundError):
            cls("model-yang-tidak-ada.onnx")
        with pytest.raises(ValueError):
            cls(model_path="tidak-ada.onnx", model_version=" ")

    backend = RecordingEmbeddingBackend([np.asarray((1.0, 0.0))])
    recognizer = SFaceRecognizer(backend=backend)
    with pytest.raises(ValueError):
        recognizer.embed([])
    with pytest.raises(TypeError):
        recognizer.embed("bukan-urutan")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        recognizer.embed([np.zeros((112, 112, 3), dtype=np.float32)])
    with pytest.raises(ValueError):
        recognizer.embed([np.zeros((100, 100, 3), dtype=np.uint8)])

    for bad_vector in (
        np.asarray((0.0, 0.0)),
        np.asarray((np.nan, 1.0)),
        np.zeros((2, 3)),
    ):
        bad_backend = RecordingEmbeddingBackend([bad_vector])
        with pytest.raises(ValueError):
            SFaceRecognizer(backend=bad_backend).embed([aligned_crop()])

    class ScalarBackend:
        def embed(self, aligned_crop_image: np.ndarray) -> object:
            return 5.0

    with pytest.raises(ValueError):
        SFaceRecognizer(backend=ScalarBackend()).embed([aligned_crop()])


def test_fake_recognizer_deterministic_and_depends_on_crop() -> None:
    recognizer = FakeRecognizer(dimension=6)
    crop_a = aligned_crop(90)
    crop_b = aligned_crop(200)
    first = recognizer.embed([crop_a, crop_b])
    second = recognizer.embed([crop_a, crop_b])
    assert first.shape == (2, 6)
    assert first.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(first, axis=1), (1.0, 1.0), rtol=1e-6)
    assert np.array_equal(first, second)
    assert not np.allclose(first[0], first[1])
    with pytest.raises(ValueError):
        FakeRecognizer(dimension=0)


def test_aggregate_embeddings_average_then_l2_normalize() -> None:
    query = aggregate_embeddings(np.asarray(((1.0, 0.0), (0.0, 1.0), (0.0, 1.0))))
    np.testing.assert_allclose(query, (1.0 / math.sqrt(5.0), 2.0 / math.sqrt(5.0)))
    assert float(np.linalg.norm(query)) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        aggregate_embeddings(np.zeros((2, 3)))
    with pytest.raises(ValueError):
        aggregate_embeddings(np.empty((0, 3)))
    with pytest.raises(ValueError):
        aggregate_embeddings(np.asarray(((np.nan, 1.0),)))


def test_matcher_uses_max_template_score_and_tau_margin_rules() -> None:
    """Skor per siswa = maks k template; cocok hanya bila top-1 >= tau dan margin >= delta."""

    matcher = FaceMatcher(tau_match=0.65, delta_margin=0.05)
    assert isinstance(matcher, FaceMatcher)
    assert Matcher is FaceMatcher

    roster = {
        "sis-a": np.asarray(((1.0, 0.0), (0.0, 1.0))),
        "sis-b": np.asarray(((0.8, 0.6),)),
    }
    result = matcher.match_embedding(np.asarray((1.0, 0.0)), roster)
    assert isinstance(result, MatchResult)
    assert result.matched is True
    assert result.top1_siswa_id == "sis-a"
    assert result.top2_siswa_id == "sis-b"
    assert result.siswa_id == "sis-a"
    assert result.skor_match == pytest.approx(1.0)
    assert result.margin == pytest.approx(0.2)
    assert result.peringkat == (("sis-a", 1.0), ("sis-b", pytest.approx(0.8)))

    # Margin kecil: top-1 tinggi tetapi delta_margin tidak terpenuhi.
    close_roster = {
        "sis-a": np.asarray(((1.0, 0.0),)),
        "sis-b": np.asarray(((0.98, 0.199),)),
    }
    close = matcher.match_embedding(np.asarray((1.0, 0.0)), close_roster)
    assert close.matched is False
    assert close.top1_siswa_id == "sis-a"
    assert close.siswa_id is None
    assert close.skor_match == pytest.approx(1.0)
    assert close.margin < 0.05

    # Top-1 di bawah tau_match.
    below = matcher.match_embedding(
        np.asarray((1.0, 0.0)),
        {"sis-x": np.asarray(((0.3, 0.9539392),))},
    )
    assert below.matched is False
    assert below.skor_match == pytest.approx(0.3)

    # Hanya satu siswa: margin dibandingkan terhadap nol.
    single = matcher.match_embedding(
        np.asarray((1.0, 0.0)),
        {"sis-tunggal": np.asarray(((1.0, 0.0),))},
    )
    assert single.matched is True
    assert single.top2_siswa_id is None
    assert single.margin == pytest.approx(1.0)
    strict_delta = FaceMatcher(tau_match=0.65, delta_margin=0.95)
    assert (
        strict_delta.match_embedding(
            np.asarray((1.0, 0.0)),
            {"sis-tunggal": np.asarray(((0.9, 0.4358899),))},
        ).matched
        is False
    )

    # Skor seri: urutan deterministik berdasarkan siswa_id, margin nol -> tidak cocok.
    tie_roster = {"sis-b": np.asarray(((1.0, 0.0),)), "sis-a": np.asarray(((1.0, 0.0),))}
    tie = matcher.match_embedding(np.asarray((1.0, 0.0)), tie_roster)
    assert tie.matched is False
    assert tie.peringkat == (("sis-a", 1.0), ("sis-b", 1.0))
    assert tie.margin == pytest.approx(0.0)

    empty = matcher.match_embedding(np.asarray((1.0, 0.0)), {})
    assert empty.matched is False
    assert empty.skor_match == 0.0
    assert empty.margin == 0.0
    assert empty.peringkat == ()


def test_matcher_crops_embeds_then_averages_and_matches() -> None:
    backend = RecordingEmbeddingBackend(
        [np.asarray((1.0, 0.0)), np.asarray((0.0, 1.0)), np.asarray((0.0, -1.0))]
    )
    recognizer = SFaceRecognizer(backend=backend)
    matcher = FaceMatcher(tau_match=0.65, delta_margin=0.05)
    roster = {
        "sis-a": np.asarray(((1.0, 0.0),)),
        "sis-b": np.asarray(((0.6, 0.8),)),
    }
    result = matcher.match_crops(
        recognizer,
        [aligned_crop(80), aligned_crop(120), aligned_crop(160)],
        roster,
    )
    # Rata-rata (1,0)+(0,1)+(0,-1) = (1/3, 0) -> query (1,0).
    assert result.matched is True
    assert result.siswa_id == "sis-a"
    assert result.skor_match == pytest.approx(1.0)
    assert result.margin == pytest.approx(0.4)
    assert len(backend.calls) == 3
    with pytest.raises(TypeError):
        matcher.match_crops("bukan-recognizer", [aligned_crop()], roster)  # type: ignore[arg-type]


def test_matcher_validation_and_from_parameters() -> None:
    matcher = FaceMatcher.from_parameters({})
    assert matcher.tau_match == pytest.approx(DEFAULT_TAU_MATCH)
    assert matcher.delta_margin == pytest.approx(DEFAULT_DELTA_MARGIN)
    custom = FaceMatcher.from_parameters({"tau_match": 0.7, "delta_margin": 0.1}, tau_match=0.8)
    assert custom.tau_match == pytest.approx(0.8)
    assert custom.delta_margin == pytest.approx(0.1)
    with pytest.raises(TypeError):
        FaceMatcher.from_parameters("bukan-mapping")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        FaceMatcher.from_parameters({}, tidak_ada=1)
    with pytest.raises(ValueError):
        FaceMatcher(tau_match=1.2)
    with pytest.raises(ValueError):
        FaceMatcher(delta_margin=-0.1)

    valid = {"sis-a": np.asarray(((1.0, 0.0),))}
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((0.0, 0.0)), valid)
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((np.nan, 1.0)), valid)
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((1.0, 0.0, 0.0)), valid)
    with pytest.raises(TypeError):
        matcher.match_embedding(np.asarray((1.0, 0.0)), "bukan-roster")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((1.0, 0.0)), {"": np.asarray((1.0, 0.0))})
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((1.0, 0.0)), {"sis-a": np.asarray(((0.0, 0.0),))})
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((1.0, 0.0)), {"sis-a": np.asarray(((np.nan, 1.0),))})
    with pytest.raises(ValueError):
        matcher.match_embedding(np.asarray((1.0, 0.0)), {"sis-a": np.empty((0, 2))})


def test_alignment_integration_with_quality_gate_candidates() -> None:
    """Crop+landmark relatif dari QualityGate dapat langsung dialinyemen."""

    image = np.full((260, 260, 3), 60, dtype=np.uint8)
    cv2.ellipse(image, (130, 130), (60, 78), 0, 0, 360, (190, 205, 225), -1)
    cv2.circle(image, (105, 102), 8, (20, 20, 20), -1)
    cv2.circle(image, (155, 102), 8, (20, 20, 20), -1)
    cv2.ellipse(image, (130, 165), (24, 8), 0, 0, 180, (45, 35, 115), 3)
    landmarks = (
        (105.0, 102.0),
        (155.0, 102.0),
        (130.0, 130.0),
        (112.0, 160.0),
        (148.0, 160.0),
    )
    box = FaceBox(x=70.0, y=50.0, w=120.0, h=156.0, score=0.95, landmarks=landmarks)
    gate = QualityGate(min_sharpness=1.0, n_min=1, k_best=1)
    assert gate.observe(image, box, track_id=1).eligible is True
    result = gate.finalize(1)
    assert result.crop_layak is True
    aligned = align_candidates(result.selected)
    assert len(aligned) == 1
    assert aligned[0].shape == (112, 112, 3)
    gate.forget(1)
    with pytest.raises(TypeError):
        align_candidates(["bukan-kandidat"])  # type: ignore[list-item]


DETERMINISM_SCRIPT = r"""
import hashlib
import json
import math

import cv2
import numpy as np

from classgate_node.vision.recognize import (
    ARCFACE_TEMPLATE_112,
    FaceMatcher,
    FakeRecognizer,
    align_face,
)

angle = math.radians(17.0)
rotation = np.asarray(
    ((math.cos(angle), -math.sin(angle)), (math.sin(angle), math.cos(angle))),
    dtype=np.float64,
)
landmarks = ARCFACE_TEMPLATE_112 @ rotation.T * 1.7 + np.asarray((75.0, 45.0))
image = np.full((260, 260, 3), 30, dtype=np.uint8)
for index, (x, y) in enumerate(landmarks):
    cv2.circle(image, (int(round(x)), int(round(y))), 12, (210, 180, 90 + index * 20), -1)
cv2.rectangle(image, (85, 75), (175, 195), (120, 150, 170), 2)
cv2.line(image, (95, 100), (165, 150), (50, 220, 200), 3)

aligned = align_face(image, landmarks)
recognizer = FakeRecognizer(dimension=6)
embeddings = recognizer.embed([aligned, aligned, aligned])
roster = {
    "sis-1": np.asarray(((0.9, 0.1, 0.2, 0.3, 0.1, 0.05), (0.2, 0.9, 0.1, 0.1, 0.2, 0.3))),
    "sis-2": np.asarray(((0.1, 0.2, 0.9, 0.2, 0.1, 0.1),)),
}
result = FaceMatcher(tau_match=0.65, delta_margin=0.05).match_crops(
    recognizer, [aligned, aligned], roster
)
payload = {
    "aligned_sha256": hashlib.sha256(aligned.tobytes()).hexdigest(),
    "embeddings_sha256": hashlib.sha256(embeddings.tobytes()).hexdigest(),
    "result": {
        "matched": result.matched,
        "top1_siswa_id": result.top1_siswa_id,
        "top2_siswa_id": result.top2_siswa_id,
        "skor_match": result.skor_match,
        "margin": result.margin,
        "peringkat": result.peringkat,
    },
}
print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
"""


def test_deterministic_across_processes() -> None:
    """Masukan sama menghasilkan alignment, embedding, dan keputusan identik antar-proses."""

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
    assert parsed["result"]["top1_siswa_id"] in {"sis-1", "sis-2"}


def test_large_faces_are_averaged_not_skipped() -> None:
    """Pola papan catur 1 piksel harus menjadi abu-abu rata, dan landmark tidak bergeser."""

    landmarks = ARCFACE_TEMPLATE_112 * 4.0 + 10.0
    board = (np.indices((500, 500)).sum(axis=0) % 2 * 255).astype(np.uint8)
    aligned = align_face(cv2.cvtColor(board, cv2.COLOR_GRAY2BGR), landmarks)
    assert aligned.std() < 3

    # Bidang miring rata: nilai di tiap titik menunjukkan koordinat asalnya.
    ramp = np.tile((np.arange(500) / 2).astype(np.uint8), (500, 1))
    row = align_face(cv2.cvtColor(ramp, cv2.COLOR_GRAY2BGR), landmarks)[56, :, 0].astype(float)
    np.testing.assert_allclose(row, (np.arange(112) * 4.0 + 10.0) / 2, atol=1.5)
