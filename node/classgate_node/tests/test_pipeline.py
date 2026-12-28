"""Uji runner pipeline visi SC-10 dengan frame, deteksi, dan model palsu.

Data rekaman SC-02 belum tersedia; skenario TC-03 (sintetis), TC-24, dan TC-27
diuji memakai citra tekstur sintetis deterministik dan wajah fiktif (tanpa data
siswa asli, tanpa menulis citra ke disk).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest
from classgate_common.timeutil import WIB, format_timestamp, parse_timestamp
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.decide import (
    DecisionKind,
    TrackDecider,
    TrackDecision,
)
from classgate_node.vision.pad import FakePad
from classgate_node.vision.pipeline import (
    DEFAULT_DECISION_TIMEOUT_S,
    DEFAULT_PRE_SESSION_WINDOW_MIN,
    LabelRecord,
    PipelineStats,
    VisionPipeline,
    evaluate_against_labels,
    load_labels_csv,
    parse_labels_csv,
    resolve_session,
)
from classgate_node.vision.quality import QualityGate
from classgate_node.vision.recognize import FaceMatcher, FakeRecognizer
from classgate_node.vision.tracker import ByteTracker, GateLine, GateSide

BASE = datetime(2027, 1, 11, 7, 0, 0, tzinfo=WIB)
SESSION_START = "2027-01-11T07:00:00.000+07:00"
SESSION_END = "2027-01-11T08:30:00.000+07:00"


def ts_at(seconds: float) -> str:
    return format_timestamp(BASE + timedelta(seconds=seconds))


def textured_image(width: int = 640, height: int = 480, seed: int = 7) -> np.ndarray:
    """Citra tekstur acak deterministik agar crop tajam tanpa wajah asli."""

    rng = np.random.default_rng(seed)
    return rng.integers(20, 235, size=(height, width, 3), dtype=np.uint8)


def face_box(
    cx: float,
    cy: float,
    *,
    width: float = 120.0,
    height: float = 156.0,
    nose_dx: float = 0.0,
    nose_dy: float = 0.0,
) -> FaceBox:
    """Kotak wajah sintetis 120x156 dengan lima landmark frontal/tilted."""

    eye_y = cy - 0.14 * height
    mouth_y = cy + 0.22 * height
    mid_y = (eye_y + mouth_y) / 2.0
    landmarks = (
        (cx - 0.20 * width, eye_y),
        (cx + 0.20 * width, eye_y),
        (cx + nose_dx, mid_y + nose_dy),
        (cx - 0.14 * width, mouth_y),
        (cx + 0.14 * width, mouth_y),
    )
    return FaceBox(
        x=cx - width / 2.0,
        y=cy - height / 2.0,
        w=width,
        h=height,
        score=0.95,
        landmarks=landmarks,
    )


def crossing_boxes(
    *,
    frames: int = 20,
    start_cy: float = 90.0,
    step_cy: float = 16.0,
    cx: float = 320.0,
    **pose: float,
) -> list[FaceBox]:
    return [face_box(cx, start_cy + step_cy * index, **pose) for index in range(frames)]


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


class FakeDetector:
    def __init__(self, boxes_by_index: Mapping[int, Sequence[FaceBox]]) -> None:
        self.boxes_by_index = {index: list(boxes) for index, boxes in boxes_by_index.items()}
        self.frames: list[Frame] = []

    def detect(self, frame: Frame) -> list[FaceBox]:
        self.frames.append(frame)
        return list(self.boxes_by_index.get(frame.index, ()))


class FakeTemplateStore:
    def __init__(self, templates: Mapping[str, Mapping[str, np.ndarray]]) -> None:
        self.templates = {
            kelas_id: {siswa_id: np.asarray(vectors) for siswa_id, vectors in items.items()}
            for kelas_id, items in templates.items()
        }
        self.calls: list[str] = []
        self.puts: list[tuple[str, str, np.ndarray]] = []

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]:
        self.calls.append(kelas_id)
        return dict(self.templates.get(kelas_id, {}))

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None:
        self.puts.append((siswa_id, model_version, np.asarray(vectors)))

    def delete(self, siswa_id: str, alasan: str) -> None:
        self.templates.pop(siswa_id, None)


def make_session(
    *,
    roster: object = None,
    mulai: str = SESSION_START,
    selesai: str = SESSION_END,
) -> dict[str, object]:
    if roster is None:
        roster = [
            {"siswa_id": "sis-0101", "opt_in": True},
            {"siswa_id": "sis-0102", "opt_in": True},
            {"siswa_id": "sis-0104", "opt_in": False},
        ]
    return {
        "sesi_id": "ses-20270111-1",
        "kelas_id": "kls-x1",
        "mulai": mulai,
        "selesai": selesai,
        "roster": roster,
    }


class FakeRuntime:
    def __init__(
        self,
        *,
        session: Mapping[str, object] | None = None,
        jadwal: Sequence[Mapping[str, object]] | None = None,
        params: Mapping[str, object] | None = None,
        profile: Mapping[str, object] | None = None,
    ) -> None:
        self.session = dict(session) if session is not None else None
        self._jadwal = [dict(item) for item in jadwal] if jadwal is not None else None
        self._params = dict(params or {})
        self._profile = dict(profile or {})

    def active_session(self, ts: str) -> dict[str, object] | None:
        del ts
        return dict(self.session) if self.session is not None else None

    def jadwal(self) -> list[dict[str, object]]:
        return [dict(item) for item in (self._jadwal or [])]

    def param(self, key: str) -> float | int | str:
        return self._params[key]

    def placement_profile(self) -> dict[str, object]:
        return dict(self._profile)


class ListFrameSource:
    def __init__(self, frames: Sequence[Frame]) -> None:
        self._frames = list(frames)

    def frames(self):
        yield from self._frames

    def healthy(self) -> bool:
        return True


DEFAULT_TEMPLATES = {
    "kls-x1": {
        "sis-0101": np.asarray(((1.0, 0.0, 0.0, 0.0),)),
        "sis-0102": np.asarray(((0.0, 1.0, 0.0, 0.0),)),
        "sis-0104": np.asarray(((1.0, 0.0, 0.0, 0.0),)),
    },
    "kls-lain": {"sis-0201": np.asarray(((1.0, 0.0, 0.0, 0.0),))},
}


def make_pipeline(
    boxes_by_index: Mapping[int, Sequence[FaceBox]],
    *,
    vector: list[float] | None = None,
    pad_score: float = 0.9,
    tau_pad: float = 0.7,
    led_ms: int = 1500,
    n_min: int = 5,
    k_best: int = 3,
    min_sharpness: float = 1.0,
    max_age_s: float = 1.0,
    decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
    pre_session_window_min: int = DEFAULT_PRE_SESSION_WINDOW_MIN,
    runtime: FakeRuntime | None = None,
    templates: Mapping[str, Mapping[str, np.ndarray]] | None = None,
    max_pitch_deg: float = 20.0,
    step_s: float = 0.1,
    base_seconds: float = 0.0,
    on_decision=None,
) -> tuple[
    VisionPipeline,
    FakeRuntime,
    FakeTemplateStore,
    RecordingEmitter,
    RecordingIndicator,
    QualityGate,
    ByteTracker,
    GateLine,
]:
    if runtime is None:
        runtime = FakeRuntime(session=make_session())
    template_store = FakeTemplateStore(templates or DEFAULT_TEMPLATES)
    emitter = RecordingEmitter()
    indicator = RecordingIndicator()
    backend = FixedBackend(vector or [1.0, 0.0, 0.0, 0.0])
    recognizer = FakeRecognizer(backend=backend, model_version="sface-test-v1")
    pad = FakePad(score_value=pad_score, tau_pad=tau_pad)
    decider = TrackDecider(
        emitter=emitter,
        indicator=indicator,
        recognizer=recognizer,
        pad=pad,
        matcher=FaceMatcher(tau_match=0.65, delta_margin=0.05),
        tau_pad=tau_pad,
        led_ms=led_ms,
    )
    tracker = ByteTracker(max_age_s=max_age_s, frame_rate=1.0 / step_s)
    gate_line = GateLine(
        [[0, 250], [640, 250]],
        "atas_ke_bawah",
        gate_hysteresis_px=10,
    )
    quality_gate = QualityGate(
        min_face_px=80,
        max_yaw_deg=25,
        max_pitch_deg=max_pitch_deg,
        min_sharpness=min_sharpness,
        n_min=n_min,
        k_best=k_best,
        max_crops_per_track=10,
    )
    pipeline = VisionPipeline(
        runtime=runtime,
        detector=FakeDetector(boxes_by_index),
        tracker=tracker,
        gate_line=gate_line,
        quality_gate=quality_gate,
        template_store=template_store,
        decider=decider,
        decision_timeout_s=decision_timeout_s,
        pre_session_window_min=pre_session_window_min,
        on_decision=on_decision,
    )
    return (
        pipeline,
        runtime,
        template_store,
        emitter,
        indicator,
        quality_gate,
        tracker,
        gate_line,
    )


def make_frames(
    count: int,
    *,
    image: np.ndarray | None = None,
    step_s: float = 0.1,
    base_seconds: float = 0.0,
    vary_image: bool = False,
) -> list[Frame]:
    base_image = image if image is not None else textured_image()
    frames: list[Frame] = []
    for index in range(count):
        frame_image = np.roll(base_image, index * 7, axis=1) if vary_image else base_image
        frames.append(
            Frame(
                image=frame_image,
                ts=ts_at(base_seconds + index * step_s),
                index=index,
                dropped_before=0,
            )
        )
    return frames


def run_frames(
    pipeline: VisionPipeline,
    frames: Sequence[Frame],
) -> list[tuple[Frame, list[TrackDecision]]]:
    results: list[tuple[Frame, list[TrackDecision]]] = []
    for frame in frames:
        decisions = pipeline.process_frame(frame)
        if decisions:
            results.append((frame, decisions))
    pipeline.finish()
    return results


def single_track_schedule(
    *,
    movement_frames: int = 20,
    tail_frames: int = 11,
    **pose: float,
) -> dict[int, list[FaceBox]]:
    schedule = {
        index: [box] for index, box in enumerate(crossing_boxes(frames=movement_frames, **pose))
    }
    for index in range(movement_frames, movement_frames + tail_frames):
        schedule[index] = []
    return schedule


def test_pipeline_detected_green_lamp_and_crops_removed_after_decision() -> None:
    """Lintasan masuk cocok roster → DETECTED + lampu hijau, crop dihapus."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11)
    (
        pipeline,
        runtime,
        template_store,
        emitter,
        indicator,
        quality_gate,
        tracker,
        gate_line,
    ) = make_pipeline(schedule)
    frames = make_frames(31)

    active_during_track: list[int] = []
    decisions_at: list[tuple[int, list[TrackDecision]]] = []
    for frame in frames:
        decisions = pipeline.process_frame(frame)
        if decisions:
            decisions_at.append((frame.index, decisions))
        if frame.index == 8:
            active_during_track.append(quality_gate.active_tracks)
        if frame.index == 30:
            active_during_track.append(quality_gate.active_tracks)

    assert active_during_track == [1, 0]
    # Lampu hijau menyala saat melintas, bukan setelah siswa hilang dari gambar.
    assert [index for index, _ in decisions_at] == [11]
    decision = decisions_at[0][1][0]
    assert decision.kind is DecisionKind.DETECTED
    assert decision.event_type == "DETECTED"
    assert decision.siswa_id == "sis-0101"
    assert decision.lamp_color == "G"
    assert decision.lamp_ms == 1500
    assert decision.track_id >= 1

    assert emitter.events == [
        (
            "DETECTED",
            {
                "siswa_id": "sis-0101",
                "skor_match": pytest.approx(1.0),
                "margin": pytest.approx(1.0),
                "skor_pad": pytest.approx(0.9),
                "waktu_lintas": decision.payload["waktu_lintas"],
                "track_id": decision.track_id,
                "model_version": "sface-test-v1",
            },
        )
    ]
    assert indicator.calls == [("G", 1500)]
    assert runtime.session is not None
    assert template_store.calls == ["kls-x1"]

    # INV-01: tidak ada crop yang tersisa di RAM setelah keputusan.
    assert quality_gate.active_tracks == 0
    assert quality_gate.stored_count(decision.track_id) == 0
    assert gate_line.side_of(decision.track_id) is GateSide.UNKNOWN
    assert tracker.live_track_count == 0
    # NF-01: keputusan ≤ 1,5 s, dihitung sejak siswa melintas.
    decided_at = parse_timestamp(ts_at(1.1)).timestamp()
    assert decision.payload is not None
    assert decision.payload["waktu_lintas"] is not None
    crossing_epoch = parse_timestamp(str(decision.payload["waktu_lintas"])).timestamp()
    assert 0 <= decided_at - crossing_epoch <= 1.5
    assert pipeline.stats == PipelineStats(
        frames_seen=31,
        frames_processed=31,
        detections=20,
        tracks=1,
        crossings=1,
        detected=1,
        t1_quality=0,
        pad_reject=0,
        unmatched=0,
        ignored=0,
    )
    assert pipeline.finish() is pipeline.stats


