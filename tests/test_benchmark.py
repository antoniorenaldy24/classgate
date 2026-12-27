"""Uji harness benchmark SC-01 dengan video/backend sintetis (tanpa citra asli)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.detector import FakeFaceDetector
from classgate_node.vision.pad import FakePad
from classgate_node.vision.recognize import FakeRecognizer

import tools.benchmark as benchmark_module
import tools.benchmark.__main__ as benchmark_cli
from tools.benchmark import (
    LABEL_INTERNAL,
    LABEL_PC_TU,
    BenchmarkError,
    BenchmarkReport,
    BenchmarkSettings,
    benchmark_decode,
    benchmark_detector,
    benchmark_pad,
    benchmark_recognizer,
    build_report,
    collect_environment,
    collect_frames,
    default_report_paths,
    evaluate_soak,
    extract_aligned_crops,
    latency_stats,
    measure_operations,
    render_markdown,
    report_to_dict,
    resolve_source_spec,
    run_full_benchmark,
    run_rtsp_soak,
    run_soak_benchmark,
    sanitize_source,
    source_kind,
    validate_label,
    write_report_json,
    write_report_markdown,
)

SECRET_URL = "rtsp://rahasia:palsu@kamera.contoh:554/stream1?token=xyz"
SAFE_URL = "rtsp://kamera.contoh:554/stream1"
SYNTHETIC_LANDMARKS = (
    (48.0, 30.0),
    (82.0, 30.0),
    (65.0, 46.0),
    (50.0, 62.0),
    (80.0, 62.0),
)


def make_face_box(score: float = 0.95) -> FaceBox:
    return FaceBox(
        x=32.0,
        y=12.0,
        w=70.0,
        h=64.0,
        score=score,
        landmarks=SYNTHETIC_LANDMARKS,
    )


def make_frame(index: int, width: int = 160, height: int = 90) -> Frame:
    image = np.full((height, width, 3), (index * 17) % 256, dtype=np.uint8)
    return Frame(
        image=image,
        ts="2026-12-22T08:00:00.000+07:00",
        index=index,
        dropped_before=0,
    )


class FakeFrameSource:
    """FrameSource palsu di RAM; tidak membuka kamera atau berkas."""

    def __init__(
        self,
        source: str,
        *,
        proc_width: int = 1280,
        proc_height: int = 720,
        proc_fps: float = 12.0,
        frame_count: int = 10,
        **_: Any,
    ) -> None:
        self.source = source
        self.proc_width = proc_width
        self.proc_height = proc_height
        self.proc_fps = proc_fps
        self.frame_count = frame_count
        self.closed = False

    def frames(self) -> Iterator[Frame]:
        for index in range(self.frame_count):
            yield make_frame(
                index,
                width=min(self.proc_width, 160),
                height=min(self.proc_height, 90),
            )

    def close(self) -> None:
        self.closed = True


class SoakClock:
    """Jam monotonic palsu yang maju saat read/sleep simulasi soak."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class SoakCapture:
    """Capture palsu berisi skrip True/False untuk tiap panggilan read."""

    def __init__(
        self,
        clock: SoakClock,
        script: Sequence[bool],
        *,
        opened: bool = True,
    ) -> None:
        self.clock = clock
        self.script = list(script)
        self.opened = opened
        self.released = False

    def isOpened(self) -> bool:
        return self.opened

    def read(self) -> tuple[bool, np.ndarray | None]:
        self.clock.now += 0.1
        if not self.script:
            return False, None
        if not self.script.pop(0):
            return False, None
        return True, np.zeros((8, 8, 3), dtype=np.uint8)

    def release(self) -> None:
        self.released = True


class ClosedCapture:
    """Capture yang selalu gagal dibuka untuk uji soak tanpa koneksi."""

    def __init__(self) -> None:
        self.releases = 0

    def isOpened(self) -> bool:
        return False

    def read(self) -> tuple[bool, np.ndarray | None]:
        return False, None

    def release(self) -> None:
        self.releases += 1


def make_soak_pass_fixture() -> tuple[SoakClock, Any, list[str]]:
    clock = SoakClock()
    captures = [
        SoakCapture(clock, [True] * 8 + [False]),
        SoakCapture(clock, [True] * 6),
    ]
    seen_sources: list[str] = []

    def factory(source: str) -> SoakCapture:
        seen_sources.append(source)
        return captures.pop(0)

    return clock, factory, seen_sources


def make_synthetic_video(
    path: Path,
    *,
    frames: int = 8,
    size: tuple[int, int] = (160, 120),
) -> None:
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"MJPG"),
        10.0,
        size,
    )
    assert writer.isOpened()
    for index in range(frames):
        image = np.zeros((size[1], size[0], 3), dtype=np.uint8)
        image[:, :, index % 3] = (index * 23) % 256
        writer.write(image)
    writer.release()


