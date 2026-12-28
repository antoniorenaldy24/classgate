"""Uji LagMeter dan sambung ulang saat gambar terlambat."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from classgate_node.vision.lag import LagMeter
from classgate_node.vision.source import OpenCVFrameSource


def late_after(
    rate: float, seconds: int, *, jitter: float = 0.0, drift: float = 0.0
) -> float | None:
    """Detik pertama dinyatakan terlambat bila video hanya maju ``rate`` kali waktu nyata."""

    meter = LagMeter()
    for index in range(1, seconds * 15):
        now = index / 15
        early = jitter if index % 15 == 0 else 0.0
        if meter.update(1000 + now * (1 + drift), now * rate + early + 5):
            return now
    return None


def test_healthy_stream_is_never_late() -> None:
    """Loncatan cap waktu C100 0,9 s dan selisih laju jam 500 ppm selama satu jam."""

    assert late_after(1.0, 3600, jitter=0.9, drift=0.0005) is None


@pytest.mark.parametrize(("rate", "limit"), [(0.8, 15), (0.65, 12), (0.95, 40)])
def test_slow_network_is_noticed(rate: float, limit: int) -> None:
    moment = late_after(rate, 120)
    assert moment is not None and moment <= limit


def test_short_stall_that_catches_up_is_not_late() -> None:
    meter = LagMeter()
    results = [meter.update(100 + i / 15, 5 + i / 15) for i in range(300)]
    results += [meter.update(124 + i / 60, 25 + i / 15) for i in range(80)]
    results += [meter.update(125.4 + i / 15, 30.4 + i / 15) for i in range(300)]
    assert not any(results)


def test_source_without_timestamps_is_left_alone() -> None:
    meter = LagMeter()
    assert not any(meter.update(float(i), 0.0) for i in range(100))


def test_late_stream_is_marked_then_reopened() -> None:
    clock = [0.0]
    opened: list[SlowCapture] = []

    class SlowCapture:
        def __init__(self) -> None:
            self.position, self.released = 5.0, False
            self.rate = 0.7 if not opened else 1.0
            opened.append(self)

        def isOpened(self) -> bool:
            return True

        def read(self) -> tuple[bool, np.ndarray]:
            clock[0] += 1 / 15
            self.position += self.rate / 15
            return True, np.zeros((48, 64, 3), dtype=np.uint8)

        def get(self, prop: int) -> float:
            assert prop == cv2.CAP_PROP_POS_MSEC
            return self.position * 1000

        def release(self) -> None:
            self.released = True

    source = OpenCVFrameSource(
        "rtsp://kamera/x",
        proc_width=32,
        proc_height=24,
        capture_factory=lambda _: SlowCapture(),
        monotonic=lambda: clock[0],
    )
    late = 0
    for frame in source.frames():
        late += frame.late
        if clock[0] >= 60:
            break
    source.close()
    assert late == 1
    assert len(opened) == 2
    assert opened[0].released
