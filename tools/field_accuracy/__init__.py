"""Analisis akurasi lapangan C500 (SC-16).

Pemilik: SC — Hersanda Muhammad Alfarizi.
Rujukan: SSOT §9.9, §14.2 (TC-03, TC-33), §15.1, §17; TASKS.md SC-16.

Modul ini hanya mengolah ringkasan anonim hasil ekspor hub (event, sesi,
kehadiran, koreksi guru) atau data sintetis. Tidak ada citra, nama asli,
NISN, nomor telepon, atau rekaman yang dibaca/ditulis.

Metrik:

- capture rate harian dari event ``DETECTED``, ``PAD_REJECT``,
  ``UNMATCHED_COUNT``, dan ``T1_QUALITY``;
- proporsi T1 terhadap total lintasan;
- estimasi FRR dari koreksi guru pada sesi bercakupan ``OK`` (sesi
  ``DEGRADED``/``DOWN`` dikecualikan);
- insiden PAD: jumlah ``PAD_REJECT`` dan estimasi ``PAD_ALERT`` (>= 2
  ``PAD_REJECT`` kandidat sama dalam sehari).

Semua angka adalah ringkasan operasional. Ini bukan klaim FMR/FRR
laboratorium dan tidak menggantikan pengujian lapangan C500 oleh manusia.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from classgate_common.enums import Cakupan, StatusHadir
from classgate_common.timeutil import WIB, parse_timestamp

COUNTED_EVENT_TYPES = frozenset({"DETECTED", "T1_QUALITY", "PAD_REJECT", "UNMATCHED_COUNT"})
PRESENT_STATUSES = frozenset({StatusHadir.HADIR, StatusHadir.TERLAMBAT})
DEFAULT_DATASET = "dataset belum diberi nama"


class FieldAccuracyError(ValueError):
    """Masukan ekspor lapangan tidak valid."""


@dataclass(frozen=True)
class _EventRecord:
    tanggal: date
    jenis: str
    jumlah: int = 1
    kandidat: str | None = None


@dataclass(frozen=True)
class _SessionRecord:
    sesi_id: str
    tanggal: date
    cakupan: Cakupan


@dataclass(frozen=True)
class _AttendanceRecord:
    sesi_id: str
    siswa_id: str
    status: StatusHadir
    sumber: str | None


@dataclass(frozen=True)
class _CorrectionRecord:
    sesi_id: str
    siswa_id: str
    dari: StatusHadir | None
    ke: StatusHadir


@dataclass(frozen=True)
class _ParsedExport:
    events: tuple[_EventRecord, ...]
    sessions: dict[str, _SessionRecord]
    attendance: tuple[_AttendanceRecord, ...]
    corrections: tuple[_CorrectionRecord, ...]
    meta: dict[str, str]


@dataclass(frozen=True)
class DailyMetrics:
    """Metrik satu hari (tanggal WIB)."""

    tanggal: str
    total_track: int
    tercapai: int
    capture_rate: float | None
    t1_quality: int
    proporsi_t1: float | None
    detected: int
    unmatched: int
    pad_reject: int
    pad_reject_rate: float | None
    pad_alert_estimasi: int
    siswa_hadir_final: int
    kasus_koreksi_hadir: int
    frr_estimasi: float | None
    sesi_ok: int
    sesi_tainted: int


@dataclass(frozen=True)
class SummaryMetrics:
    """Metrik gabungan seluruh hari (rasio dihitung dari total, bukan rata-rata)."""

    total_track: int
    tercapai: int
    capture_rate: float | None
    t1_quality: int
    proporsi_t1: float | None
    detected: int
    unmatched: int
    pad_reject: int
    pad_reject_rate: float | None
    pad_alert_estimasi: int
    siswa_hadir_final: int
    kasus_koreksi_hadir: int
    frr_estimasi: float | None
    sesi_ok: int
    sesi_tainted: int


@dataclass(frozen=True)
class FieldAccuracyReport:
    """Laporan akurasi lapangan siap ditulis JSON/Markdown."""

    generated_at: str
    dataset: str
    model_version: str | None
    operator: str | None
    sumber: str | None
    data_tersedia: bool
    daily: tuple[DailyMetrics, ...]
    summary: SummaryMetrics
    warnings: tuple[str, ...]


@dataclass
class _DayAccumulator:
    detected: int = 0
    t1_quality: int = 0
    pad_reject: int = 0
    unmatched: int = 0
    pad_candidates: Counter[str] = field(default_factory=Counter)
    hadir_keys: set[tuple[str, str]] = field(default_factory=set)
    koreksi_hadir_keys: set[tuple[str, str]] = field(default_factory=set)
    sesi_ok: int = 0
    sesi_tainted: int = 0


def _require_mapping(value: object, *, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise FieldAccuracyError(f"{name} harus berupa objek/mapping")
    return value


def _require_sequence(value: object, *, name: str) -> Sequence[object]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise FieldAccuracyError(f"{name} harus berupa daftar")
    return value


def _require_str(value: object, *, name: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise FieldAccuracyError(f"{name} wajib berupa teks tidak kosong")
    return value.strip()


def _require_int(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FieldAccuracyError(f"{name} harus berupa bilangan bulat")
    if value < 0:
        raise FieldAccuracyError(f"{name} tidak boleh negatif")
    return value


def _parse_date(value: object, *, name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        raise FieldAccuracyError(f"{name} wajib berupa tanggal YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise FieldAccuracyError(f"{name} tidak valid: {value!r}") from exc


def _parse_timestamp(value: object, *, name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise FieldAccuracyError(f"{name} wajib berupa timestamp ISO 8601")
    try:
        return parse_timestamp(value.strip())
    except (TypeError, ValueError) as exc:
        raise FieldAccuracyError(f"{name} tidak valid: {value!r}") from exc


def _parse_status(value: object, *, name: str) -> StatusHadir:
    if not isinstance(value, str) or not value.strip():
        raise FieldAccuracyError(f"{name} wajib diisi")
    try:
        return StatusHadir(value.strip().upper())
    except ValueError as exc:
        raise FieldAccuracyError(f"{name} tidak dikenal: {value!r}") from exc


def _parse_optional_status(value: object, *, name: str) -> StatusHadir | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _parse_status(value, name=name)


def _parse_meta(payload: Mapping[str, object]) -> dict[str, str]:
    raw = payload.get("meta")
    if raw is None:
        return {}
    meta = _require_mapping(raw, name="meta")
    result: dict[str, str] = {}
    for key in ("dataset", "model_version", "operator", "sumber", "catatan"):
        value = meta.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise FieldAccuracyError(f"meta.{key} harus berupa teks")
        if value.strip():
            result[key] = value.strip()
    return result


def _parse_events(payload: Mapping[str, object]) -> tuple[_EventRecord, ...]:
    raw = payload.get("events")
    if raw is None:
        return ()
    records: list[_EventRecord] = []
    for index, item in enumerate(_require_sequence(raw, name="events")):
        label = f"events[{index}]"
        event = _require_mapping(item, name=label)
        jenis = _require_str(event.get("type"), name=f"{label}.type")
        if jenis not in COUNTED_EVENT_TYPES:
            continue
        ts = _parse_timestamp(event.get("ts"), name=f"{label}.ts")
        clock_suspect = event.get("clock_suspect", False)
        if not isinstance(clock_suspect, bool):
            raise FieldAccuracyError(f"{label}.clock_suspect harus boolean")
        jumlah = 1
        kandidat: str | None = None
        event_payload = event.get("payload")
        body = (
            _require_mapping(event_payload, name=f"{label}.payload")
            if event_payload is not None
            else None
        )
        if clock_suspect:
            effective = _parse_timestamp(event.get("diterima_pada"), name=f"{label}.diterima_pada")
        else:
            waktu_lintas = body.get("waktu_lintas") if body is not None else None
            if waktu_lintas is None or (isinstance(waktu_lintas, str) and not waktu_lintas.strip()):
                effective = ts
            else:
                effective = _parse_timestamp(waktu_lintas, name=f"{label}.payload.waktu_lintas")
        tanggal = effective.astimezone(WIB).date()
        if jenis == "UNMATCHED_COUNT":
            if body is None:
                raise FieldAccuracyError(f"{label}.payload wajib memuat jumlah")
            jumlah = _require_int(body.get("jumlah"), name=f"{label}.payload.jumlah")
        elif jenis == "PAD_REJECT" and body is not None:
            candidate = body.get("kandidat_siswa_id")
            if candidate is not None:
                if not isinstance(candidate, str):
                    raise FieldAccuracyError(f"{label}.payload.kandidat_siswa_id harus teks")
                if candidate.strip():
                    kandidat = candidate.strip()
        records.append(_EventRecord(tanggal=tanggal, jenis=jenis, jumlah=jumlah, kandidat=kandidat))
    return tuple(records)


def _parse_sessions(payload: Mapping[str, object]) -> dict[str, _SessionRecord]:
    raw = payload.get("sesi")
    if raw is None:
        return {}
    sessions: dict[str, _SessionRecord] = {}
    for index, item in enumerate(_require_sequence(raw, name="sesi")):
        label = f"sesi[{index}]"
        session = _require_mapping(item, name=label)
        sesi_id = _require_str(session.get("sesi_id"), name=f"{label}.sesi_id")
        if sesi_id in sessions:
            raise FieldAccuracyError(f"sesi_id duplikat: {sesi_id!r}")
        tanggal = _parse_date(session.get("tanggal"), name=f"{label}.tanggal")
        cakupan_raw = session.get("cakupan")
        if not isinstance(cakupan_raw, str) or not cakupan_raw.strip():
            raise FieldAccuracyError(f"{label}.cakupan wajib diisi")
        try:
            cakupan = Cakupan(cakupan_raw.strip().upper())
        except ValueError as exc:
            raise FieldAccuracyError(f"{label}.cakupan tidak dikenal: {cakupan_raw!r}") from exc
        sessions[sesi_id] = _SessionRecord(
            sesi_id=sesi_id,
            tanggal=tanggal,
            cakupan=cakupan,
        )
    return sessions


def _parse_attendance(
    payload: Mapping[str, object],
    sessions: Mapping[str, _SessionRecord],
) -> tuple[_AttendanceRecord, ...]:
    raw = payload.get("kehadiran")
    if raw is None:
        return ()
    seen: set[tuple[str, str]] = set()
    records: list[_AttendanceRecord] = []
    for index, item in enumerate(_require_sequence(raw, name="kehadiran")):
        label = f"kehadiran[{index}]"
        row = _require_mapping(item, name=label)
        sesi_id = _require_str(row.get("sesi_id"), name=f"{label}.sesi_id")
        if sesi_id not in sessions:
            raise FieldAccuracyError(f"{label}.sesi_id tidak ditemukan di sesi: {sesi_id!r}")
        siswa_id = _require_str(row.get("siswa_id"), name=f"{label}.siswa_id")
        key = (sesi_id, siswa_id)
        if key in seen:
            raise FieldAccuracyError(f"kehadiran duplikat untuk {siswa_id!r} di {sesi_id!r}")
        seen.add(key)
        status = _parse_status(row.get("status_hadir"), name=f"{label}.status_hadir")
        sumber_raw = row.get("sumber_status")
        sumber = None
        if sumber_raw is not None:
            sumber = _require_str(sumber_raw, name=f"{label}.sumber_status")
        records.append(
            _AttendanceRecord(
                sesi_id=sesi_id,
                siswa_id=siswa_id,
                status=status,
                sumber=sumber,
            )
        )
    return tuple(records)


def _parse_corrections(
    payload: Mapping[str, object],
    sessions: Mapping[str, _SessionRecord],
    attendance: Sequence[_AttendanceRecord],
) -> tuple[_CorrectionRecord, ...]:
    raw = payload.get("koreksi")
    if raw is None:
        return ()
    known_rows = {(row.sesi_id, row.siswa_id) for row in attendance}
    records: list[_CorrectionRecord] = []
    for index, item in enumerate(_require_sequence(raw, name="koreksi")):
        label = f"koreksi[{index}]"
        row = _require_mapping(item, name=label)
        sesi_id = _require_str(row.get("sesi_id"), name=f"{label}.sesi_id")
        if sesi_id not in sessions:
            raise FieldAccuracyError(f"{label}.sesi_id tidak ditemukan di sesi: {sesi_id!r}")
        siswa_id = _require_str(row.get("siswa_id"), name=f"{label}.siswa_id")
        if (sesi_id, siswa_id) not in known_rows:
            raise FieldAccuracyError(
                f"{label} merujuk kehadiran yang tidak ada: {siswa_id!r} di {sesi_id!r}"
            )
        dari = _parse_optional_status(row.get("dari"), name=f"{label}.dari")
        ke = _parse_status(row.get("ke"), name=f"{label}.ke")
        records.append(
            _CorrectionRecord(
                sesi_id=sesi_id,
                siswa_id=siswa_id,
                dari=dari,
                ke=ke,
            )
        )
    return tuple(records)


def parse_export(payload: object) -> _ParsedExport:
    """Validasi dan normalisasi objek ekspor lapangan."""

    root = _require_mapping(payload, name="ekspor")
    meta = _parse_meta(root)
    events = _parse_events(root)
    sessions = _parse_sessions(root)
    attendance = _parse_attendance(root, sessions)
    corrections = _parse_corrections(root, sessions, attendance)
    return _ParsedExport(
        events=events,
        sessions=sessions,
        attendance=attendance,
        corrections=corrections,
        meta=meta,
    )


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def _summary_from_daily(daily: Sequence[DailyMetrics]) -> SummaryMetrics:
    total_track = sum(item.total_track for item in daily)
    tercapai = sum(item.tercapai for item in daily)
    t1 = sum(item.t1_quality for item in daily)
    detected = sum(item.detected for item in daily)
    unmatched = sum(item.unmatched for item in daily)
    pad_reject = sum(item.pad_reject for item in daily)
    siswa_hadir = sum(item.siswa_hadir_final for item in daily)
    kasus = sum(item.kasus_koreksi_hadir for item in daily)
    return SummaryMetrics(
        total_track=total_track,
        tercapai=tercapai,
        capture_rate=_rate(tercapai, total_track),
        t1_quality=t1,
        proporsi_t1=_rate(t1, total_track),
        detected=detected,
        unmatched=unmatched,
        pad_reject=pad_reject,
        pad_reject_rate=_rate(pad_reject, total_track),
        pad_alert_estimasi=sum(item.pad_alert_estimasi for item in daily),
        siswa_hadir_final=siswa_hadir,
        kasus_koreksi_hadir=kasus,
        frr_estimasi=_rate(kasus, siswa_hadir),
        sesi_ok=sum(item.sesi_ok for item in daily),
        sesi_tainted=sum(item.sesi_tainted for item in daily),
    )


def analyze_export(
    payload: object,
    *,
    dataset: str | None = None,
    model_version: str | None = None,
    operator: str | None = None,
    generated_at: str | None = None,
) -> FieldAccuracyReport:
    """Hitung laporan akurasi lapangan dari objek ekspor (tanpa I/O)."""

    parsed = parse_export(payload)
    days: set[date] = {event.tanggal for event in parsed.events}
    days.update(session.tanggal for session in parsed.sessions.values())

    by_day: dict[date, _DayAccumulator] = defaultdict(_DayAccumulator)
    for event in parsed.events:
        acc = by_day[event.tanggal]
        if event.jenis == "DETECTED":
            acc.detected += 1
        elif event.jenis == "T1_QUALITY":
            acc.t1_quality += 1
        elif event.jenis == "PAD_REJECT":
            acc.pad_reject += 1
            if event.kandidat is not None:
                acc.pad_candidates[event.kandidat] += 1
        else:  # UNMATCHED_COUNT
            acc.unmatched += event.jumlah

    for session in parsed.sessions.values():
        acc = by_day[session.tanggal]
        if session.cakupan == Cakupan.OK:
            acc.sesi_ok += 1
        else:
            acc.sesi_tainted += 1

    for row in parsed.attendance:
        session = parsed.sessions[row.sesi_id]
        if session.cakupan != Cakupan.OK:
            continue
        if row.status in PRESENT_STATUSES:
            by_day[session.tanggal].hadir_keys.add((row.sesi_id, row.siswa_id))

    for correction in parsed.corrections:
        session = parsed.sessions[correction.sesi_id]
        if session.cakupan != Cakupan.OK:
            continue
        if correction.ke in PRESENT_STATUSES and correction.dari not in PRESENT_STATUSES:
            by_day[session.tanggal].koreksi_hadir_keys.add(
                (correction.sesi_id, correction.siswa_id)
            )

    daily: list[DailyMetrics] = []
    for day in sorted(days):
        acc = by_day[day]
        captured = acc.detected + acc.pad_reject + acc.unmatched
        total_track = captured + acc.t1_quality
        siswa_hadir = len(acc.hadir_keys)
        kasus = len(acc.koreksi_hadir_keys & acc.hadir_keys)
        daily.append(
            DailyMetrics(
                tanggal=day.isoformat(),
                total_track=total_track,
                tercapai=captured,
                capture_rate=_rate(captured, total_track),
                t1_quality=acc.t1_quality,
                proporsi_t1=_rate(acc.t1_quality, total_track),
                detected=acc.detected,
                unmatched=acc.unmatched,
                pad_reject=acc.pad_reject,
                pad_reject_rate=_rate(acc.pad_reject, total_track),
                pad_alert_estimasi=sum(1 for count in acc.pad_candidates.values() if count >= 2),
                siswa_hadir_final=siswa_hadir,
                kasus_koreksi_hadir=kasus,
                frr_estimasi=_rate(kasus, siswa_hadir),
                sesi_ok=acc.sesi_ok,
                sesi_tainted=acc.sesi_tainted,
            )
        )

    summary = _summary_from_daily(daily)
    dataset_name = (
        dataset.strip()
        if isinstance(dataset, str) and dataset.strip()
        else parsed.meta.get("dataset", DEFAULT_DATASET)
    )
    model = model_version if model_version is not None else parsed.meta.get("model_version")
    operator_name = operator if operator is not None else parsed.meta.get("operator")
    sumber = parsed.meta.get("sumber")

    data_tersedia = bool(parsed.events or parsed.attendance)
    warnings: list[str] = []
    if not data_tersedia:
        warnings.append(
            "Belum ada data event maupun kehadiran; laporan ini belum memuat hasil lapangan."
        )
    if not parsed.events:
        warnings.append(
            "Belum ada event DETECTED/T1_QUALITY/PAD_REJECT/UNMATCHED_COUNT; "
            "capture rate, proporsi T1, dan insiden PAD belum tersedia."
        )
    if not parsed.attendance:
        warnings.append("Belum ada data kehadiran; FRR estimasi belum tersedia.")
    if summary.sesi_tainted > 0:
        warnings.append(
            f"{summary.sesi_tainted} sesi tainted (DEGRADED/DOWN) dikecualikan dari FRR estimasi."
        )
    if "sintetis" in dataset_name.casefold() or "contoh" in dataset_name.casefold():
        warnings.append(
            "Dataset bertanda sintetis/contoh: angka hanya untuk uji alat, bukan hasil lapangan."
        )

    return FieldAccuracyReport(
        generated_at=generated_at or datetime.now(UTC).isoformat(timespec="seconds"),
        dataset=dataset_name,
        model_version=model,
        operator=operator_name,
        sumber=sumber,
        data_tersedia=data_tersedia,
        daily=tuple(daily),
        summary=summary,
        warnings=tuple(warnings),
    )


def load_export_json(path: Path) -> object:
    """Baca berkas JSON ekspor lapangan."""

    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FieldAccuracyError(f"Berkas ekspor tidak dapat dibaca: {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FieldAccuracyError(f"JSON tidak valid di {path}: {exc}") from exc


def report_to_dict(report: FieldAccuracyReport) -> dict[str, Any]:
    """Bentuk JSON laporan."""

    return {
        "generated_at": report.generated_at,
        "dataset": report.dataset,
        "model_version": report.model_version,
        "operator": report.operator,
        "sumber": report.sumber,
        "data_tersedia": report.data_tersedia,
        "ringkasan": asdict(report.summary),
        "harian": [asdict(item) for item in report.daily],
        "peringatan": list(report.warnings),
    }


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.2f}%"


def render_markdown(report: FieldAccuracyReport) -> str:
    """Susun bab akurasi C500 dalam Markdown."""

    status = (
        "data ekspor tersedia; verifikasi manusia belum"
        if report.data_tersedia
        else "belum ada data lapangan yang dimasukkan"
    )
    lines = [
        "# Bab Akurasi Lapangan C500 (SC-16)",
        "",
        f"> **Status data:** {status}.",
        "> Laporan ini hanya memuat ringkasan agregat tanpa citra, nama asli, NISN,",
        "> nomor telepon, atau berkas biometrik.",
        "",
        f"- Dataset: {report.dataset}",
        f"- `model_version`: {report.model_version or '—'}",
        f"- Operator: {report.operator or '—'}",
        f"- Sumber: {report.sumber or '—'}",
        f"- Dibuat: {report.generated_at}",
        "- Verifikasi manusia: belum",
        "",
        "## 1. Definisi metrik",
        "",
        "- **Capture rate harian** = (`DETECTED` + `PAD_REJECT` + Σ `UNMATCHED_COUNT.jumlah`) "
        "/ (`DETECTED` + `PAD_REJECT` + Σ `UNMATCHED_COUNT.jumlah` + `T1_QUALITY`). "
        "`T1_QUALITY` dihitung sebagai lintasan tidak tercapai.",
        "- **Proporsi T1** = `T1_QUALITY` / total lintasan.",
        "- **FRR estimasi** = siswa-sesi final `HADIR`/`TERLAMBAT` pada sesi bercakupan "
        "`OK` yang memiliki setidaknya satu koreksi guru dari status non-hadir ke "
        "`HADIR`/`TERLAMBAT`, dibagi seluruh siswa-sesi final `HADIR`/`TERLAMBAT` pada "
        "sesi `OK`. Sesi `DEGRADED`/`DOWN` dikecualikan. Ini estimasi dari koreksi guru, "
        "bukan FMR/FRR laboratorium.",
        "- **Insiden PAD** = jumlah `PAD_REJECT` per hari dan `PAD_ALERT est.` = jumlah "
        "kandidat dengan ≥ 2 `PAD_REJECT` pada hari yang sama. `PAD_REJECT` tanpa "
        "`kandidat_siswa_id` tetap dihitung sebagai insiden, tetapi tidak membentuk "
        "`PAD_ALERT est.`.",
        "- Event `clock_suspect` dikelompokkan pada tanggal waktu terima hub "
        "(`diterima_pada`), sesuai SSOT §9.9. Event lain memakai "
        "`payload.waktu_lintas` bila valid, lalu `ts`; tanggal mengikuti WIB.",
        "",
        "## 2. Hasil harian",
        "",
    ]
    if not report.daily:
        lines.append("Belum ada data harian yang dapat ditampilkan.")
    else:
        lines.extend(
            [
                "| Tanggal | Track | Tercapai | Capture rate | T1 | Proporsi T1 | DETECTED "
                "| UNMATCHED | PAD_REJECT | Insiden PAD | PAD_ALERT est. | Hadir final (OK) "
                "| FRR est. (kasus) | Sesi OK/tainted |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for item in report.daily:
            lines.append(
                f"| {item.tanggal} | {item.total_track} | {item.tercapai} "
                f"| {_pct(item.capture_rate)} | {item.t1_quality} "
                f"| {_pct(item.proporsi_t1)} | {item.detected} | {item.unmatched} "
                f"| {item.pad_reject} | {_pct(item.pad_reject_rate)} "
                f"| {item.pad_alert_estimasi} | {item.siswa_hadir_final} "
                f"| {_pct(item.frr_estimasi)} ({item.kasus_koreksi_hadir}) "
                f"| {item.sesi_ok}/{item.sesi_tainted} |"
            )
    summary = report.summary
    lines.extend(
        [
            "",
            "## 3. Ringkasan total",
            "",
            "| Metrik | Nilai |",
            "|---|---:|",
            f"| Total lintasan | {summary.total_track} |",
            f"| Lintasan tercapai | {summary.tercapai} |",
            f"| Capture rate | {_pct(summary.capture_rate)} |",
            f"| `T1_QUALITY` | {summary.t1_quality} |",
            f"| Proporsi T1 | {_pct(summary.proporsi_t1)} |",
            f"| `DETECTED` | {summary.detected} |",
            f"| `UNMATCHED_COUNT` (total) | {summary.unmatched} |",
            f"| `PAD_REJECT` | {summary.pad_reject} |",
            f"| Insiden PAD (`PAD_REJECT`/track) | {_pct(summary.pad_reject_rate)} |",
            f"| `PAD_ALERT` estimasi | {summary.pad_alert_estimasi} |",
            f"| Siswa-sesi hadir final (sesi OK) | {summary.siswa_hadir_final} |",
            f"| Koreksi guru ke hadir (kasus FRR) | {summary.kasus_koreksi_hadir} |",
            f"| FRR estimasi | {_pct(summary.frr_estimasi)} |",
            f"| Sesi OK / tainted | {summary.sesi_ok}/{summary.sesi_tainted} |",
            "",
            "## 4. Peringatan data",
            "",
        ]
    )
    if report.warnings:
        lines.extend(f"- {warning}" for warning in report.warnings)
    else:
        lines.append("- Tidak ada peringatan data.")
    lines.extend(
        [
            "",
            "## 5. Batasan dan syarat C500",
            "",
            "- Pengujian lapangan C500 (TC-03, TC-33) wajib dilakukan manusia dengan "
            "persetujuan dan data yang sesuai SSOT §17.",
            "- FRR estimasi hanya berasal dari koreksi guru yang tercatat; siswa hadir yang "
            "tidak dikoreksi atau sesi tainted dapat membuat angka bias.",
            "- Capture rate dan proporsi T1 dihitung dari event node; jangan menafsirkan "
            "angka sebagai akurasi biometrik atau FMR.",
            "- Jangan menempel data siswa asli, citra wajah, rekaman, atau rahasia ke laporan ini.",
            "",
            "## 6. Verifikasi manusia",
            "",
            "Belum — isi bagian ini setelah pengujian lapangan C500 dan pemeriksaan laporan "
            "dilakukan oleh manusia.",
            "",
        ]
    )
    return "\n".join(lines)


def write_report_json(report: FieldAccuracyReport, path: Path) -> Path:
    """Tulis laporan JSON; direktori dibuat bila belum ada."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def write_report_markdown(report: FieldAccuracyReport, path: Path) -> Path:
    """Tulis bab akurasi C500 Markdown; direktori dibuat bila belum ada."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(report), encoding="utf-8")
    return path


__all__ = [
    "COUNTED_EVENT_TYPES",
    "DEFAULT_DATASET",
    "DailyMetrics",
    "FieldAccuracyError",
    "FieldAccuracyReport",
    "PRESENT_STATUSES",
    "SummaryMetrics",
    "analyze_export",
    "load_export_json",
    "render_markdown",
    "report_to_dict",
    "write_report_json",
    "write_report_markdown",
]