def test_pipeline_guest_and_teacher_only_unmatched_count_without_lamp_tc24() -> None:
    """TC-24: dua orang tak terdaftar diringkas ke satu UNMATCHED_COUNT, tanpa lampu."""

    schedule: dict[int, list[FaceBox]] = {}
    for index, box in enumerate(crossing_boxes(frames=20)):
        schedule[index] = [box]
    for index in range(20, 31):
        schedule[index] = []
    for offset, box in enumerate(crossing_boxes(frames=20)):
        schedule[50 + offset] = [box]
    for index in range(70, 81):
        schedule[index] = []

    pipeline, _, _, emitter, indicator, quality_gate, _, _ = make_pipeline(
        schedule,
        vector=[0.0, 0.0, 1.0, 0.0],
    )
    frames = make_frames(81)
    decisions: list[TrackDecision] = []
    for frame in frames:
        decisions.extend(pipeline.process_frame(frame))
    pipeline.finish()

    assert [decision.kind for decision in decisions] == [
        DecisionKind.UNMATCHED,
        DecisionKind.UNMATCHED,
    ]
    assert all(decision.lamp_color is None for decision in decisions)
    assert all(decision.event_type is None for decision in decisions)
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
    assert indicator.calls == []
    assert quality_gate.active_tracks == 0
    assert pipeline.stats.unmatched == 2
    assert pipeline.stats.detected == 0
    assert pipeline.stats.t1_quality == 0
    assert pipeline.stats.pad_reject == 0
    assert pipeline.stats.tracks == 2


