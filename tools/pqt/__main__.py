"""CLI PQT SC-13.

Contoh:
    python -m tools.pqt evaluate \
        --observations data/pqt_observations.json \
        --out-json tools/pqt/out/report.json \
        --out-md tools/pqt/out/laporan.md

    python -m tools.pqt profile \
        --config data/profil_penempatan.json \
        --ref-image frame_referensi.png \
        --observations data/pqt_observations.json \
        --out-yaml tools/pqt/out/profile.yaml
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
from classgate_node.pqt import STATUS_LULUS, PqtError

from . import (
    build_report,
    evaluate_observations,
    load_observations_json,
    load_profile_config,
    prepare_profile_output,
    write_profile_yaml,
    write_report_json,
    write_report_markdown,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.pqt",
        description="Evaluasi PQT S1-S7 dan susun profil penempatan.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    evaluate_parser = subparsers.add_parser(
        "evaluate",
        help="hitung metrik S1-S7 dan kelayakan kunci profil",
    )
    evaluate_parser.add_argument(
        "--observations",
        type=Path,
        required=True,
        help="JSON observasi PQT pseudonim",
    )
    evaluate_parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("tools/pqt/out/report.json"),
        help="tujuan laporan JSON (default: tools/pqt/out/report.json)",
    )
    evaluate_parser.add_argument(
        "--out-md",
        type=Path,
        help="tujuan laporan Markdown",
    )
    evaluate_parser.add_argument("--dataset", default="dataset belum diberi nama")
    evaluate_parser.add_argument("--tanggal", default=None)
    evaluate_parser.add_argument("--jumlah-relawan", type=int, default=None)
    evaluate_parser.add_argument(
        "--require-eligible",
        action="store_true",
        help="keluar dengan kode 2 bila tombol Kunci Profil belum aktif",
    )

    profile_parser = subparsers.add_parser(
        "profile",
        help="bangun placement_profile dan dokumen profil YAML",
    )
    profile_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="JSON koordinat ROI/gate line/masker dan metadata node",
    )
    profile_parser.add_argument(
        "--ref-image",
        type=Path,
        default=None,
        help="citra referensi adegan untuk menghitung ref_hash di RAM",
    )
    profile_parser.add_argument(
        "--ref-hash",
        default=None,
        help="ref_hash eksplisit (mis. dari hash referensi yang sudah dihitung)",
    )
    profile_parser.add_argument(
        "--observations",
        type=Path,
        default=None,
        help="JSON observasi PQT untuk memeriksa kelayakan status LULUS",
    )
    profile_parser.add_argument(
        "--out-yaml",
        type=Path,
        default=Path("tools/pqt/out/profile.yaml"),
        help="tujuan dokumen profil YAML (default: tools/pqt/out/profile.yaml)",
    )
    profile_parser.add_argument(
        "--flat-out",
        type=Path,
        default=None,
        help="opsional: tulis placement_profile datar untuk ConfigSync",
    )
    profile_parser.add_argument(
        "--require-eligible",
        action="store_true",
        help="keluar dengan kode 2 bila profil belum layak dikunci (status != LULUS)",
    )
    return parser


def _run_evaluate(args: argparse.Namespace) -> int:
    payload = load_observations_json(args.observations)
    evaluation = evaluate_observations(payload)
    report = build_report(
        evaluation,
        dataset=args.dataset,
        tanggal=args.tanggal,
        jumlah_relawan=args.jumlah_relawan,
    )
    json_path = write_report_json(report, args.out_json)
    markdown_path = write_report_markdown(report, args.out_md) if args.out_md is not None else None
    lock = evaluation.lock
    print(f"Kunci Profil aktif: {'ya' if lock.kunci_aktif else 'tidak'}")
    for blocker in lock.blockers:
        print(f"penghalang: {blocker}")
    print(f"JSON: {json_path}")
    if markdown_path is not None:
        print(f"Markdown: {markdown_path}")
    if args.require_eligible and not lock.kunci_aktif:
        return 2
    return 0


def _run_profile(args: argparse.Namespace) -> int:
    config = load_profile_config(args.config)
    evaluation = None
    if args.observations is not None:
        evaluation = evaluate_observations(load_observations_json(args.observations))
    image = None
    if args.ref_image is not None:
        image = cv2.imread(str(args.ref_image), cv2.IMREAD_COLOR)
        if image is None:
            raise PqtError(f"citra referensi tidak dapat dibaca: {args.ref_image}")
    profile, document = prepare_profile_output(
        config,
        ref_image=image,
        ref_hash=args.ref_hash,
        evaluation=evaluation,
    )
    yaml_path = write_profile_yaml(document, args.out_yaml)
    flat_path = None
    if args.flat_out is not None:
        flat_path = write_profile_yaml(profile, args.flat_out)
    print(f"Status profil: {document.get('status')}")
    print(f"ref_hash: {profile.get('ref_hash')}")
    print(f"YAML: {yaml_path}")
    if flat_path is not None:
        print(f"Placement profile: {flat_path}")
    if evaluation is not None:
        print(f"Kunci Profil aktif: {'ya' if evaluation.lock.kunci_aktif else 'tidak'}")
        for blocker in evaluation.lock.blockers:
            print(f"penghalang: {blocker}")
    if args.require_eligible and document.get("status") != STATUS_LULUS:
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "evaluate":
            return _run_evaluate(args)
        return _run_profile(args)
    except (PqtError, TypeError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
