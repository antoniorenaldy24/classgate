"""Uji logika PQT SC-13 dengan observasi sintetis (tanpa data asli).

Semua identitas, waktu, dan angka di sini fiktif. Uji ini memeriksa definisi
S1–S7, metrik, kelayakan kunci profil, perintah node, profil penempatan, dan
jembatan ``labels.csv`` SC-02. Tidak ada citra wajah yang ditulis ke disk.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from classgate_common.timeutil import WIB, format_timestamp
from classgate_node.pqt import (
    COMMAND_PQT_START,
    COMMAND_PQT_STOP,
    MAX_S6_DIFF,
    MAX_S7_APCER,
    MAX_S7_BPCER,
    MIN_CAPTURE_S1,
    MIN_CAPTURE_S2,
    MIN_CAPTURE_S3,
    MIN_CAPTURE_S5_KACAMATA_JILBAB,
    MIN_FACE_WIDTH_P10_PX,
    MIN_S1_TRACKS,
    MIN_S7_ATTACKS,
    SCENARIO_DEFINITIONS,
    SCENARIO_ORDER,
    LockEligibility,
    PadAttempt,
    PqtError,
    PqtEvaluation,
    PqtMode,
    PqtSession,
    Scenario,
    ScenarioResult,
    TrackObservation,
    build_placement_profile,
    build_profile_document,
    build_profile_from_config,
    can_lock_profile,
    edge_signature,
    edge_signature_from_hex,
    edge_signature_hex,
    edge_signature_sha256,
    edge_similarity,
    evaluate_pqt,
    evaluate_scenario,
    lock_eligibility,
    observations_from_sc02,
    parse_pqt_command,
    percentile_linear,
    validate_placement_profile,
    with_profile_status,
)
from classgate_node.vision.decide import DecisionKind, TrackDecision
from classgate_node.vision.pipeline import parse_labels_csv

BASE = datetime(2027, 1, 11, 7, 0, 0, tzinfo=WIB)
REPO_ROOT = Path(__file__).resolve().parents[1]


def ts(seconds: float) -> str:
    return format_timestamp(BASE + timedelta(seconds=seconds))


def track(
    index: int,
    *,
    tercapai: bool = True,
    arah: str = "masuk",
    keputusan: str | None = "DETECTED",
    kondisi: str | None = None,
    width: float | None = 100.0,
    salah_identitas: bool = False,
    dicatat: bool | None = None,
) -> TrackObservation:
    return TrackObservation(
        tercapai=tercapai,
        waktu=ts(index),
        track_id=index,
        arah=arah,
        lebar_wajah_px=width if tercapai else None,
        latensi_keputusan_s=1.0 if tercapai else None,
        kondisi=kondisi,
        keputusan=keputusan,
        prediksi=f"sis-{index:04d}" if keputusan == "DETECTED" else None,
        identitas_label=f"R{index:02d}",
        terdaftar=True,
        salah_identitas=salah_identitas,
        dicatat=dicatat,
    )


def failed_track(index: int, *, kondisi: str | None = None) -> TrackObservation:
    return track(
        index,
        tercapai=False,
        keputusan="T1_QUALITY",
        kondisi=kondisi,
    )


def exit_track(index: int, *, dicatat: bool = False) -> TrackObservation:
    return TrackObservation(
        tercapai=False,
        waktu=ts(index),
        track_id=index,
        arah="keluar",
        keputusan="DETECTED" if dicatat else None,
        prediksi=f"sis-{index:04d}" if dicatat else None,
        identitas_label=f"R{index:02d}",
        terdaftar=True,
        dicatat=dicatat,
    )


def scenario_result(
    scenario: Scenario,
    *,
    lulus: bool,
    identity_errors: int = 0,
) -> ScenarioResult:
    return ScenarioResult(
        skenario=scenario,
        lulus=lulus,
        cukup_data=True,
        alasan=() if lulus else ("data uji sengaja gagal",),
        salah_identitas=identity_errors,
    )


def eligible_evaluation() -> PqtEvaluation:
    return evaluate_pqt(
        {
            Scenario.S1: scenario_result(Scenario.S1, lulus=True),
            Scenario.S2: scenario_result(Scenario.S2, lulus=True),
            Scenario.S7: scenario_result(Scenario.S7, lulus=True),
        }
    )


def scene_image() -> np.ndarray:
    image = np.zeros((120, 160, 3), dtype=np.uint8)
    image[20:100, 40:120] = 180
    image[30:90, 20:40] = 90
    return image


def test_scenario_registry_matches_c300() -> None:
    assert [scenario.value for scenario in SCENARIO_ORDER] == [
        "S1",
        "S2",
        "S3",
        "S4",
        "S5",
        "S6",
        "S7",
    ]
    assert set(SCENARIO_DEFINITIONS) == set(SCENARIO_ORDER)
    assert [
        scenario.value for scenario in SCENARIO_ORDER if SCENARIO_DEFINITIONS[scenario].wajib_kunci
    ] == ["S1", "S2", "S7"]
    assert MIN_S1_TRACKS == 30
    assert MIN_CAPTURE_S1 == 0.90
    assert MIN_FACE_WIDTH_P10_PX == 80.0
    assert MIN_CAPTURE_S2 == 0.85
    assert MIN_CAPTURE_S3 == 0.85
    assert MIN_CAPTURE_S5_KACAMATA_JILBAB == 0.85
    assert MAX_S6_DIFF == 0.10
    assert MIN_S7_ATTACKS == 40
    assert MAX_S7_APCER == 0.05
    assert MAX_S7_BPCER == 0.05


def test_percentile_linear_matches_numpy_style() -> None:
    assert percentile_linear([], 10) is None
    assert percentile_linear([5.0], 10) == 5.0
    assert percentile_linear([90.0, 91.0, 92.0, 93.0], 10) == pytest.approx(90.3)
    assert percentile_linear([0.0, 10.0], 50) == pytest.approx(5.0)
    with pytest.raises(PqtError):
        percentile_linear([1.0], 101)


def test_s1_normal_pass_then_failures() -> None:
    tracks = [track(index, width=90.0 + index) for index in range(30)]
    tracks.append(exit_track(100))
    result = evaluate_scenario("S1", tracks=tracks)

    assert result.lulus is True
    assert result.cukup_data is True
    assert result.metrik["capture_rate"] == 1.0
    assert result.metrik["lebar_wajah_p10_px"] == pytest.approx(92.9)
    assert result.metrik["catat_saat_keluar"] == 0
    assert result.metrik["latensi_keputusan_rata_rata_s"] == 1.0
    assert result.jumlah_track_masuk == 30
    assert result.jumlah_track_keluar == 1

    recorded = evaluate_scenario("S1", tracks=[*tracks[:-1], exit_track(100, dicatat=True)])
    assert recorded.lulus is False
    assert recorded.metrik["catat_saat_keluar"] == 1
    assert any("catat_saat_keluar" in reason for reason in recorded.alasan)

    low_capture_tracks = [track(index) for index in range(26)]
    low_capture_tracks.extend(failed_track(index) for index in range(26, 30))
    low_capture_tracks.append(exit_track(100))
    low_capture = evaluate_scenario("S1", tracks=low_capture_tracks)
    assert low_capture.lulus is False
    assert any("capture_rate" in reason for reason in low_capture.alasan)

    narrow = [track(index, width=70.0 + index) for index in range(30)]
    narrow.append(exit_track(100))
    narrow_result = evaluate_scenario("S1", tracks=narrow)
    assert narrow_result.lulus is False
    assert any("lebar_wajah_p10_px" in reason for reason in narrow_result.alasan)

    missing_widths = [track(index, width=100.0) for index in range(29)]
    missing_widths.append(track(29, width=None))
    missing_widths.append(exit_track(100))
    missing_result = evaluate_scenario("S1", tracks=missing_widths)
    assert missing_result.lulus is False
    assert missing_result.cukup_data is False
    assert any("lebar_wajah_px belum tersedia" in reason for reason in missing_result.alasan)

    short = [track(index) for index in range(29)]
    short.append(exit_track(100))
    short_result = evaluate_scenario("S1", tracks=short)
    assert short_result.lulus is False
    assert any("jumlah lintasan masuk" in reason for reason in short_result.alasan)

    no_exit = evaluate_scenario("S1", tracks=[track(index) for index in range(30)])
    assert no_exit.lulus is False
    assert any("lintasan keluar" in reason for reason in no_exit.alasan)


def test_s2_capture_and_identity_error() -> None:
    tracks = [track(index) if index < 17 else failed_track(index) for index in range(20)]
    result = evaluate_scenario("S2", tracks=tracks)
    assert result.lulus is True
    assert result.metrik["capture_rate"] == pytest.approx(0.85)
    assert result.metrik["id_tertukar"] == 0

    with_identity_error = list(tracks)
    with_identity_error[0] = replace(tracks[0], salah_identitas=True)
    identity_result = evaluate_scenario("S2", tracks=with_identity_error)
    assert identity_result.lulus is False
    assert identity_result.salah_identitas == 1
    assert any("salah_identitas" in reason for reason in identity_result.alasan)

    low_capture = [track(index) if index < 16 else failed_track(index) for index in range(20)]
    low_result = evaluate_scenario("S2", tracks=low_capture)
    assert low_result.lulus is False
    assert any("capture_rate" in reason for reason in low_result.alasan)

    unregistered_wrong = replace(
        tracks[0],
        identitas_label="GURU01",
        terdaftar=False,
        prediksi="sis-0101",
        salah_identitas=None,
    )
    unregistered_result = evaluate_scenario("S2", tracks=[unregistered_wrong])
    assert unregistered_result.salah_identitas == 1
    assert unregistered_result.lulus is False


def test_s3_fast_walking_capture() -> None:
    passing = [track(index) if index < 17 else failed_track(index) for index in range(20)]
    assert evaluate_scenario("S3", tracks=passing).lulus is True

    failing = [track(index) if index < 16 else failed_track(index) for index in range(20)]
    result = evaluate_scenario("S3", tracks=failing)
    assert result.lulus is False
    assert any("capture_rate" in reason for reason in result.alasan)
    assert evaluate_scenario("S3", tracks=[]).lulus is False


def test_s4_t1_proportion_and_identity_error() -> None:
    tracks = [track(index) for index in range(6)]
    tracks.extend(failed_track(index) for index in range(6, 10))
    result = evaluate_scenario("S4", tracks=tracks)
    assert result.lulus is True
    assert result.metrik["proporsi_t1"] == pytest.approx(0.4)
    assert result.metrik["jumlah_t1"] == 4

    with_error = list(tracks)
    with_error[0] = replace(with_error[0], salah_identitas=True)
    error_result = evaluate_scenario("S4", tracks=with_error)
    assert error_result.lulus is False
    assert error_result.salah_identitas == 1


def test_s5_conditions_and_masker_exception() -> None:
    def condition_tracks(name: str, captured: int) -> list[TrackObservation]:
        return [
            track(index, kondisi=name) if index < captured else failed_track(index, kondisi=name)
            for index in range(20)
        ]

    tracks = [
        *condition_tracks("kacamata", 17),
        *condition_tracks("jilbab", 17),
        *condition_tracks("masker", 1),
    ]
    result = evaluate_scenario("S5", tracks=tracks)
    assert result.lulus is True
    assert result.metrik["capture_per_kondisi"] == {
        "kacamata": pytest.approx(0.85),
        "jilbab": pytest.approx(0.85),
        "masker": pytest.approx(0.05),
    }

    failing = [
        *condition_tracks("kacamata", 16),
        *condition_tracks("jilbab", 17),
        *condition_tracks("masker", 1),
    ]
    failing_result = evaluate_scenario("S5", tracks=failing)
    assert failing_result.lulus is False
    assert any("capture kacamata" in reason for reason in failing_result.alasan)

    missing_mask = [*condition_tracks("kacamata", 17), *condition_tracks("jilbab", 17)]
    missing_result = evaluate_scenario("S5", tracks=missing_mask)
    assert missing_result.lulus is False
    assert missing_result.cukup_data is False
    assert any("masker belum diuji" in reason for reason in missing_result.alasan)

    with pytest.raises(PqtError):
        evaluate_scenario("S5", tracks=[track(0, kondisi="topi")])


def test_s6_morning_noon_difference() -> None:
    def time_tracks(name: str, captured: int) -> list[TrackObservation]:
        return [
            track(index, kondisi=name) if index < captured else failed_track(index, kondisi=name)
            for index in range(10)
        ]

    boundary = [*time_tracks("pagi", 9), *time_tracks("siang", 8)]
    boundary_result = evaluate_scenario("S6", tracks=boundary)
    assert boundary_result.lulus is True
    assert boundary_result.metrik["selisih_poin_persen"] == pytest.approx(10.0)

    failing = [*time_tracks("pagi", 9), *time_tracks("siang", 7)]
    failing_result = evaluate_scenario("S6", tracks=failing)
    assert failing_result.lulus is False
    assert any("selisih capture" in reason for reason in failing_result.alasan)

    missing = evaluate_scenario("S6", tracks=time_tracks("pagi", 9))
    assert missing.lulus is False
    assert missing.cukup_data is False


def test_s7_apcer_bpcer_and_media_coverage() -> None:
    def attack(media: str, *, rejected: bool = True) -> PadAttempt:
        return PadAttempt("attack", rejected, media=media)

    def bona_fide(*, rejected: bool = False) -> PadAttempt:
        return PadAttempt("bona_fide", rejected)

    passing = [
        *(attack("foto_cetak") for _ in range(20)),
        *(attack("layar_ponsel") for _ in range(20)),
        *(bona_fide() for _ in range(20)),
    ]
    result = evaluate_scenario("S7", pad_attempts=passing)
    assert result.lulus is True
    assert result.metrik["apcer"] == 0.0
    assert result.metrik["bpcer"] == 0.0
    assert result.metrik["media_serangan"] == {"foto_cetak": 20, "layar_ponsel": 20}

    apcer_boundary = [
        *(attack("foto_cetak", rejected=index >= 2) for index in range(20)),
        *(attack("layar_ponsel") for _ in range(20)),
        *(bona_fide() for _ in range(20)),
    ]
    assert evaluate_scenario("S7", pad_attempts=apcer_boundary).metrik["apcer"] == pytest.approx(
        0.05
    )
    assert evaluate_scenario("S7", pad_attempts=apcer_boundary).lulus is True

    apcer_failing = [
        *(attack("foto_cetak", rejected=index >= 3) for index in range(20)),
        *(attack("layar_ponsel") for _ in range(20)),
        *(bona_fide() for _ in range(20)),
    ]
    failing = evaluate_scenario("S7", pad_attempts=apcer_failing)
    assert failing.lulus is False
    assert any("apcer" in reason for reason in failing.alasan)

    bpcer_failing = [
        *(attack("foto_cetak") for _ in range(20)),
        *(attack("layar_ponsel") for _ in range(20)),
        *(bona_fide(rejected=index < 2) for index in range(20)),
    ]
    bpcer_result = evaluate_scenario("S7", pad_attempts=bpcer_failing)
    assert bpcer_result.lulus is False
    assert any("bpcer" in reason for reason in bpcer_result.alasan)

    only_printed = [
        *(attack("foto_cetak") for _ in range(40)),
        *(bona_fide() for _ in range(20)),
    ]
    media_result = evaluate_scenario("S7", pad_attempts=only_printed)
    assert media_result.lulus is False
    assert any("layar_ponsel" in reason for reason in media_result.alasan)

    too_few = [
        *(attack("foto_cetak") for _ in range(20)),
        *(attack("layar_ponsel") for _ in range(19)),
        *(bona_fide() for _ in range(20)),
    ]
    few_result = evaluate_scenario("S7", pad_attempts=too_few)
    assert few_result.lulus is False
    assert few_result.cukup_data is False

    with pytest.raises(PqtError):
        evaluate_scenario("S7", tracks=[track(0)], pad_attempts=passing)


def test_lock_eligibility_requires_s1_s2_s7_and_zero_identity_errors() -> None:
    passing = {
        Scenario.S1: scenario_result(Scenario.S1, lulus=True),
        Scenario.S2: scenario_result(Scenario.S2, lulus=True),
        Scenario.S7: scenario_result(Scenario.S7, lulus=True),
    }
    eligible = lock_eligibility(passing)
    assert isinstance(eligible, LockEligibility)
    assert eligible.eligible is True
    assert eligible.kunci_aktif is True
    assert eligible.blockers == ()
    assert eligible.to_dict()["s1_lulus"] is True
    assert eligible.to_dict()["s7_lulus"] is True
    assert can_lock_profile(passing) is True

    for scenario in (Scenario.S1, Scenario.S2, Scenario.S7):
        failing = dict(passing)
        failing[scenario] = scenario_result(scenario, lulus=False)
        result = lock_eligibility(failing)
        assert result.eligible is False
        assert any(scenario.value in blocker for blocker in result.blockers)
        assert can_lock_profile(failing) is False

    missing = {key: value for key, value in passing.items() if key is not Scenario.S2}
    assert lock_eligibility(missing).eligible is False
    assert any("S2" in blocker for blocker in lock_eligibility(missing).blockers)

    with_other_identity_error = dict(passing)
    with_other_identity_error[Scenario.S3] = scenario_result(
        Scenario.S3,
        lulus=True,
        identity_errors=2,
    )
    identity = lock_eligibility(with_other_identity_error)
    assert identity.eligible is False
    assert identity.salah_identitas_total == 2
    assert any("salah identitas" in blocker for blocker in identity.blockers)

    only_required = evaluate_pqt(passing)
    assert only_required.lulus is True
    assert only_required.to_dict()["lulus"] is True
    assert only_required.to_dict()["lock"]["kunci_aktif"] is True

    with pytest.raises(TypeError):
        lock_eligibility([])  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        lock_eligibility({Scenario.S1: object()})  # type: ignore[dict-item]
    with pytest.raises(PqtError):
        lock_eligibility({Scenario.S1: scenario_result(Scenario.S2, lulus=True)})


def test_pqt_session_cache_and_command_validation() -> None:
    session = PqtSession("S1")
    assert session.result().lulus is False
    for index in range(30):
        session.observe_track(track(index, width=90.0 + index))
    session.observe_track(exit_track(100))
    assert session.result().lulus is True
    finished = session.finish()
    assert finished.lulus is True
    assert session.closed is True
    with pytest.raises(RuntimeError):
        session.observe_track(track(0))

    with pytest.raises(PqtError):
        PqtSession("S8")
    with pytest.raises(PqtError):
        PqtSession("S7").observe_track(track(0))
    with pytest.raises(PqtError):
        PqtSession("S1").observe_pad(PadAttempt("attack", True, media="foto_cetak"))

    start = parse_pqt_command(
        {"cmd_id": "cmd-1", "type": COMMAND_PQT_START, "args": {"skenario": "s2"}}
    )
    assert start.tipe == COMMAND_PQT_START
    assert start.skenario is Scenario.S2
    stop = parse_pqt_command({"cmd_id": "cmd-2", "type": COMMAND_PQT_STOP})
    assert stop.tipe == COMMAND_PQT_STOP
    assert stop.skenario is None
    with pytest.raises(PqtError):
        parse_pqt_command({"type": COMMAND_PQT_START, "args": {"skenario": "S1", "x": 1}})
    with pytest.raises(PqtError):
        parse_pqt_command({"type": COMMAND_PQT_START})
    with pytest.raises(PqtError):
        parse_pqt_command({"type": "ENROLL_START", "args": {"siswa_id": "sis-0101"}})
    with pytest.raises(PqtError):
        parse_pqt_command({"type": COMMAND_PQT_STOP, "args": []})


def test_pqt_mode_runs_three_required_scenarios() -> None:
    mode = PqtMode()
    assert mode.active is None
    assert mode.stop({"type": COMMAND_PQT_STOP}) is None

    mode.handle_command({"cmd_id": "c1", "type": COMMAND_PQT_START, "args": {"skenario": "S1"}})
    assert mode.active is Scenario.S1
    for index in range(30):
        mode.observe_track(track(index, width=90.0 + index))
    mode.observe_track(exit_track(100))
    with pytest.raises(PqtError):
        mode.begin({"type": COMMAND_PQT_START, "args": {"skenario": "S2"}})
    s1 = mode.stop({"type": COMMAND_PQT_STOP})
    assert s1 is not None and s1.lulus is True

    mode.begin({"type": COMMAND_PQT_START, "args": {"skenario": "S2"}})
    for index in range(20):
        if index < 17:
            mode.observe_track(track(index))
        else:
            mode.observe_track(failed_track(index))
    s2 = mode.stop({"type": COMMAND_PQT_STOP})
    assert s2 is not None and s2.lulus is True

    mode.begin({"type": COMMAND_PQT_START, "args": {"skenario": "S7"}})
    for _ in range(20):
        mode.observe_pad(PadAttempt("attack", True, media="foto_cetak"))
        mode.observe_pad(PadAttempt("attack", True, media="layar_ponsel"))
        mode.observe_pad(PadAttempt("bona_fide", False))
    s7 = mode.stop({"type": COMMAND_PQT_STOP})
    assert s7 is not None and s7.lulus is True

    evaluation = mode.evaluation()
    assert evaluation.lulus is True
    assert evaluation.lock.salah_identitas_total == 0
    assert set(mode.results) == {Scenario.S1, Scenario.S2, Scenario.S7}
    assert len(mode.history) == 3

    mode.begin({"type": COMMAND_PQT_START, "args": {"skenario": "S3"}})
    decision = TrackDecision(
        track_id=77,
        kind=DecisionKind.DETECTED,
        event_type="DETECTED",
        event_id=None,
        payload=None,
        lamp_color="hijau",
        lamp_ms=0,
        waktu_lintas=ts(1),
        siswa_id="sis-0001",
    )
    observation = mode.observe_decision(
        decision,
        identitas_label="sis-0001",
        terdaftar=True,
        lebar_wajah_px=120.0,
        latensi_keputusan_s=1.2,
    )
    assert observation.keputusan == "DETECTED"
    assert observation.lebar_wajah_px == 120.0
    assert observation.salah_identitas_efektif is False
    mode.stop({"type": COMMAND_PQT_STOP})


def test_profile_builder_schema_and_c300_document() -> None:
    image = scene_image()
    masker = [[0, 0], [40, 0], [40, 40], [0, 40]]
    ref_hash = edge_signature_sha256(image, masker=masker)
    profile = build_placement_profile(
        roi=[[0, 0], [159, 0], [159, 119], [0, 119]],
        gate_line=[[0, 60], [159, 60]],
        arah_masuk="atas_ke_bawah",
        masker=masker,
        ref_hash=ref_hash,
    )
    assert set(profile) == {"versi", "roi", "gate_line", "arah_masuk", "masker", "ref_hash"}
    assert profile["arah_masuk"] == "atas_ke_bawah"
    assert validate_placement_profile(profile) == profile

    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((REPO_ROOT / "contracts" / "config.schema.json").read_text())
    profile_schema = {
        **schema["properties"]["placement_profile"],
        "$defs": schema["$defs"],
    }
    jsonschema.Draft202012Validator(profile_schema).validate(profile)
    command_schema = {
        **schema["properties"]["commands"],
        "$defs": schema["$defs"],
    }
    jsonschema.Draft202012Validator(command_schema).validate(
        [
            {"cmd_id": "c1", "type": "PQT_START", "args": {"skenario": "S1"}},
            {"cmd_id": "c2", "type": "PQT_STOP"},
        ]
    )

    with pytest.raises(PqtError):
        build_placement_profile(
            roi=[[0, 0], [159, 0], [159, 119]],
            gate_line=[[0, 60], [159, 60]],
            arah_masuk="kiri_ke_kanan",
            ref_hash=ref_hash,
        )
    with pytest.raises(PqtError):
        validate_placement_profile({**profile, "tambahan": 1})
    with pytest.raises(PqtError):
        build_placement_profile(
            roi=[[0, 0], [159, 0], [159, 119]],
            gate_line=[[0, 60], [159, 60]],
            arah_masuk="atas_ke_bawah",
            ref_hash="hash dengan spasi",
        )
    with pytest.raises(PqtError):
        build_placement_profile(
            roi=[[0, 0], [159, 0], [159, 119]],
            gate_line=[[0, 60], [159, 60]],
            arah_masuk="atas_ke_bawah",
            ref_hash=ref_hash,
            versi=True,
        )

    config = {
        "node_id": "node-x1",
        "kelas_id": "X-1",
        "roi": [[0, 0], [159, 0], [159, 119], [0, 119]],
        "gate_line": {
            "p1": [0, 60],
            "p2": [159, 60],
            "normal_sisi_dalam": [0, -1],
            "histeresis_px": 10,
        },
        "privacy_mask": masker,
        "camera": {"rtsp_url_ref": "env:CAMERA_RTSP_URL"},
    }
    derived_profile, document = build_profile_from_config(config, ref_image=image)
    assert derived_profile["arah_masuk"] == "bawah_ke_atas"
    assert document["gate_line"]["normal_sisi_dalam"] == [0.0, -1.0]
    assert document["privacy_mask"] == [[[0.0, 0.0], [40.0, 0.0], [40.0, 40.0], [0.0, 40.0]]]
    assert document["referensi_pergeseran"]["edge_signature_sha256"] == derived_profile["ref_hash"]
    assert document["referensi_pergeseran"]["edge_signature_sha256"] == ref_hash
    assert document["status"] == "DRAF"
    assert document["pqt"]["hasil"] is None
    assert document["profile_version"] == 1

    jsonschema.Draft202012Validator(profile_schema).validate(derived_profile)

    evaluation = eligible_evaluation()
    eligible_document = build_profile_document(
        profile=derived_profile,
        node_id="node-x1",
        kelas_id="X-1",
        evaluation=evaluation,
        status="LULUS",
        tanggal="2027-01-11T07:00:00+07:00",
        jumlah_relawan=12,
        edge_signature_hex=document["referensi_pergeseran"]["edge_signature_hex"],
    )
    assert eligible_document["status"] == "LULUS"
    assert eligible_document["pqt"]["jumlah_relawan"] == 12
    assert eligible_document["pqt"]["hasil"]["S1"]["capture_rate"] is None

    with pytest.raises(PqtError):
        build_profile_document(
            profile=derived_profile,
            node_id="node-x1",
            kelas_id="X-1",
            status="LULUS",
            evaluation=evaluate_pqt({}),
        )
    with pytest.raises(PqtError):
        with_profile_status(eligible_document, status="LULUS")
    updated = with_profile_status(eligible_document, status="DRAF")
    assert updated["status"] == "DRAF"

    with pytest.raises(PqtError):
        build_profile_from_config({**config, "camera": {"rtsp_url": "rtsp://192.0.2.1/stream"}})


def test_edge_signature_hash_hex_similarity_and_masking() -> None:
    image = scene_image()
    masker = [[0, 0], [40, 0], [40, 40], [0, 40]]
    signature = edge_signature(image, masker=masker)
    assert signature.shape == (36, 64)
    assert signature.dtype == np.uint8
    assert set(np.unique(signature)).issubset({0, 1})
    assert edge_similarity(signature, signature) == 1.0

    encoded = edge_signature_hex(signature)
    decoded = edge_signature_from_hex(encoded)
    assert np.array_equal(decoded, signature)
    assert edge_signature_sha256(image, masker=masker) == edge_signature_sha256(
        image, masker=masker
    )
    assert edge_signature_sha256(image, masker=masker) != edge_signature_sha256(image)

    modified = image.copy()
    modified[0:20, 0:20] = 255
    assert edge_signature_sha256(modified, masker=masker) == edge_signature_sha256(
        image, masker=masker
    )
    before = image.copy()
    edge_signature_sha256(image, masker=masker)
    assert np.array_equal(image, before)

    shifted = np.roll(image, shift=8, axis=1)
    assert edge_similarity(edge_signature(image), edge_signature(shifted)) < 1.0

    with pytest.raises(PqtError):
        edge_signature_from_hex("zz")
    with pytest.raises(PqtError):
        edge_signature_from_hex("00")
    with pytest.raises(ValueError):
        edge_similarity(signature, np.zeros((10, 10), dtype=np.uint8))
    with pytest.raises(TypeError):
        edge_similarity(signature, "bukan-array")  # type: ignore[arg-type]


def test_sc02_labels_and_decisions_become_pqt_observations() -> None:
    label_lines = ["waktu,identitas,arah,terdaftar"]
    for index in range(30):
        label_lines.append(f"{ts(index * 2)},R{index:02d},masuk,ya")
    label_lines.append(f"{ts(60)},R00,keluar,ya")
    labels = parse_labels_csv("\n".join(label_lines))

    decisions: list[TrackDecision] = []
    for index in range(30):
        predicted = f"sis-{index:04d}" if index < 29 else "sis-9999"
        decisions.append(
            TrackDecision(
                track_id=index,
                kind=DecisionKind.DETECTED,
                event_type="DETECTED",
                event_id=None,
                payload=None,
                lamp_color="hijau",
                lamp_ms=0,
                waktu_lintas=ts(index * 2 + 0.1),
                siswa_id=predicted,
            )
        )
    decisions.append(
        TrackDecision(
            track_id=100,
            kind=DecisionKind.DETECTED,
            event_type="DETECTED",
            event_id=None,
            payload=None,
            lamp_color="hijau",
            lamp_ms=0,
            waktu_lintas=ts(60.2),
            siswa_id="sis-0000",
        )
    )

    observations = observations_from_sc02(
        decisions,
        labels,
        identitas_map={f"R{index:02d}": f"sis-{index:04d}" for index in range(30)},
        lebar_wajah_px={index: 90.0 + index for index in range(30)},
        latensi_keputusan_s={index: 1.0 + index * 0.01 for index in range(30)},
    )
    entries = [item for item in observations if item.arah == "masuk"]
    exits = [item for item in observations if item.arah == "keluar"]
    assert len(entries) == 30
    assert len(exits) == 1
    assert exits[0].dicatat is True
    assert exits[0].keputusan == "DETECTED"

    s1 = evaluate_scenario("S1", tracks=observations)
    assert s1.jumlah_track_masuk == 30
    assert s1.jumlah_track_keluar == 1
    assert s1.metrik["capture_rate"] == 1.0
    assert s1.metrik["catat_saat_keluar"] == 1
    assert s1.metrik["lebar_wajah_p10_px"] == pytest.approx(92.9)
    assert s1.salah_identitas == 1
    assert s1.lulus is False

    s2 = evaluate_scenario("S2", tracks=observations)
    assert s2.lulus is False
    assert s2.salah_identitas == 1

    s7 = evaluate_scenario(
        "S7",
        pad_attempts=[
            *(PadAttempt("attack", True, media="foto_cetak") for _ in range(20)),
            *(PadAttempt("attack", True, media="layar_ponsel") for _ in range(20)),
            *(PadAttempt("bona_fide", False) for _ in range(20)),
        ],
    )
    lock = lock_eligibility({Scenario.S1: s1, Scenario.S2: s2, Scenario.S7: s7})
    assert lock.eligible is False
    assert lock.salah_identitas_total == 2
    assert any("S1" in blocker for blocker in lock.blockers)


def test_observations_from_sc02_marks_missed_entry() -> None:
    labels = parse_labels_csv(
        "waktu,identitas,arah,terdaftar\n"
        f"{ts(0)},R01,masuk,ya\n"
        f"{ts(2)},R02,masuk,ya\n"
        f"{ts(4)},R01,keluar,ya\n"
    )
    decisions = [
        TrackDecision(
            track_id=1,
            kind=DecisionKind.T1_QUALITY,
            event_type="T1_QUALITY",
            event_id=None,
            payload=None,
            lamp_color=None,
            lamp_ms=0,
            waktu_lintas=ts(0.1),
        )
    ]
    observations = observations_from_sc02(
        decisions,
        labels,
        identitas_map={"R01": "sis-0101", "R02": "sis-0102"},
    )
    entries = [item for item in observations if item.arah == "masuk"]
    exits = [item for item in observations if item.arah == "keluar"]
    assert len(entries) == 2
    assert entries[0].keputusan == "T1_QUALITY"
    assert entries[0].tercapai is False
    assert entries[1].keputusan == "TIDAK_ADA"
    assert entries[1].tercapai is False
    assert exits[0].dicatat is False
    assert evaluate_scenario("S2", tracks=observations).metrik["capture_rate"] == 0.0