def test_pipeline_quality_failure_emits_t1_yellow_before_pad_or_match() -> None:
    """Crop layak < n_min → T1_QUALITY + lampu kuning; PAD dan pengenal tidak dipanggil."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11, nose_dy=24.0)
    (
        pipeline,
        _,
        _,
        emitter,
        indicator,
        quality_gate,
        _,
        _,
    ) = make_pipeline(schedule)
    frames = make_frames(31)
    decisions: list[TrackDecision] = []
    for frame in frames:
        decisions.extend(pipeline.process_frame(frame))
    pipeline.finish()

    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.kind is DecisionKind.T1_QUALITY
    assert decision.lamp_color == "Y"
    assert decision.payload is not None
    assert decision.payload["crop_layak"] is False
    assert decision.payload["waktu_lintas"] is not None
    assert emitter.events[0][0] == "T1_QUALITY"
    assert indicator.calls == [("Y", 1500)]
    assert quality_gate.active_tracks == 0
    assert quality_gate.stored_count(decision.track_id) == 0
    assert pipeline.stats.t1_quality == 1
    assert pipeline.stats.detected == 0
    assert pipeline.decider.pending_unmatched == 0


def test_pipeline_pad_reject_red_lamp_with_candidate() -> None:
    """PAD di bawah tau_pad → PAD_REJECT + lampu merah meskipun cocok roster."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11)
    (
        pipeline,
        _,
        _,
        emitter,
        indicator,
        quality_gate,
        _,
        _,
    ) = make_pipeline(schedule, pad_score=0.4, tau_pad=0.7)
    frames = make_frames(31)
    decisions: list[TrackDecision] = []
    for frame in frames:
        decisions.extend(pipeline.process_frame(frame))
    pipeline.finish()

    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.kind is DecisionKind.PAD_REJECT
    assert decision.lamp_color == "R"
    assert decision.siswa_id == "sis-0101"
    assert decision.payload is not None
    assert decision.payload["kandidat_siswa_id"] == "sis-0101"
    assert decision.payload["skor_pad"] == pytest.approx(0.4)
    assert emitter.events == [("PAD_REJECT", decision.payload)]
    assert indicator.calls == [("R", 1500)]
    assert quality_gate.active_tracks == 0
    assert pipeline.stats.pad_reject == 1
    assert pipeline.stats.detected == 0
    assert pipeline.decider.pending_unmatched == 0


