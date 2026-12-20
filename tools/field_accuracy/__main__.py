"""CLI laporan akurasi lapangan C500 (SC-16).

Contoh:
    python -m tools.field_accuracy \
        --export data/ekspor-lapangan-anonim.json \
        --out-json tools/field_accuracy/out/report.json \
        --out-md docs/c500/akurasi-lapangan.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    FieldAccuracyError,
    analyze_export,
    load_export_json,
    write_report_json,
    write_report_markdown,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.field_accuracy",
        description=(
            "Hitung capture rate harian, proporsi T1, FRR estimasi dari koreksi guru, "
            "dan insiden PAD dari ekspor lapangan anonim."
        ),
    )
    parser.add_argument(
        "--export",
        type=Path,
        required=True,
        help="JSON ekspor lapangan anonim (lihat tools/field_accuracy/README.md)",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("tools/field_accuracy/out/report.json"),
        help="tujuan JSON laporan (default: tools/field_accuracy/out/report.json)",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        help="tujuan bab akurasi C500 Markdown (mis. docs/c500/akurasi-lapangan.md)",
    )
    parser.add_argument("--dataset", default=None, help="nama dataset (menimpa meta.dataset)")
    parser.add_argument(
        "--model-version",
        default=None,
        help="versi model (menimpa meta.model_version)",
    )
    parser.add_argument("--operator", default=None, help="operator (menimpa meta.operator)")
    parser.add_argument(
        "--require-data",
        action="store_true",
        help="keluar dengan kode 2 bila ekspor belum memuat event maupun kehadiran",
    )
    return parser


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.2f}%"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = load_export_json(args.export)
        report = analyze_export(
            payload,
            dataset=args.dataset,
            model_version=args.model_version,
            operator=args.operator,
        )
        json_path = write_report_json(report, args.out_json)
        markdown_path = (
            write_report_markdown(report, args.out_md) if args.out_md is not None else None
        )
    except (FieldAccuracyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    summary = report.summary
    print(f"Data lapangan tersedia: {'ya' if report.data_tersedia else 'tidak'}")
    print(f"Total lintasan: {summary.total_track}")
    print(f"Capture rate: {_pct(summary.capture_rate)}")
    print(f"Proporsi T1: {_pct(summary.proporsi_t1)}")
    print(f"FRR estimasi (koreksi guru): {_pct(summary.frr_estimasi)}")
    print(f"PAD_REJECT: {summary.pad_reject} | PAD_ALERT est.: {summary.pad_alert_estimasi}")
    print(f"JSON: {json_path}")
    if markdown_path is not None:
        print(f"Markdown: {markdown_path}")
    print("Verifikasi manusia: belum")
    for warning in report.warnings:
        print(f"peringatan: {warning}")
    if args.require_data and not report.data_tersedia:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