def make_full_report(
    *,
    label: str = LABEL_INTERNAL,
    source: str = "data/video-sintetis.mp4",
    generated_at: str = "2026-12-22T01:02:03+00:00",
    tanggal: str = "2026-12-22",
) -> BenchmarkReport:
    return run_full_benchmark(
        source=source,
        label=label,
        machine="laptop-internal",
        settings=BenchmarkSettings(
            proc_width=160,
            proc_height=90,
            decode_frames=3,
            model_frames=2,
            model_iterations=2,
            warmup=1,
            batch_crops=2,
            max_crops=4,
        ),
        source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=12, **kwargs),
        timeout_s=5.0,
        vcpu_count=2,
        generated_at=generated_at,
        tanggal=tanggal,
    )


def test_source_sanitization_and_env_resolution() -> None:
    assert source_kind(SECRET_URL) == "rtsp"
    assert source_kind("http://kamera.contoh/live") == "remote"
    assert source_kind("data/video-sintetis.mp4") == "file"
    safe = sanitize_source(SECRET_URL)
    assert safe == SAFE_URL
    assert "rahasia" not in safe
    assert "palsu" not in safe
    assert "token" not in safe
    assert sanitize_source("/tmp/pribadi/video-sintetis.mp4") == "file:video-sintetis.mp4"
    assert sanitize_source("rtsp://kamera.contoh/stream") == "rtsp://kamera.contoh/stream"
    with pytest.raises(BenchmarkError):
        sanitize_source("")

    assert resolve_source_spec("video-sintetis.mp4", environ={}) == "video-sintetis.mp4"
    assert (
        resolve_source_spec("env:CLASSGATE_RTSP_URL", environ={"CLASSGATE_RTSP_URL": SECRET_URL})
        == SECRET_URL
    )
    with pytest.raises(BenchmarkError):
        resolve_source_spec("env:CLASSGATE_RTSP_URL", environ={})
    with pytest.raises(BenchmarkError):
        resolve_source_spec("env:1TIDAK_VALID", environ={})


def test_latency_stats_nearest_rank_and_validation() -> None:
    stats = latency_stats([5.0, 1.0, 3.0, 2.0, 4.0])
    assert stats.count == 5
    assert stats.median_ms == 3.0
    assert stats.p95_ms == 5.0
    assert stats.mean_ms == 3.0
    assert stats.min_ms == 1.0
    assert stats.max_ms == 5.0

    many = latency_stats([float(value) for value in range(1, 21)])
    assert many.p95_ms == 19.0

    with pytest.raises(BenchmarkError):
        latency_stats([])
    with pytest.raises(BenchmarkError):
        latency_stats([-0.1])
    with pytest.raises(BenchmarkError):
        latency_stats([float("nan")])


def test_measure_operations_resources_and_warmup() -> None:
    state = {"t": 0.0, "cpu": 0.0}
    calls: list[int] = []
    memory_values = iter([(100.0, 120.0), (104.0, 130.0)])

    def operation(index: int) -> None:
        calls.append(index)
        if index >= 1:
            state["t"] += 0.010
            state["cpu"] += 0.004

    stats, resources = measure_operations(
        operation,
        iterations=4,
        warmup=1,
        time_fn=lambda: state["t"],
        cpu_fn=lambda: state["cpu"],
        memory_fn=lambda: next(memory_values),
        vcpu_count=2,
    )
    assert calls == [0, 1, 2, 3, 4]
    assert stats.count == 4
    assert stats.median_ms == 10.0
    assert stats.p95_ms == 10.0
    assert resources.wall_ms == 40.0
    assert resources.cpu_time_ms == 16.0
    assert resources.cpu_pct_one_core == 40.0
    assert resources.cpu_pct_per_vcpu == 20.0
    assert resources.vcpu_count == 2
    assert resources.rss_before_mb == 100.0
    assert resources.rss_after_mb == 104.0
    assert resources.rss_delta_mb == 4.0
    assert resources.peak_rss_mb == 130.0

    with pytest.raises(BenchmarkError):
        measure_operations(lambda _: None, iterations=0)


