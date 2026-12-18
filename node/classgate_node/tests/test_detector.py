"""Uji FaceDetector YuNet dan SCRFD-500M (SC-05) dengan citra sintetis."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.detector import (
    FakeFaceDetector,
    ScrfdFaceDetector,
    YuNetFaceDetector,
    create_detector,
    decode_scrfd_outputs,
    decode_yunet_output,
)

TS = "2026-12-16T08:00:00.000+07:00"


def synthetic_face_frame(width: int = 640, height: int = 480, index: int = 0) -> Frame:
    """Gambar wajah sintetis (elips, mata, hidung, mulut) tanpa data siswa asli."""

    image = np.full((height, width, 3), 45, dtype=np.uint8)
    center = (width // 2, height // 2)
    face_axes = (max(width // 8, 12), max(height // 6, 16))
    cv2.ellipse(image, center, face_axes, 0, 0, 360, (190, 205, 225), -1)
    eye_y = center[1] - face_axes[1] // 3
    cv2.circle(image, (center[0] - face_axes[0] // 3, eye_y), 4, (25, 25, 25), -1)
    cv2.circle(image, (center[0] + face_axes[0] // 3, eye_y), 4, (25, 25, 25), -1)
    cv2.ellipse(image, center, (6, 10), 0, 0, 360, (120, 140, 170), -1)
    cv2.ellipse(
        image,
        (center[0], center[1] + face_axes[1] // 3),
        (face_axes[0] // 3, 4),
        0,
        0,
        180,
        (60, 60, 120),
        2,
    )
    return Frame(image=image, ts=TS, index=index, dropped_before=0)


class FakeYuNetBackend:
    def __init__(self, faces: np.ndarray | None) -> None:
        self.faces = faces
        self.sizes: list[tuple[int, int]] = []
        self.image_shapes: list[tuple[int, ...]] = []

    def set_input_size(self, size: tuple[int, int]) -> None:
        self.sizes.append(size)

    def detect(self, image: np.ndarray) -> np.ndarray | None:
        self.image_shapes.append(image.shape)
        return self.faces


class FakeScrfdBackend:
    def __init__(self, outputs: list[np.ndarray]) -> None:
        self.outputs = outputs
        self.blob_shapes: list[tuple[int, ...]] = []
        self.blob_dtypes: list[np.dtype[np.generic]] = []

    def infer(self, blob: np.ndarray) -> list[np.ndarray]:
        self.blob_shapes.append(blob.shape)
        self.blob_dtypes.append(blob.dtype)
        return self.outputs


def yunet_row(
    x: float,
    y: float,
    w: float,
    h: float,
    landmarks: tuple[tuple[float, float], ...],
    score: float,
) -> list[float]:
    row = [x, y, w, h]
    for lx, ly in landmarks:
        row.extend((lx, ly))
    row.append(score)
    return row


def test_yunet_detector_scales_filters_and_sorts_synthetic_frame() -> None:
    """YuNet: resize input, threshold skor, urutan skor, dan skala balik koordinat."""

    frame = synthetic_face_frame(640, 480)
    landmarks = ((80, 65), (110, 65), (95, 85), (82, 105), (108, 105))
    faces = np.asarray(
        [
            yunet_row(50, 40, 60, 70, landmarks, 0.90),
            yunet_row(200, 180, 40, 50, ((220, 200),) * 5, 0.75),
            yunet_row(10, 10, 20, 20, ((15, 15),) * 5, 0.20),
        ],
        dtype=np.float32,
    )
    backend = FakeYuNetBackend(faces)
    detector = YuNetFaceDetector(backend=backend, input_size=(320, 240), score_threshold=0.6)

    boxes = detector.detect(frame)

    assert backend.sizes == [(320, 240)]
    assert backend.image_shapes == [(240, 320, 3)]
    assert [box.score for box in boxes] == [pytest.approx(0.90), pytest.approx(0.75)]
    first = boxes[0]
    assert (first.x, first.y, first.w, first.h) == pytest.approx((100.0, 80.0, 120.0, 140.0))
    assert first.landmarks[0] == pytest.approx((160.0, 130.0))
    assert first.landmarks[4] == pytest.approx((216.0, 210.0))
    assert len(first.landmarks) == 5
    assert boxes[1].x == pytest.approx(400.0)


def test_yunet_detector_clips_box_and_uses_dynamic_frame_size() -> None:
    """Tanpa input_size tetap, backend memakai ukuran frame; kotak keluar dipotong."""

    frame = synthetic_face_frame(320, 240)
    backend = FakeYuNetBackend(
        np.asarray([yunet_row(-10, -20, 60, 80, ((20, 30),) * 5, 0.95)], dtype=np.float32)
    )
    detector = YuNetFaceDetector(backend=backend, score_threshold=0.5)

    boxes = detector.detect(frame)

    assert backend.sizes == [(320, 240)]
    assert backend.image_shapes == [(240, 320, 3)]
    assert len(boxes) == 1
    assert (boxes[0].x, boxes[0].y, boxes[0].w, boxes[0].h) == pytest.approx((0.0, 0.0, 50.0, 60.0))


def test_decode_yunet_output_validation_and_empty() -> None:
    assert decode_yunet_output(None, frame_size=(100, 100)) == []
    assert decode_yunet_output(np.empty((0, 15)), frame_size=(100, 100)) == []
    with pytest.raises(ValueError):
        decode_yunet_output(np.zeros((2, 14)), frame_size=(100, 100))
    with pytest.raises(ValueError):
        decode_yunet_output(
            np.asarray([[np.nan, 0, 10, 10, *([0] * 10), 0.9]]),
            frame_size=(100, 100),
        )
    with pytest.raises(ValueError):
        decode_yunet_output(np.zeros((1, 15)), frame_size=(100, 100), score_threshold=1.5)


def scrfd_outputs_for_test() -> list[np.ndarray]:
    """Keluaran SCRFD sintetis untuk input 64×64 dan tiga stride."""

    # Grid: stride 8 -> 8×8, stride 16 -> 4×4, stride 32 -> 2×2; 2 anchor/lokasi.
    counts = {8: 128, 16: 32, 32: 8}
    score: dict[int, np.ndarray] = {}
    bbox: dict[int, np.ndarray] = {}
    kps: dict[int, np.ndarray] = {}
    for stride, count in counts.items():
        score[stride] = np.zeros((1, count, 1), dtype=np.float32)
        bbox[stride] = np.zeros((1, count, 4), dtype=np.float32)
        kps[stride] = np.zeros((1, count, 10), dtype=np.float32)

    # stride 8, lokasi (x=2, y=2) -> indeks 18*2 = 36; duplikat skor lebih rendah di 37.
    score[8][0, 36, 0] = 0.90
    score[8][0, 37, 0] = 0.70
    bbox[8][0, 36, :] = (1, 1, 1, 1)
    bbox[8][0, 37, :] = (1, 1, 1, 1)
    kps[8][0, 36, :] = (0.5, 0.5, 1.0, 0.5, 0.75, 1.0, 0.5, 1.5, 1.0, 1.5)
    kps[8][0, 37, :] = (0.5, 0.5, 1.0, 0.5, 0.75, 1.0, 0.5, 1.5, 1.0, 1.5)

    # stride 32, lokasi (x=1, y=1) -> indeks 3*2 = 6.
    score[32][0, 6, 0] = 0.80
    bbox[32][0, 6, :] = (0.25, 0.25, 0.25, 0.25)
    kps[32][0, 6, :] = 0

    # Urutan sengaja diacak untuk menguji klasifikasi berdasarkan bentuk/kanal.
    return [
        bbox[8],
        kps[32],
        score[16],
        bbox[16],
        kps[8],
        score[32],
        bbox[32],
        score[8],
        kps[16],
    ]


def test_scrfd_detector_decodes_synthetic_frame_with_nms() -> None:
    """SCRFD: blob 640-style, decode anchor/landmark, NMS, dan skala balik ke frame."""

    frame = synthetic_face_frame(128, 96)
    backend = FakeScrfdBackend(scrfd_outputs_for_test())
    detector = ScrfdFaceDetector(
        backend=backend,
        input_size=(64, 64),
        score_threshold=0.5,
        nms_threshold=0.4,
    )

    boxes = detector.detect(frame)

    assert backend.blob_shapes == [(1, 3, 64, 64)]
    assert backend.blob_dtypes == [np.dtype(np.float32)]
    assert len(boxes) == 2
    first, second = boxes
    assert first.score == pytest.approx(0.90)
    assert (first.x, first.y, first.w, first.h) == pytest.approx((16.0, 12.0, 32.0, 24.0))
    np.testing.assert_allclose(
        np.asarray(first.landmarks),
        np.asarray(((40.0, 30.0), (48.0, 30.0), (44.0, 36.0), (40.0, 42.0), (48.0, 42.0))),
    )
    assert second.score == pytest.approx(0.80)
    assert (second.x, second.y, second.w, second.h) == pytest.approx((48.0, 36.0, 32.0, 24.0))
    np.testing.assert_allclose(np.asarray(second.landmarks), np.asarray(((64.0, 48.0),) * 5))


def test_scrfd_decode_errors_and_without_kps() -> None:
    outputs = scrfd_outputs_for_test()
    with pytest.raises(ValueError):
        decode_scrfd_outputs(
            outputs[:2],
            frame_size=(128, 96),
            input_size=(64, 64),
        )
    score8, bbox8 = outputs[7], outputs[0]
    score16, bbox16 = outputs[2], outputs[3]
    score32, bbox32 = outputs[5], outputs[6]
    no_kps = decode_scrfd_outputs(
        [score8, score16, score32, bbox8, bbox16, bbox32],
        frame_size=(128, 96),
        input_size=(64, 64),
        use_kps=False,
    )
    assert len(no_kps) == 2
    assert no_kps[0].landmarks == ()
    with pytest.raises(ValueError):
        decode_scrfd_outputs(
            [np.zeros((1, 4, 3))],
            frame_size=(128, 96),
            input_size=(64, 64),
        )


def test_detector_factory_selects_model_and_validates_parameters() -> None:
    """Pemilihan model lewat parameter/string, tanpa model fisik untuk uji."""

    yunet_backend = FakeYuNetBackend(None)
    scrfd_backend = FakeScrfdBackend(scrfd_outputs_for_test())
    assert isinstance(create_detector("yunet", backend=yunet_backend), YuNetFaceDetector)
    assert isinstance(create_detector("YuNet", backend=yunet_backend), YuNetFaceDetector)
    assert isinstance(create_detector("SCRFD-500M", backend=scrfd_backend), ScrfdFaceDetector)
    assert isinstance(create_detector("scrfd", backend=scrfd_backend), ScrfdFaceDetector)
    with pytest.raises(ValueError):
        create_detector("model-tidak-dikenal")
    with pytest.raises(ValueError):
        create_detector("")
    with pytest.raises(ValueError):
        YuNetFaceDetector()
    with pytest.raises(FileNotFoundError):
        YuNetFaceDetector("model-yunet-tidak-ada.onnx")
    with pytest.raises(ValueError):
        ScrfdFaceDetector()
    with pytest.raises(FileNotFoundError):
        ScrfdFaceDetector("model-scrfd-tidak-ada.onnx")
    with pytest.raises(ValueError):
        YuNetFaceDetector(backend=yunet_backend, score_threshold=1.1)
    with pytest.raises(ValueError):
        YuNetFaceDetector(backend=yunet_backend, nms_threshold=-0.1)
    with pytest.raises(ValueError):
        YuNetFaceDetector(backend=yunet_backend, input_size=(0, 10))
    with pytest.raises(ValueError):
        ScrfdFaceDetector(backend=scrfd_backend, strides=(8, 0))
    with pytest.raises(ValueError):
        ScrfdFaceDetector(backend=scrfd_backend, num_anchors=0)


def test_fake_detector_and_frame_validation() -> None:
    """Fake detector tersedia untuk pipeline; citra tidak valid ditolak."""

    box = FaceBox(
        x=10.0,
        y=20.0,
        w=30.0,
        h=40.0,
        score=0.8,
        landmarks=((1.0, 2.0),) * 5,
    )
    detector = FakeFaceDetector([box])
    frame = synthetic_face_frame(100, 100, index=4)
    assert detector.detect(frame) == [box]
    assert detector.calls == [4]
    callback_detector = FakeFaceDetector(callback=lambda f: [box] if f.index == 2 else [])
    assert callback_detector.detect(frame) == []
    with pytest.raises(TypeError):
        detector.detect(np.zeros((10, 10, 3), dtype=np.uint8))  # type: ignore[arg-type]
    yunet = YuNetFaceDetector(backend=FakeYuNetBackend(None))
    with pytest.raises(ValueError):
        yunet.detect(Frame(np.zeros((10, 10, 3), dtype=np.float32), TS, 0, 0))
    with pytest.raises(ValueError):
        yunet.detect(Frame(np.zeros((10, 10, 4), dtype=np.uint8), TS, 0, 0))
    gray_frame = Frame(np.zeros((10, 10), dtype=np.uint8), TS, 0, 0)
    assert yunet.detect(gray_frame) == []
