"""Uji ByteTrack dan GateLine (SC-06) dengan lintasan sintetis.

Data rekaman SC-02 belum tersedia; TC-04 dan skenario dua orang diuji dengan
kotak wajah sintetis yang deterministik (tanpa citra wajah/data siswa asli).
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pytest
from classgate_common.timeutil import parse_timestamp
from classgate_node.interfaces import FaceBox
from classgate_node.vision.tracker import (
    ByteTracker,
    Detection,
    GateCrossing,
    GateLine,
    GateSide,
    Track,
    Tracker,
    TrackState,
)

TS = "2026-12-16T08:00:00.000+07:00"


def face_box(
    cx: float,
    cy: float,
    width: float = 50.0,
    height: float = 60.0,
    score: float = 0.9,
) -> FaceBox:
    """Kotak wajah sintetis berpusat di (cx, cy)."""

    return FaceBox(
        x=float(cx - width / 2.0),
        y=float(cy - height / 2.0),
        w=width,
        h=height,
        score=score,
        landmarks=(),
    )


def test_byte_tracker_keeps_id_across_frames_and_short_occlusion() -> None:
    """ID bertahan untuk gerakan halus dan oklusi singkat di bawah max_age_s."""

    tracker = ByteTracker(max_age_s=1.0)
    step = 1.0 / tracker.frame_rate

    first = tracker.update([face_box(100, 100)], ts=0.0)
    assert len(first) == 1
    track = first[0]
    assert track.track_id == 1
    assert track.state == TrackState.TRACKED
    assert track.age == 1
    assert track.hits == 1
    assert track.missed == 0
    assert track.first_ts == pytest.approx(0.0)
    assert track.last_ts == pytest.approx(0.0)
    assert track.center == pytest.approx((100.0, 100.0), abs=0.5)
    assert track.box == pytest.approx((75.0, 70.0, 50.0, 60.0), abs=0.5)
    assert track.xyxy == pytest.approx((75.0, 70.0, 125.0, 130.0), abs=0.5)

    second = tracker.update([face_box(104, 101)], ts=step)
    assert len(second) == 1
    assert second[0].track_id == 1
    assert second[0].age == 2
    assert second[0].hits == 2
    assert second[0].center == pytest.approx((104.0, 101.0), abs=2.0)
    assert second[0].last_ts == pytest.approx(step)

    # Satu frame kosong (oklusi singkat): lintasan menjadi LOST, bukan output.
    assert tracker.update([], ts=2 * step) == []
    assert tracker.live_track_count == 1

    # Muncul lagi sebelum max_age_s: ID sama dipakai kembali.
    revived = tracker.update([face_box(112, 102)], ts=3 * step)
    assert [track.track_id for track in revived] == [1]
    assert revived[0].state == TrackState.TRACKED
    assert revived[0].missed == 0
    assert revived[0].hits == 3
    assert revived[0].last_ts == pytest.approx(3 * step)

    # Lewati max_age_s: lintasan LOST dibuang; deteksi berikutnya dapat ID baru.
    assert tracker.update([], ts=3 * step + 0.4) == []
    assert tracker.live_track_count == 1
    assert tracker.update([], ts=3 * step + 1.2) == []
    assert tracker.live_track_count == 0
    fresh = tracker.update([face_box(150, 100)], ts=3 * step + 1.3)
    assert [track.track_id for track in fresh] == [2]
    assert tracker.next_track_id == 3


def test_byte_tracker_low_score_second_association_keeps_id() -> None:
    """Deteksi skor rendah mempertahankan lintasan aktif; skor sangat rendah diabaikan."""

    tracker = ByteTracker(track_thresh=0.5, low_thresh=0.1, max_age_s=1.0)
    step = 1.0 / tracker.frame_rate

    high = tracker.update([face_box(200, 200, score=0.9)], ts=0.0)
    assert [track.track_id for track in high] == [1]

    low = tracker.update([face_box(202, 200, score=0.3)], ts=step)
    assert [track.track_id for track in low] == [1]
    assert low[0].score == pytest.approx(0.3)
    assert low[0].missed == 0
    assert len(low) == 1

    high_again = tracker.update([face_box(204, 200, score=0.9)], ts=2 * step)
    assert [track.track_id for track in high_again] == [1]
    assert high_again[0].hits == 3

    # Skor di bawah low_thresh tidak dipakai pada asosiasi kedua.
    assert tracker.update([face_box(206, 200, score=0.05)], ts=3 * step) == []
    recovered = tracker.update([face_box(208, 200, score=0.9)], ts=4 * step)
    assert [track.track_id for track in recovered] == [1]


def test_byte_tracker_association_independent_of_detection_order() -> None:
    """Urutan detektor tidak mengubah ID: asosiasi memakai posisi/IoU."""

    tracker = ByteTracker()
    step = 1.0 / tracker.frame_rate
    left = face_box(100, 120)
    right = face_box(400, 120)

    first = tracker.update([right, left], ts=0.0)
    assert [track.track_id for track in first] == [1, 2]
    # Track ID 1 adalah kotak kiri karena diurutkan berdasarkan ID hasil
    # pembuatan dari daftar masukan; berikutnya posisi yang menentukan pasangan.
    ids_by_side_first = {
        "left": min(first, key=lambda track: abs(track.center[0] - 100)).track_id,
        "right": max(first, key=lambda track: abs(track.center[0] - 100)).track_id,
    }
    assert ids_by_side_first["left"] != ids_by_side_first["right"]

    second = tracker.update(
        [face_box(104, 120), face_box(396, 120)],
        ts=step,
    )
    ids_by_side_second = {
        "left": min(second, key=lambda track: abs(track.center[0] - 104)).track_id,
        "right": max(second, key=lambda track: abs(track.center[0] - 104)).track_id,
    }
    assert ids_by_side_second == ids_by_side_first
    assert [track.track_id for track in second] == sorted(ids_by_side_first.values())


def test_byte_tracker_accepts_detection_and_validates_inputs() -> None:
    """FaceBox/Detection diterima; parameter, deteksi, dan waktu tidak valid ditolak."""

    assert Tracker is ByteTracker
    detection = Detection(x=10.0, y=20.0, w=30.0, h=40.0, score=0.8)
    assert detection.center == pytest.approx((25.0, 40.0))

    tracker = ByteTracker()
    iso = tracker.update([detection], ts=TS)
    assert [track.track_id for track in iso] == [1]
    assert iso[0].last_ts == pytest.approx(parse_timestamp(TS).timestamp())
    # Timestamp sama boleh (tidak mundur).
    assert len(tracker.update([face_box(30, 40)], ts=TS)) == 1
    with pytest.raises(ValueError):
        tracker.update([face_box(30, 40)], ts="2026-12-16T07:00:00.000+07:00")

    from_params = ByteTracker.from_parameters(
        {"proc_fps": 15, "track_max_age_s": 0.5},
        track_thresh=0.7,
    )
    assert from_params.frame_rate == pytest.approx(15.0)
    assert from_params.max_age_s == pytest.approx(0.5)
    assert from_params.track_thresh == pytest.approx(0.7)
    defaults = ByteTracker.from_parameters({})
    assert defaults.frame_rate == pytest.approx(12.0)
    assert defaults.max_age_s == pytest.approx(1.0)

    with pytest.raises(TypeError):
        ByteTracker.from_parameters([])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ByteTracker.from_parameters({"proc_fps": 0})
    with pytest.raises(ValueError):
        ByteTracker.from_parameters({"track_max_age_s": -1})
    with pytest.raises(ValueError):
        ByteTracker.from_parameters({"proc_fps": True})

    with pytest.raises(ValueError):
        ByteTracker(track_thresh=1.2)
    with pytest.raises(ValueError):
        ByteTracker(low_thresh=0.6, track_thresh=0.5)
    with pytest.raises(ValueError):
        ByteTracker(match_thresh=-0.1)
    with pytest.raises(ValueError):
        ByteTracker(second_match_thresh=1.5)
    with pytest.raises(ValueError):
        ByteTracker(max_age_s=-0.1)
    with pytest.raises(ValueError):
        ByteTracker(max_age_s=float("nan"))
    with pytest.raises(ValueError):
        ByteTracker(frame_rate=0)

    with pytest.raises(ValueError):
        Detection(x=0, y=0, w=0, h=10, score=0.5)
    with pytest.raises(ValueError):
        Detection(x=0, y=0, w=10, h=10, score=1.5)
    with pytest.raises(ValueError):
        Detection(x=float("nan"), y=0, w=10, h=10, score=0.5)
    with pytest.raises(ValueError):
        Detection(x=True, y=0, w=10, h=10, score=0.5)  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        ByteTracker().update("bukan-urutan")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ByteTracker().update([object()])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        ByteTracker().update([face_box(10, 10, score=1.5)])
    with pytest.raises(ValueError):
        ByteTracker().update([face_box(10, 10)], ts=float("nan"))
    with pytest.raises(TypeError):
        ByteTracker().update([face_box(10, 10)], ts=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ByteTracker().update([face_box(10, 10)], ts="bukan-waktu")


def test_two_people_crossing_paths_do_not_swap_ids() -> None:
    """Dua orang berjalan silang berdekatan: ID tidak tertukar sepanjang lintasan."""

    tracker = ByteTracker(max_age_s=1.0)
    step = 1.0 / tracker.frame_rate
    assignments: dict[int, set[str]] = defaultdict(set)

    for index in range(56):
        cx_a = 100.0 + 8.0 * index
        cx_b = 540.0 - 8.0 * index
        center_a = (cx_a, 140.0)
        center_b = (cx_b, 180.0)
        detections = [
            face_box(*center_a, width=50, height=50),
            face_box(*center_b, width=50, height=50),
        ]
        if index % 2 == 1:
            detections.reverse()
        tracks = tracker.update(detections, ts=index * step)

        assert len(tracks) == 2
        assert len({track.track_id for track in tracks}) == 2
        assert [track.track_id for track in tracks] == sorted(track.track_id for track in tracks)
        for track in tracks:
            distance_a = np.hypot(track.center[0] - center_a[0], track.center[1] - center_a[1])
            distance_b = np.hypot(track.center[0] - center_b[0], track.center[1] - center_b[1])
            person = "A" if distance_a < distance_b else "B"
            assert min(distance_a, distance_b) < 8.0
            assignments[track.track_id].add(person)

    assert len(assignments) == 2
    assert all(len(people) == 1 for people in assignments.values())
    assert {next(iter(people)) for people in assignments.values()} == {"A", "B"}


def test_entry_and_exit_two_people_tc04_synthetic() -> None:
    """TC-04 sintetis: satu orang masuk dan satu keluar; hanya lintasan masuk dihitung.

    Gate line horizontal di y=220, arah masuk atas_ke_bawah. Kedua lintasan
    diumpankan ke ByteTracker + GateLine; ID tidak tertukar dan lintasan keluar
    tidak pernah menghasilkan `GateCrossing`.
    """

    tracker = ByteTracker(max_age_s=1.0)
    gate = GateLine(
        [[0, 220], [640, 220]],
        "atas_ke_bawah",
        gate_hysteresis_px=10,
    )
    step = 1.0 / tracker.frame_rate
    crossings: list[GateCrossing] = []
    seen_ids: list[set[int]] = []
    ids_by_name: dict[str, int] = {}
    enter_side_history: list[GateSide] = []

    for index in range(60):
        fraction = index / 59.0
        enter_center = (200.0, 40.0 + 360.0 * fraction)
        exit_center = (300.0, 400.0 - 360.0 * fraction)
        detections = [face_box(*enter_center), face_box(*exit_center)]
        tracks = tracker.update(detections, ts=index * step)
        assert len(tracks) == 2

        enter_track = min(tracks, key=lambda track: abs(track.center[0] - 200.0))
        exit_track = min(tracks, key=lambda track: abs(track.center[0] - 300.0))
        assert enter_track.track_id != exit_track.track_id
        if not ids_by_name:
            ids_by_name = {"masuk": enter_track.track_id, "keluar": exit_track.track_id}
        else:
            assert enter_track.track_id == ids_by_name["masuk"]
            assert exit_track.track_id == ids_by_name["keluar"]
        seen_ids.append({track.track_id for track in tracks})

        for track in tracks:
            crossing = gate.update(track, frame_index=index)
            if crossing is not None:
                crossings.append(crossing)
        enter_side_history.append(gate.side_of(ids_by_name["masuk"]))

    assert all(ids == {ids_by_name["masuk"], ids_by_name["keluar"]} for ids in seen_ids)
    assert len(crossings) == 1
    crossing = crossings[0]
    assert crossing.track_id == ids_by_name["masuk"]
    assert crossing.direction == "masuk"
    assert crossing.signed_distance >= 10.0
    assert crossing.ts is not None
    assert crossing.frame_index is not None
    assert 28 <= crossing.frame_index <= 36
    assert crossing.point[1] >= 230.0
    assert not any(item.track_id == ids_by_name["keluar"] for item in crossings)
    assert gate.side_of(ids_by_name["masuk"]) == GateSide.INSIDE
    assert gate.side_of(ids_by_name["keluar"]) == GateSide.OUTSIDE
    assert GateSide.OUTSIDE in enter_side_history[:2]
    assert GateSide.INSIDE in enter_side_history[-2:]


def test_gate_line_hysteresis_prevents_jitter_false_entry() -> None:
    """Histeresis: pita ±10 px tidak memicu masuk bolak-balik karena goyangan."""

    gate = GateLine(
        [[0, 100], [200, 100]],
        "atas_ke_bawah",
        gate_hysteresis_px=10,
    )
    assert gate.signed_distance((50, 80)) == pytest.approx(-20.0)
    assert gate.signed_distance((50, 120)) == pytest.approx(20.0)

    assert gate.observe(1, (50, 80), ts=0.0) is None
    assert gate.side_of(1) == GateSide.OUTSIDE
    # Masih di pita histeresis: belum dianggap masuk.
    assert gate.observe(1, (50, 95), ts=0.1) is None
    assert gate.observe(1, (50, 105), ts=0.2) is None
    assert gate.side_of(1) == GateSide.OUTSIDE

    crossing = gate.observe(1, (50, 111), ts=1.0, frame_index=3)
    assert crossing is not None
    assert crossing.track_id == 1
    assert crossing.ts == pytest.approx(1.0)
    assert crossing.frame_index == 3
    assert crossing.point == pytest.approx((50.0, 111.0))
    assert crossing.signed_distance == pytest.approx(11.0)
    assert crossing.direction == "masuk"
    assert gate.side_of(1) == GateSide.INSIDE

    # Goyangan di pita setelah masuk tidak mengubah sisi dan tidak memicu event.
    assert gate.observe(1, (50, 105), ts=1.1) is None
    assert gate.observe(1, (50, 95), ts=1.2) is None
    assert gate.side_of(1) == GateSide.INSIDE

    # Keluar harus melewati -histeresis; itu bukan lintasan masuk.
    assert gate.observe(1, (50, 89), ts=2.0) is None
    assert gate.side_of(1) == GateSide.OUTSIDE
    assert gate.observe(1, (50, 105), ts=2.1) is None
    assert gate.side_of(1) == GateSide.OUTSIDE
    reentry = gate.observe(1, (50, 111), ts=2.2, frame_index=9)
    assert reentry is not None
    assert reentry.track_id == 1
    assert reentry.frame_index == 9

    # Lintasan yang pertama terlihat di sisi dalam tidak dihitung masuk.
    assert gate.observe(2, (50, 120), ts=0.0) is None
    assert gate.side_of(2) == GateSide.INSIDE
    assert gate.observe(2, (50, 80), ts=0.5) is None
    assert gate.side_of(2) == GateSide.OUTSIDE
    assert gate.observe(2, (50, 120), ts=1.0) is not None


@pytest.mark.parametrize(
    ("arah", "line", "outside", "inside"),
    [
        ("atas_ke_bawah", [[0, 100], [200, 100]], (50, 80), (50, 120)),
        ("bawah_ke_atas", [[0, 100], [200, 100]], (50, 120), (50, 80)),
        ("kiri_ke_kanan", [[100, 0], [100, 200]], (80, 50), (120, 50)),
        ("kanan_ke_kiri", [[100, 0], [100, 200]], (120, 50), (80, 50)),
    ],
)
def test_gate_line_directions_and_profile(
    arah: str,
    line: list[list[int]],
    outside: tuple[float, float],
    inside: tuple[float, float],
) -> None:
    """Arah masuk dari profil menentukan sisi positif, independen urutan titik."""

    profile = {
        "versi": 3,
        "roi": [[0, 0], [200, 0], [200, 200], [0, 200]],
        "gate_line": line,
        "arah_masuk": arah,
        "masker": [],
        "ref_hash": "contoh",
    }
    gate = GateLine.from_profile(profile, gate_hysteresis_px=10)
    assert gate.arah_masuk == arah
    assert gate.hysteresis_px == pytest.approx(10.0)

    assert gate.signed_distance(outside) < 0.0
    assert gate.signed_distance(inside) > 0.0
    assert gate.observe(10, outside) is None
    assert gate.side_of(10) == GateSide.OUTSIDE
    crossing = gate.observe(10, inside)
    assert crossing is not None
    assert crossing.track_id == 10

    reversed_gate = GateLine(list(reversed(line)), arah, gate_hysteresis_px=10)
    assert reversed_gate.signed_distance(outside) < 0.0
    assert reversed_gate.signed_distance(inside) > 0.0
    assert reversed_gate.observe(10, outside) is None
    assert reversed_gate.observe(10, inside) is not None

    same_direction_alias = GateLine(
        np.asarray(line),
        f"  {arah.replace('_', '-').title()}  ",
        gate_hysteresis_px=10,
    )
    assert same_direction_alias.arah_masuk == arah


def test_gate_line_default_hysteresis_and_zero_hysteresis() -> None:
    """Default histeresis 10 px dari SSOT §13; nilai 0 memakai tanda jarak."""

    gate = GateLine([[0, 100], [200, 100]], "atas_ke_bawah")
    assert gate.hysteresis_px == pytest.approx(10.0)
    assert gate.observe(1, (50, 80)) is None
    assert gate.observe(1, (50, 109)) is None
    assert gate.side_of(1) == GateSide.OUTSIDE
    assert gate.observe(1, (50, 110)) is not None

    zero = GateLine([[0, 100], [200, 100]], "atas_ke_bawah", gate_hysteresis_px=0)
    assert zero.observe(1, (50, 99)) is None
    assert zero.observe(1, (50, 100)) is not None
    assert zero.side_of(1) == GateSide.INSIDE
    assert zero.observe(1, (50, 99)) is None
    assert zero.side_of(1) == GateSide.OUTSIDE


def test_gate_line_update_forget_reset_and_validation() -> None:
    """Integrasi Track, lupa status, reset, dan penolakan konfigurasi tidak valid."""

    gate = GateLine([[0, 100], [200, 100]], "atas_ke_bawah", gate_hysteresis_px=10)
    outside = Track(
        track_id=7,
        x=20,
        y=50,
        w=60,
        h=60,
        score=0.9,
        state=TrackState.TRACKED,
        first_ts=0.0,
        last_ts=2.0,
    )
    assert gate.update(outside, frame_index=5) is None
    assert gate.side_of(7) == GateSide.OUTSIDE
    inside = Track(
        track_id=7,
        x=20,
        y=110,
        w=60,
        h=60,
        score=0.9,
        state=TrackState.TRACKED,
        first_ts=0.0,
        last_ts=3.0,
    )
    crossing = gate.update(inside, frame_index=6)
    assert crossing is not None
    assert crossing.track_id == 7
    assert crossing.ts == pytest.approx(3.0)
    assert crossing.frame_index == 6
    assert gate.side_of(7) == GateSide.INSIDE
    gate.forget(7)
    assert gate.side_of(7) == GateSide.UNKNOWN
    gate.observe(8, (50, 120))
    assert gate.side_of(8) == GateSide.INSIDE
    gate.reset()
    assert gate.side_of(8) == GateSide.UNKNOWN

    with pytest.raises(TypeError):
        gate.update(face_box(50, 120))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        gate.forget(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        gate.observe(True, (50, 120))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        gate.observe(1, (50, 120), frame_index=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        gate.observe(1, (50, 120), ts="bukan-waktu")

    bad_lines: list[object] = [
        None,
        [[0, 0]],
        [[0, 0], [0, 0]],
        [[0, 0], [1, float("nan")]],
        [[0, 0], [1, True]],
        "[[0,0],[10,10]]",
    ]
    for bad_line in bad_lines:
        with pytest.raises(ValueError):
            GateLine(bad_line, "atas_ke_bawah")
    with pytest.raises(ValueError):
        GateLine([[0, 0], [10, 0]], "kiri_ke_kanan")
    for bad_direction in ["", "   ", "menyamping", None, 10]:
        with pytest.raises(ValueError):
            GateLine([[0, 0], [10, 0]], bad_direction)  # type: ignore[arg-type]
    for bad_hysteresis in [-1, True, float("nan"), "10"]:
        with pytest.raises(ValueError):
            GateLine(
                [[0, 0], [10, 0]],
                "atas_ke_bawah",
                gate_hysteresis_px=bad_hysteresis,  # type: ignore[arg-type]
            )
    for bad_point in [None, (1,), "1,2", (float("nan"), 1)]:
        with pytest.raises(ValueError):
            gate.signed_distance(bad_point)  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        GateLine.from_profile([])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        GateLine.from_profile({"arah_masuk": "atas_ke_bawah"})
    with pytest.raises(ValueError):
        GateLine.from_profile({"gate_line": [[0, 100], [200, 100]]})