def test_benchmark_decode_uses_fake_source_and_sanitizes() -> None:
    created: list[FakeFrameSource] = []

    def factory(source: str, **kwargs: Any) -> FakeFrameSource:
        frame_source = FakeFrameSource(source, frame_count=12, **kwargs)
        created.append(frame_source)
        return frame_source

    result = benchmark_decode(
        SECRET_URL,
        width=1280,
        height=720,
        max_frames=4,
        warmup=1,
        source_factory=factory,
        timeout_s=5.0,
        vcpu_count=2,
    )
    assert result.id == "decode-1280x720"
    assert result.category == "decode"
    assert result.status == "ok"
    assert result.input_data["kind"] == "rtsp"
    assert result.input_data["source"] == SAFE_URL
    assert result.input_data["target_width"] == 1280
    assert result.input_data["target_height"] == 720
    assert result.latency is not None and result.latency.count == 4
    assert result.resources is not None and result.resources.vcpu_count == 2
    assert result.metrics["frames_measured"] == 4
    assert result.metrics["frames_requested"] == 4
    assert created[0].proc_width == 1280
    assert created[0].proc_height == 720
    assert created[0].proc_fps == 1_000_000.0
    assert created[0].closed
    assert "rahasia" not in json.dumps(result.input_data)
    assert "palsu" not in json.dumps(result.input_data)

    short = benchmark_decode(
        "video-sintetis.mp4",
        width=640,
        height=360,
        max_frames=5,
        warmup=0,
        source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=2, **kwargs),
        timeout_s=5.0,
        vcpu_count=1,
    )
    assert short.latency is not None and short.latency.count == 2
    assert any("sumber berakhir lebih awal" in warning for warning in short.warnings)

    with pytest.raises(BenchmarkError):
        benchmark_decode(
            "video-sintetis.mp4",
            width=640,
            height=360,
            max_frames=2,
            warmup=0,
            source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=0, **kwargs),
            timeout_s=5.0,
            vcpu_count=1,
        )


def test_collect_frames_and_extract_aligned_crops_stay_in_ram() -> None:
    frames = collect_frames(
        "video-sintetis.mp4",
        count=2,
        width=160,
        height=90,
        source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=5, **kwargs),
        timeout_s=5.0,
    )
    assert len(frames) == 2
    assert frames[0].image.shape == (90, 160, 3)

    detector = FakeFaceDetector([make_face_box()])
    crops = extract_aligned_crops(frames, detector, max_crops=1)
    assert len(crops) == 1
    assert crops[0].shape == (112, 112, 3)
    assert crops[0].dtype == np.uint8
    assert detector.calls == [0]


def test_benchmark_detector_recognizer_and_pad_with_fakes() -> None:
    frames = [make_frame(0), make_frame(1)]
    detector = FakeFaceDetector([make_face_box(), make_face_box(0.8)])
    detector_result = benchmark_detector(
        "yunet",
        detector,
        frames,
        iterations=4,
        warmup=1,
        vcpu_count=1,
    )
    assert detector.calls == [0, 1, 0, 1, 0]
    assert detector_result.latency is not None and detector_result.latency.count == 4
    assert detector_result.metrics["faces_detected_total"] == 8
    assert detector_result.metrics["calls_with_face"] == 4
    assert detector_result.metrics["mean_faces_per_call"] == 2.0
    assert detector_result.metrics["model_version"] == "fake"

    crops = [np.full((112, 112, 3), value, dtype=np.uint8) for value in (10, 20, 30)]
    recognizer = FakeRecognizer(dimension=8)
    recognizer_result = benchmark_recognizer(
        "sface-w600k",
        recognizer,
        crops,
        batch_crops=3,
        iterations=3,
        warmup=1,
        vcpu_count=1,
    )
    assert recognizer_result.latency is not None
    assert recognizer_result.latency.count == 3
    assert recognizer_result.metrics["embedding_dim"] == 8
    assert recognizer_result.metrics["batch_crops"] == 3
    assert recognizer_result.metrics["model_version"] == "fake"

    pad = FakePad(score_value=0.85)
    pad_result = benchmark_pad(
        pad,
        crops,
        batch_crops=2,
        iterations=3,
        warmup=1,
        vcpu_count=1,
    )
    assert pad_result.id == "minifasnet"
    assert pad_result.latency is not None and pad_result.latency.count == 3
    assert pad_result.metrics["score_mean"] == 0.85
    assert len(pad.calls) == 4
    assert all(len(call) == 2 for call in pad.calls)
    assert all(shape == (112, 112, 3) for call in pad.calls for shape in call)

    scores = iter([0.25, 0.5, 0.75])
    varying = FakePad(callback=lambda _: next(scores))
    varying_result = benchmark_pad(
        varying,
        crops,
        batch_crops=1,
        iterations=3,
        warmup=0,
        vcpu_count=1,
    )
    assert varying_result.metrics["score_min"] == 0.25
    assert varying_result.metrics["score_max"] == 0.75
    assert varying_result.metrics["score_mean"] == 0.5

    class OutOfRangePad:
        model_version = "bad"

        def score(self, crops: Sequence[np.ndarray]) -> float:
            return 1.5

    with pytest.raises(BenchmarkError):
        benchmark_pad(
            OutOfRangePad(),
            crops,
            iterations=1,
            warmup=0,
            vcpu_count=1,
        )


