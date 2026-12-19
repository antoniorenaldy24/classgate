"""Kalibrasi ambang pengenalan dan PAD dari skor uji.

Pemilik: SC — SC-12.
Rujukan: SSOT §13, §14.1, §14.2 (TC-33), §15.1.

Modul ini **tidak** menjalankan model atau membaca citra. Ia menerima skor
yang sudah dihitung oleh pipeline (skor kemiripan genuine/impostor dan skor
PAD bona fide/attack), lalu menghitung:

- ``tau_match`` konservatif dengan nol salah terima pada data impostor,
- ``tau_match_target`` yang memenuhi target FMR secara empiris,
- ``delta_margin`` dari margin top-1 − top-2,
- ``tau_pad`` yang memenuhi APCER ≤ target dengan BPCER minimum,
- batas atas aturan tiga (rule of three) untuk klaim FMR/APCER.

Skor harus berasal dari data yang diizinkan (SSOT §17); modul ini tidak
menyimpan citra, identitas asli, atau rekaman. Semua keputusan hanya usulan:
nilai final wajib dicatat di ``log_audit`` dan disetujui Admin TI (SSOT §13).
"""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_TAU_MATCH = 0.65
DEFAULT_DELTA_MARGIN = 0.05
DEFAULT_TAU_PAD = 0.70
DEFAULT_TARGET_FMR = 0.01
DEFAULT_TARGET_APCER = 0.05
DEFAULT_TARGET_FRR = 0.05

MATCH_LABEL_GENUINE = "genuine"
MATCH_LABEL_IMPOSTOR = "impostor"
PAD_LABEL_BONA_FIDE = "bona_fide"
PAD_LABEL_ATTACK = "attack"

_MATCH_LABELS = {
    "genuine": MATCH_LABEL_GENUINE,
    "asli": MATCH_LABEL_GENUINE,
    "true": MATCH_LABEL_GENUINE,
    "ya": MATCH_LABEL_GENUINE,
    "1": MATCH_LABEL_GENUINE,
    "impostor": MATCH_LABEL_IMPOSTOR,
    "imposter": MATCH_LABEL_IMPOSTOR,
    "palsu": MATCH_LABEL_IMPOSTOR,
    "false": MATCH_LABEL_IMPOSTOR,
    "tidak": MATCH_LABEL_IMPOSTOR,
    "0": MATCH_LABEL_IMPOSTOR,
}
_PAD_LABELS = {
    "bona_fide": PAD_LABEL_BONA_FIDE,
    "bonafide": PAD_LABEL_BONA_FIDE,
    "asli": PAD_LABEL_BONA_FIDE,
    "genuine": PAD_LABEL_BONA_FIDE,
    "0": PAD_LABEL_BONA_FIDE,
    "attack": PAD_LABEL_ATTACK,
    "serangan": PAD_LABEL_ATTACK,
    "spoof": PAD_LABEL_ATTACK,
    "1": PAD_LABEL_ATTACK,
}


class CalibrationError(ValueError):
    """Data atau parameter kalibrasi tidak valid."""


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float = 0.0,
    maximum: float = 1.0,
) -> float:
    if isinstance(value, bool):
        raise CalibrationError(f"{name} harus berupa angka")
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError as exc:
            raise CalibrationError(f"{name} harus berupa angka") from exc
    if not isinstance(value, (int, float)):
        raise CalibrationError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise CalibrationError(f"{name} harus berhingga")
    if not (minimum <= number <= maximum):
        raise CalibrationError(f"{name} harus berada di antara {minimum} dan {maximum}")
    return number


def _require_rate(name: str, value: object) -> float:
    number = _require_number(name, value, minimum=0.0, maximum=1.0)
    if number <= 0.0 or number >= 1.0:
        raise CalibrationError(f"{name} harus > 0 dan < 1")
    return number


