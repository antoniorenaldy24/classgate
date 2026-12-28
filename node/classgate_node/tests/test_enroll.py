"""Uji mode enrolmen tiga pose (SC-11) dengan citra dan model palsu.

Skenario TC-02 (penolakan siswa opt-out) dan TC-36 (tidak ada berkas citra di
disk) diuji memakai data fiktif dari ``contracts/fixtures`` dan citra sintetis
deterministik, tanpa data siswa asli dan tanpa model terlatih.
"""

from __future__ import annotations

import builtins
import copy
import json
import math
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from classgate_common.timeutil import WIB, format_timestamp
from classgate_node.enroll import (
    DEFAULT_POSE_TOLERANCE_DEG,
    POSE_ORDER,
    POSE_TARGET_YAW_DEG,
    EnrollmentConsentError,
    EnrollmentMode,
    EnrollmentStatus,
    Pose,
)
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.pad import FakePad
from classgate_node.vision.quality import QualityGate
from classgate_node.vision.recognize import FakeRecognizer

BASE = datetime(2027, 1, 11, 7, 0, 0, tzinfo=WIB)
REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROSTER = REPO_ROOT / "contracts" / "fixtures" / "roster.json"


# Wajah 120x156 di gambar 170x220: konteks 2,7 kali dibatasi ukuran gambar.
PAD_CROP_SHAPE = (220, 170, 3)


def ts_at(seconds: float) -> str:
    return format_timestamp(BASE + timedelta(seconds=seconds))


def synthetic_face_image(width: int = 260, height: int = 220) -> np.ndarray:
    """Wajah sintetis bertekstur (tanpa data siswa asli)."""

    rng = np.random.default_rng(11)
    image = rng.integers(35, 85, size=(height, width, 3), dtype=np.uint8)
    center = (width // 2, height // 2)
    axes = (60, 78)
    cv2.ellipse(image, center, axes, 0, 0, 360, (188, 204, 226), -1)
    cv2.ellipse(image, center, axes, 0, 0, 360, (95, 70, 55), 2)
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
    return image


def face_box(
    yaw_deg: float = 0.0,
    *,
    box_x: float = 70.0,
    box_y: float = 32.0,
    box_w: float = 120.0,
    box_h: float = 156.0,
    pitch_offset: float = 0.0,
) -> FaceBox:
    """Kotak wajah sintetis dengan yaw yang diminta (derajat)."""

    cx = box_x + box_w / 2.0
    eye_y = box_y + 0.36 * box_h
    mouth_y = box_y + 0.72 * box_h
    mid_y = (eye_y + mouth_y) / 2.0
    eye_dist = 0.40 * box_w
    nose_dx = eye_dist * math.tan(math.radians(yaw_deg))
    landmarks = (
        (cx - 0.20 * box_w, eye_y),
        (cx + 0.20 * box_w, eye_y),
        (cx + nose_dx, mid_y + pitch_offset),
        (cx - 0.14 * box_w, mouth_y),
        (cx + 0.14 * box_w, mouth_y),
    )
    return FaceBox(
        x=box_x,
        y=box_y,
        w=box_w,
        h=box_h,
        score=0.95,
        landmarks=landmarks,
    )


class RecordingEmitter:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def emit(self, type: str, payload: dict) -> str:
        self.events.append((type, copy.deepcopy(payload)))
        return f"evt-{len(self.events):04d}"


class FakeDetector:
    def __init__(self, boxes_by_index: Sequence[Sequence[FaceBox]]) -> None:
        self.boxes_by_index = [list(boxes) for boxes in boxes_by_index]
        self.frames: list[Frame] = []

    def detect(self, frame: Frame) -> list[FaceBox]:
        self.frames.append(frame)
        if frame.index < 0 or frame.index >= len(self.boxes_by_index):
            return []
        return list(self.boxes_by_index[frame.index])


class FakeTemplateStore:
    def __init__(self) -> None:
        self.templates: dict[str, np.ndarray] = {}
        self.puts: list[tuple[str, str, np.ndarray]] = []
        self.deleted: list[tuple[str, str]] = []

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]:
        del kelas_id
        return {siswa_id: vectors.copy() for siswa_id, vectors in self.templates.items()}

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None:
        stored = np.array(vectors, dtype=np.float32, copy=True)
        self.puts.append((siswa_id, model_version, stored))
        self.templates[siswa_id] = stored.copy()

    def delete(self, siswa_id: str, alasan: str) -> None:
        self.deleted.append((siswa_id, alasan))
        self.templates.pop(siswa_id, None)


