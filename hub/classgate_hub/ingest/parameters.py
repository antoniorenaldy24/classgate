"""Nilai awal parameter sistem yang dikirim ke node.

Pemilik: ST — ST-06.
Rujukan: SSOT §13, contracts/config.schema.json.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.models import ParameterSistem

DEFAULT_PARAMETERS: Final[dict[str, Any]] = {
    "proc_fps": 12,
    "proc_width": 1280,
    "proc_height": 720,
    "min_face_px": 80,
    "max_yaw_deg": 25,
    "max_pitch_deg": 20,
    # Belum dikalibrasi (persentil-10 data S1). 0 = saringan ketajaman netral,
    # sama dengan nilai bawaan QualityGate di node.
    "min_sharpness": 0,
    "n_min": 5,
    "k_best": 3,
    "max_crops_per_track": 10,
    "tau_pad": 0.70,
    "tau_match": 0.65,
    "delta_margin": 0.05,
    "track_max_age_s": 1.0,
    "decision_timeout_s": 3.0,
    "gate_hysteresis_px": 10,
    "led_ms": 1500,
    "late_tolerance_min": 10,
    "pre_session_window_min": 15,
    "wa_send_start": "06:30",
    "wa_send_end": "17:00",
    "wa_mode": "SHADOW",
    "ess_alpha": 0.30,
    "ess_n_min": 10,
    "ess_l1": 0.10,
    "ess_l2": 0.20,
    "ess_l3": 0.35,
    "coverage_ok_pct": 90,
    "coverage_degraded_pct": 50,
    # Diukur saat PQT (lensa ditutup, kamera digeser). None = pemeriksaan mati.
    "occluded_max_mean": None,
    "occluded_max_std": None,
    "moved_min_similarity": None,
}


def system_parameters(session: Session) -> dict[str, Any]:
    """Nilai SSOT §13 yang ditimpa isi tabel ``parameter_sistem``."""

    stored = {
        row.kunci: row.nilai
        for row in session.scalars(select(ParameterSistem)).all()
        if row.kunci in DEFAULT_PARAMETERS
    }
    return {**DEFAULT_PARAMETERS, **stored}


__all__ = ["DEFAULT_PARAMETERS", "system_parameters"]