def _normalize_label(raw: object, mapping: Mapping[str, str], *, name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise CalibrationError(f"{name} wajib diisi")
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in mapping:
        raise CalibrationError(f"{name} tidak dikenal: {raw!r}")
    return mapping[key]


def _parse_optional_number(raw: object, *, name: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    return _require_number(name, raw)


@dataclass(frozen=True)
class MatchSample:
    """Satu percobaan kemiripan: skor dan label genuine/impostor."""

    score: float
    label: str
    margin: float | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "score", _require_number("score", self.score))
        if self.label not in {MATCH_LABEL_GENUINE, MATCH_LABEL_IMPOSTOR}:
            raise CalibrationError("label match harus genuine atau impostor")
        if self.margin is not None:
            object.__setattr__(self, "margin", _require_number("margin", self.margin))
        if self.source is not None and (
            not isinstance(self.source, str) or not self.source.strip()
        ):
            raise CalibrationError("source harus berupa teks tidak kosong atau None")


@dataclass(frozen=True)
class PadSample:
    """Satu percobaan PAD: skor keaslian dan label bona fide/attack."""

    score: float
    label: str
    source: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "score", _require_number("score", self.score))
        if self.label not in {PAD_LABEL_BONA_FIDE, PAD_LABEL_ATTACK}:
            raise CalibrationError("label PAD harus bona_fide atau attack")
        if self.source is not None and (
            not isinstance(self.source, str) or not self.source.strip()
        ):
            raise CalibrationError("source harus berupa teks tidak kosong atau None")


@dataclass(frozen=True)
class ThresholdMetrics:
    """Metrik pada satu ambang; positif = genuine/bona fide, negatif = impostor/attack."""

    threshold: float
    positives: int
    negatives: int
    false_accepts: int
    false_rejects: int
    false_accept_rate: float
    false_reject_rate: float
    false_accept_upper_95: float
    false_reject_upper_95: float
    accuracy: float
    rule_of_three_required: int
    rule_of_three_ok: bool


@dataclass(frozen=True)
class ThresholdResult:
    """Ambang beserta metriknya."""

    threshold: float
    metrics: ThresholdMetrics


@dataclass(frozen=True)
class MatchCalibration:
    """Hasil kalibrasi ``tau_match`` dan ``delta_margin``."""

    target_fmr: float
    genuine_count: int
    impostor_count: int
    margin_count: int
    tau_match: ThresholdResult
    tau_match_target: ThresholdResult
    delta_margin: ThresholdResult | None
    delta_margin_target: ThresholdResult | None
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class PadCalibration:
    """Hasil kalibrasi ``tau_pad``."""

    target_apcer: float
    bona_fide_count: int
    attack_count: int
    tau_pad: ThresholdResult
    tau_pad_zero_apcer: ThresholdResult
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class CalibrationReport:
    """Laporan lengkap yang siap ditulis sebagai JSON/Markdown."""

    generated_at: str
    dataset: str
    model_version: str | None
    operator: str | None
    match: MatchCalibration | None
    pad: PadCalibration | None
    initial_parameters: Mapping[str, float]
    proposed_parameters: Mapping[str, float]
    audit_note: str
    warnings: tuple[str, ...]
    data_sufficient: bool
    zero_error_claim_supported: bool


def _parse_csv_rows(text: str, *, required: set[str]) -> tuple[list[dict[str, str]], set[str]]:
    if not isinstance(text, str):
        raise CalibrationError("isi CSV harus berupa teks")
    reader = csv.DictReader(text.splitlines())
    fields = {
        (name.strip().lower().lstrip("\ufeff") if isinstance(name, str) else name)
        for name in (reader.fieldnames or [])
        if name
    }
    missing = required - fields
    if missing:
        raise CalibrationError(f"CSV tidak memuat kolom: {sorted(missing)}")
    rows: list[dict[str, str]] = []
    for line, raw in enumerate(reader, start=2):
        if raw is None:
            continue
        normalized = {
            (key.strip().lower().lstrip("\ufeff") if isinstance(key, str) else key): value
            for key, value in raw.items()
        }
        if not any(isinstance(value, str) and value.strip() for value in normalized.values()):
            continue
        normalized["_line"] = str(line)
        rows.append(normalized)
    return rows, fields


def parse_match_csv(text: str) -> list[MatchSample]:
    """Parse CSV ``score,label[,margin,source]`` untuk pencocokan wajah."""

    rows, _ = _parse_csv_rows(text, required={"score", "label"})
    samples: list[MatchSample] = []
    for row in rows:
        line = row.get("_line", "?")
        try:
            samples.append(
                MatchSample(
                    score=_require_number(f"baris {line}: score", row.get("score")),
                    label=_normalize_label(
                        row.get("label"), _MATCH_LABELS, name=f"baris {line}: label"
                    ),
                    margin=_parse_optional_number(row.get("margin"), name=f"baris {line}: margin"),
                    source=(row.get("source") or "").strip() or None,
                )
            )
        except CalibrationError as exc:
            raise CalibrationError(str(exc)) from exc
    if not samples:
        raise CalibrationError("CSV match tidak memuat baris data")
    return samples