class SequenceBackend:
    def __init__(self, vectors: Sequence[Sequence[float]]) -> None:
        self.vectors = [np.asarray(vector, dtype=np.float64) for vector in vectors]
        self.calls = 0

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        assert aligned_crop.shape == (112, 112, 3)
        vector = self.vectors[min(self.calls, len(self.vectors) - 1)]
        self.calls += 1
        return vector.copy()


class ListFrameSource:
    def __init__(self, frames: Sequence[Frame]) -> None:
        self._frames = list(frames)

    def frames(self):
        yield from self._frames

    def healthy(self) -> bool:
        return True


def make_frames(count: int) -> list[Frame]:
    image = synthetic_face_image()
    return [
        Frame(image=image, ts=ts_at(index * 0.1), index=index, dropped_before=0)
        for index in range(count)
    ]


def make_mode(
    boxes_by_index: Sequence[Sequence[FaceBox]],
    *,
    roster: object | None = None,
    vectors: Sequence[Sequence[float]] | None = None,
    pad_score: float = 0.9,
    pad_callback: Callable[[Sequence[np.ndarray]], float] | None = None,
    tau_pad: float = 0.70,
    quality_gate: QualityGate | None = None,
    template_store: FakeTemplateStore | None = None,
    frames_per_pose: int = 1,
    candidates_per_pose: int | None = None,
    sample_interval_s: float = 0.0,
    max_retakes: int = 0,
) -> tuple[
    EnrollmentMode, FakeDetector, FakeTemplateStore, RecordingEmitter, FakePad, SequenceBackend
]:
    if roster is None:
        roster = [
            {"siswa_id": "sis-0101", "opt_in": True, "status_consent": "AKTIF"},
            {"siswa_id": "sis-0104", "opt_in": False, "status_consent": "MENOLAK"},
        ]
    if vectors is None:
        vectors = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    detector = FakeDetector(boxes_by_index)
    backend = SequenceBackend(vectors)
    recognizer = FakeRecognizer(backend=backend, model_version="sface-test-v1")
    pad = FakePad(score_value=pad_score, callback=pad_callback, tau_pad=tau_pad)
    store = template_store if template_store is not None else FakeTemplateStore()
    emitter = RecordingEmitter()
    mode = EnrollmentMode(
        roster=roster,
        detector=detector,
        recognizer=recognizer,
        pad=pad,
        template_store=store,
        emitter=emitter,
        quality_gate=quality_gate
        or QualityGate(
            min_face_px=80,
            max_yaw_deg=25,
            max_pitch_deg=20,
            min_sharpness=1.0,
            n_min=5,
            k_best=3,
            max_crops_per_track=10,
        ),
        tau_pad=tau_pad,
        frames_per_pose=frames_per_pose,
        candidates_per_pose=candidates_per_pose or frames_per_pose,
        sample_interval_s=sample_interval_s,
        max_retakes=max_retakes,
    )
    return mode, detector, store, emitter, pad, backend


def command(siswa_id: str = "sis-0101") -> dict[str, object]:
    return {
        "cmd_id": "cmd-01",
        "type": "ENROLL_START",
        "args": {"siswa_id": siswa_id},
    }