def test_pipeline_opt_out_student_excluded_from_active_roster() -> None:
    """Siswa opt-out tidak pernah dicocokkan meski template tersedia di store."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11)
    pipeline, _, _, emitter, indicator, _, _, _ = make_pipeline(
        schedule,
        vector=[1.0, 0.0, 0.0, 0.0],
        templates={
            "kls-x1": {
                "sis-0101": np.asarray(((0.0, 1.0, 0.0, 0.0),)),
                "sis-0104": np.asarray(((1.0, 0.0, 0.0, 0.0),)),
            }
        },
    )
    frames = make_frames(31)
    for frame in frames:
        pipeline.process_frame(frame)
    pipeline.finish()

    assert [event[0] for event in emitter.events] == ["UNMATCHED_COUNT"]
    assert emitter.events[0][1]["jumlah"] == 1
    assert indicator.calls == []
    assert pipeline.stats.unmatched == 1
    assert pipeline.stats.detected == 0


def test_pipeline_decision_timeout_bound_and_no_repeat_tc27() -> None:
    """TC-27: lintasan tak cocok yang tetap terlihat diputuskan pada decision_timeout_s."""

    schedule: dict[int, list[FaceBox]] = {}
    for index in range(10):
        schedule[index] = [face_box(320.0, 90.0 + 16.0 * index)]
    for index in range(10, 61):
        schedule[index] = [face_box(320.0, 270.0)]

    pipeline, _, _, emitter, indicator, quality_gate, _, _ = make_pipeline(
        schedule,
        vector=[0.0, 0.0, 1.0, 0.0],
        decision_timeout_s=3.0,
    )
    frames = make_frames(61)
    events_per_frame: list[tuple[str, list[TrackDecision]]] = []
    for frame in frames:
        decisions = pipeline.process_frame(frame)
        if decisions:
            events_per_frame.append((frame.ts, decisions))
    pipeline.finish()

    assert len(events_per_frame) == 1
    decided_ts, decisions = events_per_frame[0]
    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.kind is DecisionKind.UNMATCHED
    crossing_ts = str(decision.waktu_lintas)
    latency = parse_timestamp(decided_ts).timestamp() - parse_timestamp(crossing_ts).timestamp()
    assert latency == pytest.approx(3.0, abs=0.001)
    assert latency <= DEFAULT_DECISION_TIMEOUT_S + 1e-6
    assert [event[0] for event in emitter.events] == ["UNMATCHED_COUNT"]
    assert indicator.calls == []
    assert quality_gate.active_tracks == 0
    assert pipeline.stats.unmatched == 1
    assert pipeline.finish().unmatched == 1


def test_recognized_student_gets_green_light_while_still_visible() -> None:
    """Siswa yang cocok tidak menunggu keluar gambar atau decision_timeout_s."""

    schedule = {index: [face_box(320.0, 90.0 + 16.0 * min(index, 11))] for index in range(61)}
    pipeline, _, _, emitter, indicator, *_ = make_pipeline(schedule)
    results = run_frames(pipeline, make_frames(61))
    assert len(results) == 1  # tetap satu keputusan walau wajah masih terlihat
    frame, (decision,) = results[0]
    assert decision.kind is DecisionKind.DETECTED
    crossed = parse_timestamp(str(decision.waktu_lintas)).timestamp()
    assert parse_timestamp(frame.ts).timestamp() - crossed <= 0.1
    assert emitter.events == [("DETECTED", decision.payload)]
    assert indicator.calls == [("G", 1500)]


def test_photo_gets_no_second_early_chance() -> None:
    """Setelah satu penolakan PAD, keputusan menunggu akhir lintasan."""

    schedule = {index: [face_box(320.0, 90.0 + 16.0 * min(index, 11))] for index in range(61)}
    pipeline, _, _, emitter, indicator, *_ = make_pipeline(schedule, pad_score=0.1)
    calls: list[int] = []
    score = pipeline.decider.pad.score
    pipeline.decider.pad.score = lambda crops: calls.append(1) or score(crops)  # type: ignore
    results = run_frames(pipeline, make_frames(61))
    assert [item.kind for _, items in results for item in items] == [DecisionKind.PAD_REJECT]
    assert len(calls) == 2  # satu percobaan dini dan satu keputusan akhir
    assert indicator.calls == [("R", 1500)]


@pytest.mark.parametrize(
    ("base_seconds", "expected_kind", "expected_events"),
    [
        (-600.0, DecisionKind.DETECTED, ["DETECTED"]),
        (-900.0, DecisionKind.DETECTED, ["DETECTED"]),
        (-920.0, DecisionKind.IGNORED, []),
        (600.0, DecisionKind.DETECTED, ["DETECTED"]),
    ],
)
def test_pipeline_session_resolution_active_and_pre_session_window(
    base_seconds: float,
    expected_kind: DecisionKind,
    expected_events: list[str],
) -> None:
    """Sesi berjalan menang; tanpa sesi berjalan pakai sesi berikutnya ≤ 15 menit."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11)
    session = make_session()
    runtime = FakeRuntime(session=None, jadwal=[session])
    pipeline, _, _, emitter, indicator, quality_gate, _, _ = make_pipeline(
        schedule,
        runtime=runtime,
        base_seconds=base_seconds,
    )
    frames = make_frames(31, base_seconds=base_seconds)
    decisions: list[TrackDecision] = []
    for frame in frames:
        decisions.extend(pipeline.process_frame(frame))
    pipeline.finish()

    non_ignored = [decision for decision in decisions if decision.kind is not DecisionKind.IGNORED]
    if expected_kind is DecisionKind.IGNORED:
        assert len(decisions) == 1
        assert decisions[0].kind is DecisionKind.IGNORED
        assert decisions[0].event_type is None
        assert decisions[0].lamp_color is None
    else:
        assert len(non_ignored) == 1
        assert non_ignored[0].kind is expected_kind
    assert [event[0] for event in emitter.events] == expected_events
    assert indicator.calls == ([("G", 1500)] if expected_events else [])
    assert quality_gate.active_tracks == 0


