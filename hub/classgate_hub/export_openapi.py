"""Ekspor OpenAPI hub ke contracts/hub.openapi.json."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from classgate_hub.app import create_app

DEFAULT_OUTPUT = Path("contracts/hub.openapi.json")


def render_openapi() -> str:
    """Hasilkan OpenAPI dari aplikasi FastAPI aktif."""

    return json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Tulis atau periksa kontrak OpenAPI."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    rendered = render_openapi()
    output: Path = args.output
    if args.check:
        if not output.exists():
            print(f"OpenAPI belum ada: {output}")
            return 1
        if output.read_text(encoding="utf-8") != rendered:
            print(f"OpenAPI tidak sinkron: {output}")
            return 1
        print(f"OpenAPI sinkron: {output}")
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"OpenAPI ditulis: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