def test_enroll_three_poses_stores_templates_emits_enrolled_and_clears_state() -> None:
    """Tiga pose lolos QualityGate + PAD → 3 template disimpan dan ENROLLED dikirim."""

    boxes = [
        [],
        [face_box(0.0)],
        [face_box(-15.0), face_box(15.0)],  # dua wajah → frame diabaikan
        [face_box(-15.0)],
        [face_box(15.0)],
    ]
    mode, detector, store, emitter, pad, backend = make_mode(boxes)
    frames = make_frames(len(boxes))

    result = mode.enroll(command(), frames)

    assert result.enrolled is True
    assert result.status is EnrollmentStatus.ENROLLED
    assert result.siswa_id == "sis-0101"
    assert result.model_version == "sface-test-v1"
    assert result.poses == POSE_ORDER
    assert result.missing_poses == ()
    assert result.jumlah_template == 3
    assert result.frames_seen == 5
    assert result.event_id == "evt-0001"
    assert result.payload == {
        "siswa_id": "sis-0101",
        "model_version": "sface-test-v1",
        "jumlah_template": 3,
    }

    assert len(detector.frames) == 5
    assert backend.calls == 3
    # PAD menerima tepat satu potongan konteks untuk setiap pose yang lolos kualitas.
    assert pad.calls == [(PAD_CROP_SHAPE,), (PAD_CROP_SHAPE,), (PAD_CROP_SHAPE,)]
    assert len(store.puts) == 1
    siswa_id, model_version, vectors = store.puts[0]
    assert siswa_id == "sis-0101"
    assert model_version == "sface-test-v1"
    assert vectors.shape == (3, 4)
    assert vectors == pytest.approx(
        np.asarray(
            (
                (1.0, 0.0, 0.0, 0.0),
                (0.0, 1.0, 0.0, 0.0),
                (0.0, 0.0, 1.0, 0.0),
            ),
            dtype=np.float32,
        )
    )
    assert emitter.events == [
        (
            "ENROLLED",
            {
                "siswa_id": "sis-0101",
                "model_version": "sface-test-v1",
                "jumlah_template": 3,
            },
        )
    ]
    # Crop tidak ditahan di QualityGate maupun sesi setelah selesai.
    assert mode.quality_gate.active_tracks == 0
    session = mode.begin(command())
    assert session.finish().status is EnrollmentStatus.INCOMPLETE
    assert session.done is True
    assert session.finish().status is EnrollmentStatus.INCOMPLETE


def test_enroll_averages_several_frames_per_pose() -> None:
    """Satu gambar buruk tidak menjadi acuan; tiap pose menunggu gambarnya cukup."""

    boxes = [[face_box(yaw)] for yaw in (0.0, 0.0, 0.0, -15.0, -15.0, 15.0, 15.0)]
    good, bad = [1.0, 0.0], [0.6, 0.8]
    mode, _, store, _, _, backend = make_mode(
        boxes, vectors=[good, bad, good, good, good, good], frames_per_pose=2
    )
    session = mode.begin(command())
    frames = make_frames(len(boxes))
    assert session.process_frame(frames[0]) is None
    assert session.missing_poses == POSE_ORDER and session.progress(Pose.FRONTAL) == 0.5
    for frame in frames[1:]:
        result = session.process_frame(frame)
    assert result is not None and result.enrolled
    assert backend.calls == 6  # gambar frontal ketiga tidak dipakai lagi
    vectors = store.puts[0][2]
    assert vectors.shape == (3, 2)
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-6)
    np.testing.assert_allclose(vectors[0], np.array([0.8, 0.4]) / np.hypot(0.8, 0.4), atol=1e-6)


def unit(degrees: float) -> list[float]:
    return [math.cos(math.radians(degrees)), math.sin(math.radians(degrees))]


def test_enroll_keeps_the_most_alike_pictures_of_a_pose() -> None:
    """Dari empat gambar, dua yang menyimpang tidak ikut membentuk acuan."""

    boxes = [[face_box(yaw)] for yaw in (0.0,) * 4 + (-15.0,) * 4 + (15.0,) * 4]
    front = [unit(80), unit(1), unit(-1), unit(-70)]
    vectors = front + [unit(-20)] * 4 + [unit(20)] * 4
    mode, _, store, _, _, _ = make_mode(
        boxes, vectors=vectors, frames_per_pose=2, candidates_per_pose=4
    )
    result = mode.enroll(command(), make_frames(len(boxes)))
    assert result.enrolled and result.weak_poses == () and result.retakes == 0
    np.testing.assert_allclose(store.puts[0][2][0], [1.0, 0.0], atol=1e-6)


def test_enroll_drops_blurred_pictures_even_when_they_agree() -> None:
    boxes = [[face_box(yaw)] for yaw in (0.0,) * 10 + (-15.0,) * 10 + (15.0,) * 10]
    vectors = [unit(40)] * 2 + [unit(2 * i - 7) for i in range(8)] + [unit(0)] * 20
    mode, _, store, _, _, _ = make_mode(
        boxes, vectors=vectors, frames_per_pose=2, candidates_per_pose=10
    )
    frames = make_frames(len(boxes))
    for index in (0, 1):
        soft = cv2.GaussianBlur(frames[index].image, (5, 5), 0)
        frames[index] = Frame(soft, frames[index].ts, index, 0)
    mode.enroll(command(), frames)
    assert store.puts[0][2][0] @ np.array(unit(40)) < 0.9