def load_match_csv(path: str | Path) -> list[MatchSample]:
    """Baca CSV skor pencocokan dari disk (teks, bukan citra)."""

    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return parse_match_csv(handle.read())


def parse_pad_csv(text: str) -> list[PadSample]:
    """Parse CSV ``score,label[,source]`` untuk PAD."""

    rows, _ = _parse_csv_rows(text, required={"score", "label"})
    samples: list[PadSample] = []
    for row in rows:
        line = row.get("_line", "?")
        try:
            samples.append(
                PadSample(
                    score=_require_number(f"baris {line}: score", row.get("score")),
                    label=_normalize_label(
                        row.get("label"), _PAD_LABELS, name=f"baris {line}: label"
                    ),
                    source=(row.get("source") or "").strip() or None,
                )
            )
        except CalibrationError as exc:
            raise CalibrationError(str(exc)) from exc
    if not samples:
        raise CalibrationError("CSV PAD tidak memuat baris data")
    return samples


def load_pad_csv(path: str | Path) -> list[PadSample]:
    """Baca CSV skor PAD dari disk (teks, bukan citra)."""

    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return parse_pad_csv(handle.read())


def _wilson_upper(successes: int, total: int, *, z: float = 1.96) -> float:
    """Batas atas interval Wilson 95% untuk proporsi binomial."""

    if total <= 0:
        return 1.0
    p = successes / total
    denominator = 1.0 + z * z / total
    centre = (p + z * z / (2.0 * total)) / denominator
    margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total) / denominator
    return min(1.0, max(0.0, centre + margin))


def _threshold_metrics(
    positives: Sequence[float],
    negatives: Sequence[float],
    threshold: float,
    *,
    target_false_accept: float,
) -> ThresholdMetrics:
    false_accepts = sum(1 for score in negatives if score >= threshold)
    false_rejects = sum(1 for score in positives if score < threshold)
    n_pos = len(positives)
    n_neg = len(negatives)
    total = n_pos + n_neg
    fa_rate = false_accepts / n_neg if n_neg else 0.0
    fr_rate = false_rejects / n_pos if n_pos else 0.0
    correct = (n_pos - false_rejects) + (n_neg - false_accepts)
    required = max(1, math.ceil(3.0 / target_false_accept))
    upper = 3.0 / n_neg if false_accepts == 0 and n_neg else _wilson_upper(false_accepts, n_neg)
    reject_upper = (
        3.0 / n_pos if false_rejects == 0 and n_pos else _wilson_upper(false_rejects, n_pos)
    )
    return ThresholdMetrics(
        threshold=threshold,
        positives=n_pos,
        negatives=n_neg,
        false_accepts=false_accepts,
        false_rejects=false_rejects,
        false_accept_rate=fa_rate,
        false_reject_rate=fr_rate,
        false_accept_upper_95=min(1.0, upper),
        false_reject_upper_95=min(1.0, reject_upper),
        accuracy=correct / total if total else 0.0,
        rule_of_three_required=required,
        rule_of_three_ok=n_neg >= required and false_accepts == 0,
    )


def _next_threshold(boundary: float) -> float:
    """Ambang minimum di atas ``boundary``, dibulatkan ke atas 6 desimal."""

    if boundary >= 1.0:
        return 1.0
    scale = 1_000_000
    return min(1.0, (math.floor(boundary * scale) + 1) / scale)


def _threshold_for_target(
    negative_scores: Sequence[float],
    target: float,
    *,
    strict: bool,
) -> float:
    """Ambang minimum yang memenuhi target laju salah terima negatif.

    ``strict=True`` untuk FMR < target; ``strict=False`` untuk APCER <= target.
    Ambang dipilih tepat di atas skor negatif yang boleh lolos sehingga
    laju salah terima sekecil mungkin dan laju tolak positif ikut minimum.
    """

    n_neg = len(negative_scores)
    if n_neg == 0:
        raise CalibrationError("tidak ada skor negatif untuk kalibrasi ambang")
    allowed = math.ceil(target * n_neg) - 1 if strict else math.floor(target * n_neg)
    allowed = max(0, allowed)
    if allowed >= n_neg:
        return 0.0
    ordered = sorted(negative_scores, reverse=True)
    return _next_threshold(ordered[allowed])


