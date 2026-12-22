"""Batas nilai ambang yang boleh diubah Admin TI (A-05).

Pemilik: RPL — RPL-14.
Rujukan: SSOT §13, contracts/config.schema.json.

Nilai bertanda "tetap" di SSOT dan jam kirim WhatsApp tidak ada di sini: bagian
hub yang memakainya membaca konstanta, sehingga mengubahnya di tabel tidak akan
berpengaruh.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final

from classgate_common.timeutil import now_wib
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import ParameterSistem
from classgate_hub.services.audit import record_audit

from .parameters import DEFAULT_PARAMETERS, system_parameters


@dataclass(frozen=True)
class Rule:
    """Satu ambang: nama tampilan, rentang, dan dasar pengukurannya."""

    label: str
    low: float
    high: float
    basis: str
    whole: bool = False
    optional: bool = False


RULES: Final[dict[str, Rule]] = {
    "proc_fps": Rule("Frame diproses per detik", 1, 30, "Benchmark G-1", whole=True),
    "proc_width": Rule("Lebar gambar proses (px)", 320, 1920, "Benchmark G-1", whole=True),
    "proc_height": Rule("Tinggi gambar proses (px)", 180, 1080, "Benchmark G-1", whole=True),
    "min_face_px": Rule("Lebar wajah minimum (px)", 20, 400, "PQT", whole=True),
    "max_yaw_deg": Rule("Batas toleh kiri/kanan (derajat)", 5, 90, "PQT"),
    "max_pitch_deg": Rule("Batas tunduk/tengadah (derajat)", 5, 90, "PQT"),
    "min_sharpness": Rule("Ketajaman minimum", 0, 10_000, "PQT, persentil-10 data S1"),
    "n_min": Rule("Jumlah frame layak minimum", 1, 60, "PQT", whole=True),
    "tau_pad": Rule("Ambang keaslian wajah", 0, 1, "Kalibrasi"),
    "tau_match": Rule("Ambang kecocokan wajah", 0, 1, "Kalibrasi"),
    "delta_margin": Rule("Selisih kandidat pertama dan kedua", 0, 1, "Kalibrasi"),
    "track_max_age_s": Rule("Lintasan hilang setelah (detik)", 0.1, 10, "PQT"),
    "decision_timeout_s": Rule("Batas waktu keputusan (detik)", 0.5, 30, "PQT"),
    "gate_hysteresis_px": Rule("Toleransi garis pintu (px)", 0, 200, "PQT"),
    "coverage_ok_pct": Rule("Cakupan kamera baik (%)", 0, 100, "C500"),
    "coverage_degraded_pct": Rule("Cakupan kamera terganggu (%)", 0, 100, "C500"),
    "occluded_max_mean": Rule(
        "Kamera tertutup: terang rata-rata maksimum", 0, 255, "PQT", optional=True
    ),
    "occluded_max_std": Rule("Kamera tertutup: variasi maksimum", 0, 255, "PQT", optional=True),
    "moved_min_similarity": Rule("Kamera bergeser: kemiripan minimum", 0, 1, "PQT", optional=True),
}


def _number(key: str, value: Any) -> int | float | None:
    rule = RULES[key]
    if value is None and rule.optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ApiError("NILAI_TIDAK_VALID", f"{rule.label} harus berupa angka.", status_code=422)
    if rule.whole and value != int(value):
        raise ApiError("NILAI_TIDAK_VALID", f"{rule.label} harus bilangan bulat.", status_code=422)
    if not rule.low <= value <= rule.high:
        raise ApiError(
            "NILAI_TIDAK_VALID",
            f"{rule.label} harus antara {rule.low:g} dan {rule.high:g}.",
            status_code=422,
        )
    return int(value) if rule.whole else value


def set_parameter(session: Session, key: str, value: Any, *, actor: uuid.UUID) -> Any:
    """Simpan satu ambang dan catat nilai lama serta barunya di log audit."""

    if key not in RULES:
        raise ApiError("PARAMETER_TIDAK_DIKENAL", "Ambang ini tidak dapat diubah.", status_code=404)
    number = _number(key, value)
    current = system_parameters(session)
    after = current | {key: number}
    if after["coverage_degraded_pct"] > after["coverage_ok_pct"]:
        raise ApiError(
            "NILAI_TIDAK_VALID",
            "Cakupan terganggu tidak boleh melebihi cakupan baik.",
            status_code=422,
        )
    row = session.get(ParameterSistem, key)
    if row is None:
        row = ParameterSistem(kunci=key, nilai=number)
        session.add(row)
    row.nilai, row.diubah_oleh, row.diubah_pada = number, actor, now_wib()
    record_audit(
        session,
        aktor=actor,
        aksi="PARAMETER_DIUBAH",
        objek=f"parameter:{key}",
        detail={"lama": current[key], "baru": number, "bawaan": DEFAULT_PARAMETERS[key]},
    )
    session.commit()
    return number


__all__ = ["RULES", "Rule", "set_parameter"]
