"""Penghitung metrik dan kelayakan kunci profil PQT (SC-13).

Ambang lulus diambil langsung dari C300 Bab 4.4 dan tidak ditebak. Kriteria
"Kunci Profil" mengikuti kalimat PQT lulus: S1, S2, S7 lulus dan 0 salah
identitas di seluruh skenario.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from .types import (
    MAX_S6_DIFF,
    MAX_S7_APCER,
    MAX_S7_BPCER,
    MIN_CAPTURE_S1,
    MIN_CAPTURE_S2,
    MIN_CAPTURE_S3,
    MIN_CAPTURE_S5_KACAMATA_JILBAB,
    MIN_FACE_WIDTH_P10_PX,
    MIN_S1_TRACKS,
    MIN_S7_ATTACKS,
    S5_CONDITIONS,
    S6_TIMES,
    S7_MEDIA,
    LockEligibility,
    PadAttempt,
    PqtError,
    PqtEvaluation,
    Scenario,
    ScenarioResult,
    TrackObservation,
    normalize_scenario,
)

_EPS = 1e-9


def percentile_linear(values: Sequence[float], quantile: float) -> float | None:
    """Persentil dengan interpolasi linear (setara ``numpy.percentile``)."""

    if not values:
        return None
    if not (0.0 <= quantile <= 100.0):
        raise PqtError("kuantil harus berada di antara 0 dan 100")
    data = sorted(float(value) for value in values)
    if len(data) == 1:
        return data[0]
    rank = (len(data) - 1) * (quantile / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    fraction = rank - low
    return data[low] + (data[high] - data[low]) * fraction


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def _validate_records(
    tracks: object,
    pad_attempts: object,
) -> tuple[list[TrackObservation], list[PadAttempt]]:
    if isinstance(tracks, (str, bytes)) or not isinstance(tracks, Sequence):
        raise TypeError("tracks harus berupa urutan TrackObservation")
    if isinstance(pad_attempts, (str, bytes)) or not isinstance(pad_attempts, Sequence):
        raise TypeError("pad_attempts harus berupa urutan PadAttempt")
    parsed_tracks: list[TrackObservation] = []
    for item in tracks:
        if not isinstance(item, TrackObservation):
            raise TypeError("setiap track harus berupa TrackObservation")
        parsed_tracks.append(item)
    parsed_attempts: list[PadAttempt] = []
    for item in pad_attempts:
        if not isinstance(item, PadAttempt):
            raise TypeError("setiap percobaan PAD harus berupa PadAttempt")
        parsed_attempts.append(item)
    return parsed_tracks, parsed_attempts


def _base_metrics(
    entry: Sequence[TrackObservation],
    exit_tracks: Sequence[TrackObservation],
    *,
    identity_errors: int,
) -> dict[str, object]:
    captured = sum(1 for item in entry if item.tercapai)
    return {
        "capture_rate": _rate(captured, len(entry)),
        "jumlah_track_masuk": len(entry),
        "jumlah_track_keluar": len(exit_tracks),
        "tercapai": captured,
        "salah_identitas": identity_errors,
    }


def _evaluate_s1(tracks: Sequence[TrackObservation]) -> ScenarioResult:
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)

    captured = [item for item in entry if item.tercapai]
    widths = [item.lebar_wajah_px for item in captured if item.lebar_wajah_px is not None]
    p10 = percentile_linear(widths, 10.0)
    exit_recordings = sum(1 for item in exit_tracks if item.diputuskan)
    latencies = [item.latensi_keputusan_s for item in entry if item.latensi_keputusan_s is not None]
    metrics.update(
        {
            "lebar_wajah_p10_px": p10,
            "catat_saat_keluar": exit_recordings,
            "latensi_keputusan_rata_rata_s": (
                sum(latencies) / len(latencies) if latencies else None
            ),
            "latensi_keputusan_maks_s": max(latencies) if latencies else None,
        }
    )

    alasan: list[str] = []
    peringatan: list[str] = []
    cukup_data = True
    if len(entry) < MIN_S1_TRACKS:
        cukup_data = False
        alasan.append(f"jumlah lintasan masuk {len(entry)} < {MIN_S1_TRACKS}")
    if not exit_tracks:
        cukup_data = False
        alasan.append("belum ada lintasan keluar normal yang diuji")
    capture_rate = metrics["capture_rate"]
    assert isinstance(capture_rate, float | None)
    if capture_rate is None:
        cukup_data = False
        alasan.append("capture_rate belum tersedia")
    elif capture_rate < MIN_CAPTURE_S1 - _EPS:
        alasan.append(f"capture_rate {capture_rate:.4f} < {MIN_CAPTURE_S1:.2f}")
    if p10 is None:
        cukup_data = False
        alasan.append("lebar_wajah_p10_px belum tersedia")
    elif p10 < MIN_FACE_WIDTH_P10_PX - _EPS:
        alasan.append(f"lebar_wajah_p10_px {p10:.2f} < {MIN_FACE_WIDTH_P10_PX:.0f}")
    missing_widths = len(captured) - len(widths)
    if missing_widths > 0:
        cukup_data = False
        alasan.append(f"lebar_wajah_px belum tersedia untuk {missing_widths} lintasan tercapai")
    if exit_recordings != 0:
        alasan.append(f"catat_saat_keluar {exit_recordings} != 0")

    return ScenarioResult(
        skenario=Scenario.S1,
        lulus=not alasan,
        cukup_data=cukup_data,
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
        peringatan=tuple(peringatan),
    )


def _evaluate_capture_and_identity(
    scenario: Scenario,
    tracks: Sequence[TrackObservation],
    *,
    min_capture: float,
) -> ScenarioResult:
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)
    metrics["id_tertukar"] = identity_errors

    alasan: list[str] = []
    cukup_data = bool(entry)
    capture_rate = metrics["capture_rate"]
    assert isinstance(capture_rate, float | None)
    if not entry:
        alasan.append("belum ada lintasan masuk yang diuji")
    elif capture_rate is None:
        cukup_data = False
        alasan.append("capture_rate belum tersedia")
    elif capture_rate < min_capture - _EPS:
        alasan.append(f"capture_rate {capture_rate:.4f} < {min_capture:.2f}")
    if identity_errors != 0:
        alasan.append(f"salah_identitas {identity_errors} != 0")

    return ScenarioResult(
        skenario=scenario,
        lulus=not alasan,
        cukup_data=cukup_data,
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
    )


def _evaluate_s3(tracks: Sequence[TrackObservation]) -> ScenarioResult:
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)
    alasan: list[str] = []
    capture_rate = metrics["capture_rate"]
    assert isinstance(capture_rate, float | None)
    if not entry:
        alasan.append("belum ada lintasan masuk yang diuji")
    elif capture_rate is None:
        alasan.append("capture_rate belum tersedia")
    elif capture_rate < MIN_CAPTURE_S3 - _EPS:
        alasan.append(f"capture_rate {capture_rate:.4f} < {MIN_CAPTURE_S3:.2f}")
    return ScenarioResult(
        skenario=Scenario.S3,
        lulus=not alasan,
        cukup_data=bool(entry),
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
    )


def _evaluate_s4(tracks: Sequence[TrackObservation]) -> ScenarioResult:
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)
    t1_count = sum(1 for item in entry if item.t1)
    metrics["proporsi_t1"] = _rate(t1_count, len(entry))
    metrics["jumlah_t1"] = t1_count

    alasan: list[str] = []
    if not entry:
        alasan.append("belum ada lintasan masuk yang diuji")
    if identity_errors != 0:
        alasan.append(f"salah_identitas {identity_errors} != 0")
    return ScenarioResult(
        skenario=Scenario.S4,
        lulus=not alasan,
        cukup_data=bool(entry),
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
    )


def _record_condition(tracks: Sequence[TrackObservation], *, scenario: Scenario) -> None:
    allowed = S5_CONDITIONS if scenario is Scenario.S5 else S6_TIMES
    for item in tracks:
        if item.arah != "masuk":
            continue
        if item.kondisi is None:
            raise PqtError(f"{scenario.value}: kondisi wajib diisi untuk setiap lintasan masuk")
        if item.kondisi not in allowed:
            raise PqtError(
                f"{scenario.value}: kondisi {item.kondisi!r} tidak dikenal "
                f"(pilih {', '.join(allowed)})"
            )


def _evaluate_s5(tracks: Sequence[TrackObservation]) -> ScenarioResult:
    _record_condition(tracks, scenario=Scenario.S5)
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)

    groups: dict[str, list[TrackObservation]] = {condition: [] for condition in S5_CONDITIONS}
    for item in entry:
        assert item.kondisi is not None
        groups[item.kondisi].append(item)
    rates: dict[str, float | None] = {}
    counts: dict[str, int] = {}
    captured_counts: dict[str, int] = {}
    for condition in S5_CONDITIONS:
        group = groups[condition]
        counts[condition] = len(group)
        captured_counts[condition] = sum(1 for item in group if item.tercapai)
        rates[condition] = _rate(captured_counts[condition], len(group))
    metrics["capture_per_kondisi"] = rates
    metrics["jumlah_per_kondisi"] = counts

    alasan: list[str] = []
    cukup_data = True
    for condition in S5_CONDITIONS:
        if counts[condition] == 0:
            cukup_data = False
            alasan.append(f"kondisi {condition} belum diuji")
    for condition in ("kacamata", "jilbab"):
        rate = rates[condition]
        if rate is not None and rate < MIN_CAPTURE_S5_KACAMATA_JILBAB - _EPS:
            alasan.append(f"capture {condition} {rate:.4f} < {MIN_CAPTURE_S5_KACAMATA_JILBAB:.2f}")

    return ScenarioResult(
        skenario=Scenario.S5,
        lulus=not alasan,
        cukup_data=cukup_data,
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
    )


def _evaluate_s6(tracks: Sequence[TrackObservation]) -> ScenarioResult:
    _record_condition(tracks, scenario=Scenario.S6)
    entry = [item for item in tracks if item.arah == "masuk"]
    exit_tracks = [item for item in tracks if item.arah == "keluar"]
    identity_errors = sum(1 for item in tracks if item.salah_identitas_efektif)
    metrics = _base_metrics(entry, exit_tracks, identity_errors=identity_errors)

    rates: dict[str, float | None] = {}
    counts: dict[str, int] = {}
    for time_name in S6_TIMES:
        group = [item for item in entry if item.kondisi == time_name]
        counts[time_name] = len(group)
        rates[time_name] = _rate(sum(1 for item in group if item.tercapai), len(group))
    metrics["capture_per_waktu"] = rates
    metrics["jumlah_per_waktu"] = counts
    metrics["capture_pagi"] = rates["pagi"]
    metrics["capture_siang"] = rates["siang"]

    alasan: list[str] = []
    cukup_data = True
    for time_name in S6_TIMES:
        if counts[time_name] == 0:
            cukup_data = False
            alasan.append(f"kondisi waktu {time_name} belum diuji")
    pagi = rates["pagi"]
    siang = rates["siang"]
    diff_points = None
    if pagi is not None and siang is not None:
        diff_points = abs(pagi - siang) * 100.0
        metrics["selisih_poin_persen"] = diff_points
        if abs(pagi - siang) > MAX_S6_DIFF + _EPS:
            alasan.append(
                f"selisih capture pagi-siang {diff_points:.2f} poin persen > "
                f"{MAX_S6_DIFF * 100.0:.0f}"
            )
    else:
        metrics["selisih_poin_persen"] = None

    return ScenarioResult(
        skenario=Scenario.S6,
        lulus=not alasan,
        cukup_data=cukup_data,
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=len(entry),
        jumlah_track_keluar=len(exit_tracks),
        salah_identitas=identity_errors,
    )


def _evaluate_s7(attempts: Sequence[PadAttempt]) -> ScenarioResult:
    attacks = [item for item in attempts if item.jenis == "attack"]
    bona_fide = [item for item in attempts if item.jenis == "bona_fide"]
    accepted_attacks = sum(1 for item in attacks if not item.ditolak)
    rejected_bona = sum(1 for item in bona_fide if item.ditolak)
    apcer = _rate(accepted_attacks, len(attacks))
    bpcer = _rate(rejected_bona, len(bona_fide))
    media_counts: dict[str, int] = {media: 0 for media in S7_MEDIA}
    for item in attacks:
        if item.media is not None:
            media_counts[item.media] += 1
    identity_errors = sum(1 for item in attempts if item.salah_identitas)

    metrics: dict[str, object] = {
        "apcer": apcer,
        "bpcer": bpcer,
        "jumlah_serangan": len(attacks),
        "jumlah_bona_fide": len(bona_fide),
        "serangan_lolos": accepted_attacks,
        "bona_fide_ditolak": rejected_bona,
        "media_serangan": media_counts,
        "salah_identitas": identity_errors,
    }

    alasan: list[str] = []
    peringatan: list[str] = []
    cukup_data = True
    if len(attacks) < MIN_S7_ATTACKS:
        cukup_data = False
        alasan.append(f"jumlah serangan {len(attacks)} < {MIN_S7_ATTACKS}")
    if not bona_fide:
        cukup_data = False
        alasan.append("belum ada percobaan bona fide untuk BPCER")
    for media in S7_MEDIA:
        if media_counts[media] == 0:
            cukup_data = False
            alasan.append(f"serangan {media} belum diuji")
    if apcer is not None and apcer > MAX_S7_APCER + _EPS:
        alasan.append(f"apcer {apcer:.4f} > {MAX_S7_APCER:.2f}")
    if bpcer is not None and bpcer > MAX_S7_BPCER + _EPS:
        alasan.append(f"bpcer {bpcer:.4f} > {MAX_S7_BPCER:.2f}")

    return ScenarioResult(
        skenario=Scenario.S7,
        lulus=not alasan,
        cukup_data=cukup_data,
        alasan=tuple(alasan),
        metrik=metrics,
        jumlah_track_masuk=0,
        jumlah_track_keluar=0,
        salah_identitas=identity_errors,
        peringatan=tuple(peringatan),
    )


def evaluate_scenario(
    scenario: Scenario | str,
    *,
    tracks: Sequence[TrackObservation] = (),
    pad_attempts: Sequence[PadAttempt] = (),
) -> ScenarioResult:
    """Hitung metrik dan status lulus satu skenario dari observasi sintetis/lapangan."""

    kode = normalize_scenario(scenario)
    parsed_tracks, parsed_attempts = _validate_records(tracks, pad_attempts)
    if kode is Scenario.S7:
        if parsed_tracks:
            raise PqtError("S7 memakai pad_attempts, bukan tracks")
        return _evaluate_s7(parsed_attempts)
    if parsed_attempts:
        raise PqtError(f"{kode.value}: pad_attempts hanya dipakai pada skenario S7")
    if kode is Scenario.S1:
        return _evaluate_s1(parsed_tracks)
    if kode is Scenario.S2:
        return _evaluate_capture_and_identity(
            Scenario.S2,
            parsed_tracks,
            min_capture=MIN_CAPTURE_S2,
        )
    if kode is Scenario.S3:
        return _evaluate_s3(parsed_tracks)
    if kode is Scenario.S4:
        return _evaluate_s4(parsed_tracks)
    if kode is Scenario.S5:
        return _evaluate_s5(parsed_tracks)
    return _evaluate_s6(parsed_tracks)


def lock_eligibility(
    results: Mapping[Scenario | str, ScenarioResult],
) -> LockEligibility:
    """Tentukan apakah tombol "Kunci Profil" boleh aktif.

    Syarat C300 Bab 4.4: S1, S2, dan S7 lulus, serta 0 salah identitas di
    seluruh skenario yang tersedia. Skenario lain dilaporkan tetapi tidak
    menjadi syarat tambahan di luar salah identitas.
    """

    if not isinstance(results, Mapping):
        raise TypeError("results harus berupa mapping skenario -> ScenarioResult")
    normalized: dict[Scenario, ScenarioResult] = {}
    for key, result in results.items():
        kode = normalize_scenario(key)
        if not isinstance(result, ScenarioResult):
            raise TypeError("setiap hasil harus berupa ScenarioResult")
        if result.skenario is not kode:
            raise PqtError(
                f"kunci hasil {kode.value} tidak cocok dengan skenario {result.skenario.value}"
            )
        normalized[kode] = result

    blockers: list[str] = []
    for kode in (Scenario.S1, Scenario.S2, Scenario.S7):
        result = normalized.get(kode)
        if result is None:
            blockers.append(f"{kode.value} belum dijalankan")
        elif not result.lulus:
            detail = "; ".join(result.alasan) if result.alasan else "kriteria belum terpenuhi"
            blockers.append(f"{kode.value} belum lulus: {detail}")
    total_identity = sum(item.salah_identitas for item in normalized.values())
    if total_identity != 0:
        blockers.append(f"masih ada {total_identity} salah identitas di seluruh skenario (harus 0)")
    eligible = not blockers
    return LockEligibility(
        eligible=eligible,
        blockers=tuple(blockers),
        s1_lulus=(Scenario.S1 in normalized and normalized[Scenario.S1].lulus),
        s2_lulus=(Scenario.S2 in normalized and normalized[Scenario.S2].lulus),
        s7_lulus=(Scenario.S7 in normalized and normalized[Scenario.S7].lulus),
        salah_identitas_total=total_identity,
    )


def can_lock_profile(
    results: Mapping[Scenario | str, ScenarioResult],
) -> bool:
    """True hanya bila S1, S2, S7 lulus dan 0 salah identitas."""

    return lock_eligibility(results).eligible


def evaluate_pqt(
    results: Mapping[Scenario | str, ScenarioResult],
) -> PqtEvaluation:
    """Gabungkan hasil skenario menjadi evaluasi PQT lengkap."""

    if not isinstance(results, Mapping):
        raise TypeError("results harus berupa mapping skenario -> ScenarioResult")
    normalized: dict[Scenario, ScenarioResult] = {}
    for key, result in results.items():
        kode = normalize_scenario(key)
        if not isinstance(result, ScenarioResult):
            raise TypeError("setiap hasil harus berupa ScenarioResult")
        if result.skenario is not kode:
            raise PqtError(
                f"kunci hasil {kode.value} tidak cocok dengan skenario {result.skenario.value}"
            )
        normalized[kode] = result
    return PqtEvaluation(
        hasil=dict(normalized),
        lock=lock_eligibility(normalized),
    )


__all__ = [
    "can_lock_profile",
    "evaluate_pqt",
    "evaluate_scenario",
    "lock_eligibility",
    "percentile_linear",
]