def _threshold_for_zero_false_accept(negative_scores: Sequence[float]) -> float:
    if not negative_scores:
        raise CalibrationError("tidak ada skor negatif untuk kalibrasi ambang")
    return _next_threshold(max(negative_scores))


def _split_labels(
    samples: Sequence[MatchSample] | Sequence[PadSample],
    *,
    positive_label: str,
    negative_label: str,
) -> tuple[list[float], list[float]]:
    positives = [sample.score for sample in samples if sample.label == positive_label]
    negatives = [sample.score for sample in samples if sample.label == negative_label]
    return positives, negatives


def _split_margins(samples: Sequence[MatchSample]) -> tuple[list[float], list[float]]:
    positives = [
        sample.margin
        for sample in samples
        if sample.label == MATCH_LABEL_GENUINE and sample.margin is not None
    ]
    negatives = [
        sample.margin
        for sample in samples
        if sample.label == MATCH_LABEL_IMPOSTOR and sample.margin is not None
    ]
    return positives, negatives


def calibrate_match(
    samples: Sequence[MatchSample],
    *,
    target_fmr: float = DEFAULT_TARGET_FMR,
) -> MatchCalibration:
    """Kalibrasi ``tau_match`` dan ``delta_margin`` dari skor uji.

    ``tau_match`` adalah ambang konservatif tanpa salah terima impostor;
    ``tau_match_target`` adalah ambang minimum yang memenuhi FMR target secara
    empiris. Nilai konservatif dipakai sebagai usulan utama agar klaim FMR
    dapat didukung aturan tiga bila jumlah impostor mencukupi.
    """

    if isinstance(samples, (str, bytes)) or not isinstance(samples, Sequence):
        raise TypeError("samples harus berupa urutan MatchSample")
    if not samples:
        raise CalibrationError("tidak ada sampel match")
    for sample in samples:
        if not isinstance(sample, MatchSample):
            raise TypeError("setiap sampel harus berupa MatchSample")
    target = _require_rate("target_fmr", target_fmr)
    genuine, impostor = _split_labels(
        samples,
        positive_label=MATCH_LABEL_GENUINE,
        negative_label=MATCH_LABEL_IMPOSTOR,
    )
    if not genuine or not impostor:
        raise CalibrationError("kalibrasi match membutuhkan sampel genuine dan impostor")

    tau_match = _threshold_for_zero_false_accept(impostor)
    tau_target = _threshold_for_target(impostor, target, strict=True)
    warnings: list[str] = []
    required = max(1, math.ceil(3.0 / target))
    if len(impostor) < required:
        warnings.append(
            f"Jumlah impostor {len(impostor)} < {required}; klaim FMR < {target:.0%} "
            "belum didukung aturan tiga."
        )
    if len(genuine) < max(1, math.ceil(3.0 / DEFAULT_TARGET_FRR)):
        warnings.append(
            f"Jumlah genuine {len(genuine)} < {math.ceil(3.0 / DEFAULT_TARGET_FRR)}; "
            "batas atas FRR 95% masih lebar."
        )

    tau_result = ThresholdResult(
        threshold=tau_match,
        metrics=_threshold_metrics(genuine, impostor, tau_match, target_false_accept=target),
    )
    tau_target_result = ThresholdResult(
        threshold=tau_target,
        metrics=_threshold_metrics(genuine, impostor, tau_target, target_false_accept=target),
    )
    if tau_result.metrics.false_accepts > 0:
        warnings.append(
            "Tidak ada ambang ≤ 1,0 yang menolak semua impostor; periksa skor yang bertabrakan."
        )
    if tau_target_result.metrics.false_accept_rate >= target:
        warnings.append(
            "Ambang target tidak mencapai FMR < target karena skor negatif bertabrakan; "
            "gunakan ambang konservatif."
        )

    margin_samples = [sample for sample in samples if sample.margin is not None]
    delta_result: ThresholdResult | None = None
    delta_target_result: ThresholdResult | None = None
    if not margin_samples:
        warnings.append("Kolom margin tidak tersedia; delta_margin tidak dikalibrasi.")
    else:
        if len(margin_samples) != len(samples):
            warnings.append(
                f"Hanya {len(margin_samples)}/{len(samples)} sampel memiliki margin; "
                "delta_margin dihitung dari subset tersebut."
            )
        margin_genuine, margin_impostor = _split_margins(margin_samples)
        if not margin_genuine or not margin_impostor:
            warnings.append(
                "Margin membutuhkan sampel genuine dan impostor; delta_margin dilewati."
            )
        else:
            delta = _threshold_for_zero_false_accept(margin_impostor)
            delta_target = _threshold_for_target(margin_impostor, target, strict=True)
            delta_result = ThresholdResult(
                threshold=delta,
                metrics=_threshold_metrics(
                    margin_genuine,
                    margin_impostor,
                    delta,
                    target_false_accept=target,
                ),
            )
            delta_target_result = ThresholdResult(
                threshold=delta_target,
                metrics=_threshold_metrics(
                    margin_genuine,
                    margin_impostor,
                    delta_target,
                    target_false_accept=target,
                ),
            )
            if delta_result.metrics.false_accepts > 0:
                warnings.append("Tidak ada delta_margin ≤ 1,0 yang menolak semua margin impostor.")

    return MatchCalibration(
        target_fmr=target,
        genuine_count=len(genuine),
        impostor_count=len(impostor),
        margin_count=len(margin_samples),
        tau_match=tau_result,
        tau_match_target=tau_target_result,
        delta_margin=delta_result,
        delta_margin_target=delta_target_result,
        warnings=tuple(warnings),
    )


