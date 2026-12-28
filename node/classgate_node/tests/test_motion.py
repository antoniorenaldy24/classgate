"""Uji MotionGate dan masker privasi ROI (SC-04) tanpa kamera fisik."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.motion import (
    MotionGate,
    PrivacyMasker,
    mask_frame,
    normalize_polygons,
    polygon_mask,
)

TS = "2026-12-16T08:00:00.000+07:00"


def make_frame(image: np.ndarray, index: int = 0) -> Frame:
    return Frame(image=image, ts=TS, index=index, dropped_before=0)


def corridor_frames(count: int = 30) -> list[Frame]:
    """Rekaman koridor kosong sintetis dengan noise sensor dan cahaya bergeser pelan."""

    rng = np.random.default_rng(7)
    height, width = 120, 160
    base = np.full((height, width, 3), 90, dtype=np.int16)
    base[25:105, 55:105] = 110
    frames: list[Frame] = []
    for index in range(count):
        lit = base + min(index * 2, 40)
        noise = rng.integers(-2, 3, size=base.shape, dtype=np.int16)
        image = np.clip(lit + noise, 0, 255).astype(np.uint8)
        frames.append(make_frame(image, index))
    return frames


class BrightBlobDetector:
    """Detektor palsu yang menganggap blok terang sebagai wajah."""

    def detect(self, frame: Frame) -> list[FaceBox]:
        gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
        _, bright = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)
        count, _, stats, _ = cv2.connectedComponentsWithStats(bright)
        boxes: list[FaceBox] = []
        for label in range(1, count):
            x, y, w, h, area = (int(v) for v in stats[label])
            if area < 20:
                continue
            boxes.append(
                FaceBox(
                    x=float(x),
                    y=float(y),
                    w=float(w),
                    h=float(h),
                    score=1.0,
                    landmarks=((0.0, 0.0),) * 5,
                )
            )
        return boxes


def test_motion_gate_skips_empty_corridor_at_least_80_percent() -> None:
    """Koridor kosong: minimal 80% frame dilewati dan frame pertama diteruskan."""

    frames = corridor_frames(30)
    gate = MotionGate(roi=[[20, 10], [140, 10], [140, 110], [20, 110]])
    original_first = frames[0].image.copy()

    accepted = list(gate.filter_frames(frames))
    skipped = len(frames) - len(accepted)

    assert skipped / len(frames) >= 0.8
    assert len(accepted) == 1
    assert accepted[0].index == 0
    np.testing.assert_array_equal(frames[0].image, original_first)


def test_motion_gate_detects_motion_only_inside_roi() -> None:
    """Gerakan di luar ROI diabaikan; gerakan di dalam ROI meloloskan frame."""

    static = np.full((120, 160, 3), 70, dtype=np.uint8)
    roi = [[30, 20], [130, 20], [130, 100], [30, 100]]
    gate = MotionGate(roi=roi)

    assert gate.should_process(static)
    assert not gate.should_process(static)

    inside = static.copy()
    inside[40:80, 50:90] = 230
    assert gate.should_process(inside)
    assert not gate.should_process(inside)

    outside_change = inside.copy()
    outside_change[5:115, 2:22] = 230
    assert not gate.should_process(outside_change)


def test_motion_gate_supports_profile_multi_polygon_and_reset() -> None:
    """Profil dengan beberapa poligon ROI; reset mengosongkan acuan gerakan."""

    profile = {
        "roi": [
            [[0, 0], [20, 0], [20, 20], [0, 20]],
            [[50, 50], [90, 50], [90, 90], [50, 90]],
        ],
        "masker": [],
    }
    gate = MotionGate.from_profile(profile)
    static = np.full((100, 100, 3), 50, dtype=np.uint8)

    assert len(gate.polygons) == 2
    assert gate.should_process(static)
    assert not gate.should_process(static)

    moving = static.copy()
    moving[60:80, 60:80] = 220
    assert gate.should_process(moving)
    gate.reset()
    assert gate.should_process(moving)


def test_motion_gate_accepts_grayscale_and_resets_on_shape_change() -> None:
    """Citra grayscale diterima; perubahan ukuran frame memicu acuan baru."""

    gate = MotionGate()
    first = np.full((40, 60), 80, dtype=np.uint8)
    assert gate.should_process(first)
    assert not gate.should_process(first)
    assert gate.should_process(np.full((30, 50), 80, dtype=np.uint8))


def test_motion_gate_empty_roi_means_full_frame() -> None:
    """ROI kosong/None memakai seluruh bidang gambar."""

    gate = MotionGate(roi=None)
    static = np.full((60, 80, 3), 40, dtype=np.uint8)
    assert gate.should_process(static)
    moved_edge = static.copy()
    moved_edge[0:10, 0:10] = 200
    assert gate.should_process(moved_edge)


def test_privacy_masker_blackens_polygon_without_mutating_input() -> None:
    """Area masker hitam pada Frame baru; piksel luar dan citra asal tetap."""

    image = np.full((100, 120, 3), 180, dtype=np.uint8)
    polygon = [[20, 20], [60, 20], [60, 60], [20, 60]]
    masker = PrivacyMasker(masker=polygon)
    frame = Frame(image=image, ts=TS, index=7, dropped_before=2)

    masked = masker.apply(frame)

    assert masked.ts == frame.ts
    assert masked.index == 7
    assert masked.dropped_before == 2
    assert masked.image is not image
    assert np.all(masked.image[25:55, 25:55] == 0)
    assert np.all(masked.image[5, 5] == 180)
    assert np.all(image == 180)


def test_privacy_masker_supports_profile_multiple_polygons_and_grayscale() -> None:
    """Daftar poligon dari profil ditutup semua, termasuk citra grayscale 2D."""

    profile = {
        "masker": [
            [[10, 10], [30, 10], [30, 30], [10, 30]],
            [[60, 40], [90, 40], [90, 80], [60, 80]],
        ]
    }
    masker = PrivacyMasker.from_profile(profile)
    image = np.full((100, 120), 200, dtype=np.uint8)
    frame = make_frame(image)

    masked = masker.apply(frame)
    assert len(masker.polygons) == 2
    assert np.all(masked.image[15:25, 15:25] == 0)
    assert np.all(masked.image[50:70, 70:85] == 0)
    assert masked.image[2, 2] == 200

    via_helper = mask_frame(frame, profile)
    np.testing.assert_array_equal(via_helper.image, masked.image)
    assert isinstance(mask_frame(frame, {"masker": [[[0, 0], [40, 0], [40, 40]]]}), Frame)


def test_face_in_masked_area_is_never_detected() -> None:
    """Wajah sintetis di area masker hilang sebelum detektor melihat frame."""

    image = np.full((140, 200, 3), 30, dtype=np.uint8)
    cv2.circle(image, (55, 60), 28, (235, 235, 235), -1)
    cv2.circle(image, (160, 80), 22, (235, 235, 235), -1)
    frame = make_frame(image)
    detector = BrightBlobDetector()

    before = detector.detect(frame)
    assert len(before) == 2
    assert any(box.x < 100 and box.x + box.w > 20 for box in before)

    masker = PrivacyMasker(masker=[[15, 15], [100, 15], [100, 110], [15, 110]])
    masked = masker.apply(frame)
    after = detector.detect(masked)

    assert len(after) == 1
    assert after[0].x >= 100
    assert np.all(masked.image[30:90, 30:80] == 0)


def test_motion_and_masker_do_not_write_images_to_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Operasi SC-04 hanya di RAM (INV-01): cv2.imwrite tidak pernah dipanggil."""

    def forbidden(*_: object) -> bool:
        raise AssertionError("citra tidak boleh ditulis ke disk")

    monkeypatch.setattr(cv2, "imwrite", forbidden)
    frames = corridor_frames(5)
    gate = MotionGate(roi=[[0, 0], [160, 0], [160, 120], [0, 120]])
    masker = PrivacyMasker(masker=[[0, 0], [10, 0], [10, 10], [0, 10]])
    for frame in gate.filter_frames(frames):
        masked = masker.apply(frame)
        assert masked.image.shape == frame.image.shape