def test_enroll_repeats_a_front_pose_that_does_not_fit_the_sides() -> None:
    """Wajah depan harus berada di antara kiri dan kanan; bila tidak, hanya ia yang diulang."""

    boxes = [[face_box(yaw)] for yaw in (0.0, -15.0, 15.0, -15.0, 0.0)]
    vectors = [unit(120), unit(-20), unit(20), unit(0)]
    mode, _, store, emitter, _, backend = make_mode(boxes, vectors=vectors, max_retakes=2)
    session = mode.begin(command())
    frames = make_frames(len(boxes))
    for frame in frames[:3]:
        assert session.process_frame(frame) is None
    assert store.puts == [] and emitter.events == []
    assert session.repeating == session.missing_poses == (Pose.FRONTAL,)
    assert session.progress(Pose.FRONTAL) == 0.0 and session.progress(Pose.YAW_KIRI) == 1.0
    assert session.process_frame(frames[3]) is None  # sisi kiri sudah punya acuan
    result = session.process_frame(frames[4])
    assert result is not None and result.enrolled
    assert (result.retakes, result.weak_poses, session.repeating) == (1, (), ())
    assert backend.calls == 4
    np.testing.assert_allclose(store.puts[0][2][0], [1.0, 0.0], atol=1e-6)


def test_enroll_ignores_a_difference_smaller_than_the_spread() -> None:
    boxes = [[face_box(yaw)] for yaw in (0.0, 0.0, -15.0, -15.0, 15.0, 15.0)]
    for offset, retakes in ((10, 0), (25, 1)):
        vectors = [unit(8), unit(-8)] + [unit(offset)] * 4
        mode, _, _, _, _, _ = make_mode(boxes, vectors=vectors, frames_per_pose=2, max_retakes=1)
        session = mode.begin(command())
        for frame in make_frames(len(boxes)):
            session.process_frame(frame)
        assert session.retakes == retakes


def test_enroll_repeats_inconsistent_side_then_stops_and_keeps_the_better() -> None:
    """Pengulangan dibatasi; acuan yang lebih cocok disimpan dan ditandai lemah."""

    boxes = [[face_box(yaw)] for yaw in (0.0, 0.0, -15.0, -15.0, 15.0, 15.0, -15.0, -15.0)]
    vectors = [unit(0)] * 2 + [unit(-60), unit(20)] + [unit(20)] * 2 + [unit(-170), unit(100)]
    mode, _, store, _, _, _ = make_mode(boxes, vectors=vectors, frames_per_pose=2, max_retakes=1)
    result = mode.enroll(command(), make_frames(len(boxes)))
    assert result.enrolled and result.retakes == 1
    assert Pose.YAW_KIRI in result.weak_poses
    np.testing.assert_allclose(store.puts[0][2][1], unit(-20), atol=1e-6)


def test_enroll_spaces_out_the_pictures() -> None:
    boxes = [[face_box(0.0)] for _ in range(7)]
    mode, _, _, _, _, backend = make_mode(
        boxes, vectors=[unit(0)], frames_per_pose=5, sample_interval_s=0.15
    )
    session = mode.begin(command())
    for frame in make_frames(7):  # tiap 0,1 detik
        session.process_frame(frame)
    assert backend.calls == 4


def test_enroll_out_of_order_poses_written_in_canonical_order() -> None:
    """Pose boleh datang tidak berurutan; vektor template selalu frontal,kiri,kanan."""

    boxes = [[face_box(0.0)], [face_box(15.0)], [face_box(-15.0)]]
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    mode, _, store, emitter, _, _ = make_mode(boxes, vectors=vectors)

    result = mode.enroll(command(), ListFrameSource(make_frames(3)))

    assert result.enrolled is True
    assert len(store.puts) == 1
    stored = store.puts[0][2]
    # Urutan panggilan: frontal=v0, kanan=v1, kiri=v2.
    assert stored == pytest.approx(
        np.asarray(
            (
                (1.0, 0.0, 0.0),
                (0.0, 0.0, 1.0),
                (0.0, 1.0, 0.0),
            ),
            dtype=np.float32,
        )
    )
    assert [event[0] for event in emitter.events] == ["ENROLLED"]