def test_run_full_benchmark_skips_models_without_paths() -> None:
    report = make_full_report(source=SECRET_URL)
    assert report.mode == "full"
    assert report.source_kind == "rtsp"
    assert report.source == SAFE_URL
    assert report.label == LABEL_INTERNAL
    assert report.machine == "laptop-internal"
    assert report.generated_at == "2026-12-22T01:02:03+00:00"
    assert report.tanggal == "2026-12-22"
    assert report.verification == "belum"
    assert set(report.decode) == {"720p", "1080p"}
    for result in report.decode.values():
        assert result.status == "ok"
        assert result.latency is not None and result.latency.count == 3
        assert result.resources is not None
    assert report.decode["720p"].input_data["target_width"] == 1280
    assert report.decode["720p"].input_data["target_height"] == 720
    assert report.decode["1080p"].input_data["target_width"] == 1920
    assert report.decode["1080p"].input_data["target_height"] == 1080
    for key in ("yunet", "scrfd-500m"):
        assert report.detectors[key].status == "skipped"
    for key in ("sface-w600k", "mobilefacenet-w600k", "iresnet50-w600k"):
        assert report.recognizers[key].status == "skipped"
    assert report.pad is not None
    assert report.pad.id == "minifasnet"
    assert report.pad.status == "skipped"
    assert report.soak is None
    assert any("Tidak ada path model" in warning for warning in report.warnings)
    assert any("sumber yang sama" in warning for warning in report.warnings)

    payload = report_to_dict(report)
    assert payload["schema_version"] == 1
    assert payload["verification"] == "belum"
    assert payload["source"] == {"kind": "rtsp", "sanitized": SAFE_URL}
    assert payload["rtsp_soak"] is None
    json.dumps(payload)
    assert "rahasia" not in json.dumps(payload)
    assert "palsu" not in json.dumps(payload)
    assert "token" not in json.dumps(payload)


def test_run_full_benchmark_with_fake_model_backends(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    model_paths = {}
    for name in (
        "yunet.onnx",
        "scrfd-500m.onnx",
        "sface.onnx",
        "mobilefacenet.onnx",
        "iresnet50.onnx",
        "minifasnet.onnx",
    ):
        path = tmp_path / name
        path.write_bytes(b"model sintetis untuk uji")
        model_paths[name] = path

    def fake_create_detector(model: str, *, model_path: Any = None, **_: Any) -> FakeFaceDetector:
        assert model_path is not None
        detector = FakeFaceDetector([make_face_box()])
        detector.model_version = f"fake-{model}"
        return detector

    def fake_create_recognizer(model: str, model_path: Any = None, **_: Any) -> FakeRecognizer:
        assert model_path is not None
        return FakeRecognizer(dimension=8, model_version=f"fake-{model}")

    def fake_pad(*, model_path: Any = None, **_: Any) -> FakePad:
        assert model_path is not None
        return FakePad(score_value=0.88, model_version="fake-pad")

    monkeypatch.setattr(benchmark_module, "create_detector", fake_create_detector)
    monkeypatch.setattr(benchmark_module, "create_recognizer", fake_create_recognizer)
    monkeypatch.setattr(benchmark_module, "MiniFASNetPad", fake_pad)

    report = run_full_benchmark(
        source="data/sintetis.mp4",
        label=LABEL_INTERNAL,
        machine="laptop-internal",
        detector_paths={
            "yunet": model_paths["yunet.onnx"],
            "scrfd-500m": model_paths["scrfd-500m.onnx"],
        },
        recognizer_paths={
            "sface-w600k": model_paths["sface.onnx"],
            "mobilefacenet-w600k": model_paths["mobilefacenet.onnx"],
            "iresnet50-w600k": model_paths["iresnet50.onnx"],
        },
        pad_path=model_paths["minifasnet.onnx"],
        settings=BenchmarkSettings(
            proc_width=160,
            proc_height=90,
            decode_frames=2,
            model_frames=3,
            model_iterations=2,
            warmup=1,
            batch_crops=2,
            max_crops=4,
        ),
        source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=10, **kwargs),
        timeout_s=5.0,
        vcpu_count=2,
        generated_at="2026-12-22T01:02:03+00:00",
        tanggal="2026-12-22",
    )
    assert set(report.detectors) == {"yunet", "scrfd-500m"}
    for result in report.detectors.values():
        assert result.status == "ok"
        assert result.latency is not None and result.latency.count == 2
        assert result.metrics["faces_detected_total"] >= 2
        assert result.metrics["calls_with_face"] == 2
        assert result.metrics["model_version"].startswith("fake-")

    assert set(report.recognizers) == {
        "sface-w600k",
        "mobilefacenet-w600k",
        "iresnet50-w600k",
    }
    for result in report.recognizers.values():
        assert result.status == "ok"
        assert result.latency is not None and result.latency.count == 2
        assert result.metrics["embedding_dim"] == 8
        assert result.metrics["batch_crops"] == 2
        assert result.metrics["model_version"].startswith("fake-")

    assert report.pad is not None
    assert report.pad.status == "ok"
    assert report.pad.latency is not None and report.pad.latency.count == 2
    assert report.pad.metrics["score_mean"] == 0.88
    assert report.pad.metrics["model_version"] == "fake-pad"
    assert not any("dilewati" in warning for warning in report.warnings)