def test_pipeline_ignores_exit_direction_track_and_no_session() -> None:
    """Lintasan keluar dan lintasan tanpa sesi diabaikan tanpa event/lampu."""

    # Lintasan keluar: dari dalam (bawah) ke luar (atas), tidak pernah masuk.
    schedule: dict[int, list[FaceBox]] = {
        index: [face_box(200.0, 380.0 - 16.0 * index)] for index in range(20)
    }
    for index in range(20, 31):
        schedule[index] = []
    pipeline, _, _, emitter, indicator, quality_gate, _, _ = make_pipeline(schedule)
    for frame in make_frames(31):
        pipeline.process_frame(frame)
    pipeline.finish()
    assert emitter.events == []
    assert indicator.calls == []
    assert quality_gate.active_tracks == 0
    assert pipeline.stats.crossings == 0
    assert pipeline.stats.ignored == 0

    # Lintasan masuk tetapi tidak ada sesi/jadwal → diabaikan saat melintas.
    schedule_cross = single_track_schedule(movement_frames=20, tail_frames=11)
    runtime = FakeRuntime(session=None, jadwal=[])
    pipeline2, _, _, emitter2, indicator2, quality_gate2, _, _ = make_pipeline(
        schedule_cross,
        runtime=runtime,
    )
    decisions: list[TrackDecision] = []
    for index, frame in enumerate(make_frames(31)):
        decisions.extend(pipeline2.process_frame(frame))
        if index >= 15:
            # Crop sudah dibuang sejak lintasan diabaikan saat melintas.
            assert quality_gate2.active_tracks == 0
    pipeline2.finish()
    assert [decision.kind for decision in decisions] == [DecisionKind.IGNORED]
    assert decisions[0].waktu_lintas is not None
    assert emitter2.events == []
    assert indicator2.calls == []
    assert pipeline2.stats.crossings == 1
    assert pipeline2.stats.ignored == 1


