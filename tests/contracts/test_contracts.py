"""Validasi kontrak J-01 terhadap fixture event."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EVENT_SCHEMA = ROOT / "contracts" / "event.schema.json"
EVENTS_DIR = ROOT / "contracts" / "fixtures" / "events"
EVENT_TYPES = (
    "DETECTED",
    "T1_QUALITY",
    "PAD_REJECT",
    "UNMATCHED_COUNT",
    "CAMERA_STATUS",
    "HEARTBEAT",
    "LOCAL_VERIFY",
    "ENROLLED",
    "TEMPLATE_DELETED",
    "CONFIG_APPLIED",
    "NODE_START",
)


def _check_jsonschema() -> str:
    executable = shutil.which("check-jsonschema")
    assert executable is not None, "check-jsonschema harus tersedia sebagai dependensi dev"
    return executable


def _validate(paths: list[Path]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_check_jsonschema(), "--schemafile", str(EVENT_SCHEMA), *map(str, paths)],
        capture_output=True,
        text=True,
    )


def test_fixture_counts_per_event_type() -> None:
    """Setiap jenis event punya tiga contoh valid dan tiga contoh tidak valid."""
    for event_type in EVENT_TYPES:
        assert len(list(EVENTS_DIR.glob(f"{event_type}.valid.*.json"))) == 3
        assert len(list(EVENTS_DIR.glob(f"{event_type}.invalid.*.json"))) == 3


def test_all_valid_event_examples_pass() -> None:
    """Semua contoh valid harus lolos check-jsonschema."""
    files = sorted(EVENTS_DIR.glob("*.valid.*.json"))
    assert files
    result = _validate(files)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "event_file",
    sorted(EVENTS_DIR.glob("*.invalid.*.json")),
    ids=lambda path: path.name,
)
def test_invalid_event_examples_fail(event_file: Path) -> None:
    """Setiap contoh tidak valid harus ditolak check-jsonschema."""
    result = _validate([event_file])
    assert result.returncode != 0, f"{event_file.name} seharusnya tidak valid"


def test_hash_vector_events_are_schema_valid(tmp_path: Path) -> None:
    """Event di hash_vectors.json harus memenuhi skema event."""
    fixture = json.loads(
        (ROOT / "contracts" / "fixtures" / "hash_vectors.json").read_text(encoding="utf-8")
    )
    event_files = []
    for index, vector in enumerate(fixture["vectors"], start=1):
        path = tmp_path / f"hash-vector-{index}.json"
        path.write_text(json.dumps(vector["event"], ensure_ascii=False), encoding="utf-8")
        event_files.append(path)
    result = _validate(event_files)
    assert result.returncode == 0, result.stdout + result.stderr
