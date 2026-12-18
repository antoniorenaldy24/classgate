"""Uji TrackDecider (SC-10) untuk aturan keputusan SSOT §9.1."""

from __future__ import annotations

import copy

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox
from classgate_node.vision.decide import (
    DEFAULT_LED_MS,
    LAMP_DETECTED,
    LAMP_PAD_REJECT,
    LAMP_T1_QUALITY,
    DecisionKind,
    TrackDecider,
    TrackDecision,
)
from classgate_node.vision.pad import FakePad
from classgate_node.vision.quality import QualityGate, QualityResult
from classgate_node.vision.recognize import FaceMatcher, FakeRecognizer

TS = "2027-01-11T07:00:00.000+07:00"


def synthetic_face_image(width: int = 260, height: int = 220) -> np.ndarray:
    rng = np.random.default_rng(21)
    image = rng.integers(35, 85, size=(height, width, 3), dtype=np.uint8)
    center = (width // 2, height // 2)
    cv2.ellipse(image, center, (60, 78), 0, 0, 360, (188, 204, 226), -1)
    eye_y = center[1] - 28
    for offset in (-25, 25):
        cv2.circle(image, (center[0] + offset, eye_y), 7, (20, 20, 25), -1)
        cv2.circle(image, (center[0] + offset, eye_y), 3, (235, 235, 235), -1)
    cv2.line(image, (center[0], eye_y + 8), (center[0], center[1] + 12), (110, 80, 65), 2)
    cv2.ellipse(image, (center[0], center[1] + 38), (24, 9), 0, 0, 180, (45, 35, 115), 3)
    return image


def frontal_landmarks(
    box_x: float = 70.0,
    box_y: float = 32.0,
    box_w: float = 120.0,
    box_h: float = 156.0,
) -> tuple[tuple[float, float], ...]:
    cx = box_x + box_w / 2.0
    eye_y = box_y + 0.36 * box_h
    mouth_y = box_y + 0.72 * box_h
    mid_y = (eye_y + mouth_y) / 2.0
    return (
        (cx - 0.20 * box_w, eye_y),
        (cx + 0.20 * box_w, eye_y),
        (cx, mid_y),
        (cx - 0.14 * box_w, mouth_y),
        (cx + 0.14 * box_w, mouth_y),
    )


def frontal_box() -> FaceBox:
    return FaceBox(
        x=70.0,
        y=32.0,
        w=120.0,
        h=156.0,
        score=0.95,
        landmarks=frontal_landmarks(),
    )


class RecordingEmitter:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def emit(self, type: str, payload: dict) -> str:
        self.events.append((type, copy.deepcopy(payload)))
        return f"evt-{len(self.events):04d}"


class RecordingIndicator:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail = fail

    def show(self, color: str, ms: int = 1500) -> None:
        self.calls.append((color, ms))
        if self.fail:
            raise RuntimeError("lampu putus")


class FixedBackend:
    def __init__(self, vector: list[float]) -> None:
        self.vector = np.asarray(vector, dtype=np.float64)
        self.calls = 0

    def embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        self.calls += 1
        return self.vector.reshape(1, -1)


def make_quality(
    *,
    track_id: int = 1,
    eligible_frames: int = 1,
    n_min: int = 1,
    k_best: int = 1,
) -> QualityResult:
    gate = QualityGate(n_min=n_min, k_best=k_best, min_sharpness=1.0)
    image = synthetic_face_image()
    for _ in range(eligible_frames):
        gate.observe(image, frontal_box(), track_id=track_id)
    result = gate.finalize(track_id)
    gate.forget(track_id)
    return result


def make_decider(
    *,
    vector: list[float] | None = None,
    pad_score: float = 0.9,
    tau_pad: float = 0.7,
    fail_indicator: bool = False,
) -> tuple[TrackDecider, RecordingEmitter, RecordingIndicator, FixedBackend]:
    emitter = RecordingEmitter()
    indicator = RecordingIndicator(fail=fail_indicator)
    backend = FixedBackend(vector or [1.0, 0.0, 0.0, 0.0])
    recognizer = FakeRecognizer(backend=backend, model_version="sface-test-v1")
    decider = TrackDecider(
        emitter=emitter,
        indicator=indicator,
        recognizer=recognizer,
        pad=FakePad(score_value=pad_score, tau_pad=tau_pad),
        matcher=FaceMatcher(tau_match=0.65, delta_margin=0.05),
        tau_pad=tau_pad,
        led_ms=1500,
    )
    return decider, emitter, indicator, backend


ROSTER = {"sis-0101": np.asarray(((1.0, 0.0, 0.0, 0.0),))}


def test_decider_detected_event_payload_and_green_lamp() -> None:
    decider, emitter, indicator, backend = make_decider()
    quality = make_quality(track_id=4)
    assert quality.crop_layak is True

    decision = decider.decide(4, TS, quality, ROSTER)

    assert isinstance(decision, TrackDecision)
    assert decision.kind is DecisionKind.DETECTED
    assert decision.event_type == "DETECTED"
    assert decision.event_id == "evt-0001"
    assert decision.siswa_id == "sis-0101"
    assert decision.lamp_color == LAMP_DETECTED
    assert decision.lamp_ms == DEFAULT_LED_MS
    assert backend.calls == 1
    assert emitter.events == [
        (
            "DETECTED",
            {
                "siswa_id": "sis-0101",
                "skor_match": pytest.approx(1.0),
                "margin": pytest.approx(1.0),
                "skor_pad": pytest.approx(0.9),
                "waktu_lintas": TS,
                "track_id": 4,
                "model_version": "sface-test-v1",
            },
        )
    ]
    assert indicator.calls == [("G", 1500)]
    assert decider.pending_unmatched == 0


def test_decider_t1_quality_yellow_without_pad_or_match() -> None:
    decider, emitter, indicator, backend = make_decider()
    quality = make_quality(track_id=2, eligible_frames=1, n_min=2)
    assert quality.t1 is True

    decision = decider.decide(2, TS, quality, ROSTER)

    assert decision.kind is DecisionKind.T1_QUALITY
    assert decision.event_type == "T1_QUALITY"
    assert decision.lamp_color == LAMP_T1_QUALITY
    assert decision.payload == {
        "waktu_lintas": TS,
        "crop_layak": False,
        "track_id": 2,
    }
    assert emitter.events == [("T1_QUALITY", decision.payload)]
    assert indicator.calls == [("Y", 1500)]
    assert backend.calls == 0
    assert decider.pending_unmatched == 0


def test_decider_pad_reject_red_with_matched_candidate_and_null_candidate() -> None:
    decider, emitter, indicator, _ = make_decider(pad_score=0.4, tau_pad=0.7)
    quality = make_quality(track_id=3)

    decision = decider.decide(3, TS, quality, ROSTER)

    assert decision.kind is DecisionKind.PAD_REJECT
    assert decision.event_type == "PAD_REJECT"
    assert decision.lamp_color == LAMP_PAD_REJECT
    assert decision.siswa_id == "sis-0101"
    assert decision.skor_pad == pytest.approx(0.4)
    assert emitter.events == [
        (
            "PAD_REJECT",
            {
                "kandidat_siswa_id": "sis-0101",
                "skor_pad": pytest.approx(0.4),
                "waktu_lintas": TS,
                "track_id": 3,
            },
        )
    ]
    assert indicator.calls == [("R", 1500)]
    assert decider.pending_unmatched == 0

    # Wajah tak dikenal tetap PAD_REJECT dengan kandidat null.
    unknown_decider, unknown_emitter, unknown_indicator, _ = make_decider(
        vector=[0.0, 1.0, 0.0, 0.0], pad_score=0.4, tau_pad=0.7
    )
    unknown = unknown_decider.decide(5, TS, make_quality(track_id=5), ROSTER)
    assert unknown.kind is DecisionKind.PAD_REJECT
    assert unknown.payload is not None
    assert unknown.payload["kandidat_siswa_id"] is None
    assert unknown_emitter.events[0][1]["kandidat_siswa_id"] is None
    assert unknown_indicator.calls == [("R", 1500)]


def test_decider_unmatched_count_summarized_per_five_minutes_without_lamp() -> None:
    decider, emitter, indicator, _ = make_decider(vector=[0.0, 1.0, 0.0, 0.0])
    t1 = "2027-01-11T07:01:00.000+07:00"
    t2 = "2027-01-11T07:04:59.000+07:00"
    t3 = "2027-01-11T07:05:00.000+07:00"
    t4 = "2027-01-11T07:06:00.000+07:00"

    first = decider.decide(1, t1, make_quality(track_id=1), ROSTER)
    second = decider.decide(2, t2, make_quality(track_id=2), ROSTER)
    assert first.kind is DecisionKind.UNMATCHED
    assert second.kind is DecisionKind.UNMATCHED
    assert first.event_type is None and first.lamp_color is None
    assert decider.pending_unmatched == 2
    assert decider.pending_unmatched_windows == (
        (
            "2027-01-11T07:00:00.000+07:00",
            "2027-01-11T07:05:00.000+07:00",
            2,
        ),
    )
    assert emitter.events == []

    # Tepat di batas jendela berikutnya, jendela lama dikirim.
    decider.tick(t3)
    assert emitter.events == [
        (
            "UNMATCHED_COUNT",
            {
                "jumlah": 2,
                "jendela_mulai": "2027-01-11T07:00:00.000+07:00",
                "jendela_akhir": "2027-01-11T07:05:00.000+07:00",
            },
        )
    ]
    assert decider.unmatched_events_emitted == 1
    assert decider.pending_unmatched == 0

    # Keputusan berikutnya di jendela baru, lalu flush akhir mengirim sisanya.
    decider.decide(3, t4, make_quality(track_id=3), ROSTER)
    assert decider.pending_unmatched == 1
    decider.flush_unmatched()
    assert emitter.events[-1] == (
        "UNMATCHED_COUNT",
        {
            "jumlah": 1,
            "jendela_mulai": "2027-01-11T07:05:00.000+07:00",
            "jendela_akhir": "2027-01-11T07:10:00.000+07:00",
        },
    )
    assert decider.unmatched_events_emitted == 2
    assert decider.pending_unmatched == 0
    assert indicator.calls == []


def test_decider_tie_and_below_threshold_are_unmatched() -> None:
    decider, emitter, indicator, _ = make_decider(vector=[1.0, 0.0, 0.0, 0.0])
    close_roster = {
        "sis-a": np.asarray(((1.0, 0.0, 0.0, 0.0),)),
        "sis-b": np.asarray(((0.99, 0.141067, 0.0, 0.0),)),
    }
    decision = decider.decide(1, TS, make_quality(track_id=1), close_roster)
    assert decision.kind is DecisionKind.UNMATCHED
    assert decision.siswa_id is None
    assert decision.lamp_color is None
    assert emitter.events == []
    assert indicator.calls == []

    below = decider.decide(
        2,
        TS,
        make_quality(track_id=2),
        {"sis-a": np.asarray(((0.0, 1.0, 0.0, 0.0),))},
    )
    assert below.kind is DecisionKind.UNMATCHED
    assert decider.pending_unmatched == 2


def test_decider_validation_from_parameters_and_indicator_resilience() -> None:
    decider, emitter, indicator, _ = make_decider(fail_indicator=True)
    decision = decider.decide(1, TS, make_quality(track_id=1), ROSTER)
    assert decision.kind is DecisionKind.DETECTED
    assert decider.indicator_errors == 1
    assert emitter.events[0][0] == "DETECTED"
    assert indicator.calls == [("G", 1500)]

    emitter2 = RecordingEmitter()
    indicator2 = RecordingIndicator()
    backend = FixedBackend([1.0, 0.0, 0.0, 0.0])
    recognizer = FakeRecognizer(backend=backend)
    decider2 = TrackDecider.from_parameters(
        {"tau_pad": 0.8, "led_ms": 900},
        emitter=emitter2,
        indicator=indicator2,
        recognizer=recognizer,
        pad=FakePad(score_value=0.85, tau_pad=0.8),
        matcher=FaceMatcher(),
    )
    assert decider2.tau_pad == pytest.approx(0.8)
    assert decider2.led_ms == 900

    with pytest.raises(TypeError):
        TrackDecider.from_parameters(
            "bukan-mapping",  # type: ignore[arg-type]
            emitter=emitter2,
            indicator=indicator2,
            recognizer=recognizer,
            pad=FakePad(),
            matcher=FaceMatcher(),
        )
    with pytest.raises(TypeError):
        TrackDecider.from_parameters(
            {},
            emitter=emitter2,
            indicator=indicator2,
            recognizer=recognizer,
            pad=FakePad(),
            matcher=FaceMatcher(),
            tidak_ada=1,
        )
    with pytest.raises(ValueError):
        TrackDecider(
            emitter=emitter2,
            indicator=indicator2,
            recognizer=recognizer,
            pad=FakePad(),
            matcher=FaceMatcher(),
            tau_pad=1.5,
        )
    with pytest.raises(ValueError):
        TrackDecider(
            emitter=emitter2,
            indicator=indicator2,
            recognizer=recognizer,
            pad=FakePad(),
            matcher=FaceMatcher(),
            led_ms=-1,
        )
    with pytest.raises(ValueError):
        decider2.decide(1, "bukan-timestamp", make_quality(track_id=1), ROSTER)
    with pytest.raises(ValueError):
        decider2.decide(2, TS, make_quality(track_id=1), ROSTER)
    with pytest.raises(TypeError):
        decider2.decide(1, TS, "bukan-quality", ROSTER)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        decider2.decide(1, TS, make_quality(track_id=1), "bukan-roster")  # type: ignore[arg-type]

    class BadPad:
        def score(self, crops: object) -> float:
            return 1.5

    bad_decider = TrackDecider(
        emitter=emitter2,
        indicator=indicator2,
        recognizer=recognizer,
        pad=BadPad(),
        matcher=FaceMatcher(),
    )
    with pytest.raises(ValueError):
        bad_decider.decide(1, TS, make_quality(track_id=1), ROSTER)