def test_resolve_session_prefers_active_and_validates_inputs() -> None:
    sesi1 = make_session()
    sesi1["sesi_id"] = "sesi-1"
    sesi2 = make_session(
        mulai="2027-01-11T08:30:00.000+07:00",
        selesai="2027-01-11T10:00:00.000+07:00",
    )
    sesi2["sesi_id"] = "sesi-2"
    sesi3 = make_session(
        mulai="2027-01-11T10:31:00.000+07:00",
        selesai="2027-01-11T11:45:00.000+07:00",
    )
    sesi3["sesi_id"] = "sesi-3"
    jadwal = [sesi3, sesi2, sesi1]

    active = resolve_session(jadwal, "2027-01-11T07:05:00.000+07:00", 15)
    assert active is not None
    assert active["sesi_id"] == "sesi-1"
    # Tepat di batas selesai/mulai, sesi berikutnya yang berjalan.
    switched = resolve_session(jadwal, "2027-01-11T08:30:00.000+07:00", 15)
    assert switched is not None
    assert switched["sesi_id"] == "sesi-2"
    # Di jeda antar sesi, sesi berikutnya dipakai bila ≤ 15 menit lagi.
    upcoming = resolve_session(jadwal, "2027-01-11T10:16:00.000+07:00", 15)
    assert upcoming is not None
    assert upcoming["sesi_id"] == "sesi-3"
    too_early = resolve_session(jadwal, "2027-01-11T10:15:59.999+07:00", 15)
    assert too_early is None
    assert resolve_session({"sesi": jadwal}, "2027-01-11T07:05:00.000+07:00", 15)

    with pytest.raises(TypeError):
        resolve_session("bukan-jadwal", SESSION_START, 15)
    with pytest.raises(TypeError):
        resolve_session(jadwal, 123, 15)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        resolve_session(jadwal, SESSION_START, -1)
    with pytest.raises(ValueError):
        resolve_session([{"mulai": SESSION_START}], SESSION_START, 15)
    with pytest.raises(ValueError):
        resolve_session(
            [
                {
                    "mulai": SESSION_END,
                    "selesai": SESSION_START,
                }
            ],
            SESSION_START,
            15,
        )
    with pytest.raises(ValueError):
        resolve_session(
            [{"mulai": "bukan-waktu", "selesai": SESSION_END}],
            SESSION_START,
            15,
        )
    with pytest.raises(TypeError):
        resolve_session([["bukan-mapping"]], SESSION_START, 15)


def test_pipeline_from_runtime_and_run_with_frame_source() -> None:
    """from_runtime merangkai parameter/profil ConfigSync dengan MotionGate + masker."""

    profile = {
        "versi": 2,
        "roi": [[0, 0], [640, 0], [640, 480], [0, 480]],
        "gate_line": [[0, 250], [640, 250]],
        "arah_masuk": "atas_ke_bawah",
        "masker": [[0, 0], [10, 0], [10, 10], [0, 10]],
        "ref_hash": "uji",
    }
    params = {
        "proc_fps": 10,
        "proc_width": 640,
        "proc_height": 480,
        "min_face_px": 80,
        "max_yaw_deg": 25,
        "max_pitch_deg": 20,
        "min_sharpness": 1.0,
        "n_min": 2,
        "k_best": 1,
        "max_crops_per_track": 10,
        "tau_pad": 0.7,
        "tau_match": 0.65,
        "delta_margin": 0.05,
        "track_max_age_s": 0.5,
        "decision_timeout_s": 3.0,
        "gate_hysteresis_px": 10,
        "led_ms": 1200,
        "pre_session_window_min": 15,
    }
    runtime = FakeRuntime(
        session=make_session(),
        params=params,
        profile=profile,
    )
    template_store = FakeTemplateStore(DEFAULT_TEMPLATES)
    emitter = RecordingEmitter()
    indicator = RecordingIndicator()
    backend = FixedBackend([1.0, 0.0, 0.0, 0.0])
    recognizer = FakeRecognizer(backend=backend, model_version="sface-test-v1")
    schedule = single_track_schedule(movement_frames=20, tail_frames=8)

    pipeline = VisionPipeline.from_runtime(
        runtime=runtime,
        detector=FakeDetector(schedule),
        template_store=template_store,
        emitter=emitter,
        indicator=indicator,
        recognizer=recognizer,
        pad=FakePad(score_value=0.9, tau_pad=0.7),
    )
    frames = make_frames(28, vary_image=True)
    stats = pipeline.run(ListFrameSource(frames))

    assert stats.detected == 1
    assert stats.frames_seen == 28
    assert stats.frames_processed >= 20
    assert [event[0] for event in emitter.events] == ["DETECTED"]
    assert indicator.calls == [("G", 1200)]
    assert template_store.calls == ["kls-x1"]
    assert pipeline.active_tracks == 0
    assert pipeline.quality_gate.n_min == 2
    assert pipeline.quality_gate.k_best == 1
    assert pipeline.gate_line.hysteresis_px == pytest.approx(10.0)
    assert pipeline.tracker.max_age_s == pytest.approx(0.5)


