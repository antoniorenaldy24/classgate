"""Uji inti ST-03: hash, tanda tangan, enkripsi, event, dan waktu."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import rfc8785
from classgate_common import crypto, signing, timeutil
from classgate_common.enums import (
    Aal,
    AlasanPnc,
    Cakupan,
    StatusHadir,
)
from classgate_common.events import (
    EventType,
    validate_event,
    validate_event_json,
)
from classgate_common.hashing import (
    compute_event_hash,
    event_body,
    genesis_hash,
    hash_event,
    verify_event_hash,
)
from classgate_common.signing import (
    public_key_base64,
    public_key_from_base64,
    request_message,
    sign_bytes,
    sign_request,
    verify_bytes,
    verify_request,
)
from cryptography.exceptions import InvalidTag
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
HASH_VECTORS = json.loads(
    (ROOT / "contracts" / "fixtures" / "hash_vectors.json").read_text(encoding="utf-8")
)
EVENTS_DIR = ROOT / "contracts" / "fixtures" / "events"
VALID_EVENT_FILES = sorted(EVENTS_DIR.glob("*.valid.*.json"))
INVALID_EVENT_FILES = sorted(EVENTS_DIR.glob("*.invalid.*.json"))


@pytest.fixture(scope="module")
def signing_key() -> signing.Ed25519PrivateKey:
    return signing.private_key_from_seed(bytes(HASH_VECTORS["test_keys"]["signing_seed_bytes"]))


@pytest.fixture(scope="module")
def public_key() -> signing.Ed25519PublicKey:
    return public_key_from_base64(HASH_VECTORS["test_keys"]["public_key_base64"])


def test_hash_vectors_match() -> None:
    """JCS, hash, dan signature cocok dengan vektor kontrak."""

    previous = genesis_hash("node-x1")
    for vector in HASH_VECTORS["vectors"]:
        event = vector["event"]
        body = event_body(event)
        assert rfc8785.dumps(body).decode("utf-8") == vector["jcs"]
        assert hash_event(previous, body) == event["hash"]
        assert event["prev_hash"] == previous
        assert compute_event_hash(event) == event["hash"]
        assert verify_event_hash(event)
        previous = event["hash"]


def test_event_and_request_signatures(
    signing_key: signing.Ed25519PrivateKey,
    public_key: signing.Ed25519PublicKey,
) -> None:
    """Ed25519 menandatangani event, hash, dan permintaan node."""

    public_key_from_base64(public_key_base64(public_key))
    assert signing.verify_event(public_key, HASH_VECTORS["vectors"][0]["event"])
    assert not signing.verify_event(
        public_key,
        {**HASH_VECTORS["vectors"][0]["event"], "sig": "rusak"},
    )

    message = request_message(
        "node-x1",
        "2026-12-28T07:00:00.000+07:00",
        "/api/v1/nodes/node-x1/config",
    )
    signature = sign_bytes(signing_key, message)
    assert verify_bytes(public_key, message, signature)
    assert (
        sign_request(
            signing_key,
            "node-x1",
            "2026-12-28T07:00:00.000+07:00",
            "/api/v1/nodes/node-x1/config",
        )
        == signature
    )
    assert verify_request(
        public_key,
        "node-x1",
        "2026-12-28T07:00:00.000+07:00",
        "/api/v1/nodes/node-x1/config",
        signature,
    )
    assert not verify_request(public_key, "node-x1", "salah", "/config", signature)
    assert not verify_bytes(public_key, message, "bukan base64!")


def test_signing_helpers_and_boundaries(
    signing_key: signing.Ed25519PrivateKey,
    public_key: signing.Ed25519PublicKey,
) -> None:
    """Kunci acak, seed, signature event, dan input rusak."""

    event = HASH_VECTORS["vectors"][0]["event"]
    assert signing.sign_event(signing_key, event) == event["sig"]
    assert signing.sign_hash(signing_key, event["hash"]) == event["sig"]
    assert signing.private_key_seed(signing_key) == bytes(
        HASH_VECTORS["test_keys"]["signing_seed_bytes"]
    )
    assert len(signing.private_key_seed(signing.generate_private_key())) == 32
    with pytest.raises(ValueError):
        signing.generate_private_key(b"pendek")
    with pytest.raises(ValueError):
        public_key_from_base64("bukan-base64!")
    assert not signing.verify_hash(public_key, "bukan-hex", event["sig"])


def test_aes_gcm_and_key_file(tmp_path: Path) -> None:
    """AES-256-GCM, AAD, deteksi tamper, dan kunci berkas 0600."""

    key = crypto.generate_key()
    assert len(key) == 32
    payload = b"data hadir siswa"
    encrypted = crypto.encrypt(payload, key, b"sis-0101")
    assert crypto.decrypt(encrypted, key, b"sis-0101") == payload
    with pytest.raises(InvalidTag):
        crypto.decrypt(encrypted, key, b"sis-0102")
    tampered = bytearray(encrypted)
    tampered[-1] ^= 1
    with pytest.raises(InvalidTag):
        crypto.decrypt(bytes(tampered), key, b"sis-0101")
    with pytest.raises(ValueError):
        crypto.encrypt(payload, b"pendek")
    with pytest.raises(ValueError):
        crypto.decrypt(b"pendek", key)

    key_path = tmp_path / "secret.key"
    crypto.save_key(key_path, key)
    assert crypto.load_key(key_path) == key
    if os.name != "nt":
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    created = crypto.load_or_create_key(tmp_path / "baru.key")
    assert crypto.load_or_create_key(tmp_path / "baru.key") == created


def test_time_helpers() -> None:
    """Format WIB, parsing, dan ambang selisih jam SSOT §9.9."""

    moment = datetime(2026, 12, 28, 7, 3, 12, 481_000, tzinfo=timeutil.WIB)
    assert timeutil.format_timestamp(moment) == "2026-12-28T07:03:12.481+07:00"
    assert timeutil.parse_timestamp("2026-12-28T00:03:12.481Z").hour == 0
    assert timeutil.parse_timestamp("2026-12-28T07:03:12.481+07:00") == moment
    assert (
        timeutil.format_timestamp(datetime(2026, 12, 28, 7, 3)) == "2026-12-28T07:03:00.000+07:00"
    )
    assert timeutil.parse_timestamp("2026-12-28T07:03:12.481").tzinfo is timeutil.WIB
    assert timeutil.now_wib().tzinfo is timeutil.WIB

    later = moment + timedelta(seconds=31)
    assert timeutil.clock_skew_ms(moment, later) == 31_000.0
    assert timeutil.is_clock_warning(moment, later)
    assert timeutil.is_clock_suspect(moment, later)
    assert timeutil.evaluate_clock_skew(moment, moment).warning is False
    assert timeutil.evaluate_clock_skew(moment, moment + timedelta(seconds=2)) == (
        timeutil.ClockSkew(2_000.0, False, False)
    )
    assert timeutil.evaluate_clock_skew(moment, moment + timedelta(seconds=31)).suspect


@pytest.mark.parametrize("event_file", VALID_EVENT_FILES, ids=lambda path: path.name)
def test_valid_fixtures_pass_pydantic(event_file: Path) -> None:
    """Semua contoh valid J-01 lolos model event."""

    event = validate_event(json.loads(event_file.read_text(encoding="utf-8")))
    assert event.type in set(EventType)
    assert event.payload is not None


@pytest.mark.parametrize("event_file", INVALID_EVENT_FILES, ids=lambda path: path.name)
def test_invalid_fixtures_fail_pydantic(event_file: Path) -> None:
    """Semua contoh tidak valid J-01 ditolak model event."""

    with pytest.raises(ValidationError):
        validate_event(json.loads(event_file.read_text(encoding="utf-8")))


def test_event_json_and_roundtrip() -> None:
    """Event dapat dibaca dari JSON dan payload tetap dapat didump."""

    raw = VALID_EVENT_FILES[0].read_text(encoding="utf-8")
    event = validate_event_json(raw)
    assert validate_event(json.loads(raw)) == event
    dumped = event.model_dump(mode="json")
    assert dumped["type"] == event.type.value
    assert dumped["payload"]


def test_enum_values() -> None:
    """Nilai enum inti sesuai SSOT §8.1."""

    from classgate_common.enums import ENUM_GROUPS

    assert StatusHadir.HADIR.value == "HADIR"
    assert Aal.AAL2.value == "AAL2"
    assert Cakupan.DEGRADED.value == "DEGRADED"
    assert AlasanPnc.PENDING_LEAVE.value == "PENDING_LEAVE"
    assert len(ENUM_GROUPS) == 18
