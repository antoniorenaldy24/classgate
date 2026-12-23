"""Model konfigurasi node, setara contracts/config.schema.json.

Pemilik: ST — ST-05.
Rujukan: SSOT §8.7, §13.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .events import NODE_ID_PATTERN
from .timeutil import parse_timestamp

Text = Annotated[str, Field(min_length=1)]
Ratio = Annotated[float, Field(ge=0, le=1)]
Percent = Annotated[float, Field(ge=0, le=100)]
Clock = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Point = tuple[float, float]
Polygon = Annotated[list[Point], Field(min_length=3)]
Positive = Annotated[int, Field(ge=1)]
Natural = Annotated[int, Field(ge=0)]
NonNegative = Annotated[float, Field(ge=0)]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClassConfig(ConfigModel):
    kelas_id: Text
    nama: Text


class RosterEntry(ConfigModel):
    siswa_id: Text
    nama: Text
    opt_in: bool


class TeacherEntry(ConfigModel):
    """Akun guru untuk verifikasi lokal; hanya pengampu dan wali kelas ini."""

    guru_id: Text
    nama: Text
    username: Text
    password_hash: Annotated[str, Field(min_length=1, repr=False)]


class ScheduleEntry(ConfigModel):
    sesi_id: Text
    mulai: Text
    selesai: Text
    mapel: Text
    reset_sebelum: bool
    guru_ids: list[Text]

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if parse_timestamp(self.mulai) >= parse_timestamp(self.selesai):
            raise ValueError("sesi harus selesai setelah mulai")
        return self


class ParameterConfig(ConfigModel):
    proc_fps: Positive
    proc_width: Positive
    proc_height: Positive
    min_face_px: Natural
    max_yaw_deg: float
    max_pitch_deg: float
    min_sharpness: NonNegative
    n_min: Natural
    k_best: Positive
    max_crops_per_track: Positive
    tau_pad: Ratio
    tau_match: Ratio
    delta_margin: Ratio
    track_max_age_s: NonNegative
    decision_timeout_s: NonNegative
    gate_hysteresis_px: NonNegative
    led_ms: Natural
    late_tolerance_min: Natural
    pre_session_window_min: Natural
    wa_send_start: Clock
    wa_send_end: Clock
    wa_mode: Text
    ess_alpha: Ratio
    ess_n_min: Natural
    ess_l1: Ratio
    ess_l2: Ratio
    ess_l3: Ratio
    coverage_ok_pct: Percent
    coverage_degraded_pct: Percent
    occluded_max_mean: Annotated[float, Field(ge=0, le=255)] | None
    occluded_max_std: Annotated[float, Field(ge=0, le=255)] | None
    moved_min_similarity: Ratio | None


class PlacementProfileConfig(ConfigModel):
    versi: Natural
    roi: Polygon | list[Polygon]
    gate_line: Annotated[list[Point], Field(min_length=2, max_length=2)]
    arah_masuk: Text
    masker: Polygon | list[Polygon]
    ref_hash: Text
    edge_signature_hex: Annotated[str, Field(pattern=r"^[0-9a-f]+$")] | None = None


class CameraConfig(ConfigModel):
    rtsp_url_ref: Annotated[str, Field(pattern=r"^env:[A-Z][A-Z0-9_]*$")]


class NodeCommand(ConfigModel):
    cmd_id: Text
    type: Literal["ENROLL_START", "TEMPLATE_DELETE", "PQT_START", "PQT_STOP", "RELOAD_PROFILE"]
    args: dict[str, Any] = Field(default_factory=dict)


class NodeConfig(ConfigModel):
    """Isi balasan ``GET /api/v1/nodes/{id}/config``."""

    config_version: Natural
    node_id: Annotated[str, Field(pattern=NODE_ID_PATTERN)]
    kelas: ClassConfig
    roster: list[RosterEntry]
    guru: list[TeacherEntry]
    jadwal: list[ScheduleEntry]
    parameter: ParameterConfig
    placement_profile: PlacementProfileConfig
    camera: CameraConfig
    commands: list[NodeCommand]


__all__ = [
    "NodeCommand",
    "NodeConfig",
    "ParameterConfig",
    "PlacementProfileConfig",
    "RosterEntry",
    "ScheduleEntry",
    "TeacherEntry",
]
