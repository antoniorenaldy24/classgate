"""Uji alat laporan akurasi lapangan SC-16 dengan data sintetis/fixture fiktif."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.field_accuracy import (
    DEFAULT_DATASET,
    FieldAccuracyError,
    analyze_export,
    load_export_json,
    render_markdown,
    report_to_dict,
    write_report_json,
    write_report_markdown,
)
from tools.field_accuracy.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "tools" / "field_accuracy" / "contoh_ekspor.json"
EVENT_FIXTURES = ROOT / "contracts" / "fixtures" / "events"


def test_analyze_example_export_metrics_and_markdown() -> None:
    payload = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    report = analyze_export(payload, generated_at="2027-01-12T00:00:00+00:00")

    assert report.data_tersedia is True
    assert report.dataset == "sintetis contoh, bukan data lapangan"
    assert report.model_version == "sface-w600k-v1"
    assert report.operator == "contoh"
    assert report.sumber == "data fiktif untuk uji alat"
    assert len(report.daily) == 1
    day = report.daily[0]
    assert day.tanggal == "2027-01-11"
    assert day.total_track == 7
    assert day.tercapai == 6
    assert day.capture_rate == pytest.approx(6 / 7)
    assert day.t1_quality == 1
    assert day.proporsi_t1 == pytest.approx(1 / 7)
    assert day.detected == 1
    assert day.unmatched == 2
    assert day.pad_reject == 3
    assert day.pad_reject_rate == pytest.approx(3 / 7)
    assert day.pad_alert_estimasi == 1
    assert day.siswa_hadir_final == 2
    assert day.kasus_koreksi_hadir == 1
    assert day.frr_estimasi == pytest.approx(0.5)
    assert day.sesi_ok == 1
    assert day.sesi_tainted == 0

    summary = report.summary
    assert summary.total_track == 7
    assert summary.tercapai == 6
    assert summary.capture_rate == pytest.approx(6 / 7)
    assert summary.t1_quality == 1
    assert summary.proporsi_t1 == pytest.approx(1 / 7)
    assert summary.detected == 1
    assert summary.unmatched == 2
    assert summary.pad_reject == 3
    assert summary.pad_reject_rate == pytest.approx(3 / 7)
    assert summary.pad_alert_estimasi == 1
    assert summary.siswa_hadir_final == 2
    assert summary.kasus_koreksi_hadir == 1
    assert summary.frr_estimasi == pytest.approx(0.5)
    assert summary.sesi_ok == 1
    assert summary.sesi_tainted == 0
    assert any("sintetis" in warning for warning in report.warnings)
    assert not any("tainted" in warning for warning in report.warnings)

    data = report_to_dict(report)
    assert data["generated_at"] == "2027-01-12T00:00:00+00:00"
    assert data["data_tersedia"] is True
    assert data["ringkasan"]["frr_estimasi"] == pytest.approx(0.5)  # type: ignore[index]
    assert data["harian"][0]["pad_alert_estimasi"] == 1  # type: ignore[index]
    assert data["peringatan"] == list(report.warnings)

    markdown = render_markdown(report)
    assert "# Bab Akurasi Lapangan C500 (SC-16)" in markdown
    assert "data ekspor tersedia; verifikasi manusia belum" in markdown
    assert "Verifikasi manusia: belum" in markdown
    assert "85.71%" in markdown
    assert "14.29%" in markdown
    assert "50.00%" in markdown
    assert "2027-01-11" in markdown
    assert "TC-03" in markdown and "TC-33" in markdown


def test_empty_export_is_labeled_pending_and_has_no_rates() -> None:
    report = analyze_export({}, generated_at="2027-01-12T00:00:00+00:00")

    assert report.data_tersedia is False
    assert report.dataset == DEFAULT_DATASET
    assert report.daily == ()
    assert report.summary.total_track == 0
    assert report.summary.capture_rate is None
    assert report.summary.proporsi_t1 is None
    assert report.summary.frr_estimasi is None
    assert report.summary.pad_reject_rate is None
    assert any("Belum ada data event maupun kehadiran" in item for item in report.warnings)
    assert any(
        "capture rate, proporsi T1, dan insiden PAD belum tersedia" in item
        for item in report.warnings
    )
    assert any("FRR estimasi belum tersedia" in item for item in report.warnings)
    markdown = render_markdown(report)
    assert "belum ada data lapangan yang dimasukkan" in markdown
    assert "Belum ada data harian yang dapat ditampilkan." in markdown
    assert "Verifikasi manusia: belum" in markdown
    assert "50.00%" not in markdown


def test_multiday_totals_tainted_exclusion_and_cross_day_pad() -> None:
    payload = {
        "meta": {"dataset": "sintetis uji multidia"},
        "sesi": [
            {"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"},
            {"sesi_id": "ses-2", "tanggal": "2027-01-11", "cakupan": "DEGRADED"},
            {"sesi_id": "ses-3", "tanggal": "2027-01-12", "cakupan": "OK"},
        ],
        "events": [
            {"type": "DETECTED", "ts": "2027-01-11T07:05:00+07:00"},
            {"type": "DETECTED", "ts": "2027-01-11T07:06:00+07:00"},
            {
                "type": "PAD_REJECT",
                "ts": "2027-01-11T07:07:00+07:00",
                "payload": {"kandidat_siswa_id": "sis-0103"},
            },
            {
                "type": "PAD_REJECT",
                "ts": "2027-01-11T07:08:00+07:00",
                "payload": {"kandidat_siswa_id": "sis-0103"},
            },
            {
                "type": "PAD_REJECT",
                "ts": "2027-01-11T07:09:00+07:00",
                "payload": {"kandidat_siswa_id": "sis-0104"},
            },
            {"type": "T1_QUALITY", "ts": "2027-01-11T07:10:00+07:00"},
            {"type": "T1_QUALITY", "ts": "2027-01-11T07:11:00+07:00"},
            {
                "type": "UNMATCHED_COUNT",
                "ts": "2027-01-11T07:12:00+07:00",
                "payload": {"jumlah": 2},
            },
            {
                "type": "DETECTED",
                "ts": "2027-01-11T23:59:00+07:00",
                "clock_suspect": True,
                "diterima_pada": "2027-01-12T00:01:00+07:00",
            },
            {"type": "DETECTED", "ts": "2027-01-12T07:00:00+07:00"},
            {
                "type": "PAD_REJECT",
                "ts": "2027-01-12T07:01:00+07:00",
                "payload": {"kandidat_siswa_id": "sis-0104"},
            },
            {
                "type": "PAD_REJECT",
                "ts": "2027-01-12T07:02:00+07:00",
                "payload": {"kandidat_siswa_id": "sis-0201"},
            },
            {"type": "T1_QUALITY", "ts": "2027-01-12T07:03:00+07:00"},
            {"type": "HEARTBEAT", "ts": "bukan-timestamp-tetapi-diabaikan"},
        ],
        "kehadiran": [
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0101",
                "status_hadir": "HADIR",
                "sumber_status": "KAMERA",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0102",
                "status_hadir": "TERLAMBAT",
                "sumber_status": "KAMERA",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0103",
                "status_hadir": "HADIR",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0104",
                "status_hadir": "HADIR",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0105",
                "status_hadir": "ALFA",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0106",
                "status_hadir": "SAKIT",
                "sumber_status": "IZIN",
            },
            {
                "sesi_id": "ses-2",
                "siswa_id": "sis-0101",
                "status_hadir": "HADIR",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-2",
                "siswa_id": "sis-0107",
                "status_hadir": "HADIR",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0201",
                "status_hadir": "HADIR",
                "sumber_status": "KAMERA",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0202",
                "status_hadir": "TERLAMBAT",
                "sumber_status": "KAMERA",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0203",
                "status_hadir": "HADIR",
                "sumber_status": "MANUAL",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0204",
                "status_hadir": "BELUM_DIKETAHUI",
            },
        ],
        "koreksi": [
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0103",
                "dari": "ALFA",
                "ke": "HADIR",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0104",
                "dari": "BELUM_DIKETAHUI",
                "ke": "HADIR",
            },
            {
                "sesi_id": "ses-1",
                "siswa_id": "sis-0105",
                "dari": "BELUM_DIKETAHUI",
                "ke": "ALFA",
            },
            {
                "sesi_id": "ses-2",
                "siswa_id": "sis-0101",
                "dari": "ALFA",
                "ke": "HADIR",
            },
            {
                "sesi_id": "ses-2",
                "siswa_id": "sis-0107",
                "dari": "ALFA",
                "ke": "HADIR",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0202",
                "dari": "HADIR",
                "ke": "TERLAMBAT",
            },
            {
                "sesi_id": "ses-3",
                "siswa_id": "sis-0203",
                "dari": "T1_KONFIRMASI",
                "ke": "HADIR",
            },
        ],
    }
    report = analyze_export(payload, generated_at="2027-01-13T00:00:00+00:00")
    assert [day.tanggal for day in report.daily] == ["2027-01-11", "2027-01-12"]
    first, second = report.daily

    assert first.total_track == 9
    assert first.tercapai == 7
    assert first.capture_rate == pytest.approx(7 / 9)
    assert first.t1_quality == 2
    assert first.proporsi_t1 == pytest.approx(2 / 9)
    assert first.pad_reject == 3
    assert first.pad_alert_estimasi == 1
    assert first.siswa_hadir_final == 4
    assert first.kasus_koreksi_hadir == 2
    assert first.frr_estimasi == pytest.approx(0.5)
    assert first.sesi_ok == 1
    assert first.sesi_tainted == 1

    assert second.total_track == 5
    assert second.tercapai == 4
    assert second.capture_rate == pytest.approx(4 / 5)
    assert second.detected == 2
    assert second.t1_quality == 1
    assert second.pad_reject == 2
    assert second.pad_alert_estimasi == 0
    assert second.siswa_hadir_final == 3
    assert second.kasus_koreksi_hadir == 1
    assert second.frr_estimasi == pytest.approx(1 / 3)
    assert second.sesi_ok == 1
    assert second.sesi_tainted == 0

    summary = report.summary
    assert summary.total_track == 14
    assert summary.tercapai == 11
    assert summary.capture_rate == pytest.approx(11 / 14)
    assert summary.proporsi_t1 == pytest.approx(3 / 14)
    assert summary.pad_reject == 5
    assert summary.pad_alert_estimasi == 1
    assert summary.siswa_hadir_final == 7
    assert summary.kasus_koreksi_hadir == 3
    assert summary.frr_estimasi == pytest.approx(3 / 7)
    assert summary.sesi_ok == 2
    assert summary.sesi_tainted == 1
    assert any("1 sesi tainted" in warning for warning in report.warnings)
    assert any("sintetis" in warning for warning in report.warnings)
    assert "42.86%" in render_markdown(report)


def test_clock_suspect_uses_receipt_day_and_requires_receipt() -> None:
    normal = {
        "type": "DETECTED",
        "ts": "2027-01-11T23:59:00+07:00",
        "clock_suspect": False,
        "diterima_pada": "2027-01-12T00:05:00+07:00",
    }
    suspect = {
        "type": "DETECTED",
        "ts": "2027-01-11T23:59:00+07:00",
        "clock_suspect": True,
        "diterima_pada": "2027-01-12T00:05:00+07:00",
    }
    lintas = {
        "type": "DETECTED",
        "ts": "2027-01-12T00:01:00+07:00",
        "clock_suspect": False,
        "payload": {"waktu_lintas": "2027-01-11T23:59:00+07:00"},
    }
    suspect_dengan_lintas = {
        **suspect,
        "payload": {"waktu_lintas": "2027-01-11T20:00:00+07:00"},
    }
    normal_report = analyze_export({"events": [normal]})
    assert [day.tanggal for day in normal_report.daily] == ["2027-01-11"]
    suspect_report = analyze_export({"events": [suspect]})
    assert [day.tanggal for day in suspect_report.daily] == ["2027-01-12"]
    lintas_report = analyze_export({"events": [lintas]})
    assert [day.tanggal for day in lintas_report.daily] == ["2027-01-11"]
    suspect_lintas_report = analyze_export({"events": [suspect_dengan_lintas]})
    assert [day.tanggal for day in suspect_lintas_report.daily] == ["2027-01-12"]
    invalid_lintas = {
        "type": "DETECTED",
        "ts": "2027-01-11T23:59:00+07:00",
        "payload": {"waktu_lintas": "bukan-waktu"},
    }
    with pytest.raises(FieldAccuracyError, match=r"events\[0\]\.payload\.waktu_lintas tidak valid"):
        analyze_export({"events": [invalid_lintas]})

    with pytest.raises(FieldAccuracyError, match=r"events\[0\]\.diterima_pada"):
        analyze_export(
            {
                "events": [
                    {
                        "type": "DETECTED",
                        "ts": "2027-01-11T23:59:00+07:00",
                        "clock_suspect": True,
                    }
                ]
            }
        )
    with pytest.raises(FieldAccuracyError, match=r"clock_suspect harus boolean"):
        analyze_export(
            {
                "events": [
                    {
                        "type": "DETECTED",
                        "ts": "2027-01-11T23:59:00+07:00",
                        "clock_suspect": "ya",
                    }
                ]
            }
        )


def test_contract_fixture_events_pad_reject_lalu_detected() -> None:
    fixture_names = (
        "DETECTED.valid.1.json",
        "T1_QUALITY.valid.1.json",
        "PAD_REJECT.valid.1.json",
        "UNMATCHED_COUNT.valid.1.json",
    )
    events = [
        json.loads((EVENT_FIXTURES / name).read_text(encoding="utf-8")) for name in fixture_names
    ]
    repeat_pad = json.loads(
        (EVENT_FIXTURES / "PAD_REJECT.valid.1.json").read_text(encoding="utf-8")
    )
    repeat_pad["event_id"] = "01J00000000000000000000099"
    repeat_pad["seq"] = 99
    events.append(repeat_pad)

    report = analyze_export({"events": events})
    assert [day.tanggal for day in report.daily] == ["2026-12-28"]
    day = report.daily[0]
    assert day.detected == 1
    assert day.pad_reject == 2
    assert day.t1_quality == 1
    assert day.unmatched == 3
    assert day.total_track == 7
    assert day.tercapai == 6
    assert day.capture_rate == pytest.approx(6 / 7)
    assert day.pad_alert_estimasi == 1


def test_pad_reject_without_candidate_counts_incident_but_not_alert() -> None:
    report = analyze_export(
        {
            "events": [
                {"type": "PAD_REJECT", "ts": "2027-01-11T07:00:00+07:00"},
                {
                    "type": "PAD_REJECT",
                    "ts": "2027-01-11T07:01:00+07:00",
                    "payload": {"kandidat_siswa_id": "  "},
                },
            ]
        }
    )
    assert report.daily[0].pad_reject == 2
    assert report.daily[0].pad_alert_estimasi == 0


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "ekspor harus berupa objek/mapping"),
        ({"meta": []}, "meta harus berupa objek/mapping"),
        ({"meta": {"dataset": 1}}, "meta.dataset harus berupa teks"),
        ({"events": "bukan-daftar"}, "events harus berupa daftar"),
        ({"events": [{}]}, r"events\[0\]\.type"),
        ({"events": [{"type": "DETECTED", "ts": "bukan-waktu"}]}, r"events\[0\]\.ts tidak valid"),
        (
            {"events": [{"type": "DETECTED", "ts": "2027-01-11T07:00:00+07:00", "payload": "x"}]},
            r"events\[0\]\.payload harus berupa objek/mapping",
        ),
        (
            {"events": [{"type": "UNMATCHED_COUNT", "ts": "2027-01-11T07:00:00+07:00"}]},
            r"events\[0\]\.payload wajib memuat jumlah",
        ),
        (
            {
                "events": [
                    {
                        "type": "UNMATCHED_COUNT",
                        "ts": "2027-01-11T07:00:00+07:00",
                        "payload": {"jumlah": -1},
                    }
                ]
            },
            "tidak boleh negatif",
        ),
        (
            {
                "events": [
                    {
                        "type": "UNMATCHED_COUNT",
                        "ts": "2027-01-11T07:00:00+07:00",
                        "payload": {"jumlah": True},
                    }
                ]
            },
            "jumlah harus berupa bilangan bulat",
        ),
        (
            {
                "sesi": [
                    {"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"},
                    {"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"},
                ]
            },
            "sesi_id duplikat",
        ),
        (
            {"sesi": [{"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "RUSAK"}]},
            "cakupan tidak dikenal",
        ),
        (
            {"sesi": [{"sesi_id": "ses-1", "tanggal": "11-01-2027", "cakupan": "OK"}]},
            "tanggal tidak valid",
        ),
        (
            {
                "kehadiran": [
                    {
                        "sesi_id": "ses-1",
                        "siswa_id": "sis-1",
                        "status_hadir": "HADIR",
                    }
                ]
            },
            "sesi_id tidak ditemukan di sesi",
        ),
        (
            {
                "sesi": [{"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"}],
                "kehadiran": [
                    {"sesi_id": "ses-1", "siswa_id": "sis-1", "status_hadir": "HADIR"},
                    {"sesi_id": "ses-1", "siswa_id": "sis-1", "status_hadir": "ALFA"},
                ],
            },
            "kehadiran duplikat",
        ),
        (
            {
                "sesi": [{"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"}],
                "kehadiran": [{"sesi_id": "ses-1", "siswa_id": "sis-1", "status_hadir": "MUNGKIN"}],
            },
            "status_hadir tidak dikenal",
        ),
        (
            {
                "sesi": [{"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"}],
                "koreksi": [{"sesi_id": "ses-1", "siswa_id": "sis-1", "ke": "HADIR"}],
            },
            "merujuk kehadiran yang tidak ada",
        ),
        (
            {
                "sesi": [{"sesi_id": "ses-1", "tanggal": "2027-01-11", "cakupan": "OK"}],
                "kehadiran": [{"sesi_id": "ses-1", "siswa_id": "sis-1", "status_hadir": "ALFA"}],
                "koreksi": [{"sesi_id": "ses-1", "siswa_id": "sis-1", "ke": "TIDAK_ADA"}],
            },
            "ke tidak dikenal",
        ),
    ],
)
def test_validation_errors(payload: object, message: str) -> None:
    with pytest.raises(FieldAccuracyError, match=message):
        analyze_export(payload)


def test_write_helpers_and_load_json(tmp_path: Path) -> None:
    report = analyze_export(json.loads(EXAMPLE.read_text(encoding="utf-8")))
    json_path = write_report_json(report, tmp_path / "nested" / "report.json")
    markdown_path = write_report_markdown(report, tmp_path / "nested" / "report.md")
    assert json.loads(json_path.read_text(encoding="utf-8"))["data_tersedia"] is True
    assert markdown_path.read_text(encoding="utf-8").startswith("# Bab Akurasi Lapangan C500")
    assert load_export_json(json_path) == json.loads(json_path.read_text(encoding="utf-8"))

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{", encoding="utf-8")
    with pytest.raises(FieldAccuracyError, match="JSON tidak valid"):
        load_export_json(bad_json)
    missing = tmp_path / "tidak-ada.json"
    with pytest.raises(FieldAccuracyError, match="tidak dapat dibaca"):
        load_export_json(missing)


def test_cli_writes_reports_and_require_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "laporan.md"
    code = main(
        [
            "--export",
            str(EXAMPLE),
            "--out-json",
            str(json_out),
            "--out-md",
            str(md_out),
            "--dataset",
            "sintetis CLI",
        ]
    )
    assert code == 0
    stdout = capsys.readouterr().out
    assert "Data lapangan tersedia: ya" in stdout
    assert "Capture rate: 85.71%" in stdout
    assert "FRR estimasi (koreksi guru): 50.00%" in stdout
    assert "PAD_REJECT: 3 | PAD_ALERT est.: 1" in stdout
    assert "Verifikasi manusia: belum" in stdout
    assert f"JSON: {json_out}" in stdout
    assert f"Markdown: {md_out}" in stdout
    assert "peringatan:" in stdout
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["dataset"] == "sintetis CLI"
    assert data["data_tersedia"] is True
    assert "Verifikasi manusia: belum" in md_out.read_text(encoding="utf-8")

    empty = tmp_path / "kosong.json"
    empty.write_text("{}", encoding="utf-8")
    empty_json = tmp_path / "kosong-report.json"
    empty_md = tmp_path / "kosong.md"
    assert (
        main(
            [
                "--export",
                str(empty),
                "--out-json",
                str(empty_json),
                "--out-md",
                str(empty_md),
            ]
        )
        == 0
    )
    assert "belum ada data lapangan yang dimasukkan" in empty_md.read_text(encoding="utf-8")
    capsys.readouterr()
    assert (
        main(
            [
                "--export",
                str(empty),
                "--out-json",
                str(tmp_path / "kosong-2.json"),
                "--require-data",
            ]
        )
        == 2
    )
    assert "Data lapangan tersedia: tidak" in capsys.readouterr().out


def test_cli_invalid_input_returns_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "rusak.json"
    bad.write_text("{bukan json", encoding="utf-8")
    code = main(["--export", str(bad), "--out-json", str(tmp_path / "out.json")])
    assert code == 2
    assert "JSON tidak valid" in capsys.readouterr().err

    missing = tmp_path / "hilang.json"
    code = main(["--export", str(missing), "--out-json", str(tmp_path / "out.json")])
    assert code == 2
    assert "tidak dapat dibaca" in capsys.readouterr().err