def calibrate_pad(
    samples: Sequence[PadSample],
    *,
    target_apcer: float = DEFAULT_TARGET_APCER,
) -> PadCalibration:
    """Kalibrasi ``tau_pad``: APCER ≤ target dan BPCER minimum."""

    if isinstance(samples, (str, bytes)) or not isinstance(samples, Sequence):
        raise TypeError("samples harus berupa urutan PadSample")
    if not samples:
        raise CalibrationError("tidak ada sampel PAD")
    for sample in samples:
        if not isinstance(sample, PadSample):
            raise TypeError("setiap sampel harus berupa PadSample")
    target = _require_rate("target_apcer", target_apcer)
    bona_fide, attacks = _split_labels(
        samples,
        positive_label=PAD_LABEL_BONA_FIDE,
        negative_label=PAD_LABEL_ATTACK,
    )
    if not bona_fide or not attacks:
        raise CalibrationError("kalibrasi PAD membutuhkan sampel bona fide dan attack")

    tau_pad = _threshold_for_target(attacks, target, strict=False)
    tau_zero = _threshold_for_zero_false_accept(attacks)
    warnings: list[str] = []
    required = max(1, math.ceil(3.0 / target))
    if len(attacks) < max(40, required):
        warnings.append(
            f"Jumlah serangan {len(attacks)} < {max(40, required)}; "
            f"klaim APCER ≤ {target:.0%} belum didukung aturan tiga/SSOT §15."
        )
    if len(bona_fide) < max(1, math.ceil(3.0 / DEFAULT_TARGET_FRR)):
        warnings.append(
            f"Jumlah bona fide {len(bona_fide)} < {math.ceil(3.0 / DEFAULT_TARGET_FRR)}; "
            "batas atas BPCER 95% masih lebar."
        )

    target_result = ThresholdResult(
        threshold=tau_pad,
        metrics=_threshold_metrics(bona_fide, attacks, tau_pad, target_false_accept=target),
    )
    zero_result = ThresholdResult(
        threshold=tau_zero,
        metrics=_threshold_metrics(bona_fide, attacks, tau_zero, target_false_accept=target),
    )
    if target_result.metrics.false_accept_rate > target:
        warnings.append(
            "Ambang PAD tidak mencapai APCER ≤ target karena skor serangan bertabrakan."
        )
    if zero_result.metrics.false_accepts > 0:
        warnings.append("Tidak ada tau_pad ≤ 1,0 yang menolak semua serangan.")

    return PadCalibration(
        target_apcer=target,
        bona_fide_count=len(bona_fide),
        attack_count=len(attacks),
        tau_pad=target_result,
        tau_pad_zero_apcer=zero_result,
        warnings=tuple(warnings),
    )


