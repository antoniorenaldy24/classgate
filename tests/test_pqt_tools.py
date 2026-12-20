"""Uji alat PQT SC-13: evaluasi JSON, laporan, profil YAML, dan CLI sintetis."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from classgate_common.timeutil import WIB, format_timestamp
from classgate_node.pqt import (
    PadAttempt,
    PqtError,
    Scenario,
    TrackObservation,
    build_placement_profile,
    edge_signature_sha256,
    evaluate_pqt,
    evaluate_scenario,
)

from tools.pqt import (
    build_report,
    evaluate_observations,
    load_observations_json,
    parse_observations,
    prepare_profile_output,
    render_markdown,
    render_profile_yaml,
    render_yaml,
    report_to_dict,
    write_profile_yaml,
    write_report_json,
    write_report_markdown,
)
from tools.pqt.__main__ import main

BASE = datetime(2027, 1, 11, 7, 0, 0, tzinfo=WIB)


def ts(seconds: float) -> str:
    return format_timestamp(BASE + timedelta(seconds=seconds))


def track_record(
    index: int,
    *,
    captured: bool = True,
    arah: str = "masuk",
    kondisi: str | None = None,
    dicatat: bool | None = None,
) -> dict[str, object]:
    record: dict[str, object] = {
        "waktu": ts(index),
        "track_id": index,
        "arah": arah,
        "tercapai": captured,
        "lebar_wajah_px": 90.0 + index if captured else None,
        "latensi_keputusan_s": 1.0 if captured else None,
        "keputusan": "DETECTED" if captured else "T1_QUALITY",
        "prediksi": f"sis-{index:04d}" if captured else None,
        "identitas_label": f"R{index:02d}",
        "terdaftar": True,
        "salah_identitas": False,
    }
    if kondisi is not None:
        record["kondisi"] = kondisi
    if dicatat is not None:
        record["dicatat"] = dicatat
    return record


def eligible_payload() -> dict[str, object]:
    s1_tracks = [track_record(index) for index in range(30)]
    s1_tracks.append(
        {
            "waktu": ts(100),
            "track_id": 100,
            "arah": "keluar",
            "tercapai": False,
            "identitas_label": "R00",
            "terdaftar": True,
            "salah_identitas": False,
            "dicatat": False,
        }
    )
    s2_tracks = [track_record(index, captured=index < 17) for index in range(20)]
    pad_attempts: list[dict[str, object]] = []
    for _ in range(20):
        pad_attempts.append({"jenis": "attack", "ditolak": True, "media": "foto_cetak"})
        pad_attempts.append({"jenis": "attack", "ditolak": True, "media": "layar_ponsel"})
        pad_attempts.append({"jenis": "bona_fide", "ditolak": False})
    return {
        "meta": {"dataset": "sintetis"},
        "scenarios": {
            "S1": {"tracks": s1_tracks},
            "S2": {"tracks": s2_tracks},
            "S7": {"pad_attempts": pad_attempts},
        },
    }


def test_parse_observations_strict_and_scenario_forms() -> None:
    parsed = parse_observations(
        {
            "S1": [track_record(0)],
            "S7": [{"jenis": "attack", "ditolak": True, "media": "foto_cetak"}],
        }
    )
    assert set(parsed) == {Scenario.S1, Scenario.S7}
    assert len(parsed[Scenario.S1][0]) == 1
    assert parsed[Scenario.S1][1] == ()
    assert parsed[Scenario.S7][1] == (PadAttempt("attack", True, media="foto_cetak"),)

    with pytest.raises(PqtError):
        parse_observations({})
    with pytest.raises(PqtError):
        parse_observations({"S1": [{"tercapai": True, "tidak_dikenal": 1}]})
    with pytest.raises(PqtError):
        parse_observations({"S8": []})
    with pytest.raises(PqtError):
        parse_observations({"S7": {"tracks": [track_record(0)]}})
    with pytest.raises(PqtError):
        parse_observations({"S1": {"pad_attempts": [{"jenis": "attack", "ditolak": True}]}})
    with pytest.raises(PqtError):
        parse_observations({"S7": {"pad_attempts": [{"jenis": "attack"}]}})
    with pytest.raises(PqtError):
        parse_observations({"S5": {"tracks": [{"tercapai": True}], "lain": 1}})


def test_evaluate_observations_and_report_markdown(tmp_path: Path) -> None:
    payload = eligible_payload()
    evaluation = evaluate_observations(payload)
    assert evaluation.lulus is True
    assert evaluation.lock.kunci_aktif is True
    assert set(evaluation.hasil) == {Scenario.S1, Scenario.S2, Scenario.S7}

    report = build_report(
        evaluation,
        dataset="sintetis SC-02",
        tanggal="2027-01-11T07:00:00+07:00",
        jumlah_relawan=12,
    )
    data = report_to_dict(report)
    assert data["lulus"] is True
    assert data["verifikasi_manusia"] == "belum"
    assert data["lock"]["kunci_aktif"] is True  # type: ignore[index]
    assert data["dataset"] == "sintetis SC-02"
    assert any("S3 belum dijalankan" in warning for warning in report.warnings)

    markdown = render_markdown(report)
    assert "Verifikasi manusia: belum" in markdown
    assert 'Tombol "Kunci Profil" aktif: **ya**' in markdown
    assert "S1" in markdown and "S7" in markdown
    assert "APCER" not in markdown or "S7" in markdown

    json_path = write_report_json(report, tmp_path / "report.json")
    markdown_path = write_report_markdown(report, tmp_path / "laporan.md")
    assert json.loads(json_path.read_text(encoding="utf-8"))["lulus"] is True
    assert markdown_path.read_text(encoding="utf-8") == markdown

    small_report = build_report(
        evaluate_pqt(
            {
                Scenario.S2: evaluate_scenario(
                    "S2",
                    tracks=[
                        TrackObservation(
                            tercapai=True,
                            waktu=ts(0),
                            keputusan="DETECTED",
                            prediksi="sis-0101",
                            identitas_label="R01",
                            terdaftar=True,
                            salah_identitas=False,
                        )
                    ],
                )
            }
        ),
        dataset="sebagian",
        jumlah_relawan=3,
    )
    small_data = report_to_dict(small_report)
    assert small_data["lulus"] is False
    assert small_data["lock"]["kunci_aktif"] is False  # type: ignore[index]
    assert any("di luar rentang" in warning for warning in small_report.warnings)

    with pytest.raises(PqtError):
        build_report(evaluation, dataset="  ")
    with pytest.raises(TypeError):
        build_report("bukan evaluasi")  # type: ignore[arg-type]


def test_yaml_render_profile_document_and_flat_output(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    image = np.zeros((120, 160, 3), dtype=np.uint8)
    image[20:100, 40:120] = 180
    config: dict[str, object] = {
        "node_id": "node-x1",
        "kelas_id": "X-1",
        "profile_version": 2,
        "roi": [[0, 0], [159, 0], [159, 119], [0, 119]],
        "gate_line": {
            "p1": [0, 60],
            "p2": [159, 60],
            "normal_sisi_dalam": [0, -1],
            "histeresis_px": 10,
        },
        "privacy_mask": [[0, 0], [40, 0], [40, 40], [0, 40]],
        "tanggal": "2027-01-11T07:00:00+07:00",
        "jumlah_relawan": 12,
    }
    evaluation = evaluate_observations(eligible_payload())
    profile, document = prepare_profile_output(
        config,
        ref_image=image,
        evaluation=evaluation,
    )
    assert document["status"] == "LULUS"
    assert document["profile_version"] == 2
    assert profile["ref_hash"] == edge_signature_sha256(
        image,
        masker=config["privacy_mask"],
    )
    assert document["pqt"]["hasil"]["S1"]["catat_saat_keluar"] == 0

    text = render_profile_yaml(document)
    loaded = yaml.safe_load(text)
    assert loaded["status"] == "LULUS"
    assert loaded["placement_profile"] == profile
    assert loaded["camera"]["rtsp_url_ref"] == "env:CAMERA_RTSP_URL"
    assert loaded["gate_line"]["normal_sisi_dalam"] == [0.0, -1.0]
    assert loaded["referensi_pergeseran"]["edge_signature_sha256"] == profile["ref_hash"]
    assert len(loaded["referensi_pergeseran"]["edge_signature_hex"]) == 576

    yaml_path = write_profile_yaml(document, tmp_path / "profile.yaml")
    flat_path = write_profile_yaml(profile, tmp_path / "placement_profile.yaml")
    assert yaml.safe_load(yaml_path.read_text(encoding="utf-8")) == loaded
    assert yaml.safe_load(flat_path.read_text(encoding="utf-8")) == profile

    rendered = render_yaml(
        {
            "meta": {
                "daftar": [1, "dua", None, True],
                "poligon": [[0, 0], [10, 0], [10, 10]],
                "items": [{"a": 1, "b": [1, 2]}, {"a": 2}],
            }
        }
    )
    assert yaml.safe_load(rendered)["meta"]["items"][1]["a"] == 2
    with pytest.raises(PqtError):
        render_yaml({"nilai": float("nan")})
    with pytest.raises(PqtError):
        render_profile_yaml(
            {
                "placement_profile": {
                    "versi": [],
                    "roi": [],
                    "gate_line": [],
                    "arah_masuk": "x",
                    "masker": [],
                    "ref_hash": "x",
                }
            }
        )

    ineligible = evaluate_pqt({})
    draf_profile, draf_document = prepare_profile_output(
        config,
        ref_image=image,
        evaluation=ineligible,
    )
    assert draf_document["status"] == "DRAF"
    assert draf_profile["ref_hash"] == profile["ref_hash"]

    with pytest.raises(PqtError):
        prepare_profile_output({**config, "status": "LULUS"}, ref_image=image)
    with pytest.raises(PqtError):
        prepare_profile_output(config)


def test_cli_evaluate_and_profile(tmp_path: Path) -> None:
    yaml = pytest.importorskip("yaml")
    observations_path = tmp_path / "observations.json"
    observations_path.write_text(
        json.dumps(eligible_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    report_json = tmp_path / "out" / "report.json"
    report_md = tmp_path / "out" / "laporan.md"
    assert (
        main(
            [
                "evaluate",
                "--observations",
                str(observations_path),
                "--out-json",
                str(report_json),
                "--out-md",
                str(report_md),
                "--dataset",
                "sintetis",
                "--jumlah-relawan",
                "12",
                "--require-eligible",
            ]
        )
        == 0
    )
    assert json.loads(report_json.read_text(encoding="utf-8"))["lulus"] is True
    assert "Verifikasi manusia: belum" in report_md.read_text(encoding="utf-8")

    ineligible_path = tmp_path / "ineligible.json"
    ineligible_path.write_text(
        json.dumps(
            {
                "scenarios": {
                    "S2": {
                        "tracks": [
                            track_record(0, captured=True),
                            track_record(1, captured=False),
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    ineligible_json = tmp_path / "out" / "ineligible.json"
    assert (
        main(
            [
                "evaluate",
                "--observations",
                str(ineligible_path),
                "--out-json",
                str(ineligible_json),
                "--require-eligible",
            ]
        )
        == 2
    )
    assert json.loads(ineligible_json.read_text(encoding="utf-8"))["lulus"] is False

    config_path = tmp_path / "profil.json"
    config_path.write_text(
        json.dumps(
            {
                "node_id": "node-x1",
                "kelas_id": "X-1",
                "roi": [[0, 0], [100, 0], [100, 100], [0, 100]],
                "gate_line": [[0, 50], [100, 50]],
                "arah_masuk": "atas_ke_bawah",
                "masker": [],
                "daftar": [],
            }
        ),
        encoding="utf-8",
    )
    profile_yaml = tmp_path / "profile.yaml"
    flat_yaml = tmp_path / "placement_profile.yaml"
    assert (
        main(
            [
                "profile",
                "--config",
                str(config_path),
                "--ref-hash",
                "a" * 64,
                "--observations",
                str(observations_path),
                "--out-yaml",
                str(profile_yaml),
                "--flat-out",
                str(flat_yaml),
                "--require-eligible",
            ]
        )
        == 0
    )
    loaded = yaml.safe_load(profile_yaml.read_text(encoding="utf-8"))
    assert loaded["status"] == "LULUS"
    assert loaded["placement_profile"]["ref_hash"] == "a" * 64
    flat_loaded = yaml.safe_load(flat_yaml.read_text(encoding="utf-8"))
    assert set(flat_loaded) == {"versi", "roi", "gate_line", "arah_masuk", "masker", "ref_hash"}

    assert main(["profile", "--config", str(tmp_path / "tidak_ada.json")]) == 2


def test_tools_exports_expected_lock_shape() -> None:
    evaluation = evaluate_observations(eligible_payload())
    report = build_report(evaluation, dataset="sintetis")
    data = report_to_dict(report)
    assert data["lock"] == {
        "kunci_aktif": True,
        "eligible": True,
        "blockers": [],
        "s1_lulus": True,
        "s2_lulus": True,
        "s7_lulus": True,
        "salah_identitas": 0,
    }
    assert load_observations_json  # diekspor dan dapat dipanggil
    assert build_placement_profile is not None
