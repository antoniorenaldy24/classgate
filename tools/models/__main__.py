"""CLI ``python -m tools.models`` untuk ``make models`` (SC-17)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    DEFAULT_DEST,
    DEFAULT_MANIFEST,
    ModelRegistryError,
    fetch_models,
    filter_entries,
    load_manifest,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.models",
        description=(
            "Unduh model ONNX yang tercatat di models/manifest.yaml, verifikasi "
            "sha256, dan tulis ke models/ tanpa meng-commit bobot."
        ),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="path manifest model (default: models/manifest.yaml)",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help="direktori tujuan berkas model (default: models)",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NAMA",
        help="hanya unduh model dengan nama tertentu (boleh berulang)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="unduh ulang walaupun berkas sudah ada dan sha256 cocok",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        entries = filter_entries(load_manifest(args.manifest), args.only)
        results = fetch_models(entries, args.dest, force=args.force)
    except (ModelRegistryError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    for result in results:
        label = "sudah ada" if result.status == "sudah-ada" else "diunduh"
        print(f"[{label}] {result.nama} -> {result.path} (sha256 {result.sha256[:12]}...)")
    print(f"{len(results)} model siap di {args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