def test_run_full_benchmark_rejects_missing_model_file(tmp_path: Path) -> None:
    with pytest.raises(BenchmarkError, match="tidak ditemukan"):
        run_full_benchmark(
            source="data/sintetis.mp4",
            label=LABEL_INTERNAL,
            machine="laptop-internal",
            detector_paths={"yunet": tmp_path / "hilang.onnx"},
            settings=BenchmarkSettings(
                proc_width=160,
                proc_height=90,
                decode_frames=1,
                model_frames=1,
                model_iterations=1,
                warmup=0,
                batch_crops=1,
                max_crops=1,
            ),
            source_factory=lambda s, **kwargs: FakeFrameSource(s, frame_count=5, **kwargs),
            timeout_s=5.0,
            vcpu_count=1,
            generated_at="2026-12-22T01:02:03+00:00",
            tanggal="2026-12-22",
        )


def test_evaluate_soak_thresholds() -> None:
    passed = evaluate_soak(
        duration_s=10.0,
        expected_fps=10.0,
        frames_received=99,
        disconnect_count=1,
        recovery_times_s=[2.0],
    )
    assert passed.expected_frames == 100.0
    assert passed.lost_frames == 1.0
    assert passed.frame_loss_pct == 1.0
    assert passed.max_recovery_s == 2.0
    assert passed.passed is True

    too_many_disconnects = evaluate_soak(
        duration_s=10.0,
        expected_fps=10.0,
        frames_received=100,
        disconnect_count=2,
    )
    assert too_many_disconnects.passed is False

    slow_recovery = evaluate_soak(
        duration_s=10.0,
        expected_fps=10.0,
        frames_received=100,
        disconnect_count=1,
        recovery_times_s=[10.5],
    )
    assert slow_recovery.passed is False

    high_loss = evaluate_soak(
        duration_s=10.0,
        expected_fps=10.0,
        frames_received=97,
        disconnect_count=0,
    )
    assert high_loss.frame_loss_pct == 3.0
    assert high_loss.passed is False

    unrecovered = evaluate_soak(
        duration_s=10.0,
        expected_fps=10.0,
        frames_received=100,
        disconnect_count=1,
        unrecovered_outages=1,
        unrecovered_durations_s=[1.0],
    )
    assert unrecovered.passed is False

    with pytest.raises(BenchmarkError):
        evaluate_soak(
            duration_s=0.0,
            expected_fps=10.0,
            frames_received=0,
            disconnect_count=0,
        )


def test_run_rtsp_soak_counts_disconnect_recovery_and_frame_loss() -> None:
    clock, factory, seen_sources = make_soak_pass_fixture()
    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=2.0,
        expected_fps=7.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=2.0,
        capture_factory=factory,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert seen_sources == [SECRET_URL, SECRET_URL]
    assert result.frames_received == 14
    assert result.expected_frames == 14.0
    assert result.lost_frames == 0.0
    assert result.frame_loss_pct == 0.0
    assert result.disconnect_count == 1
    assert result.recovery_times_s == (0.7,)
    assert result.max_recovery_s == 0.7
    assert result.mean_recovery_s == 0.7
    assert result.connection_failures == 1
    assert result.unrecovered_outages == 0
    assert result.passed is True
    assert clock.sleeps == [0.5]