def load_initial_parameters(path: str | Path | None = None) -> dict[str, float]:
    """Baca parameter awal dari JSON ConfigSync; default SSOT §13."""

    values = {
        "tau_match": DEFAULT_TAU_MATCH,
        "delta_margin": DEFAULT_DELTA_MARGIN,
        "tau_pad": DEFAULT_TAU_PAD,
    }
    if path is None:
        return values
    with Path(path).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, Mapping):
        raise CalibrationError("berkas parameter harus berupa objek JSON")
    raw_parameters = payload.get("parameter", payload)
    if not isinstance(raw_parameters, Mapping):
        raise CalibrationError("parameter harus berupa objek JSON")
    for key in values:
        if key in raw_parameters:
            values[key] = _require_number(f"parameter.{key}", raw_parameters[key])
    return values


def build_report(
    *,
    match: MatchCalibration | None,
    pad: PadCalibration | None,
    dataset: str,
    model_version: str | None = None,
    operator: str | None = None,
    initial_parameters: Mapping[str, float] | None = None,
    generated_at: str | None = None,
) -> CalibrationReport:
    """Gabungkan hasil kalibrasi menjadi laporan dengan catatan audit."""

    if match is None and pad is None:
        raise CalibrationError("minimal satu kalibrasi match atau PAD harus tersedia")
    if not isinstance(dataset, str) or not dataset.strip():
        raise CalibrationError("dataset wajib diisi")
    initial = load_initial_parameters()
    if initial_parameters is not None:
        for key, value in initial_parameters.items():
            initial[key] = _require_number(f"parameter.{key}", value)
    proposed: dict[str, float] = {}
    if match is not None:
        proposed["tau_match"] = match.tau_match.threshold
        if match.delta_margin is not None:
            proposed["delta_margin"] = match.delta_margin.threshold
    if pad is not None:
        proposed["tau_pad"] = pad.tau_pad.threshold

    warnings: list[str] = []
    if match is not None:
        warnings.extend(match.warnings)
    if pad is not None:
        warnings.extend(pad.warnings)
    sufficient = True
    zero_error_supported = True
    if match is not None:
        sufficient = sufficient and match.impostor_count >= max(
            1, math.ceil(3.0 / match.target_fmr)
        )
        sufficient = sufficient and match.genuine_count >= max(
            1, math.ceil(3.0 / DEFAULT_TARGET_FRR)
        )
        zero_error_supported = zero_error_supported and match.tau_match.metrics.rule_of_three_ok
    if pad is not None:
        sufficient = sufficient and pad.attack_count >= max(40, math.ceil(3.0 / pad.target_apcer))
        sufficient = sufficient and pad.bona_fide_count >= max(
            1, math.ceil(3.0 / DEFAULT_TARGET_FRR)
        )
        zero_error_supported = (
            zero_error_supported and pad.tau_pad_zero_apcer.metrics.rule_of_three_ok
        )

    parts: list[str] = []
    if match is not None:
        parts.append(
            f"tau_match={_format_number(match.tau_match.threshold)} "
            f"(FMR={match.tau_match.metrics.false_accept_rate:.4%}, "
            f"FRR={match.tau_match.metrics.false_reject_rate:.4%})"
        )
        if match.delta_margin is not None:
            parts.append(f"delta_margin={_format_number(match.delta_margin.threshold)}")
    if pad is not None:
        parts.append(
            f"tau_pad={_format_number(pad.tau_pad.threshold)} "
            f"(APCER={pad.tau_pad.metrics.false_accept_rate:.4%}, "
            f"BPCER={pad.tau_pad.metrics.false_reject_rate:.4%})"
        )
    audit_note = (
        f"Usulan kalibrasi dari {dataset.strip()}"
        + (f" (model {model_version})" if model_version else "")
        + ": "
        + "; ".join(parts)
        + ". Nilai belum diterapkan ke parameter_sistem; perubahan wajib dicatat di "
        "log_audit dan disetujui Admin TI (SSOT §13)."
    )
    if not sufficient:
        audit_note += (
            " Jumlah sampel belum memenuhi syarat aturan tiga; angka ini belum boleh dipakai "
            "untuk klaim FMR < 1% atau APCER ≤ 5%."
        )
    if not zero_error_supported:
        audit_note += (
            " Klaim nol salah terima/nol serangan lolos belum didukung aturan tiga; "
            "gunakan ambang konservatif dan tambah data."
        )

    return CalibrationReport(
        generated_at=generated_at or datetime.now(UTC).isoformat(timespec="seconds"),
        dataset=dataset.strip(),
        model_version=model_version.strip() if model_version and model_version.strip() else None,
        operator=operator.strip() if operator and operator.strip() else None,
        match=match,
        pad=pad,
        initial_parameters=initial,
        proposed_parameters=proposed,
        audit_note=audit_note,
        warnings=tuple(warnings),
        data_sufficient=sufficient,
        zero_error_claim_supported=zero_error_supported,
    )