def test_pipeline_validation_and_error_handling() -> None:
    """Tipe masukan dan parameter tidak valid ditolak; stream selesai tidak dapat dipakai ulang."""

    schedule = single_track_schedule(movement_frames=4, tail_frames=12)
    (
        pipeline,
        runtime,
        template_store,
        emitter,
        indicator,
        quality_gate,
        tracker,
        gate_line,
    ) = make_pipeline(schedule, max_age_s=0.5)
    frames = make_frames(16)

    with pytest.raises(TypeError):
        pipeline.process_frame("bukan-frame")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=object(),  # type: ignore[arg-type]
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=object(),  # type: ignore[arg-type]
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=object(),  # type: ignore[arg-type]
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=object(),  # type: ignore[arg-type]
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=object(),  # type: ignore[arg-type]
            template_store=template_store,
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=object(),  # type: ignore[arg-type]
            decider=pipeline.decider,
        )
    with pytest.raises(TypeError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=object(),  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
            decision_timeout_s=-1,
        )
    with pytest.raises(ValueError):
        VisionPipeline(
            runtime=runtime,
            detector=FakeDetector({}),
            tracker=tracker,
            gate_line=gate_line,
            quality_gate=quality_gate,
            template_store=template_store,
            decider=pipeline.decider,
            pre_session_window_min=-1,
        )

    pipeline.finish(ts_at(1.6))
    with pytest.raises(RuntimeError):
        pipeline.process_frame(frames[0])
    assert pipeline.finish() is pipeline.stats

    # from_runtime menolak runtime/profil yang tidak lengkap.
    with pytest.raises(TypeError):
        VisionPipeline.from_runtime(
            runtime=object(),  # type: ignore[arg-type]
            detector=FakeDetector({}),
            template_store=template_store,
            emitter=emitter,
            indicator=indicator,
            recognizer=FakeRecognizer(backend=FixedBackend([1.0, 0.0])),
            pad=FakePad(),
        )
    broken_profile = {
        "versi": 1,
        "roi": [],
        "gate_line": [[0, 250], [0, 250]],
        "arah_masuk": "atas_ke_bawah",
        "masker": [],
        "ref_hash": "x",
    }
    runtime_broken = FakeRuntime(
        session=make_session(),
        profile=broken_profile,
    )
    with pytest.raises(ValueError):
        VisionPipeline.from_runtime(
            runtime=runtime_broken,
            detector=FakeDetector({}),
            template_store=template_store,
            emitter=emitter,
            indicator=indicator,
            recognizer=FakeRecognizer(backend=FixedBackend([1.0, 0.0])),
            pad=FakePad(),
        )


def test_pipeline_invalid_session_and_roster_raise_clear_errors() -> None:
    """Sesi tanpa kelas_id atau roster rusak tidak boleh menghasilkan event diam-diam."""

    schedule = single_track_schedule(movement_frames=20, tail_frames=11)

    runtime_no_kelas = FakeRuntime(
        session={
            "sesi_id": "ses-1",
            "mulai": SESSION_START,
            "selesai": SESSION_END,
            "roster": [],
        }
    )
    pipeline, *_ = make_pipeline(schedule, runtime=runtime_no_kelas)
    with pytest.raises(ValueError, match="kelas_id"):
        for frame in make_frames(15):
            pipeline.process_frame(frame)
    assert pipeline.quality_gate.active_tracks >= 1

    runtime_bad_roster = FakeRuntime(
        session={
            "kelas_id": "kls-x1",
            "roster": [{"siswa_id": "sis-0101", "opt_in": "ya"}],
        }
    )
    pipeline2, *_ = make_pipeline(schedule, runtime=runtime_bad_roster)
    with pytest.raises(ValueError, match="opt_in"):
        for frame in make_frames(15):
            pipeline2.process_frame(frame)