def test_run_rtsp_soak_counts_hidden_stall_and_records_timeline() -> None:
    """Baca yang mencapai batas waktu adalah putus walau OpenCV memberi frame lama."""

    clock = SoakClock()

    class StalledCapture(SoakCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            if len(self.script) == 1:
                self.clock.now += 5.0
            return super().read()

    captures = [StalledCapture(clock, [True] * 11), SoakCapture(clock, [True] * 500)]
    events: list[str] = []
    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=20.0,
        expected_fps=10.0,
        capture_factory=lambda _: captures.pop(0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        on_event=events.append,
    )
    assert result.disconnect_count == 1
    assert result.recovery_times_s == (5.7,)
    assert [(o.offset_s, o.duration_s, o.recovered) for o in result.outages] == [(1.0, 5.7, True)]
    assert result.frame_loss_pct > 25.0
    assert result.loss_while_connected_pct is not None
    assert result.loss_while_connected_pct < 2.0
    assert events[0] == "frame pertama diterima"
    assert events[1].startswith("mulai putus") and "pulih setelah 5.7 s" in events[2]


def test_run_rtsp_soak_measures_outage_from_first_gap_not_leftover_frames() -> None:
    """Relay yang macet mengeluarkan sisa frame sebelum menutup sambungan."""

    clock = SoakClock()

    class Leftovers(SoakCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            if len(self.script) in {1, 2}:
                self.clock.now += 3.0
            return super().read()

    captures = [Leftovers(clock, [True] * 52), SoakCapture(clock, [True] * 500)]
    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=30.0,
        expected_fps=10.0,
        capture_factory=lambda _: captures.pop(0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert [(o.offset_s, o.duration_s) for o in result.outages] == [(5.0, 6.9)]


def test_run_rtsp_soak_accepts_first_frame_after_slow_open() -> None:
    """Waktu membuka kamera bukan waktu baca; kamera lambat bukan putus."""

    clock = SoakClock()

    def slow_open(_: str) -> SoakCapture:
        clock.now += 6.0
        return SoakCapture(clock, [True] * 500)

    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=20.0,
        expected_fps=10.0,
        capture_factory=slow_open,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert result.disconnect_count == 0
    assert result.connection_failures == 0


def test_waiting_for_the_first_frame_is_not_an_outage() -> None:
    """Webcam 28-12-2026: 13 s menunggu relay sempat tercatat sebagai putus 3,2 s."""

    clock = SoakClock()
    captures = [SoakCapture(clock, [False]), SoakCapture(clock, [True] * 500)]
    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=20.0,
        expected_fps=10.0,
        capture_factory=lambda _: captures.pop(0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert result.outages == ()
    assert result.recovery_times_s == ()
    assert result.max_recovery_s == 0.0
    assert result.first_frame_after_s is not None and result.first_frame_after_s > 0.0
    assert result.received_fps is not None


def test_interrupted_soak_keeps_partial_result_but_never_passes() -> None:
    clock = SoakClock()

    class Interrupted(SoakCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            if self.clock.now >= 600.0:
                raise KeyboardInterrupt
            return super().read()

    events: list[str] = []
    result = run_rtsp_soak(
        SECRET_URL,
        duration_s=3600.0,
        expected_fps=10.0,
        capture_factory=lambda _: Interrupted(clock, [True] * 9000),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        on_event=events.append,
    )
    assert result.completed is False and result.passed is False
    assert result.duration_s == pytest.approx(600.0, abs=0.2)
    assert result.frame_loss_pct < 1.0
    assert any(event.startswith("menit 5:") for event in events)
    assert events[-1] == "dihentikan pada menit 10.0"


def test_default_report_paths_never_reuse_existing_report(tmp_path: Path) -> None:
    first, _ = default_report_paths("vm-node-x1", tanggal="2026-12-27", directory=tmp_path)
    first.write_text("{}", encoding="utf-8")
    second = default_report_paths("vm-node-x1", tanggal="2026-12-27", directory=tmp_path)
    assert [path.name for path in second] == [
        "benchmark-2026-12-27-vm-node-x1-2.json",
        "benchmark-2026-12-27-vm-node-x1-2.md",
    ]


def test_run_rtsp_soak_never_connects_and_validation() -> None:
    clock = SoakClock()
    closed = ClosedCapture()
    result = run_rtsp_soak(
        "rtsp://kamera.contoh/stream",
        duration_s=1.0,
        expected_fps=10.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=1.0,
        capture_factory=lambda _: closed,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert result.frames_received == 0
    assert result.disconnect_count == 1
    assert result.unrecovered_outages == 1
    assert result.connection_failures == 2
    assert result.passed is False
    assert closed.releases == 2

    with pytest.raises(BenchmarkError):
        run_rtsp_soak(
            "data/video-sintetis.mp4",
            duration_s=1.0,
            expected_fps=10.0,
            capture_factory=lambda _: closed,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
    with pytest.raises(BenchmarkError):
        run_rtsp_soak(
            "rtsp://kamera.contoh/stream",
            duration_s=1.0,
            expected_fps=10.0,
            reconnect_initial_s=1.0,
            reconnect_max_s=0.5,
            capture_factory=lambda _: closed,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )


def test_run_soak_benchmark_report_sanitizes_and_renders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLASSGATE_RTSP_URL", SECRET_URL)
    clock, factory, seen_sources = make_soak_pass_fixture()
    report = run_soak_benchmark(
        source="env:CLASSGATE_RTSP_URL",
        label=LABEL_INTERNAL,
        machine="vm-node-x1",
        duration_s=2.0,
        expected_fps=7.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=2.0,
        capture_factory=factory,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        vcpu_count=2,
        generated_at="2026-12-22T03:04:05+00:00",
        tanggal="2026-12-22",
    )
    assert seen_sources == [SECRET_URL, SECRET_URL]
    assert report.mode == "rtsp-soak"
    assert report.source_kind == "rtsp"
    assert report.source == SAFE_URL
    assert report.machine == "vm-node-x1"
    assert report.decode == {}
    assert report.detectors == {}
    assert report.recognizers == {}
    assert report.pad is None
    assert report.soak is not None and report.soak.passed is True
    assert report.warnings == ()

    payload = report_to_dict(report)
    dumped = json.dumps(payload)
    assert "rahasia" not in dumped
    assert "palsu" not in dumped
    assert "token" not in dumped
    assert payload["rtsp_soak"]["passed"] is True
    assert payload["rtsp_soak"]["disconnect_count"] == 1
    assert payload["rtsp_soak"]["max_recovery_s"] == 0.7
    text = render_markdown(report)
    assert "## 5. Mode `rtsp-soak`" in text
    assert "LULUS ambang" in text
    assert "rahasia" not in text
    assert "palsu" not in text

    clock_fail = SoakClock()
    failed = run_soak_benchmark(
        source="rtsp://kamera.contoh/stream",
        label=LABEL_INTERNAL,
        machine="vm-node-x1",
        duration_s=1.0,
        expected_fps=10.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=1.0,
        capture_factory=lambda _: ClosedCapture(),
        monotonic=clock_fail.monotonic,
        sleep=clock_fail.sleep,
        vcpu_count=2,
        generated_at="2026-12-22T03:04:05+00:00",
        tanggal="2026-12-22",
    )
    assert failed.soak is not None and failed.soak.passed is False
    assert any("belum memenuhi ambang" in warning for warning in failed.warnings)
    failed_md = render_markdown(failed)
    assert "BELUM LULUS ambang" in failed_md


def test_report_files_markdown_and_default_paths(tmp_path: Path) -> None:
    report = make_full_report()
    json_path = tmp_path / "reports" / "benchmark-2026-12-22-laptop-internal.json"
    md_path = json_path.with_suffix(".md")
    assert write_report_json(report, json_path) == json_path
    assert write_report_markdown(report, md_path) == md_path

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["label"] == "internal"
    assert payload["machine"] == "laptop-internal"
    assert payload["tanggal"] == "2026-12-22"
    assert payload["verification"] == "belum"
    assert set(payload["decode"]) == {"720p", "1080p"}

    text = md_path.read_text(encoding="utf-8")
    for expected in (
        "# Laporan Benchmark Pipeline (SC-01)",
        "Label: internal",
        "bukan laporan PC TU",
        "## 1. Decode 720p vs 1080p",
        "## 2. Detektor wajah (G-1)",
        "## 3. Pengenal wajah (G-2)",
        "## 4. PAD pasif (G-3)",
        "## 5. Mode `rtsp-soak`",
        "Verifikasi manusia",
        "Belum — isi setelah operator memeriksa mesin, perintah, dan laporan.",
    ):
        assert expected in text

    default_json, default_md = default_report_paths(
        "vm-node-x1",
        tanggal="2026-12-22",
        directory=tmp_path,
    )
    assert default_json == tmp_path / "benchmark-2026-12-22-vm-node-x1.json"
    assert default_md == tmp_path / "benchmark-2026-12-22-vm-node-x1.md"

    slug_json, _ = default_report_paths(
        "Laptop-01 (internal)!",
        tanggal="2026-12-22",
        directory=tmp_path,
    )
    assert slug_json.name == "benchmark-2026-12-22-laptop-01-internal.json"

    with pytest.raises(BenchmarkError):
        default_report_paths("vm-node-x1", tanggal="22-12-2026", directory=tmp_path)
    with pytest.raises(BenchmarkError):
        validate_label("publik")

    pc_report = build_report(
        label=LABEL_PC_TU,
        machine="pc-tu-sekolah",
        mode="full",
        source_kind="file",
        source="file:sintetis.mp4",
        environment=collect_environment(vcpu_count=4),
        parameters={},
        generated_at="2026-12-22T00:00:00+00:00",
        tanggal="2026-12-22",
    )
    pc_md = render_markdown(pc_report)
    assert "Label: pc-tu" in pc_md
    assert "`vm-node-x1`" in pc_md

    with pytest.raises(BenchmarkError):
        build_report(
            label=LABEL_INTERNAL,
            machine="laptop-internal",
            mode="rtsp-soak",
            source_kind="rtsp",
            source=SAFE_URL,
            environment={},
            parameters={},
        )


def test_cli_full_from_synthetic_video_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    video = tmp_path / "video-sintetis.avi"
    make_synthetic_video(video, frames=8, size=(160, 120))
    out_dir = tmp_path / "reports"

    exit_code = benchmark_cli.main(
        [
            "--source",
            str(video),
            "--machine",
            "laptop-internal",
            "--label",
            "internal",
            "--tanggal",
            "2026-12-22",
            "--decode-frames",
            "3",
            "--warmup",
            "1",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    json_path = out_dir / "benchmark-2026-12-22-laptop-internal.json"
    md_path = json_path.with_suffix(".md")
    assert json_path.is_file()
    assert md_path.is_file()

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["mode"] == "full"
    assert payload["source"] == {"kind": "file", "sanitized": "file:video-sintetis.avi"}
    assert payload["decode"]["720p"]["status"] == "ok"
    assert payload["decode"]["720p"]["latency"]["count"] == 3
    assert payload["decode"]["1080p"]["status"] == "ok"
    assert payload["decode"]["1080p"]["input"]["target_width"] == 1920
    assert payload["detectors"]["yunet"]["status"] == "skipped"
    assert payload["verification"] == "belum"

    captured = capsys.readouterr()
    assert "Decode 720p: median" in captured.out
    assert "Verifikasi manusia: belum" in captured.out
    assert "JSON:" in captured.out
    assert "Markdown:" in captured.out


def test_cli_error_does_not_leak_env_value(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = benchmark_cli.main(
        [
            "--source",
            "env:CLASSGATE_RTSP_TIDAK_ADA",
            "--machine",
            "laptop-internal",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "CLASSGATE_RTSP_TIDAK_ADA" in captured.err
    assert list(tmp_path.iterdir()) == []


def test_cli_soak_mode_writes_reports_and_require_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock, factory, _ = make_soak_pass_fixture()
    passing = run_soak_benchmark(
        source=SECRET_URL,
        label=LABEL_INTERNAL,
        machine="vm-node-x1",
        duration_s=2.0,
        expected_fps=7.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=2.0,
        capture_factory=factory,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        vcpu_count=2,
        generated_at="2026-12-22T03:04:05+00:00",
        tanggal="2026-12-22",
    )
    recorded: dict[str, Any] = {}

    def fake_run_soak(**kwargs: Any) -> BenchmarkReport:
        recorded.update(kwargs)
        return passing

    monkeypatch.setattr(benchmark_cli, "run_soak_benchmark", fake_run_soak)
    out_dir = tmp_path / "pass"
    exit_code = benchmark_cli.main(
        [
            "--mode",
            "rtsp-soak",
            "--source",
            SECRET_URL,
            "--machine",
            "vm-node-x1",
            "--label",
            "internal",
            "--tanggal",
            "2026-12-22",
            "--duration-s",
            "2",
            "--expected-fps",
            "7",
            "--out-dir",
            str(out_dir),
            "--require-pass",
        ]
    )
    assert exit_code == 0
    assert recorded["source"] == SECRET_URL
    assert recorded["duration_s"] == 2.0
    assert recorded["expected_fps"] == 7.0
    assert recorded["machine"] == "vm-node-x1"
    assert recorded["label"] == "internal"
    json_path = out_dir / "benchmark-2026-12-22-vm-node-x1.json"
    md_path = json_path.with_suffix(".md")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["mode"] == "rtsp-soak"
    assert payload["source"] == {"kind": "rtsp", "sanitized": SAFE_URL}
    assert payload["rtsp_soak"]["passed"] is True
    assert "LULUS ambang" in md_path.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    assert "Soak: putus 1" in captured.out
    assert "rahasia" not in captured.out
    assert "palsu" not in captured.out
    assert "token" not in captured.out

    clock_fail = SoakClock()
    failing = run_soak_benchmark(
        source=SAFE_URL,
        label=LABEL_INTERNAL,
        machine="vm-node-x1",
        duration_s=1.0,
        expected_fps=10.0,
        reconnect_initial_s=0.5,
        reconnect_max_s=1.0,
        capture_factory=lambda _: ClosedCapture(),
        monotonic=clock_fail.monotonic,
        sleep=clock_fail.sleep,
        vcpu_count=2,
        generated_at="2026-12-22T03:04:05+00:00",
        tanggal="2026-12-22",
    )
    monkeypatch.setattr(benchmark_cli, "run_soak_benchmark", lambda **_: failing)
    fail_dir = tmp_path / "fail"
    fail_code = benchmark_cli.main(
        [
            "--mode",
            "rtsp-soak",
            "--source",
            SAFE_URL,
            "--machine",
            "vm-node-x1",
            "--tanggal",
            "2026-12-22",
            "--duration-s",
            "1",
            "--out-dir",
            str(fail_dir),
            "--require-pass",
        ]
    )
    assert fail_code == 2
    failed_payload = json.loads(
        (fail_dir / "benchmark-2026-12-22-vm-node-x1.json").read_text(encoding="utf-8")
    )
    assert failed_payload["rtsp_soak"]["passed"] is False
    fail_out = capsys.readouterr().out
    assert "lulus ambang: tidak" in fail_out
    assert "Verifikasi manusia: belum" in fail_out


def test_cli_soak_rejects_non_rtsp_source(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = benchmark_cli.main(
        [
            "--mode",
            "rtsp-soak",
            "--source",
            str(tmp_path / "video-sintetis.mp4"),
            "--machine",
            "vm-node-x1",
            "--out-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert exit_code == 2
    assert "URL RTSP" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()
