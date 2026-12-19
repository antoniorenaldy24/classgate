"""CLI kalibrasi ambang SC-12.

Contoh:
    python -m tools.calibrate \
        --match-csv data/match_scores.csv \
        --pad-csv data/pad_scores.csv \
        --dataset "L2 pintu tiruan" \
        --model-version sface-w600k-v1 \
        --out-md docs/c500/akurasi.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import (
    DEFAULT_TARGET_APCER,
    DEFAULT_TARGET_FMR,
    CalibrationError,
    build_report,
    calibrate_match,
    calibrate_pad,
    load_initial_parameters,
    load_match_csv,
    load_pad_csv,
    write_report_json,
    write_report_markdown,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.calibrate",
        description="Kalibrasi tau_match, delta_margin, dan tau_pad dari skor uji.",
    )
    parser.add_argument("--match-csv", type=Path, help="CSV skor genuine/impostor")
    parser.add_argument("--pad-csv", type=Path, help="CSV skor bona fide/attack")
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("tools/calibrate/out/calibration.json"),
        help="tujuan JSON (default: tools/calibrate/out/calibration.json)",
    )
    parser.add_argument("--out-md", type=Path, help="tujuan laporan Markdown")
    parser.add_argument(
        "--parameters",
        type=Path,
        help="JSON parameter_sistem awal; default nilai SSOT §13",
    )
    parser.add_argument(
        "--target-fmr",
        type=float,
        default=DEFAULT_TARGET_FMR,
        help="target FMR untuk tau_match/delta_margin (default: 0.01)",
    )
    parser.add_argument(
        "--target-apcer",
        type=float,
        default=DEFAULT_TARGET_APCER,
        help="target APCER untuk tau_pad (default: 0.05)",
    )
    parser.add_argument("--dataset", default="dataset belum diberi nama")
    parser.add_argument("--model-version", default=None)
    parser.add_argument("--operator", default=None)
    parser.add_argument(
        "--require-sufficient",
        action="store_true",
        help="keluar dengan kode 2 bila jumlah sampel belum memenuhi aturan tiga",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.match_csv is None and args.pad_csv is None:
        parser.error("isi minimal satu dari --match-csv atau --pad-csv")

    try:
        match = (
            calibrate_match(load_match_csv(args.match_csv), target_fmr=args.target_fmr)
            if args.match_csv is not None
            else None
        )
        pad = (
            calibrate_pad(load_pad_csv(args.pad_csv), target_apcer=args.target_apcer)
            if args.pad_csv is not None
            else None
        )
        initial = load_initial_parameters(args.parameters)
        report = build_report(
            match=match,
            pad=pad,
            dataset=args.dataset,
            model_version=args.model_version,
            operator=args.operator,
            initial_parameters=initial,
        )
        json_path = write_report_json(report, args.out_json)
        markdown_path = (
            write_report_markdown(report, args.out_md) if args.out_md is not None else None
        )
    except (CalibrationError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if match is not None:
        print(
            "tau_match="
            f"{match.tau_match.threshold:.6f} "
            f"(FMR={match.tau_match.metrics.false_accept_rate:.2%}, "
            f"FRR={match.tau_match.metrics.false_reject_rate:.2%})"
        )
        if match.delta_margin is not None:
            print(f"delta_margin={match.delta_margin.threshold:.6f}")
    if pad is not None:
        print(
            "tau_pad="
            f"{pad.tau_pad.threshold:.6f} "
            f"(APCER={pad.tau_pad.metrics.false_accept_rate:.2%}, "
            f"BPCER={pad.tau_pad.metrics.false_reject_rate:.2%})"
        )
    print(f"JSON: {json_path}")
    if markdown_path is not None:
        print(f"Markdown: {markdown_path}")
    print(f"Data memadai (aturan tiga): {'ya' if report.data_sufficient else 'belum'}")
    for warning in report.warnings:
        print(f"peringatan: {warning}")
    if args.require_sufficient and not report.data_sufficient:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