def test_enroll_rejects_opt_out_student_without_detecting_or_storing_tc02() -> None:
    """TC-02: siswa opt-out/consent tidak AKTIF ditolak di node sebelum frame diproses."""

    roster_data = json.loads(FIXTURE_ROSTER.read_text(encoding="utf-8"))["siswa"]
    mode, detector, store, emitter, pad, backend = make_mode(
        [[face_box(0.0)]],
        roster=roster_data,
    )

    assert mode.is_eligible("sis-0101") is True
    assert mode.is_eligible("sis-0111") is False  # opt_in false / MENOLAK
    assert mode.is_eligible("sis-0127") is False
    assert mode.is_eligible("sis-tidak-ada") is False
    assert mode.is_eligible("") is False

    frames = make_frames(1)
    with pytest.raises(EnrollmentConsentError, match="sis-0111"):
        mode.enroll(command("sis-0111"), frames)
    with pytest.raises(EnrollmentConsentError, match="sis-tidak-ada"):
        mode.begin(command("sis-tidak-ada"))

    assert detector.frames == []
    assert backend.calls == 0
    assert pad.calls == []
    assert store.puts == []
    assert emitter.events == []
    assert mode.quality_gate.active_tracks == 0

    # opt_in true tetapi status_consent tidak AKTIF tetap ditolak.
    revoked = [
        {"siswa_id": "sis-0201", "opt_in": True, "status_consent": "DICABUT"},
        {"siswa_id": "sis-0202", "opt_in": True},
        {"siswa_id": "sis-0203", "opt_in": False},
    ]
    mode2, _, _, _, _, _ = make_mode([], roster=revoked)
    assert mode2.is_eligible("sis-0201") is False
    assert mode2.is_eligible("sis-0202") is True
    assert mode2.is_eligible("sis-0203") is False
    with pytest.raises(EnrollmentConsentError):
        mode2.begin(command("sis-0201"))
    with pytest.raises(EnrollmentConsentError):
        mode2.begin(command("sis-0203"))

    # Mapping roster juga diterima (bool maupun mapping per siswa).
    mapped, _, _, _, _, _ = make_mode(
        [],
        roster={
            "sis-0301": True,
            "sis-0302": False,
            "sis-0303": {"opt_in": True, "status_consent": "AKTIF"},
            "sis-0304": {"opt_in": True, "status_consent": "MENOLAK"},
        },
    )
    assert mapped.is_eligible("sis-0301") is True
    assert mapped.is_eligible("sis-0302") is False
    assert mapped.is_eligible("sis-0303") is True
    assert mapped.is_eligible("sis-0304") is False
    # Fixture roster.json utuh (dengan pembungkus "siswa") juga dapat dipakai.
    wrapped = json.loads(FIXTURE_ROSTER.read_text(encoding="utf-8"))
    wrapped_mode, _, _, _, _, _ = make_mode([], roster=wrapped)
    assert wrapped_mode.is_eligible("sis-0101") is True
    assert wrapped_mode.is_eligible("sis-0111") is False


