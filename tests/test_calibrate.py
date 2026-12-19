"""Uji alat kalibrasi SC-12 dengan skor sintetis (tanpa citra/data asli)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.calibrate import (
    CalibrationError,
    MatchSample,
    PadSample,
    build_report,
    calibrate_match,
    calibrate_pad,
    load_initial_parameters,
    load_match_csv,
    load_pad_csv,
    parse_match_csv,
    parse_pad_csv,
    render_markdown,
    report_to_dict,
    write_report_json,
    write_report_markdown,
)
from tools.calibrate.__main__ import main


def match_samples(
    *,
    impostors: int = 400,
    genuine: int = 100,
    with_margin: bool = True,
) -> list[MatchSample]:
    """Skor sintetis yang terpisah jelas; bukan data pengukuran."""

    samples: list[MatchSample] = []
    for index in range(impostors):
        score = 0.60 * index / max(1, impostors - 1)
        margin = 0.01 + 0.04 * index / max(1, impostors - 1)
        samples.append(
            MatchSample(
                score=score,
                label="impostor",
                margin=margin if with_margin else None,
            )
        )
    for index in range(genuine):
        score = 0.80 + 0.19 * index / max(1, genuine - 1)
        margin = 0.20 + 0.09 * index / max(1, genuine - 1)
        samples.append(
            MatchSample(
                score=score,
                label="genuine",
                margin=margin if with_margin else None,
            )
        )
    return samples


def pad_samples(*, bona_fide: int = 100, attacks: int = 60) -> list[PadSample]:
    samples = [
        PadSample(score=0.80 + 0.19 * index / max(1, bona_fide - 1), label="bona_fide")
        for index in range(bona_fide)
    ]
    samples.extend(
        PadSample(score=0.39 * index / max(1, attacks - 1), label="attack")
        for index in range(attacks)
    )
    return samples


def test_calibrate_match_zero_false_accept_and_target() -> None:
    calibration = calibrate_match(match_samples())

    assert calibration.genuine_count == 100
    assert calibration.impostor_count == 400
    assert calibration.margin_count == 500
    assert calibration.tau_match.metrics.false_accepts == 0
    assert calibration.tau_match.metrics.false_accept_rate == 0.0
    assert calibration.tau_match.metrics.rule_of_three_ok is True
    assert calibration.tau_match.threshold > 0.60
    assert calibration.tau_match_target.threshold <= calibration.tau_match.threshold
    assert calibration.tau_match_target.metrics.false_accept_rate < 0.01
    assert calibration.tau_match_target.metrics.false_accepts == 3

    assert calibration.delta_margin is not None
    assert calibration.delta_margin.metrics.false_accepts == 0
    assert calibration.delta_margin.threshold > 0.049
    assert calibration.delta_margin_target is not None
    assert calibration.delta_margin_target.threshold <= calibration.delta_margin.threshold


def test_calibrate_match_warns_on_small_sample_and_missing_margin() -> None:
    calibration = calibrate_match(match_samples(impostors=50, genuine=20, with_margin=False))

    assert calibration.tau_match.metrics.rule_of_three_ok is False
    assert calibration.delta_margin is None
    assert any("Jumlah impostor" in warning for warning in calibration.warnings)
    assert any("margin tidak tersedia" in warning for warning in calibration.warnings)

    report = build_report(match=calibration, pad=None, dataset="sintetis")
    assert report.data_sufficient is False
    assert report.zero_error_claim_supported is False
    assert "Jumlah sampel belum" in report.audit_note


def test_calibrate_match_with_partial_margin_uses_subset() -> None:
    samples = match_samples()
    samples[0] = MatchSample(score=samples[0].score, label=samples[0].label, margin=None)

    calibration = calibrate_match(samples)

    assert calibration.margin_count == len(samples) - 1
    assert calibration.delta_margin is not None
    assert calibration.delta_margin.metrics.false_accepts == 0
    assert any("Hanya" in warning for warning in calibration.warnings)


def test_build_report_merges_partial_initial_parameters() -> None:
    match = calibrate_match(match_samples())
    report = build_report(
        match=match,
        pad=None,
        dataset="sintetis",
        initial_parameters={"tau_match": 0.7},
    )

    assert report.initial_parameters == {
        "tau_match": 0.7,
        "delta_margin": 0.05,
        "tau_pad": 0.70,
    }


def test_calibrate_pad_target_apcer_and_minimum_bpcer() -> None:
    calibration = calibrate_pad(pad_samples())

    assert calibration.bona_fide_count == 100
    assert calibration.attack_count == 60
    assert calibration.tau_pad.metrics.false_accept_rate <= 0.05
    assert calibration.tau_pad.metrics.false_accepts == 3
    assert calibration.tau_pad.metrics.false_reject_rate == 0.0
    assert calibration.tau_pad_zero_apcer.metrics.false_accepts == 0
    assert calibration.tau_pad_zero_apcer.threshold > calibration.tau_pad.threshold
    assert calibration.tau_pad_zero_apcer.metrics.rule_of_three_ok is True


def test_calibrate_pad_warns_when_attack_count_below_rule_of_three() -> None:
    calibration = calibrate_pad(pad_samples(attacks=40))

    assert calibration.attack_count == 40
    assert calibration.tau_pad_zero_apcer.metrics.rule_of_three_ok is False
    assert any("Jumlah serangan" in warning for warning in calibration.warnings)

    report = build_report(match=None, pad=calibration, dataset="sintetis")
    assert report.data_sufficient is False
    assert report.zero_error_claim_supported is False


def test_threshold_ties_at_one_are_reported() -> None:
    calibration = calibrate_match(
        [
            MatchSample(score=1.0, label="impostor"),
            MatchSample(score=1.0, label="impostor"),
            MatchSample(score=1.0, label="genuine"),
        ]
    )
    assert calibration.tau_match.threshold == 1.0
    assert calibration.tau_match.metrics.false_accepts == 2
    assert any("Tidak ada ambang" in warning for warning in calibration.warnings)

    pad = calibrate_pad(
        [
            PadSample(score=1.0, label="attack"),
            PadSample(score=1.0, label="attack"),
            PadSample(score=1.0, label="bona_fide"),
        ]
    )
    assert pad.tau_pad.metrics.false_accepts == 2
    assert any("Tidak ada tau_pad" in warning for warning in pad.warnings)


def test_parse_csv_aliases_and_validation() -> None:
    matches = parse_match_csv(
        "score,label,margin,source\n0.91,asli,0.31,R01\n0.42,palsu,0.03,R02\n"
    )
    assert matches[0].label == "genuine"
    assert matches[0].margin == 0.31
    assert matches[0].source == "R01"
    assert matches[1].label == "impostor"

    pads = parse_pad_csv("score,label\n0.93,asli\n0.22,serangan\n")
    assert pads[0].label == "bona_fide"
    assert pads[1].label == "attack"

    with pytest.raises(CalibrationError, match="tidak memuat kolom"):
        parse_match_csv("score\n0.5\n")
    with pytest.raises(CalibrationError, match="label tidak dikenal"):
        parse_match_csv("score,label\n0.5,tidak-tahu\n")
    with pytest.raises(CalibrationError, match="harus berada"):
        parse_match_csv("score,label\n1.2,genuine\n")
    with pytest.raises(CalibrationError, match="tidak memuat baris"):
        parse_match_csv("score,label\n")
    with pytest.raises(CalibrationError, match="harus berada"):
        MatchSample(score=-0.1, label="genuine")


def test_load_csv_and_initial_parameters(tmp_path: Path) -> None:
    match_path = tmp_path / "match.csv"
    match_path.write_text("score,label\n0.9,genuine\n0.4,impostor\n", encoding="utf-8")
    assert len(load_match_csv(match_path)) == 2

    pad_path = tmp_path / "pad.csv"
    pad_path.write_text("score,label\n0.9,bona_fide\n0.2,attack\n", encoding="utf-8")
    assert len(load_pad_csv(pad_path)) == 2

    params_path = tmp_path / "params.json"
    params_path.write_text(
        json.dumps(
            {
                "parameter": {
                    "tau_match": 0.7,
                    "delta_margin": 0.08,
                    "tau_pad": 0.75,
                }
            }
        ),
        encoding="utf-8",
    )
    params = load_initial_parameters(params_path)
    assert params == {"tau_match": 0.7, "delta_margin": 0.08, "tau_pad": 0.75}

    with pytest.raises(CalibrationError, match="harus berada"):
        params_path.write_text(json.dumps({"parameter": {"tau_match": 1.5}}), encoding="utf-8")
        load_initial_parameters(params_path)


def test_report_json_and_markdown(tmp_path: Path) -> None:
    match = calibrate_match(match_samples())
    pad = calibrate_pad(pad_samples())
    report = build_report(
        match=match,
        pad=pad,
        dataset="L2 sintetis",
        model_version="sface-w600k-v1",
        operator="SC",
        initial_parameters={"tau_match": 0.65, "delta_margin": 0.05, "tau_pad": 0.70},
    )
    payload = report_to_dict(report)
    assert payload["schema_version"] == 1
    assert payload["parameter_lama"]["tau_match"] == 0.65
    assert payload["parameter_baru"]["tau_match"] == match.tau_match.threshold
    assert payload["parameter_baru"]["delta_margin"] == match.delta_margin.threshold
    assert payload["parameter_baru"]["tau_pad"] == pad.tau_pad.threshold
    assert payload["data_sufficient"] is True
    assert payload["zero_error_claim_supported"] is True
    assert "log_audit" in payload["audit_note"]

    markdown = render_markdown(report)
    assert "# Laporan Kalibrasi Ambang dan Akurasi" in markdown
    assert "Aturan tiga" in markdown
    assert "Verifikasi manusia: belum" in markdown
    assert "sface-w600k-v1" in markdown
    # Ambang tidak boleh terbulatkan ke bawah melewati skor impostor tertinggi.
    assert f"{match.tau_match.threshold:.6f}" in markdown
    assert f"{pad.tau_pad.threshold:.6f}".rstrip("0") in markdown

    json_path = write_report_json(report, tmp_path / "out" / "calibration.json")
    md_path = write_report_markdown(report, tmp_path / "out" / "akurasi.md")
    assert json.loads(json_path.read_text(encoding="utf-8"))["dataset"] == "L2 sintetis"
    assert "tau_match" in md_path.read_text(encoding="utf-8")


def test_cli_end_to_end_and_require_sufficient(tmp_path: Path) -> None:
    match_path = tmp_path / "match.csv"
    pad_path = tmp_path / "pad.csv"
    match_path.write_text(
        "score,label,margin\n"
        + "\n".join(
            f"{sample.score:.4f},{sample.label},{sample.margin:.4f}" for sample in match_samples()
        )
        + "\n",
        encoding="utf-8",
    )
    pad_path.write_text(
        "score,label\n"
        + "\n".join(f"{sample.score:.4f},{sample.label}" for sample in pad_samples())
        + "\n",
        encoding="utf-8",
    )
    out_json = tmp_path / "out" / "calibration.json"
    out_md = tmp_path / "out" / "akurasi.md"

    code = main(
        [
            "--match-csv",
            str(match_path),
            "--pad-csv",
            str(pad_path),
            "--dataset",
            "uji sintetis",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert code == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["dataset"] == "uji sintetis"
    assert "tau_match" in payload["parameter_baru"]
    assert out_md.exists()

    small_match = tmp_path / "small.csv"
    small_match.write_text("score,label\n0.9,genuine\n0.4,impostor\n", encoding="utf-8")
    code = main(
        [
            "--match-csv",
            str(small_match),
            "--out-json",
            str(tmp_path / "small.json"),
            "--require-sufficient",
        ]
    )
    assert code == 2


def test_cli_invalid_input_returns_two(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_text("score,label\n0.9,genuine\n0.4,tidak-dikenal\n", encoding="utf-8")
    code = main(["--match-csv", str(bad), "--out-json", str(tmp_path / "out.json")])
    assert code == 2