def report_to_dict(report: CalibrationReport) -> dict[str, Any]:
    """Ubah laporan menjadi objek JSON yang stabil."""

    payload = asdict(report)
    payload["schema_version"] = 1
    payload["parameter_lama"] = dict(report.initial_parameters)
    payload["parameter_baru"] = dict(report.proposed_parameters)
    payload["perubahan"] = {
        key: {
            "lama": report.initial_parameters.get(key),
            "baru": value,
            "selisih": (
                value - report.initial_parameters[key] if key in report.initial_parameters else None
            ),
        }
        for key, value in report.proposed_parameters.items()
    }
    return payload


def _format_number(value: float | None, *, digits: int = 6) -> str:
    if value is None:
        return "—"
    if round(value, digits) == 0:
        return "0"
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _format_percent(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2%}"


def _metrics_rows(label: str, result: ThresholdResult | None) -> list[str]:
    if result is None:
        return [f"| {label} | — | — | — | — | — | — |"]
    metrics = result.metrics
    status = "ya" if metrics.rule_of_three_ok else "belum"
    return [
        "| "
        + " | ".join(
            (
                label,
                _format_number(result.threshold),
                _format_percent(metrics.false_accept_rate),
                _format_percent(metrics.false_reject_rate),
                _format_percent(metrics.false_accept_upper_95),
                f"{metrics.false_accepts}/{metrics.negatives}",
                status,
            )
        )
        + " |"
    ]


