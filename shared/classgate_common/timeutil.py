"""Utilitas waktu WIB dan deteksi selisih jam.

Pemilik: ST — ST-03.
Rujukan: SSOT §9.9.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final

WIB: Final = timezone(timedelta(hours=7), name="WIB")
CLOCK_WARN_MS: Final = 2_000.0
CLOCK_SUSPECT_MS: Final = 30_000.0


def _system_clock() -> datetime:
    return datetime.now(WIB)


def now_wib() -> datetime:
    """Waktu sekarang dalam WIB.

    Satu-satunya sumber waktu aturan bisnis di hub dan node. Uji e2e memutar hari sekolah
    dengan mengganti ``_system_clock``, jadi jangan memanggil ``datetime.now`` langsung.
    """

    return _system_clock()


def format_timestamp(value: datetime) -> str:
    """Format waktu menjadi ISO 8601 WIB dengan presisi milidetik."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=WIB)
    return value.astimezone(WIB).isoformat(timespec="milliseconds")


def parse_timestamp(value: str) -> datetime:
    """Parse ISO 8601; nilai tanpa zona waktu dianggap WIB."""

    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=WIB)
    return parsed


def clock_skew_ms(node_ts: str | datetime, hub_ts: str | datetime) -> float:
    """Selisih absolut jam node dan hub dalam milidetik."""

    node_value = parse_timestamp(node_ts) if isinstance(node_ts, str) else node_ts
    hub_value = parse_timestamp(hub_ts) if isinstance(hub_ts, str) else hub_ts
    return abs((node_value - hub_value).total_seconds()) * 1000.0


def is_clock_warning(node_ts: str | datetime, hub_ts: str | datetime) -> bool:
    """True bila selisih jam melewati ambang peringatan > 2 s."""

    return clock_skew_ms(node_ts, hub_ts) > CLOCK_WARN_MS


def is_clock_suspect(node_ts: str | datetime, hub_ts: str | datetime) -> bool:
    """True bila selisih jam melewati ambang clock_suspect > 30 s."""

    return clock_skew_ms(node_ts, hub_ts) > CLOCK_SUSPECT_MS


@dataclass(frozen=True)
class ClockSkew:
    """Hasil evaluasi selisih jam node terhadap hub."""

    milliseconds: float
    warning: bool
    suspect: bool


def evaluate_clock_skew(node_ts: str | datetime, hub_ts: str | datetime) -> ClockSkew:
    """Hitung selisih sekaligus status peringatan dan suspect."""

    milliseconds = clock_skew_ms(node_ts, hub_ts)
    return ClockSkew(
        milliseconds=milliseconds,
        warning=milliseconds > CLOCK_WARN_MS,
        suspect=milliseconds > CLOCK_SUSPECT_MS,
    )