def test_invalid_inputs_and_parameters_raise() -> None:
    """Poligon dan parameter tidak valid ditolak dengan ValueError."""

    with pytest.raises(ValueError):
        normalize_polygons([[0, 0], [1, 1]])
    with pytest.raises(ValueError):
        normalize_polygons("bukan poligon")
    with pytest.raises(ValueError):
        normalize_polygons([[0, 0], [1, 1], [float("nan"), 2]])
    with pytest.raises(ValueError):
        normalize_polygons([[[0, 0], [1, 1]]])
    with pytest.raises(ValueError):
        polygon_mask((0, 10), ())

    valid = [[0, 0], [10, 0], [10, 10]]
    with pytest.raises(ValueError):
        MotionGate(roi=valid, pixel_delta=0)
    with pytest.raises(ValueError):
        MotionGate(roi=valid, min_changed_ratio=0)
    with pytest.raises(ValueError):
        MotionGate(roi=valid, blur_ksize=4)
    with pytest.raises(ValueError):
        MotionGate(roi=valid, morph_ksize=2)
    with pytest.raises(ValueError):
        PrivacyMasker(masker=valid, fill_value=256)
    with pytest.raises(ValueError):
        MotionGate().should_process(np.zeros((4, 4, 3), dtype=np.float32))
    with pytest.raises(TypeError):
        PrivacyMasker().apply(np.zeros((4, 4, 3), dtype=np.uint8))  # type: ignore[arg-type]


def test_masker_also_covers_the_original_image() -> None:
    """Wajah dipotong dari gambar asli, jadi area masker di sana juga harus hitam."""

    full = np.full((200, 240, 3), 180, dtype=np.uint8)
    frame = Frame(np.full((100, 120, 3), 180, dtype=np.uint8), TS, 1, 0, full=full)
    masked = PrivacyMasker(masker=[[20, 20], [60, 20], [60, 60], [20, 60]]).apply(frame)
    assert masked.full is not None
    assert np.all(masked.full[40:121, 40:121] == 0)
    assert np.all(masked.full[:38] == 180) and np.all(masked.full[:, 123:] == 180)
    assert np.all(full == 180)