def render_markdown(report: CalibrationReport) -> str:
    """Render laporan kalibrasi sebagai Markdown untuk docs/c500/akurasi.md."""

    lines: list[str] = [
        "# Laporan Kalibrasi Ambang dan Akurasi (SC-12)",
        "",
        "> Status: **draf hasil alat kalibrasi**. Angka hanya berlaku untuk dataset dan "
        "`model_version` yang tercatat. Ini bukan klaim akurasi lapangan sampai data "
        "SC-02/SC-13 dan verifikasi manusia tersedia.",
        "",
        "## Metadata",
        "",
        "| Kunci | Nilai |",
        "|---|---|",
        f"| Dataset | {report.dataset} |",
        f"| Model | {report.model_version or '—'} |",
        f"| Operator | {report.operator or '—'} |",
        f"| Dibuat | {report.generated_at} |",
        f"| Jumlah sampel memadai | {'ya' if report.data_sufficient else 'belum'} |",
        "| Ambang konservatif nol salah terima/serangan lolos didukung aturan tiga | "
        f"{'ya' if report.zero_error_claim_supported else 'belum'} |",
        "",
        "## Usulan parameter",
        "",
        "| Parameter | Nilai awal (SSOT §13) | Usulan | Selisih |",
        "|---|---:|---:|---:|",
    ]
    for key in ("tau_match", "delta_margin", "tau_pad"):
        if key not in report.proposed_parameters:
            continue
        old = report.initial_parameters.get(key)
        new = report.proposed_parameters[key]
        delta = None if old is None else new - old
        lines.append(
            f"| `{key}` | {_format_number(old)} | {_format_number(new)} | {_format_number(delta)} |"
        )
    lines.extend(
        [
            "",
            "Nilai usulan utama untuk `tau_match` dan `delta_margin` adalah ambang "
            "konservatif tanpa salah terima pada data uji. Nilai target empiris "
            "dicantumkan sebagai pembanding, bukan default produksi.",
            "",
            "## Pencocokan wajah",
            "",
        ]
    )
    if report.match is None:
        lines.append("Tidak ada data skor pencocokan pada laporan ini.")
    else:
        match = report.match
        lines.extend(
            [
                f"- Sampel genuine: **{match.genuine_count}**",
                f"- Sampel impostor: **{match.impostor_count}**",
                f"- Sampel dengan margin: **{match.margin_count}**",
                f"- Target FMR: **{match.target_fmr:.2%}**",
                "",
                "| Ambang | Nilai | FMR | FRR | Batas atas FMR 95% | Salah terima | Aturan tiga |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        lines.extend(_metrics_rows("`tau_match` (0 salah terima)", match.tau_match))
        lines.extend(_metrics_rows("`tau_match_target` (empiris)", match.tau_match_target))
        lines.extend(_metrics_rows("`delta_margin` (0 salah terima)", match.delta_margin))
        lines.extend(_metrics_rows("`delta_margin_target` (empiris)", match.delta_margin_target))
    lines.extend(["", "## PAD", ""])
    if report.pad is None:
        lines.append("Tidak ada data skor PAD pada laporan ini.")
    else:
        pad = report.pad
        lines.extend(
            [
                f"- Sampel bona fide: **{pad.bona_fide_count}**",
                f"- Sampel serangan: **{pad.attack_count}**",
                f"- Target APCER: **{pad.target_apcer:.2%}**",
                "",
                "| Ambang | Nilai | APCER | BPCER | Batas atas APCER 95% | "
                "Serangan lolos | Aturan tiga |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        lines.extend(_metrics_rows("`tau_pad` (BPCER minimum)", pad.tau_pad))
        lines.extend(_metrics_rows("`tau_pad_zero_apcer`", pad.tau_pad_zero_apcer))
    lines.extend(
        [
            "",
            "## Aturan tiga dan kecukupan data",
            "",
            "- Klaim FMR < 1% membutuhkan minimal **300** perbandingan impostor tanpa salah "
            "terima (3/300 = 1%).",
            "- Klaim APCER ≤ 5% membutuhkan minimal **60** serangan tanpa serangan lolos "
            "(3/60 = 5%); SSOT §15 juga mensyaratkan minimal 40 serangan.",
            "- Bila jumlah sampel belum memenuhi, laporan menandai data belum memadai dan "
            "angka tidak boleh dipakai sebagai klaim final.",
            "",
            "## Catatan audit",
            "",
            report.audit_note,
            "",
        ]
    )
    if report.warnings:
        lines.append("Peringatan:")
        lines.append("")
        for warning in report.warnings:
            lines.append(f"- {warning}")
        lines.append("")
    lines.extend(
        [
            "## Keterbatasan",
            "",
            "- Alat ini hanya membaca skor; ia tidak menjalankan model, tidak membaca citra, "
            "dan tidak menulis citra ke disk.",
            "- Hasil hanya sebaik dataset dan `model_version` yang dipakai. Data sintetis "
            "hanya untuk menguji kode, bukan untuk klaim akurasi.",
            "- Nilai final wajib ditinjau manusia, dicatat di `log_audit`, dan diterapkan "
            "lewat ConfigSync.",
            "",
            "Verifikasi manusia: belum",
            "",
        ]
    )
    return "\n".join(lines)


def write_report_json(report: CalibrationReport, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report_to_dict(report), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return destination


def write_report_markdown(report: CalibrationReport, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_markdown(report), encoding="utf-8")
    return destination


__all__ = [
    "CalibrationError",
    "CalibrationReport",
    "DEFAULT_DELTA_MARGIN",
    "DEFAULT_TARGET_APCER",
    "DEFAULT_TARGET_FMR",
    "DEFAULT_TARGET_FRR",
    "DEFAULT_TAU_MATCH",
    "DEFAULT_TAU_PAD",
    "MATCH_LABEL_GENUINE",
    "MATCH_LABEL_IMPOSTOR",
    "MatchCalibration",
    "MatchSample",
    "PAD_LABEL_ATTACK",
    "PAD_LABEL_BONA_FIDE",
    "PadCalibration",
    "PadSample",
    "ThresholdMetrics",
    "ThresholdResult",
    "build_report",
    "calibrate_match",
    "calibrate_pad",
    "load_initial_parameters",
    "load_match_csv",
    "load_pad_csv",
    "parse_match_csv",
    "parse_pad_csv",
    "render_markdown",
    "report_to_dict",
    "write_report_json",
    "write_report_markdown",
]
