"""Model Pydantic amplop event dan validasi payload.

Pemilik: ST — ST-03.
Rujukan: SSOT §8.2, §8.4.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import StatusKamera

ULID_PATTERN: Final = r"^[0-9A-HJKMNP-TV-Z]{26}$"
NODE_ID_PATTERN: Final = r"^node-[a-z0-9-]{1,32}$"
TIMESTAMP_PATTERN: Final = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"\.[0-9]{3}\+07:00$"
)
HASH_PATTERN: Final = r"^[0-9a-f]{64}$"
SIGNATURE_PATTERN: Final = r"^[A-Za-z0-9+/]{86}==$"


class EventType(StrEnum):
    DETECTED = "DETECTED"
    T1_QUALITY = "T1_QUALITY"
    PAD_REJECT = "PAD_REJECT"
    UNMATCHED_COUNT = "UNMATCHED_COUNT"
    CAMERA_STATUS = "CAMERA_STATUS"
    HEARTBEAT = "HEARTBEAT"
    LOCAL_VERIFY = "LOCAL_VERIFY"
    ENROLLED = "ENROLLED"
    TEMPLATE_DELETED = "TEMPLATE_DELETED"
    CONFIG_APPLIED = "CONFIG_APPLIED"
    NODE_START = "NODE_START"


class PayloadModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DetectedPayload(PayloadModel):
    siswa_id: str = Field(min_length=1)
    skor_match: float = Field(ge=0, le=1)
    margin: float = Field(ge=0, le=1)
    skor_pad: float = Field(ge=0, le=1)
    waktu_lintas: str = Field(pattern=TIMESTAMP_PATTERN)
    track_id: int = Field(ge=0)
    model_version: str = Field(min_length=1)


class T1QualityPayload(PayloadModel):
    waktu_lintas: str = Field(pattern=TIMESTAMP_PATTERN)
    crop_layak: bool
    track_id: int = Field(ge=0)


class PadRejectPayload(PayloadModel):
    kandidat_siswa_id: Annotated[str, Field(min_length=1)] | None
    skor_pad: float = Field(ge=0, le=1)
    waktu_lintas: str = Field(pattern=TIMESTAMP_PATTERN)
    track_id: int = Field(ge=0)


class UnmatchedCountPayload(PayloadModel):
    jumlah: int = Field(ge=0)
    jendela_mulai: str = Field(pattern=TIMESTAMP_PATTERN)
    jendela_akhir: str = Field(pattern=TIMESTAMP_PATTERN)


class CameraStatusPayload(PayloadModel):
    status: StatusKamera
    sejak: str = Field(pattern=TIMESTAMP_PATTERN)
    detail: str | None


class HeartbeatPayload(PayloadModel):
    cpu_pct: float = Field(ge=0, le=100)
    ram_mb: float = Field(ge=0)
    disk_free_mb: float = Field(ge=0)
    fps: float = Field(ge=0)
    skew_ms: float


class LocalVerifyPayload(PayloadModel):
    sesi_id: str = Field(min_length=1)
    guru_id: str = Field(min_length=1)
    hitung_kepala: int = Field(ge=0)
    audit: list[dict[str, Any]]
    konfirmasi: list[dict[str, Any]]
    koreksi: list[dict[str, Any]]


class EnrolledPayload(PayloadModel):
    siswa_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    jumlah_template: int = Field(ge=0)


class TemplateDeletedPayload(PayloadModel):
    siswa_id: str = Field(min_length=1)
    alasan: str = Field(min_length=1)


class ConfigAppliedPayload(PayloadModel):
    config_version: int = Field(ge=0)
    profil_version: int = Field(ge=0)


class NodeStartPayload(PayloadModel):
    versi_software: str = Field(min_length=1)
    alasan: str = Field(min_length=1)


PAYLOAD_MODELS: dict[EventType, type[PayloadModel]] = {
    EventType.DETECTED: DetectedPayload,
    EventType.T1_QUALITY: T1QualityPayload,
    EventType.PAD_REJECT: PadRejectPayload,
    EventType.UNMATCHED_COUNT: UnmatchedCountPayload,
    EventType.CAMERA_STATUS: CameraStatusPayload,
    EventType.HEARTBEAT: HeartbeatPayload,
    EventType.LOCAL_VERIFY: LocalVerifyPayload,
    EventType.ENROLLED: EnrolledPayload,
    EventType.TEMPLATE_DELETED: TemplateDeletedPayload,
    EventType.CONFIG_APPLIED: ConfigAppliedPayload,
    EventType.NODE_START: NodeStartPayload,
}


class EventEnvelope(BaseModel):
    """Amplop event node; payload divalidasi sesuai field type."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(pattern=ULID_PATTERN)
    node_id: str = Field(pattern=NODE_ID_PATTERN)
    seq: int = Field(ge=1)
    type: EventType
    ts: str = Field(pattern=TIMESTAMP_PATTERN)
    payload: Any
    clock_suspect: bool
    prev_hash: str = Field(pattern=HASH_PATTERN)
    hash: str = Field(pattern=HASH_PATTERN)
    sig: str = Field(pattern=SIGNATURE_PATTERN)

    @model_validator(mode="after")
    def _validate_payload(self) -> Self:
        self.payload = PAYLOAD_MODELS[self.type].model_validate(self.payload)
        return self


def validate_event(data: Mapping[str, Any]) -> EventEnvelope:
    """Validasi satu event terhadap model amplop dan payload."""

    return EventEnvelope.model_validate(dict(data))


def validate_event_json(data: str | bytes) -> EventEnvelope:
    """Validasi event dari JSON mentah."""

    return EventEnvelope.model_validate_json(data)
