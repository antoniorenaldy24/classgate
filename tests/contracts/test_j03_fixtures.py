"""Validasi data fiktif dan skenario emas J-03."""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "contracts" / "fixtures"
SCENARIOS = FIXTURES / "scenarios"
EVENT_SCHEMA = ROOT / "contracts" / "event.schema.json"

SCENARIO_SLUGS = {
    "tc19-k2-inheritance",
    "tc20-k4-reset",
    "tc21-hitung-kepala",
    "tc22-terlambat-pasca-verifikasi",
    "tc23-tainted-release-aal1",
    "session-gap",
    "spot-mismatch",
    "izin-menunggu",
    "ess-4-minggu",
}


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_roster_32_siswa_sintetis() -> None:
    roster = _load("roster.json")
    siswa = roster["siswa"]
    assert len(siswa) == 32
    assert len({item["siswa_id"] for item in siswa}) == 32
    assert len({item["nisn"] for item in siswa}) == 32
    assert all(re.fullmatch(r"\d{10}", item["nisn"]) for item in siswa)
    assert all(re.fullmatch(r"\+62800000\d{4}", item["wali"]["no_whatsapp"]) for item in siswa)
    assert any(not item["opt_in"] for item in siswa)
    assert all(
        item["status_consent"] == ("AKTIF" if item["opt_in"] else "MENOLAK") for item in siswa
    )


def test_guru_dan_jadwal() -> None:
    guru = _load("guru.json")["guru"]
    jadwal = _load("jadwal.json")["sesi"]
    assert len(guru) == 6
    assert len(jadwal) == 25
    assert len({item["sesi_id"] for item in jadwal}) == 25
    guru_ids = {item["guru_id"] for item in guru}
    assert all(item["guru_id"] in guru_ids for item in jadwal)
    per_day: dict[str, int] = {}
    for item in jadwal:
        per_day[item["tanggal"]] = per_day.get(item["tanggal"], 0) + 1
    assert sorted(per_day.values()) == [5, 5, 5, 5, 5]
    assert all(item["reset_sebelum"] for item in jadwal if item["nomor"] in {1, 3, 4})
    assert not any(item["reset_sebelum"] for item in jadwal if item["nomor"] in {2, 5})


def test_csv_impor_sesuai_json() -> None:
    roster = _load("roster.json")["siswa"]
    guru = _load("guru.json")["guru"]
    jadwal = _load("jadwal.json")["sesi"]

    def rows(name: str) -> list[dict[str, str]]:
        with (FIXTURES / "impor" / name).open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    assert len(rows("siswa.csv")) == 32
    assert len(rows("wali_murid.csv")) == 32
    assert len(rows("guru.csv")) == len(guru)
    assert len(rows("jadwal.csv")) == len(jadwal)
    assert {row["siswa_id"] for row in rows("siswa.csv")} == {item["siswa_id"] for item in roster}


def test_scenarios_lengkap() -> None:
    assert {path.name for path in SCENARIOS.iterdir() if path.is_dir()} == SCENARIO_SLUGS
    for slug in SCENARIO_SLUGS:
        folder = SCENARIOS / slug
        assert (folder / "events.json").is_file()
        context = json.loads((folder / "context.json").read_text(encoding="utf-8"))
        expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        assert {"status_akhir", "pnc", "ess", "aig"} <= set(expected)
        session_ids = {item["sesi_id"] for item in context["sessions"]}
        scope = set(context["scope_siswa"])
        covered = {(item["siswa_id"], item["sesi_id"]) for item in expected["status_akhir"]}
        assert covered == {
            (siswa_id, session_id) for siswa_id in scope for session_id in session_ids
        }


def test_expected_ess_dan_pnc() -> None:
    tc23 = json.loads(
        (SCENARIOS / "tc23-tainted-release-aal1" / "expected.json").read_text(encoding="utf-8")
    )
    assert len(tc23["pnc"]) == 32
    assert all(item["keputusan"] == "RELEASE" and item["aal"] == "AAL1" for item in tc23["pnc"])

    tc21 = json.loads(
        (SCENARIOS / "tc21-hitung-kepala" / "expected.json").read_text(encoding="utf-8")
    )
    assert tc21["verification"]["simpan_diizinkan_sebelum_penandaan"] is False
    assert tc21["verification"]["siswa_wajib_ditandai"] == ["sis-0132"]

    ess = json.loads((SCENARIOS / "ess-4-minggu" / "expected.json").read_text(encoding="utf-8"))[
        "ess"
    ]
    assert [round(item["skor_ewma"], 6) for item in ess] == [0.105, 0.2085, 0.35595, 0.249165]
    assert [item["level_ess"] for item in ess] == ["L1", "L2", "L3", "L2"]


def test_event_schema_for_all_scenarios(tmp_path: Path) -> None:
    executable = shutil.which("check-jsonschema")
    assert executable is not None
    event_files = []
    for slug in sorted(SCENARIO_SLUGS):
        document = json.loads((SCENARIOS / slug / "events.json").read_text(encoding="utf-8"))
        for index, event in enumerate(document["events"], start=1):
            path = tmp_path / f"{slug}-{index:03d}.json"
            path.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
            event_files.append(str(path))
    result = subprocess.run(
        [executable, "--schemafile", str(EVENT_SCHEMA), *event_files],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("slug", sorted(SCENARIO_SLUGS))
def test_scenario_event_chain(slug: str) -> None:
    document = json.loads((SCENARIOS / slug / "events.json").read_text(encoding="utf-8"))
    public_key = Ed25519PublicKey.from_public_bytes(
        base64.b64decode(document["test_public_key_base64"])
    )
    previous = hashlib.sha256(("GENESIS:" + document["node_id"]).encode("utf-8")).hexdigest()
    for index, event in enumerate(document["events"], start=1):
        assert event["seq"] == index
        body = {
            key: event[key]
            for key in ("event_id", "node_id", "seq", "type", "ts", "payload", "clock_suspect")
        }
        digest = hashlib.sha256(previous.encode("utf-8") + b"\n" + rfc8785.dumps(body)).hexdigest()
        assert event["prev_hash"] == previous
        assert event["hash"] == digest
        public_key.verify(base64.b64decode(event["sig"]), bytes.fromhex(digest))
        previous = digest