def test_enroll_pad_failure_per_pose_retries_and_incomplete_emits_nothing() -> None:
    """Pose yang gagal PAD tidak disimpan; sesi tidak lengkap tidak mengirim ENROLLED."""

    # PAD gagal pada percobaan yaw kiri pertama, lalu lolos pada percobaan kedua.
    scores = iter([0.90, 0.40, 0.90, 0.90])
    boxes = [
        [face_box(0.0)],
        [face_box(-15.0)],
        [face_box(15.0)],
        [face_box(-15.0)],
    ]
    mode, detector, store, emitter, pad, backend = make_mode(
        boxes,
        pad_callback=lambda crops: next(scores),
    )

    result = mode.enroll(command(), make_frames(4))

    assert result.enrolled is True
    assert len(detector.frames) == 4
    assert pad.calls == [(PAD_CROP_SHAPE,)] * 4
    assert backend.calls == 3  # percobaan PAD gagal tidak sampai embedding
    assert len(store.puts) == 1
    stored = store.puts[0][2]
    # Panggilan embed sukses: frontal=v0, kanan=v1, kiri=v2 → kanonik frontal,kiri,kanan.
    assert stored == pytest.approx(
        np.asarray(
            (
                (1.0, 0.0, 0.0, 0.0),
                (0.0, 0.0, 1.0, 0.0),
                (0.0, 1.0, 0.0, 0.0),
            ),
            dtype=np.float32,
        )
    )
    assert [event[0] for event in emitter.events] == ["ENROLLED"]

    # Tanpa percobaan ulang pose kiri: sesi INCOMPLETE, tanpa put/event.
    mode2, _, store2, emitter2, _, backend2 = make_mode(
        [[face_box(0.0)], [face_box(-15.0)], [face_box(15.0)]],
        pad_callback=lambda crops: 0.40 if len(crops) == 1 else 0.0,
    )
    # Callback di atas selalu 0.4 → tidak ada pose yang tersimpan.
    result2 = mode2.enroll(command(), make_frames(3))
    assert result2.status is EnrollmentStatus.INCOMPLETE
    assert result2.enrolled is False
    assert result2.poses == ()
    assert result2.missing_poses == POSE_ORDER
    assert result2.jumlah_template == 0
    assert result2.event_id is None
    assert result2.payload is None
    assert backend2.calls == 0
    assert store2.puts == []
    assert emitter2.events == []

    # Hanya pose frontal dan kanan lolos: pose kiri ditolak PAD.
    calls = {"n": 0}

    def pad_scores(crops: Sequence[np.ndarray]) -> float:
        del crops
        calls["n"] += 1
        return 0.40 if calls["n"] == 2 else 0.90

    mode3, _, store3, emitter3, _, _ = make_mode(
        [[face_box(0.0)], [face_box(-15.0)], [face_box(15.0)]],
        pad_callback=pad_scores,
    )
    partial = mode3.enroll(command(), make_frames(3))
    assert partial.status is EnrollmentStatus.INCOMPLETE
    assert partial.poses == (Pose.FRONTAL, Pose.YAW_KANAN)
    assert partial.missing_poses == (Pose.YAW_KIRI,)
    assert partial.jumlah_template == 0
    assert store3.puts == []
    assert emitter3.events == []


def test_enroll_quality_gate_and_pose_window_filter_frames() -> None:
    """Frame gagal QualityGate atau di luar jendela pose ±5° diabaikan."""

    gate = QualityGate(
        min_face_px=80,
        max_yaw_deg=25,
        max_pitch_deg=20,
        min_sharpness=1.0,
        n_min=5,
        k_best=3,
        max_crops_per_track=10,
    )
    boxes = [
        [face_box(30.0)],  # yaw di luar max_yaw_deg QualityGate
        [face_box(0.0, pitch_offset=28.0)],  # pitch berlebih
        [face_box(0.0, box_w=60.0, box_h=78.0)],  # terlalu kecil
        [face_box(8.0)],  # lolos QualityGate tetapi bukan pose target
        [face_box(0.0)],
    ]
    mode, _, store, emitter, pad, backend = make_mode(boxes, quality_gate=gate)

    result = mode.enroll(command(), make_frames(5))

    assert result.status is EnrollmentStatus.INCOMPLETE
    assert result.poses == (Pose.FRONTAL,)
    assert result.missing_poses == (Pose.YAW_KIRI, Pose.YAW_KANAN)
    assert backend.calls == 1
    assert pad.calls == [(PAD_CROP_SHAPE,)]
    assert store.puts == []
    assert emitter.events == []
    assert pytest.approx(5.0) == DEFAULT_POSE_TOLERANCE_DEG


