"""Uji HealthMonitor ST-08 dengan jam palsu dan citra sintetis."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from classgate_common.enums import StatusKamera
from classgate_node.fakes import FakeEmitter
from classgate_node.health import HealthMonitor, HealthSettings
from classgate_node.interfaces import Frame
from classgate_node.pqt.profile import edge_signature, edge_signature_hex

# Ambang khusus citra sintetis di uji ini, bukan nilai kalibrasi lapangan.
DARK = {"occluded_max_mean": 20.0, "occluded_max_std": 5.0}


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def scene(shift: int = 0) -> np.ndarray:
    """Ruang kelas sintetis: pintu, jendela, dan papan tulis."""

    image = np.full((360, 640, 3), 150, dtype=np.uint8)
    for x, y, w, h, shade in (
        (60, 80, 110, 270, 60),
        (260, 60, 140, 90, 230),
        (460, 100, 130, 150, 90),
    ):
        cv2.rectangle(image, (x + shift, y), (x + shift + w, y + h), (shade,) * 3, -1)
    return image


class Rig:
    def __init__(self, **settings: object) -> None:
        self.clock = Clock()
        self.emitter = FakeEmitter()
        self.monitor = HealthMonitor(
            self.emitter, HealthSettings(**settings), monotonic=self.clock, skew_ms=lambda: 12.0
        )

    def play(self, image: np.ndarray | None, seconds: int, fps: int = 10) -> None:
        for _ in range(seconds):
            for index in range(fps):
                if image is not None:
                    self.monitor.observe(Frame(image, "", index, 0))
                self.clock.now += 1 / fps
            self.monitor.tick()

    def statuses(self) -> list[str]:
        return [item["status"] for kind, item in self.emitter.events if kind == "CAMERA_STATUS"]

    def seconds_until(self, image: np.ndarray, status: StatusKamera, limit: int) -> int:
        for second in range(1, limit + 1):
            self.play(image, 1)
            if self.monitor.status is status:
                return second
        raise AssertionError(f"{status} tidak tercapai dalam {limit} s: {self.statuses()}")


def test_healthy_camera_and_heartbeat() -> None:
    rig = Rig()
    rig.play(scene(), 185)
    assert rig.statuses() == ["OK"]
    beats = [item for kind, item in rig.emitter.events if kind == "HEARTBEAT"]
    assert len(beats) == 3
    assert beats[-1]["fps"] == pytest.approx(10, abs=0.2)
    assert beats[-1]["skew_ms"] == 12.0
    assert beats[-1]["disk_free_mb"] > 0


def test_down_within_10_seconds_then_recovers_without_degraded_blip() -> None:
    rig = Rig()
    rig.play(scene(), 70)
    rig.play(None, 10)
    assert rig.statuses() == ["OK", "DOWN"]
    rig.play(scene(), 90)
    assert rig.statuses() == ["OK", "DOWN", "OK"]


def test_camera_never_connected_is_down() -> None:
    rig = Rig()
    rig.play(None, 10)
    assert rig.statuses() == ["DOWN"]


def test_covered_lens_is_occluded_within_60_seconds() -> None:
    """TC-16 bagian lensa tertutup, versi sintetis."""

    rig = Rig(**DARK)
    rig.play(scene(), 20)
    covered = np.random.default_rng(3).integers(0, 6, (360, 640, 3), dtype=np.uint8)
    assert rig.seconds_until(covered, StatusKamera.OCCLUDED, 60) <= 60
    rig.play(scene(), 2)
    assert rig.statuses() == ["OK", "OCCLUDED", "OK"]


def test_short_darkness_is_ignored() -> None:
    rig = Rig(**DARK)
    rig.play(scene(), 20)
    rig.play(np.zeros((360, 640, 3), dtype=np.uint8), 20)
    rig.play(scene(), 20)
    assert rig.statuses() == ["OK"]


@pytest.mark.parametrize("offset", [0, 1, 30, 59])
def test_shifted_camera_is_moved_within_120_seconds(offset: int) -> None:
    """TC-16 bagian kamera digeser, versi sintetis."""

    reference = edge_signature_hex(edge_signature(scene()))
    rig = Rig(edge_reference_hex=reference, moved_min_similarity=0.5)
    rig.play(scene(), 61 + offset)
    assert rig.statuses() == ["OK"]
    assert rig.seconds_until(scene(shift=90), StatusKamera.MOVED, 121) <= 120
    rig.monitor.configure(HealthSettings())
    rig.play(scene(shift=90), 1)
    assert rig.statuses()[-1] == "OK"


def test_person_at_door_once_is_not_moved() -> None:
    reference = edge_signature_hex(edge_signature(scene()))
    rig = Rig(edge_reference_hex=reference, moved_min_similarity=0.5)
    rig.play(scene(), 30)
    rig.play(scene(shift=90), 45)
    rig.play(scene(), 90)
    assert rig.statuses() == ["OK"]


def test_late_pictures_are_degraded_for_a_minute() -> None:
    """Fps masih wajar, tetapi sumber menandai gambarnya terlambat."""

    rig = Rig()
    rig.play(scene(), 70)
    rig.monitor.observe(Frame(scene(), "", 0, 0, late=True))
    rig.play(scene(), 50)
    assert rig.monitor.status is StatusKamera.DEGRADED
    rig.play(scene(), 15)
    assert rig.statuses() == ["OK", "DEGRADED", "OK"]


def test_low_fps_is_degraded_after_60_seconds() -> None:
    rig = Rig()
    rig.play(scene(), 59, fps=5)
    assert rig.statuses() == ["OK"]
    rig.play(scene(), 3, fps=5)
    assert rig.statuses() == ["OK", "DEGRADED"]
    rig.play(scene(), 60, fps=12)
    assert rig.statuses() == ["OK", "DEGRADED", "OK"]