def test_pipeline_no_image_files_written_inv01(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """INV-01: pipeline tidak menulis berkas citra ke disk selama pemrosesan."""

    def forbidden_imwrite(*args: object, **kwargs: object) -> bool:
        raise AssertionError("pipeline tidak boleh menulis citra ke disk")

    monkeypatch.setattr(cv2, "imwrite", forbidden_imwrite)
    schedule = single_track_schedule(movement_frames=20, tail_frames=11)
    pipeline, *_ = make_pipeline(schedule)
    for frame in make_frames(31):
        pipeline.process_frame(frame)
    pipeline.finish()
    assert list(tmp_path.iterdir()) == []


def make_decision(
    track_id: int,
    ts: str | None,
    kind: DecisionKind,
    *,
    siswa_id: str | None = None,
) -> TrackDecision:
    payload: dict[str, object] | None = None
    event_type: str | None = kind.value
    lamp_color: str | None = None
    if kind is DecisionKind.DETECTED:
        payload = {"waktu_lintas": ts, "siswa_id": siswa_id}
        lamp_color = "G"
    elif kind is DecisionKind.UNMATCHED or kind is DecisionKind.IGNORED:
        event_type = None
    elif kind is DecisionKind.T1_QUALITY:
        payload = {"waktu_lintas": ts, "crop_layak": False, "track_id": track_id}
        lamp_color = "Y"
    elif kind is DecisionKind.PAD_REJECT:
        payload = {"waktu_lintas": ts, "kandidat_siswa_id": siswa_id}
        lamp_color = "R"
    return TrackDecision(
        track_id=track_id,
        kind=kind,
        event_type=event_type,
        event_id=None,
        payload=payload,
        lamp_color=lamp_color,
        lamp_ms=1500 if lamp_color else 0,
        waktu_lintas=ts,
        siswa_id=siswa_id,
    )


def test_parse_and_load_labels_csv() -> None:
    """Format labels.csv SC-02 dibaca, dinormalkan, dan divalidasi."""

    text = (
        "waktu,identitas,arah,terdaftar\n"
        "2027-01-11T07:00:05+07:00,R01,masuk,ya\n"
        "\n"
        "2027-01-11T07:00:08.000+07:00,R01,keluar,TIDAK\n"
    )
    records = parse_labels_csv(text)
    assert records == [
        LabelRecord(
            waktu="2027-01-11T07:00:05.000+07:00",
            identitas="R01",
            arah="masuk",
            terdaftar=True,
        ),
        LabelRecord(
            waktu="2027-01-11T07:00:08.000+07:00",
            identitas="R01",
            arah="keluar",
            terdaftar=False,
        ),
    ]

    for bad in (
        "waktu,identitas,arah\n2027-01-11T07:00:05+07:00,R01,masuk\n",
        "waktu,identitas,arah,terdaftar\nbukan-waktu,R01,masuk,ya\n",
        "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,,masuk,ya\n",
        "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,R01,menyamping,ya\n",
        "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,R01,masuk,mungkin\n",
        "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,R01,masuk,\n",
    ):
        with pytest.raises(ValueError):
            parse_labels_csv(bad)
    with pytest.raises(TypeError):
        parse_labels_csv(b"bukan-teks")  # type: ignore[arg-type]


def test_labels_csv_accuracy_report_per_track(tmp_path) -> None:
    """TC-03 (sintetis): laporan ketepatan per lintasan dari labels.csv."""

    labels_path = tmp_path / "labels.csv"
    labels_path.write_text(
        "waktu,identitas,arah,terdaftar\n"
        "2027-01-11T07:00:05.000+07:00,R01,masuk,ya\n"
        "2027-01-11T07:00:06.000+07:00,R02,masuk,ya\n"
        "2027-01-11T07:00:07.000+07:00,GURU01,masuk,tidak\n"
        "2027-01-11T07:00:08.000+07:00,R01,keluar,ya\n"
        "2027-01-11T07:00:20.000+07:00,R02,masuk,ya\n"
        "2027-01-11T07:00:40.000+07:00,R01,masuk,ya\n",
        encoding="utf-8",
    )
    labels = load_labels_csv(labels_path)
    assert len(labels) == 6
    decisions = [
        make_decision(
            1, "2027-01-11T07:00:05.100+07:00", DecisionKind.DETECTED, siswa_id="sis-0101"
        ),
        make_decision(
            2, "2027-01-11T07:00:06.200+07:00", DecisionKind.DETECTED, siswa_id="sis-0102"
        ),
        make_decision(3, "2027-01-11T07:00:07.300+07:00", DecisionKind.UNMATCHED),
        make_decision(4, "2027-01-11T07:00:08.500+07:00", DecisionKind.IGNORED),
        make_decision(
            5, "2027-01-11T07:00:30.000+07:00", DecisionKind.DETECTED, siswa_id="sis-0101"
        ),
        make_decision(
            6, "2027-01-11T07:00:40.100+07:00", DecisionKind.DETECTED, siswa_id="sis-0102"
        ),
    ]
    report = evaluate_against_labels(
        decisions,
        labels,
        identitas_map={"R01": "sis-0101", "R02": "sis-0102"},
    )

    assert report.total_prediksi == 5
    assert report.total_label_masuk == 5
    assert report.cocok == 4
    assert report.benar == 3
    assert report.salah == 2
    assert report.tanpa_label == 1
    assert report.label_tanpa_prediksi == 1
    assert report.ketepatan == pytest.approx(0.6)
    by_track = {row.track_id: row for row in report.rows if row.track_id is not None}
    assert by_track[1].benar is True
    assert by_track[1].prediksi == "sis-0101"
    assert by_track[1].identitas_label == "R01"
    assert by_track[1].selisih_waktu_s == pytest.approx(0.1, abs=1e-6)
    assert by_track[2].benar is True
    assert by_track[3].benar is True
    assert by_track[3].jenis == "UNMATCHED"
    assert by_track[5].benar is None
    assert by_track[5].catatan == "label_tidak_ada"
    assert by_track[6].benar is False
    assert by_track[6].catatan == "salah_identitas"
    missed = [row for row in report.rows if row.track_id is None]
    assert len(missed) == 1
    assert missed[0].benar is False
    assert missed[0].catatan == "terlewat"
    assert missed[0].identitas_label == "R02"

    # Prediksi T1/PAD tidak dianggap benar untuk siswa terdaftar.
    t1_report = evaluate_against_labels(
        [make_decision(1, "2027-01-11T07:00:05.000+07:00", DecisionKind.T1_QUALITY)],
        [LabelRecord("2027-01-11T07:00:05.000+07:00", "sis-0101", "masuk", True)],
    )
    assert t1_report.benar == 0
    assert t1_report.salah == 1
    assert t1_report.rows[0].catatan == "t1_quality"

    with pytest.raises(TypeError):
        evaluate_against_labels("bukan-urutan", labels)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        evaluate_against_labels(decisions, ["bukan-label"])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        evaluate_against_labels([object()], labels)  # type: ignore[list-item]
    with pytest.raises(ValueError):
        evaluate_against_labels(decisions, labels, time_tolerance_s=-1)
    with pytest.raises(TypeError):
        evaluate_against_labels(decisions, labels, identitas_map=[])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_against_labels(
            [make_decision(1, None, DecisionKind.UNMATCHED)],
            [],
        )
