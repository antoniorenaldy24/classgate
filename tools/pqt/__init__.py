"""Alat PQT offline: evaluasi observasi, laporan, dan profil YAML (SC-13).

Pemilik: SC — SC-13.
Rujukan: SSOT §5.2, §15; C300 Bab 4.4 dan Lampiran B.

Alat ini tidak membaca citra wajah dan tidak menulis citra ke disk. Masukan
berupa JSON observasi pseudonim/ringkasan angka (atau citra referensi adegan
untuk ``ref_hash``), keluaran berupa laporan JSON/Markdown dan profil YAML.
Eksekusi lapangan S1–S7 dengan kamera asli dan 10–15 relawan berpersetujuan
tetap dilakukan manusia.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from classgate_node.pqt import (
    CAPTURED_DECISIONS,
    DECISION_VALUES,
    SCENARIO_DEFINITIONS,
    SCENARIO_ORDER,
    STATUS_DRAF,
    STATUS_LULUS,
    LockEligibility,
    PadAttempt,
    PqtError,
    PqtEvaluation,
    Scenario,
    TrackObservation,
    build_profile_from_config,
    evaluate_pqt,
    evaluate_scenario,
    normalize_scenario,
    profile_to_flat_yaml_data,
    validate_placement_profile,
)

TRACK_KEYS = frozenset(
    {
        "waktu",
        "track_id",
        "arah",
        "tercapai",
        "lebar_wajah_px",
        "latensi_keputusan_s",
        "kondisi",
        "keputusan",
        "prediksi",
        "identitas_label",
        "terdaftar",
        "salah_identitas",
        "dicatat",
    }
)
PAD_KEYS = frozenset({"jenis", "ditolak", "media", "waktu", "salah_identitas"})
SCENARIO_DATA_KEYS = frozenset({"tracks", "pad_attempts", "catatan"})


def _require_mapping(value: object, *, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise PqtError(f"{name} harus berupa objek/mapping")
    return value


def _parse_track_record(raw: object, *, scenario: Scenario, index: int) -> TrackObservation:
    label = f"{scenario.value}.tracks[{index}]"
    record = _require_mapping(raw, name=label)
    unknown = set(record) - TRACK_KEYS
    if unknown:
        raise PqtError(f"{label} memuat kunci tidak dikenal: {sorted(unknown)}")
    keputusan = record.get("keputusan")
    tercapai = record.get("tercapai")
    if tercapai is None:
        inferred = True
        if isinstance(keputusan, str):
            key = keputusan.strip().upper()
            if key in DECISION_VALUES:
                inferred = key in CAPTURED_DECISIONS
        tercapai = inferred
    try:
        return TrackObservation(
            tercapai=tercapai,  # type: ignore[arg-type]
            waktu=record.get("waktu"),  # type: ignore[arg-type]
            track_id=record.get("track_id"),  # type: ignore[arg-type]
            arah=record.get("arah", "masuk"),  # type: ignore[arg-type]
            lebar_wajah_px=record.get("lebar_wajah_px"),  # type: ignore[arg-type]
            latensi_keputusan_s=record.get("latensi_keputusan_s"),  # type: ignore[arg-type]
            kondisi=record.get("kondisi"),  # type: ignore[arg-type]
            keputusan=keputusan,  # type: ignore[arg-type]
            prediksi=record.get("prediksi"),  # type: ignore[arg-type]
            identitas_label=record.get("identitas_label"),  # type: ignore[arg-type]
            terdaftar=record.get("terdaftar"),  # type: ignore[arg-type]
            salah_identitas=record.get("salah_identitas"),  # type: ignore[arg-type]
            dicatat=record.get("dicatat"),  # type: ignore[arg-type]
        )
    except PqtError as exc:
        raise PqtError(f"{label}: {exc}") from exc


def _parse_pad_record(raw: object, *, index: int) -> PadAttempt:
    label = f"S7.pad_attempts[{index}]"
    record = _require_mapping(raw, name=label)
    unknown = set(record) - PAD_KEYS
    if unknown:
        raise PqtError(f"{label} memuat kunci tidak dikenal: {sorted(unknown)}")
    if "jenis" not in record:
        raise PqtError(f"{label} wajib memuat jenis")
    if "ditolak" not in record:
        raise PqtError(f"{label} wajib memuat ditolak")
    try:
        return PadAttempt(
            jenis=record["jenis"],  # type: ignore[arg-type]
            ditolak=record["ditolak"],  # type: ignore[arg-type]
            media=record.get("media"),  # type: ignore[arg-type]
            waktu=record.get("waktu"),  # type: ignore[arg-type]
            salah_identitas=record.get("salah_identitas", False),  # type: ignore[arg-type]
        )
    except PqtError as exc:
        raise PqtError(f"{label}: {exc}") from exc


def _parse_scenario_entries(
    scenario: Scenario,
    raw: object,
) -> tuple[tuple[TrackObservation, ...], tuple[PadAttempt, ...]]:
    if isinstance(raw, Mapping):
        unknown = set(raw) - SCENARIO_DATA_KEYS
        if unknown:
            raise PqtError(f"{scenario.value} memuat kunci tidak dikenal: {sorted(unknown)}")
        raw_tracks = raw.get("tracks", [])
        raw_attempts = raw.get("pad_attempts", [])
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        if scenario is Scenario.S7:
            raw_tracks, raw_attempts = [], raw
        else:
            raw_tracks, raw_attempts = raw, []
    else:
        raise PqtError(f"data {scenario.value} harus berupa mapping atau daftar")

    if isinstance(raw_tracks, (str, bytes)) or not isinstance(raw_tracks, Sequence):
        raise PqtError(f"{scenario.value}.tracks harus berupa daftar")
    if isinstance(raw_attempts, (str, bytes)) or not isinstance(raw_attempts, Sequence):
        raise PqtError(f"{scenario.value}.pad_attempts harus berupa daftar")
    if scenario is Scenario.S7 and raw_tracks:
        raise PqtError("S7 memakai pad_attempts, bukan tracks")
    if scenario is not Scenario.S7 and raw_attempts:
        raise PqtError(f"{scenario.value}.pad_attempts hanya untuk S7")
    tracks = tuple(
        _parse_track_record(item, scenario=scenario, index=index)
        for index, item in enumerate(raw_tracks)
    )
    attempts = tuple(
        _parse_pad_record(item, index=index) for index, item in enumerate(raw_attempts)
    )
    return tracks, attempts


def parse_observations(
    payload: object,
) -> dict[Scenario, tuple[tuple[TrackObservation, ...], tuple[PadAttempt, ...]]]:
    """Parse JSON observasi PQT menjadi data per skenario.

    Bentuk utama: ``{"scenarios": {"S1": {"tracks": [...]}, ...}}``. Bentuk
    ringkas ``{"S1": [...]}`` juga diterima. Kunci skenario dinormalisasi.
    """

    document = _require_mapping(payload, name="observasi")
    raw_scenarios = document.get("scenarios")
    if raw_scenarios is None:
        raw_scenarios = {
            key: value for key, value in document.items() if key not in {"meta", "catatan"}
        }
    scenario_map = _require_mapping(raw_scenarios, name="scenarios")
    if not scenario_map:
        raise PqtError("observasi tidak memuat skenario S1..S7")
    parsed: dict[Scenario, tuple[tuple[TrackObservation, ...], tuple[PadAttempt, ...]]] = {}
    for key, value in scenario_map.items():
        scenario = normalize_scenario(key)
        if scenario in parsed:
            raise PqtError(f"skenario {scenario.value} duplikat")
        parsed[scenario] = _parse_scenario_entries(scenario, value)
    return parsed


def evaluate_observations(payload: object) -> PqtEvaluation:
    """Evaluasi seluruh skenario dari dokumen observasi JSON."""

    parsed = parse_observations(payload)
    results = {
        scenario: evaluate_scenario(
            scenario,
            tracks=tracks,
            pad_attempts=attempts,
        )
        for scenario, (tracks, attempts) in parsed.items()
    }
    return evaluate_pqt(results)


def load_observations_json(path: str | Path) -> object:
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


@dataclass(frozen=True)
class PqtReport:
    """Laporan PQT yang siap ditulis sebagai JSON/Markdown."""

    generated_at: str
    dataset: str
    tanggal: str | None
    jumlah_relawan: int | None
    evaluation: PqtEvaluation
    warnings: tuple[str, ...]


def build_report(
    evaluation: PqtEvaluation,
    *,
    dataset: str = "dataset belum diberi nama",
    tanggal: str | None = None,
    jumlah_relawan: int | None = None,
    generated_at: str | None = None,
) -> PqtReport:
    """Bungkus evaluasi PQT dengan metadata dan peringatan."""

    if not isinstance(evaluation, PqtEvaluation):
        raise TypeError("evaluation harus berupa PqtEvaluation")
    if not isinstance(dataset, str) or not dataset.strip():
        raise PqtError("dataset wajib diisi")
    warnings: list[str] = []
    for scenario in SCENARIO_ORDER:
        result = evaluation.hasil.get(scenario)
        if result is None:
            if scenario not in {Scenario.S1, Scenario.S2, Scenario.S7}:
                warnings.append(f"{scenario.value} belum dijalankan; metrik belum lengkap")
            continue
        for warning in result.peringatan:
            warnings.append(f"{scenario.value}: {warning}")
    if jumlah_relawan is not None and not 10 <= jumlah_relawan <= 15:
        warnings.append(f"jumlah_relawan {jumlah_relawan} di luar rentang C300 10-15 relawan")
    return PqtReport(
        generated_at=generated_at or datetime.now(UTC).isoformat(timespec="seconds"),
        dataset=dataset.strip(),
        tanggal=tanggal,
        jumlah_relawan=jumlah_relawan,
        evaluation=evaluation,
        warnings=tuple(warnings),
    )


def report_to_dict(report: PqtReport) -> dict[str, object]:
    """Ubah laporan menjadi objek JSON yang stabil."""

    payload = report.evaluation.to_dict()
    payload.update(
        {
            "schema_version": 1,
            "generated_at": report.generated_at,
            "dataset": report.dataset,
            "tanggal": report.tanggal,
            "jumlah_relawan": report.jumlah_relawan,
            "warnings": list(report.warnings),
            "verifikasi_manusia": "belum",
        }
    )
    return payload


def _format_metric_value(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        if value == 0.0:
            return "0"
        if abs(value) <= 1.0:
            return f"{value:.4f}"
        return f"{value:.2f}"
    if isinstance(value, Mapping):
        return json.dumps(dict(value), ensure_ascii=False, sort_keys=True)
    return str(value)


def render_markdown(report: PqtReport) -> str:
    """Render laporan PQT sebagai Markdown untuk bukti/tinjauan manusia."""

    evaluation = report.evaluation
    lock = evaluation.lock
    relawan = "—" if report.jumlah_relawan is None else str(report.jumlah_relawan)
    lines: list[str] = [
        "# Laporan Placement Qualification Test (PQT) (SC-13)",
        "",
        "> Status: **draf hasil alat PQT**. Laporan ini hanya memuat ringkasan "
        "observasi pseudonim. Eksekusi lapangan dengan kamera asli dan 10–15 "
        "relawan berpersetujuan tetap wajib dilakukan dan diverifikasi manusia.",
        "",
        "## Metadata",
        "",
        "| Kunci | Nilai |",
        "|---|---|",
        f"| Dataset | {report.dataset} |",
        f"| Tanggal PQT | {report.tanggal or '—'} |",
        f"| Jumlah relawan | {relawan} |",
        f"| Dibuat | {report.generated_at} |",
        "| Verifikasi manusia | belum |",
        "",
        "## Kelayakan kunci profil",
        "",
        f'- Tombol "Kunci Profil" aktif: **{"ya" if lock.kunci_aktif else "tidak"}**',
        f"- S1 lulus: **{'ya' if lock.s1_lulus else 'tidak'}**",
        f"- S2 lulus: **{'ya' if lock.s2_lulus else 'tidak'}**",
        f"- S7 lulus: **{'ya' if lock.s7_lulus else 'tidak'}**",
        f"- Salah identitas total: **{lock.salah_identitas_total}**",
        "",
    ]
    if lock.blockers:
        lines.extend(["Penghalang:", ""])
        for blocker in lock.blockers:
            lines.append(f"- {blocker}")
        lines.append("")
    lines.extend(
        [
            "## Ringkasan skenario",
            "",
            "| Skenario | Nama | Lulus | Cukup data | Alasan |",
            "|---|---|---|---|---|",
        ]
    )
    for scenario in SCENARIO_ORDER:
        result = evaluation.hasil.get(scenario)
        definition = SCENARIO_DEFINITIONS[scenario]
        if result is None:
            lines.append(f"| {scenario.value} | {definition.nama} | belum | — | belum dijalankan |")
            continue
        alasan = "; ".join(result.alasan) if result.alasan else "—"
        lines.append(
            f"| {scenario.value} | {definition.nama} | {'ya' if result.lulus else 'tidak'} "
            f"| {'ya' if result.cukup_data else 'tidak'} | {alasan} |"
        )
    lines.append("")
    for scenario in SCENARIO_ORDER:
        result = evaluation.hasil.get(scenario)
        if result is None:
            continue
        definition = SCENARIO_DEFINITIONS[scenario]
        lines.extend(
            [
                f"### {scenario.value} — {definition.nama}",
                "",
                f"- Isi: {definition.isi}",
                f"- Kriteria lulus: {definition.kriteria}",
                f"- Status: {'lulus' if result.lulus else 'belum lulus'}",
                f"- Salah identitas: {result.salah_identitas}",
            ]
        )
        for key, value in result.metrik.items():
            lines.append(f"- `{key}`: {_format_metric_value(value)}")
        if result.alasan:
            lines.append(f"- Alasan belum lulus: {'; '.join(result.alasan)}")
        if result.peringatan:
            lines.append(f"- Peringatan: {'; '.join(result.peringatan)}")
        lines.append("")
    if report.warnings:
        lines.extend(["## Peringatan", ""])
        for warning in report.warnings:
            lines.append(f"- {warning}")
        lines.append("")
    lines.extend(
        [
            "## Keterbatasan",
            "",
            "- Data uji sintetis hanya memvalidasi logika kode, bukan klaim kelayakan "
            "penempatan kamera.",
            "- Modul PQT tidak menulis citra/crop wajah ke disk (INV-01); `ref_hash` "
            "dihitung di RAM dari citra referensi.",
            "- Profil hanya boleh dikunci di hub (RPL-14) setelah S1, S2, S7 lulus dan "
            "0 salah identitas.",
            "",
            "Verifikasi manusia: belum",
            "",
        ]
    )
    return "\n".join(lines)


def write_report_json(report: PqtReport, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report_to_dict(report), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return destination


def write_report_markdown(report: PqtReport, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_markdown(report), encoding="utf-8")
    return destination


def _yaml_scalar(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PqtError("nilai YAML tidak boleh NaN/Infinity")
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise PqtError(f"tipe YAML tidak didukung: {type(value).__name__}")


def _yaml_key(key: object) -> str:
    if not isinstance(key, str) or not key:
        raise PqtError("kunci YAML harus berupa teks tidak kosong")
    if key.replace("_", "a").replace("-", "a").isalnum() and key[0].isalpha():
        return key
    return json.dumps(key, ensure_ascii=False)


def _is_inline_sequence(value: object) -> bool:
    if not isinstance(value, list):
        return False
    for item in value:
        if isinstance(item, Mapping):
            return False
        if isinstance(item, list):
            if not _is_inline_sequence(item):
                return False
        elif not (item is None or isinstance(item, (bool, int, float, str))):
            return False
    return True


def _yaml_inline(value: object) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_yaml_inline(item) for item in value) + "]"
    return _yaml_scalar(value)


def _emit_yaml_mapping(mapping: Mapping[str, object], indent: int, lines: list[str]) -> None:
    prefix = " " * indent
    if not mapping:
        lines.append(prefix + "{}")
        return
    for key, value in mapping.items():
        key_text = _yaml_key(key)
        if isinstance(value, Mapping):
            if not value:
                lines.append(f"{prefix}{key_text}: {{}}")
            else:
                lines.append(f"{prefix}{key_text}:")
                _emit_yaml_mapping(value, indent + 2, lines)
        elif isinstance(value, list):
            if not value:
                lines.append(f"{prefix}{key_text}: []")
            elif _is_inline_sequence(value):
                lines.append(f"{prefix}{key_text}: {_yaml_inline(value)}")
            else:
                lines.append(f"{prefix}{key_text}:")
                for item in value:
                    if isinstance(item, Mapping):
                        lines.append(f"{prefix}  -")
                        _emit_yaml_mapping(item, indent + 4, lines)
                    elif isinstance(item, list):
                        if _is_inline_sequence(item):
                            lines.append(f"{prefix}  - {_yaml_inline(item)}")
                        else:
                            lines.append(f"{prefix}  -")
                            for nested in item:
                                lines.append(f"{prefix}    - {_yaml_inline(nested)}")
                    else:
                        lines.append(f"{prefix}  - {_yaml_scalar(item)}")
        else:
            lines.append(f"{prefix}{key_text}: {_yaml_scalar(value)}")


def render_yaml(value: Mapping[str, object]) -> str:
    """Serialisasi mapping sederhana ke YAML deterministik tanpa dependensi luar."""

    if not isinstance(value, Mapping):
        raise TypeError("nilai YAML tingkat atas harus berupa mapping")
    lines: list[str] = []
    _emit_yaml_mapping(value, 0, lines)
    return "\n".join(lines) + "\n"


def render_profile_yaml(document: Mapping[str, object]) -> str:
    """Render dokumen profil penempatan menjadi YAML."""

    if not isinstance(document, Mapping):
        raise TypeError("document harus berupa mapping")
    if "placement_profile" in document:
        validate_placement_profile(document["placement_profile"])  # type: ignore[arg-type]
    return render_yaml(document)


def write_profile_yaml(document: Mapping[str, object], path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_profile_yaml(document), encoding="utf-8")
    return destination


def load_profile_config(path: str | Path) -> dict[str, object]:
    with Path(path).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, Mapping):
        raise PqtError("konfigurasi profil harus berupa objek JSON")
    return dict(payload)


def prepare_profile_output(
    config: Mapping[str, object],
    *,
    ref_image: object = None,
    ref_hash: object = None,
    evaluation: PqtEvaluation | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Bangun profil dan dokumen, tentukan status dari evaluasi bila ada."""

    working = dict(config)
    if "status" not in working and evaluation is not None:
        working["status"] = STATUS_LULUS if evaluation.lock.eligible else STATUS_DRAF
    profile, document = build_profile_from_config(
        working,
        ref_image=ref_image,  # type: ignore[arg-type]
        ref_hash=ref_hash,
        evaluation=evaluation,
    )
    profile_to_flat_yaml_data(profile)
    return profile, document


def lock_status_dict(lock: LockEligibility) -> dict[str, object]:
    """Bentuk siap pakai untuk UI RPL-14 (tombol Kunci Profil)."""

    if not isinstance(lock, LockEligibility):
        raise TypeError("lock harus berupa LockEligibility")
    return lock.to_dict()


__all__ = [
    "PAD_KEYS",
    "SCENARIO_DATA_KEYS",
    "TRACK_KEYS",
    "PqtReport",
    "build_report",
    "evaluate_observations",
    "load_observations_json",
    "load_profile_config",
    "lock_status_dict",
    "parse_observations",
    "prepare_profile_output",
    "render_markdown",
    "render_profile_yaml",
    "render_yaml",
    "report_to_dict",
    "write_profile_yaml",
    "write_report_json",
    "write_report_markdown",
]
