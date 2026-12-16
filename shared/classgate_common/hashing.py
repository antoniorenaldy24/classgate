"""Hash JCS dan rantai hash event ClassGate.

Pemilik: ST — ST-03.
Rujukan: SSOT §8.2, §8.3.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, Final

import rfc8785

BODY_FIELDS: Final[tuple[str, ...]] = (
    "event_id",
    "node_id",
    "seq",
    "type",
    "ts",
    "payload",
    "clock_suspect",
)


def canonical_json(value: Any) -> bytes:
    """Kanonikalisasi RFC 8785 (JCS)."""

    return rfc8785.dumps(value)


def genesis_hash(node_id: str) -> str:
    """Hash genesis untuk event pertama sebuah node."""

    return hashlib.sha256(f"GENESIS:{node_id}".encode()).hexdigest()


def event_body(event: Mapping[str, Any]) -> dict[str, Any]:
    """Ambil field body event yang di-hash, tanpa prev_hash/hash/sig."""

    return {field: event[field] for field in BODY_FIELDS}


def hash_event(prev_hash: str, body: Mapping[str, Any]) -> str:
    """Hitung hash event dari hash sebelumnya dan body event."""

    material = prev_hash.encode("utf-8") + b"\n" + canonical_json(dict(body))
    return hashlib.sha256(material).hexdigest()


def compute_event_hash(event: Mapping[str, Any]) -> str:
    """Hitung ulang hash event yang sudah memiliki field prev_hash."""

    return hash_event(str(event["prev_hash"]), event_body(event))


def verify_event_hash(event: Mapping[str, Any]) -> bool:
    """Periksa apakah field hash cocok dengan isi event."""

    return compute_event_hash(event) == event.get("hash")
