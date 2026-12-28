"""Uji QualityGate dan pemilihan crop terbaik (SC-07) dengan citra sintetis."""

from __future__ import annotations

import builtins
import math

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.quality import (
    DEFAULT_K_BEST,
    DEFAULT_MAX_CROPS_PER_TRACK,
    DEFAULT_MAX_PITCH_DEG,
    DEFAULT_MAX_YAW_DEG,
    DEFAULT_MIN_FACE_PX,
    DEFAULT_N_MIN,
    CropQuality,
    QualityGate,
    QualityResult,
    context_crop,
)
from classgate_node.vision.recognize import align_candidates, align_face

TS = "2026-12-16T08:00:00.000+07:00"


def synthetic_face_image(width: int = 260, height: int = 220) -> np.ndarray:
    """Wajah sintetis bertekstur (tanpa data siswa asli)."""

    rng = np.random.default_rng(11)
    image = rng.integers(35, 85, size=(height, width, 3), dtype=np.uint8)
    center = (width // 2, height // 2)
    axes = (60, 78)
    cv2.ellipse(image, center, axes, 0, 0, 360, (188, 204, 226), -1)
    cv2.ellipse(image, center, axes, 0, 0, 360, (95, 70, 55), 2)
    # Mata, hidung, mulut dengan tepi tajam agar varians Laplacian > 0.
    eye_y = center[1] - 28
    for offset in (-25, 25):
        cv2.circle(image, (center[0] + offset, eye_y), 7, (20, 20, 25), -1)
        cv2.circle(image, (center[0] + offset, eye_y), 3, (235, 235, 235), -1)
    cv2.line(
        image,
        (center[0], eye_y + 8),
        (center[0], center[1] + 12),
        (110, 80, 65),
        2,
    )
    cv2.ellipse(
        image,
        (center[0], center[1] + 38),
        (24, 9),
        0,
        0,
        180,
        (45, 35, 115),
        3,
    )
    cv2.ellipse(
        image,
        (center[0] - 42, center[1] + 4),
        (11, 17),
        0,
        0,
        360,
        (205, 190, 175),
        -1,
    )
    return image


def frontal_landmarks(
    box_x: float = 70.0,
    box_y: float = 32.0,
    box_w: float = 120.0,
    box_h: float = 156.0,
    *,
    nose_dx: float = 0.0,
    nose_dy: float = 0.0,
) -> tuple[tuple[float, float], ...]:
    """Lima landmark sintetis pada koordinat frame (netral di tengah)."""

    cx = box_x + box_w / 2.0
    eye_y = box_y + 0.36 * box_h
    mouth_y = box_y + 0.72 * box_h
    mid_y = (eye_y + mouth_y) / 2.0
    return (
        (cx - 0.20 * box_w, eye_y),
        (cx + 0.20 * box_w, eye_y),
        (cx + nose_dx, mid_y + nose_dy),
        (cx - 0.14 * box_w, mouth_y),
        (cx + 0.14 * box_w, mouth_y),
    )


def frontal_box(**pose: float) -> FaceBox:
    return FaceBox(
        x=70.0,
        y=32.0,
        w=120.0,
        h=156.0,
        score=0.95,
        landmarks=frontal_landmarks(**pose),
    )


def test_quality_metrics_score_formula_and_thresholds() -> None:
    """Lebar, yaw/pitch, ketajaman, frontalitas, dan skor dihitung dari crop."""

    image = synthetic_face_image()
    gate = QualityGate(min_face_px=80, max_yaw_deg=25, max_pitch_deg=20, min_sharpness=1.0)
    box = frontal_box()

    quality = gate.observe(image, box, track_id=1)

    assert isinstance(quality, CropQuality)
    assert quality.eligible is True
    assert quality.reasons == ()
    assert quality.width_px == pytest.approx(120.0)
    assert quality.height_px == pytest.approx(156.0)
    assert quality.yaw_deg == pytest.approx(0.0, abs=1e-9)
    assert quality.pitch_deg == pytest.approx(0.0, abs=1e-9)
    expected_crop = image[32:188, 70:190]
    expected_sharpness = float(
        cv2.Laplacian(cv2.cvtColor(expected_crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
    )
    assert quality.sharpness == pytest.approx(expected_sharpness, rel=1e-9)
    assert quality.sharpness >= 1.0
    assert quality.frontality == pytest.approx(1.0)
    assert quality.score == pytest.approx(
        quality.width_px * quality.sharpness * quality.frontality,
        rel=1e-12,
    )
    assert gate.stored_count(1) == 1
    assert gate.active_tracks == 1


def test_quality_pose_angles_and_reasons() -> None:
    """Kemiringan yaw/pitch dan ukuran kecil menghasilkan alasan penolakan."""

    image = synthetic_face_image()
    gate = QualityGate(min_face_px=80, max_yaw_deg=25, max_pitch_deg=20, min_sharpness=1.0)

    yawed = frontal_box(nose_dx=30.0)
    q_yaw = gate.observe(image, yawed, track_id=1)
    assert q_yaw.eligible is False
    assert "yaw_berlebih" in q_yaw.reasons
    assert q_yaw.yaw_deg is not None and q_yaw.yaw_deg > 25.0
    assert q_yaw.pitch_deg == pytest.approx(0.0, abs=1e-9)
    assert q_yaw.frontality == 0.0
    half = gate.assess(image, frontal_box(nose_dx=48.0 * math.tan(math.radians(12.5))))
    assert half.eligible and half.frontality == pytest.approx(0.5)
    assert gate.stored_count(1) == 0

    tilted = frontal_box(nose_dy=22.0)
    q_pitch = gate.observe(image, tilted, track_id=2)
    assert q_pitch.eligible is False
    assert "pitch_berlebih" in q_pitch.reasons
    assert q_pitch.pitch_deg is not None and q_pitch.pitch_deg > 20.0

    small_image = synthetic_face_image()
    small_box = FaceBox(
        x=70.0,
        y=32.0,
        w=60.0,
        h=78.0,
        score=0.9,
        landmarks=frontal_landmarks(box_w=60.0, box_h=78.0),
    )
    q_small = gate.observe(small_image, small_box, track_id=3)
    assert q_small.eligible is False
    assert "lebar_wajah_kurang" in q_small.reasons

    blunt_gate = QualityGate(min_face_px=80, min_sharpness=10_000.0)
    q_blur = blunt_gate.observe(image, frontal_box(), track_id=4)
    assert q_blur.eligible is False
    assert "kurang_tajam" in q_blur.reasons


def test_frontal_faces_replace_stored_side_faces() -> None:
    """Siswa yang lama menyamping lalu menghadap kamera dinilai dari wajah lurusnya."""

    image = synthetic_face_image()
    soft = cv2.addWeighted(image, 0.75, np.full_like(image, 128), 0.25, 0)  # kurang tajam
    gate = QualityGate(min_sharpness=1.0)
    side = frontal_box(nose_dx=48.0 * math.tan(math.radians(20)))
    for _ in range(30):
        assert gate.observe(image, side, track_id=1).eligible
    for _ in range(3):
        assert gate.observe(soft, frontal_box(), track_id=1).eligible
    assert [round(item.quality.yaw_deg or 0) for item in gate.finalize(1).selected] == [0, 0, 0]


def test_looking_down_scenario_produces_t1_quality() -> None:
    """Skenario menunduk: crop layak < n_min, finalize menjadi T1."""

    image = synthetic_face_image()
    gate = QualityGate(
        max_pitch_deg=DEFAULT_MAX_PITCH_DEG,
        n_min=DEFAULT_N_MIN,
        max_crops_per_track=DEFAULT_MAX_CROPS_PER_TRACK,
        min_sharpness=1.0,
    )
    looking_down = frontal_box(nose_dy=24.0)

    for frame_index in range(8):
        image_variant = np.roll(image, frame_index, axis=1)
        quality = gate.observe(image_variant, looking_down, track_id=7)
        assert quality.eligible is False
        assert "pitch_berlebih" in quality.reasons

    result = gate.finalize(7)
    assert isinstance(result, QualityResult)
    assert result.crop_layak is False
    assert result.t1 is True
    assert result.n_layak == 0
    assert result.n_layak < DEFAULT_N_MIN
    assert result.selected == ()
    assert result.crops == ()
    assert result.landmarks == ()
    gate.forget(7)
    assert gate.active_tracks == 0


def test_mixed_looking_down_track_still_t1_when_below_n_min() -> None:
    """Dua crop frontal lalu menunduk: jumlah layak 2 < n_min 5 → T1."""

    image = synthetic_face_image()
    gate = QualityGate(n_min=5, min_sharpness=1.0)

    for _ in range(2):
        assert gate.observe(image, frontal_box(), track_id=5).eligible is True
    for _ in range(6):
        assert gate.observe(image, frontal_box(nose_dy=24.0), track_id=5).eligible is False

    result = gate.finalize(5)
    assert result.crop_layak is False
    assert result.t1 is True
    assert result.n_layak == 2
    assert result.selected == ()


def test_select_k_best_and_cap_max_crops_per_track() -> None:
    """Penyimpanan dibatasi max_crops_per_track dan finalize memilih k_best skor tertinggi."""

    base = synthetic_face_image(400, 260)
    gate = QualityGate(
        min_face_px=80,
        max_yaw_deg=25,
        max_pitch_deg=20,
        min_sharpness=1.0,
        n_min=2,
        k_best=2,
        max_crops_per_track=4,
    )

    scores: list[float] = []
    # Lebar berbeda menghasilkan komponen skor berbeda tanpa melanggar ambang.
    widths = [90.0, 104.0, 118.0, 132.0, 146.0, 160.0]
    for index, width in enumerate(widths):
        x = 40.0 + index * 12.0
        box = FaceBox(
            x=x,
            y=30.0,
            w=width,
            h=150.0,
            score=0.95,
            landmarks=frontal_landmarks(box_x=x, box_y=30.0, box_w=width, box_h=150.0),
        )
        quality = gate.observe(base, box, track_id=9)
        assert quality.eligible is True
        scores.append(quality.score)
        assert gate.stored_count(9) <= 4

    assert gate.stored_count(9) == 4
    result = gate.finalize(9)
    assert result.crop_layak is True
    assert result.n_layak == 4
    assert len(result.selected) == 2
    top_two_scores = sorted(scores, reverse=True)[:2]
    selected_scores = [item.quality.score for item in result.selected]
    assert selected_scores == pytest.approx(top_two_scores)
    assert selected_scores == sorted(selected_scores, reverse=True)
    assert [crop.shape for crop in result.crops] == [
        (150, 160, 3),
        (150, 146, 3),
    ]
    for item in result.selected:
        assert item.image.shape[:2] == (
            round(item.quality.height_px),
            round(item.quality.width_px),
        )
        assert len(item.landmarks) == 5

    gate.forget(9)
    assert gate.active_tracks == 0
    after_forget = gate.finalize(9)
    assert after_forget.crop_layak is False
    assert after_forget.selected == ()


def test_crops_never_written_to_disk_inv01(monkeypatch: pytest.MonkeyPatch) -> None:
    """INV-01: observe/finalize/forget tidak memanggil cv2.imwrite atau open."""

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("QualityGate tidak boleh menulis citra ke disk")

    monkeypatch.setattr(cv2, "imwrite", forbidden)
    monkeypatch.setattr(builtins, "open", forbidden)

    image = synthetic_face_image()
    gate = QualityGate(n_min=2, k_best=1, min_sharpness=1.0)
    for _ in range(3):
        quality = gate.observe(image, frontal_box(), track_id=3)
        assert quality.eligible is True
    result = gate.finalize(3)
    assert result.crop_layak is True
    assert len(result.crops) == 1
    assert result.crops[0].shape == (156, 120, 3)
    gate.forget(3)
    assert gate.active_tracks == 0


def test_quality_gate_accepts_frame_and_handles_invalid_inputs() -> None:
    """Frame didukung; kotak/landmark rusak tidak membuat crash pipeline."""

    image = synthetic_face_image()
    gate = QualityGate(min_sharpness=1.0)
    frame = Frame(image=image, ts=TS, index=3, dropped_before=0)

    quality = gate.observe(frame, frontal_box(), track_id=0)
    assert quality.eligible is True
    assert gate.assess(frame, frontal_box()).eligible is True

    outside = FaceBox(x=500.0, y=500.0, w=100.0, h=100.0, score=0.9, landmarks=())
    q_outside = gate.observe(image, outside, track_id=0)
    assert q_outside.eligible is False
    assert "kotak_tidak_valid" in q_outside.reasons

    no_landmarks = FaceBox(x=70.0, y=32.0, w=120.0, h=156.0, score=0.9, landmarks=())
    q_missing = gate.observe(image, no_landmarks, track_id=0)
    assert q_missing.eligible is False
    assert "landmark_tidak_lengkap" in q_missing.reasons

    degenerate = FaceBox(
        x=70.0,
        y=32.0,
        w=120.0,
        h=156.0,
        score=0.9,
        landmarks=((100.0, 100.0),) * 5,
    )
    q_degenerate = gate.observe(image, degenerate, track_id=0)
    assert q_degenerate.eligible is False
    assert "geometri_landmark_tidak_valid" in q_degenerate.reasons

    with pytest.raises(ValueError):
        gate.observe(image, frontal_box(), track_id=-1)
    with pytest.raises(ValueError):
        gate.observe(image, frontal_box(), track_id=True)
    with pytest.raises(TypeError):
        gate.observe(image, "bukan-facebox", track_id=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        gate.observe(np.zeros((10, 10, 3), dtype=np.float32), frontal_box(), track_id=1)
    with pytest.raises(ValueError):
        QualityGate(max_yaw_deg=-1)
    with pytest.raises(ValueError):
        QualityGate(k_best=0)
    with pytest.raises(ValueError):
        QualityGate(max_crops_per_track=0)
    with pytest.raises(TypeError):
        QualityGate.from_parameters({}, tidak_ada=1)


def test_quality_gate_from_parameters_reads_ssot_defaults_and_overrides() -> None:
    params = {
        "min_face_px": 90,
        "max_yaw_deg": 22.5,
        "max_pitch_deg": 18.0,
        "min_sharpness": 42.0,
        "n_min": 4,
        "k_best": 2,
        "max_crops_per_track": 8,
    }
    gate = QualityGate.from_parameters(params)
    assert gate.min_face_px == 90
    assert gate.max_yaw_deg == pytest.approx(22.5)
    assert gate.max_pitch_deg == pytest.approx(18.0)
    assert gate.min_sharpness == pytest.approx(42.0)
    assert gate.n_min == 4
    assert gate.k_best == 2
    assert gate.max_crops_per_track == 8

    defaults = QualityGate.from_parameters({})
    assert defaults.min_face_px == DEFAULT_MIN_FACE_PX
    assert defaults.max_yaw_deg == pytest.approx(DEFAULT_MAX_YAW_DEG)
    assert defaults.max_pitch_deg == pytest.approx(DEFAULT_MAX_PITCH_DEG)
    assert defaults.min_sharpness == pytest.approx(0.0)
    assert defaults.n_min == DEFAULT_N_MIN
    assert defaults.k_best == DEFAULT_K_BEST
    assert defaults.max_crops_per_track == DEFAULT_MAX_CROPS_PER_TRACK

    overridden = QualityGate.from_parameters(params, n_min=2)
    assert overridden.n_min == 2
    with pytest.raises(TypeError):
        QualityGate.from_parameters("bukan-mapping")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        QualityGate.from_parameters({"n_min": True})


# --- potongan konteks -------------------------------------------------------


@pytest.mark.parametrize(
    ("box", "size", "origin"),
    [
        ((500, 300, 100, 120), (271, 325), (415, 198)),  # di tengah: 2,7 kali
        ((0, 0, 100, 120), (270, 324), (0, 0)),  # di sudut: digeser, bukan dipotong
        ((300, 100, 400, 500), (576, 720), (212, 0)),  # besar: dibatasi tinggi gambar
    ],
)
def test_context_crop_surrounds_the_face(
    box: tuple[int, int, int, int], size: tuple[int, int], origin: tuple[int, int]
) -> None:
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    x, y, w, h = box
    image[y : y + h, x : x + w] = 255
    crop, (left, top) = context_crop(image, FaceBox(x, y, w, h, 0.9, ()))
    assert abs(crop.shape[1] - size[0]) <= 1 and abs(crop.shape[0] - size[1]) <= 1
    assert abs(left - origin[0]) <= 1 and abs(top - origin[1]) <= 1
    inside = crop[y - top : y - top + h, x - left : x - left + w]
    assert inside.min() == 255 and int((crop[..., 0] == 255).sum()) == w * h


def test_pad_sees_context_and_alignment_has_no_black_border() -> None:
    """Crop rapat membuat PAD menolak wajah asli dan pengenal melihat tepi hitam."""

    image = np.random.default_rng(3).integers(60, 255, (720, 1280, 3), dtype=np.uint8)
    points = ((570.0, 350.0), (630.0, 350.0), (600.0, 385.0), (578.0, 420.0), (622.0, 420.0))
    box = FaceBox(535.0, 290.0, 130.0, 170.0, 0.95, points)
    gate = QualityGate(n_min=1)
    assert gate.observe(image, box, track_id=1).eligible
    result = gate.finalize(1)
    assert result.crops[0].shape[:2] == (170, 130)
    assert result.pad_crops[0].shape[1] == pytest.approx(130 * 2.7, abs=1)
    aligned = align_candidates(result.selected)[0]
    # Pembulatan warpAffine boleh berbeda tipis karena titik asalnya digeser.
    difference = np.abs(aligned.astype(int) - align_face(image, points).astype(int))
    assert difference.mean() < 2
    assert aligned.min() > 0


def test_faces_are_cut_from_the_original_image() -> None:
    """Lebar wajah, potongan, dan landmark memakai piksel gambar asli kamera."""

    small = synthetic_face_image()
    full = cv2.resize(small, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_NEAREST)
    box = frontal_box()
    limit = int(box.w) + 10  # terlalu kecil di gambar kecil, cukup di gambar asli
    gate = QualityGate(min_face_px=limit, n_min=1, k_best=1)
    assert gate.assess(Frame(small, "", 0, 0), box).reasons == ("lebar_wajah_kurang",)

    quality = gate.observe(Frame(small, "", 0, 0, full=full), box, track_id=1)
    assert quality.eligible
    assert quality.width_px == pytest.approx(box.w * 1.5, abs=2)
    chosen = gate.finalize(1).selected[0]
    assert chosen.image.shape[1] == quality.width_px
    left, top = int(box.x * 1.5), int(box.y * 1.5)
    np.testing.assert_allclose(
        np.array(chosen.landmarks) + (left, top), np.array(box.landmarks) * 1.5, atol=1
    )
