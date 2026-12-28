"""Uji FrameSource SC-03 tanpa kamera fisik."""

from __future__ import annotations

import re

import numpy as np
import pytest
from classgate_node.vision import source as source_module
from classgate_node.vision.source import OpenCVFrameSource


class FakeClock:
    """Jam monotonic yang maju saat read dan sleep."""

    def __init__(self, step: float = 1 / 30) -> None:
        self.now = 0.0
        self.step = step
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeCapture:
    """Capture palsu dengan antrean frame dan kegagalan yang bisa diatur."""

    def __init__(
        self,
        frames: list[np.ndarray],
        clock: FakeClock,
        *,
        opened: bool = True,
        fail_after: int | None = None,
    ) -> None:
        self.frames = list(frames)
        self.clock = clock
        self.opened = opened
        self.fail_after = fail_after
        self.reads = 0
        self.released = False

    def isOpened(self) -> bool:
        return self.opened

    def read(self) -> tuple[bool, np.ndarray | None]:
        self.clock.advance(self.clock.step)
        if self.fail_after is not None and self.reads >= self.fail_after:
            return False, None
        self.reads += 1
        if not self.frames:
            return False, None
        return True, self.frames.pop(0)

    def release(self) -> None:
        self.released = True


def make_frames(count: int) -> list[np.ndarray]:
    return [np.full((48, 64, 3), value, dtype=np.uint8) for value in range(count)]


def test_frame_source_resize_throttle_and_health() -> None:
    """Resize, batas fps, dropped_before, dan healthy 5 detik."""

    clock = FakeClock()
    capture = FakeCapture(make_frames(8), clock)
    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        proc_fps=12,
        capture_factory=lambda _: capture,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    iterator = source.frames()
    first = next(iterator)
    second = next(iterator)

    assert first.index == 0
    assert second.index == 1
    assert first.image.shape == (24, 32, 3)
    assert first.image.dtype == np.uint8
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+07:00",
        first.ts,
    )
    assert first.dropped_before == 0
    assert second.dropped_before == 2
    assert source.healthy()

    clock.advance(5.1)
    assert not source.healthy()
    source.close()
    assert capture.released


@pytest.mark.parametrize(
    ("camera_fps", "expected"), [(15, 12.0), (20, 12.0), (30, 12.0), (10, 10.0)]
)
def test_throttle_keeps_the_average_rate(camera_fps: int, expected: float) -> None:
    """C100 mengirim 15 fps; batas 12 dulu menghasilkan 7,5 fps dan status DEGRADED."""

    clock = FakeClock()

    class SteadyCapture(FakeCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            clock.advance(1.0 / camera_fps)
            return True, make_frames(1)[0]

    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        proc_fps=12,
        capture_factory=lambda _: SteadyCapture([], clock),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    started, count = clock.monotonic(), 0
    for _ in source.frames():
        count += 1
        if clock.monotonic() - started >= 60.0:
            break
    source.close()
    assert count / 60.0 == pytest.approx(expected, abs=0.2)


def test_source_reconnects_after_disconnect() -> None:
    """Capture yang putus dibuka ulang dengan backoff dan frame lanjut."""

    clock = FakeClock()
    first = FakeCapture(make_frames(1), clock, fail_after=1)
    second = FakeCapture(make_frames(2), clock)
    captures = [first, second]
    opened: list[FakeCapture] = []

    def factory(_: str | int) -> FakeCapture:
        capture = captures[len(opened)]
        opened.append(capture)
        return capture

    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        proc_fps=12,
        reconnect_initial_s=0.5,
        capture_factory=factory,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    iterator = source.frames()
    first_frame = next(iterator)
    second_frame = next(iterator)

    assert first_frame.index == 0
    assert second_frame.index == 1
    assert second_frame.dropped_before == 1
    assert first.released
    assert clock.sleeps == [0.5]
    assert len(opened) == 2
    source.close()


def test_source_treats_timed_out_read_as_disconnect() -> None:
    """Sisa frame dekoder setelah batas baca tidak dikirim sebagai frame baru."""

    clock = FakeClock()

    class Stalled(FakeCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            if self.reads == 1:
                self.clock.advance(source_module.READ_TIMEOUT_S)
            return super().read()

    stalled = Stalled([np.full((48, 64, 3), 200, np.uint8)] * 3, clock)
    fresh = FakeCapture([np.zeros((48, 64, 3), np.uint8)], clock)
    captures = [stalled, fresh]
    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        capture_factory=lambda _: captures.pop(0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    iterator = source.frames()
    assert next(iterator).image.max() == 200
    assert next(iterator).image.max() == 0
    assert stalled.released
    source.close()


def test_file_source_stops_at_eof() -> None:
    """Berkas video berhenti di EOF tanpa reconnect berulang."""

    clock = FakeClock()
    capture = FakeCapture(make_frames(2), clock)
    source = OpenCVFrameSource(
        "video-kelas.mp4",
        proc_width=32,
        proc_height=24,
        proc_fps=60,
        capture_factory=lambda _: capture,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    frames = list(source.frames())

    assert len(frames) == 2
    assert clock.sleeps == []
    assert capture.released
    assert source.is_file


def test_file_open_failure_and_invalid_parameters() -> None:
    """Berkas yang gagal dibuka melempar galat; parameter divalidasi."""

    clock = FakeClock()
    capture = FakeCapture([], clock, opened=False)
    source = OpenCVFrameSource(
        "hilang.mp4",
        capture_factory=lambda _: capture,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    with pytest.raises(FileNotFoundError):
        next(source.frames())
    assert capture.released

    with pytest.raises(ValueError):
        OpenCVFrameSource("x.mp4", proc_width=0)
    with pytest.raises(ValueError):
        OpenCVFrameSource("x.mp4", proc_fps=0)
    with pytest.raises(ValueError):
        OpenCVFrameSource("x.mp4", reconnect_initial_s=2, reconnect_max_s=1)


def test_source_alias_and_fresh_health() -> None:
    """Alias FrameSource tersedia dan sumber belum membaca dianggap tidak sehat."""

    assert source_module.FrameSource is OpenCVFrameSource
    source = OpenCVFrameSource("video.mp4")
    assert not source.healthy()
    assert source.is_file


@pytest.mark.parametrize(("width", "keeps_original"), [(96, True), (32, False)])
def test_original_image_travels_with_the_small_one(width: int, keeps_original: bool) -> None:
    """Deteksi memakai gambar kecil; wajah dipotong dari gambar asli."""

    clock = FakeClock()
    original = np.full((width * 3 // 4, width, 3), 7, dtype=np.uint8)
    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        capture_factory=lambda _: FakeCapture([original], clock),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    frame = next(source.frames())
    source.close()
    assert frame.image.shape == (24, 32, 3)
    assert (frame.full is original) is keeps_original
    assert keeps_original or frame.full is None