def test_enroll_from_config_and_parameters() -> None:
    """from_config membaca roster, parameter QualityGate, dan tau_pad ConfigSync."""

    roster_data = json.loads(FIXTURE_ROSTER.read_text(encoding="utf-8"))["siswa"]
    config = {
        "config_version": 17,
        "roster": roster_data,
        "parameter": {
            "min_face_px": 80,
            "max_yaw_deg": 25,
            "max_pitch_deg": 20,
            "min_sharpness": 1.0,
            "n_min": 5,
            "k_best": 3,
            "max_crops_per_track": 10,
            "tau_pad": 0.80,
        },
    }
    boxes = [[face_box(0.0)], [face_box(-15.0)], [face_box(15.0)]]
    detector = FakeDetector(boxes)
    backend = SequenceBackend([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    store = FakeTemplateStore()
    emitter = RecordingEmitter()
    pad = FakePad(score_value=0.85)
    mode = EnrollmentMode.from_config(
        config,
        detector=detector,
        recognizer=FakeRecognizer(backend=backend, model_version="sface-test-v1"),
        pad=pad,
        template_store=store,
        emitter=emitter,
        frames_per_pose=1,
        candidates_per_pose=1,
        sample_interval_s=0.0,
        max_retakes=0,
    )

    assert mode.tau_pad == pytest.approx(0.80)
    assert mode.quality_gate.min_sharpness == pytest.approx(1.0)
    assert mode.quality_gate.n_min == 5
    assert mode.is_eligible("sis-0101") is True
    assert mode.is_eligible("sis-0111") is False

    result = mode.enroll(command(), make_frames(3))
    assert result.enrolled is True
    # Skor PAD 0,85 >= tau_pad 0,80 sehingga lolos.
    assert len(store.puts) == 1
    assert store.puts[0][2].shape == (3, 2)
    assert [event[0] for event in emitter.events] == ["ENROLLED"]

    # tau_pad dari config benar-benar dipakai: 0,75 < 0,80 ditolak.
    pad_fail = FakePad(score_value=0.75)
    mode_fail = EnrollmentMode.from_config(
        config,
        detector=FakeDetector(boxes),
        recognizer=FakeRecognizer(backend=SequenceBackend([[1.0, 0.0]])),
        pad=pad_fail,
        template_store=FakeTemplateStore(),
        emitter=RecordingEmitter(),
        frames_per_pose=1,
        candidates_per_pose=1,
        sample_interval_s=0.0,
        max_retakes=0,
    )
    failed = mode_fail.enroll(command(), make_frames(3))
    assert failed.status is EnrollmentStatus.INCOMPLETE
    assert failed.missing_poses == POSE_ORDER

    with pytest.raises(TypeError):
        EnrollmentMode.from_config(
            "bukan-config",  # type: ignore[arg-type]
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )
    with pytest.raises(ValueError, match="roster"):
        EnrollmentMode.from_config(
            {"parameter": {}},
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )
    with pytest.raises(TypeError, match="parameter"):
        EnrollmentMode.from_config(
            {"roster": [], "parameter": "bukan-mapping"},
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )


def test_enroll_no_image_files_written_tc36(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-36/INV-01: setelah enrolmen tidak ada berkas citra di disk mana pun."""

    def forbidden_imwrite(*args: object, **kwargs: object) -> bool:
        raise AssertionError("enrolmen tidak boleh menulis citra ke disk")

    def forbidden_imencode(*args: object, **kwargs: object):
        raise AssertionError("enrolmen tidak boleh mengodekan citra ke disk")

    def forbidden_open(file: object, *args: object, **kwargs: object):
        raise AssertionError(f"enrolmen tidak boleh membuka berkas: {file!r}")

    monkeypatch.setattr(cv2, "imwrite", forbidden_imwrite)
    monkeypatch.setattr(cv2, "imencode", forbidden_imencode)
    monkeypatch.setattr(builtins, "open", forbidden_open)
    monkeypatch.chdir(tmp_path)

    boxes = [[face_box(0.0)], [face_box(-15.0)], [face_box(15.0)]]
    mode, _, store, emitter, _, _ = make_mode(boxes)
    result = mode.enroll(command(), make_frames(3))

    assert result.enrolled is True
    assert len(store.puts) == 1
    assert [event[0] for event in emitter.events] == ["ENROLLED"]
    assert list(tmp_path.rglob("*")) == []
    assert mode.quality_gate.active_tracks == 0


def test_enroll_validation_and_session_errors() -> None:
    """Perintah, roster, antarmuka, dan urutan sesi divalidasi dengan jelas."""

    with pytest.raises(ValueError):
        make_mode([], roster=[{"siswa_id": "sis-1", "opt_in": "ya"}])
    with pytest.raises(ValueError):
        make_mode([], roster={"sis-1": "ya"})
    with pytest.raises(ValueError):
        make_mode([], roster="bukan-roster")
    with pytest.raises(ValueError):
        make_mode([], roster=[{"opt_in": True}])
    with pytest.raises(ValueError):
        make_mode([], roster=[{"siswa_id": "sis-1", "opt_in": True, "status_consent": 1}])
    with pytest.raises(ValueError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
            tau_pad=1.5,
        )
    with pytest.raises(ValueError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
            pose_tolerance_deg=-1,
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=object(),  # type: ignore[arg-type]
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=object(),  # type: ignore[arg-type]
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=object(),  # type: ignore[arg-type]
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=object(),  # type: ignore[arg-type]
            emitter=RecordingEmitter(),
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=object(),  # type: ignore[arg-type]
        )
    with pytest.raises(TypeError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=FakeRecognizer(),
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
            quality_gate=object(),  # type: ignore[arg-type]
        )

    class BlankVersionRecognizer:
        model_version = "  "

        def embed(self, aligned_crops: Sequence[np.ndarray]) -> np.ndarray:
            return np.ones((len(aligned_crops), 4), dtype=np.float32)

    with pytest.raises(ValueError):
        EnrollmentMode(
            roster=[],
            detector=FakeDetector([]),
            recognizer=BlankVersionRecognizer(),  # type: ignore[arg-type]
            pad=FakePad(),
            template_store=FakeTemplateStore(),
            emitter=RecordingEmitter(),
        )

    mode, _, store, emitter, _, _ = make_mode([[]])
    for bad in (
        "bukan-perintah",
        {"type": "TEMPLATE_DELETE"},
        {"type": "ENROLL_START"},
        {"type": "ENROLL_START", "args": {"siswa_id": ""}},
        {"type": "ENROLL_START", "args": {"siswa_id": 123}},
        {"args": {"siswa_id": "sis-0101"}},
    ):
        with pytest.raises((TypeError, ValueError)):
            mode.begin(bad)  # type: ignore[arg-type]

    frames = make_frames(1)
    session = mode.begin(command())
    with pytest.raises(TypeError):
        session.process_frame("bukan-frame")  # type: ignore[arg-type]
    # Frame tanpa wajah tidak menyelesaikan sesi.
    assert session.process_frame(frames[0]) is None
    assert session.frames_seen == 1
    assert session.missing_poses == POSE_ORDER
    result = session.finish()
    assert result.status is EnrollmentStatus.INCOMPLETE
    assert session.result is result
    assert session.finish() is result
    with pytest.raises(RuntimeError):
        session.process_frame(frames[0])
    assert store.puts == []
    assert emitter.events == []

    # Sesi yang sudah lengkap juga menolak frame berikutnya.
    complete_boxes = [[face_box(0.0)], [face_box(-15.0)], [face_box(15.0)]]
    mode_ok, _, store_ok, _, _, _ = make_mode(complete_boxes)
    session_ok = mode_ok.begin(command())
    frames_ok = make_frames(3)
    assert session_ok.process_frame(frames_ok[0]) is None
    assert session_ok.process_frame(frames_ok[1]) is None
    result_ok = session_ok.process_frame(frames_ok[2])
    assert result_ok is not None and result_ok.enrolled is True
    assert session_ok.done is True
    assert session_ok.result is result_ok
    assert session_ok.finish() is result_ok
    with pytest.raises(RuntimeError):
        session_ok.process_frame(frames_ok[0])
    assert len(store_ok.puts) == 1

    # Detektor yang mengembalikan tipe salah dan PAD di luar 0..1 ditolak.
    class BadDetector:
        def detect(self, frame: Frame) -> object:
            del frame
            return "bukan-urutan"

    bad_detector_mode = EnrollmentMode(
        roster=[{"siswa_id": "sis-0101", "opt_in": True}],
        detector=BadDetector(),  # type: ignore[arg-type]
        recognizer=FakeRecognizer(),
        pad=FakePad(),
        template_store=FakeTemplateStore(),
        emitter=RecordingEmitter(),
    )
    with pytest.raises(TypeError):
        bad_detector_mode.enroll(command(), make_frames(1))

    class BadPad:
        def score(self, crops: object) -> float:
            del crops
            return 1.5

    bad_pad_mode = EnrollmentMode(
        roster=[{"siswa_id": "sis-0101", "opt_in": True}],
        detector=FakeDetector([[face_box(0.0)]]),
        recognizer=FakeRecognizer(),
        pad=BadPad(),  # type: ignore[arg-type]
        template_store=FakeTemplateStore(),
        emitter=RecordingEmitter(),
        quality_gate=QualityGate(min_sharpness=1.0),
    )
    with pytest.raises(ValueError):
        bad_pad_mode.enroll(command(), make_frames(1))


def test_pose_target_map_matches_brief() -> None:
    """Peta sudut pose sesuai brief: frontal 0°, kiri −15°, kanan +15°."""

    assert POSE_TARGET_YAW_DEG == {
        Pose.FRONTAL: 0.0,
        Pose.YAW_KIRI: -15.0,
        Pose.YAW_KANAN: 15.0,
    }
    assert tuple(POSE_TARGET_YAW_DEG[pose] for pose in POSE_ORDER) == (0.0, -15.0, 15.0)
