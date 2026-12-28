"""Runner pipeline visi node ClassGate.

Pemilik: SC — SC-10.
Rujukan: SSOT §5.2, §8.5, §9.1, §13.

Pipeline merangkai komponen visi SC-03 sampai SC-10 untuk satu sumber frame:

``FrameSource -> MotionGate -> PrivacyMasker -> FaceDetector -> ByteTracker``
``-> GateLine -> QualityGate -> TrackDecider``

Setiap lintasan hanya diputuskan bila melintasi gate line ke arah masuk.
Lintasan yang selesai (hilang lebih dari ``track_max_age_s``) atau melewati
batas ``decision_timeout_s`` setelah melintas diputuskan lewat
:class:`~classgate_node.vision.decide.TrackDecider`; crop di RAM selalu
dibuang setelah keputusan (INV-01). Sesi aktif dan roster diselesaikan lewat
``RuntimeContext`` dan ``TemplateStore``. Bila tidak ada sesi berjalan,
pipeline memakai sesi berikutnya dalam ``pre_session_window_min`` menit (bila
runtime menyediakan ``next_session``); bila tetap tidak ada, lintasan
diabaikan.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from classgate_common.timeutil import format_timestamp, parse_timestamp

from ..interfaces import (
    Emitter,
    FaceBox,
    FaceDetector,
    Frame,
    FrameSource,
    Indicator,
    PresentationAttackDetector,
    Recognizer,
    RuntimeContext,
    TemplateStore,
)
from .decide import (
    DEFAULT_LED_MS,
    DEFAULT_TAU_PAD,
    DecisionKind,
    TrackDecider,
    TrackDecision,
)
from .motion import MotionGate, PrivacyMasker
from .quality import QualityGate
from .recognize import FaceMatcher
from .tracker import ByteTracker, GateLine, Track

DEFAULT_DECISION_TIMEOUT_S = 3.0
EARLY_RETRY_S = 0.5
"""Jeda antarpercobaan mengenali wajah yang sudah melintas tetapi masih terlihat."""
DEFAULT_PRE_SESSION_WINDOW_MIN = 15
DEFAULT_MAX_AGE_S = 1.0
DEFAULT_GATE_HYSTERESIS_PX = 10.0

_PARAM_DEFAULTS: dict[str, object] = {
    "proc_fps": 12.0,
    "track_max_age_s": DEFAULT_MAX_AGE_S,
    "min_face_px": 80,
    "max_yaw_deg": 25.0,
    "max_pitch_deg": 20.0,
    "min_sharpness": 0.0,
    "n_min": 5,
    "k_best": 3,
    "max_crops_per_track": 10,
    "tau_pad": DEFAULT_TAU_PAD,
    "tau_match": 0.65,
    "delta_margin": 0.05,
    "decision_timeout_s": DEFAULT_DECISION_TIMEOUT_S,
    "gate_hysteresis_px": DEFAULT_GATE_HYSTERESIS_PX,
    "led_ms": DEFAULT_LED_MS,
    "pre_session_window_min": DEFAULT_PRE_SESSION_WINDOW_MIN,
}

SessionResolver = Callable[[str, int], Mapping[str, object] | None]
RosterProvider = Callable[[str, Mapping[str, object]], Mapping[str, np.ndarray]]
DecisionCallback = Callable[[TrackDecision], None]


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} harus berhingga")
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _require_int(name: str, value: object, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} harus bilangan bulat")
    number = int(value)
    if number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    return number


def _read_parameters(
    runtime: RuntimeContext,
    overrides: Mapping[str, object] | None,
) -> dict[str, object]:
    params = dict(_PARAM_DEFAULTS)
    if overrides is None:
        param_fn = getattr(runtime, "param", None)
        if callable(param_fn):
            for key in params:
                try:
                    value = param_fn(key)
                except (KeyError, NotImplementedError, AttributeError):
                    continue
                if value is not None:
                    params[key] = value
    else:
        if not isinstance(overrides, Mapping):
            raise TypeError("parameters harus berupa mapping")
        params.update(overrides)
    return params


def _extract_kelas_id(session: Mapping[str, object]) -> str:
    value = session.get("kelas_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    kelas = session.get("kelas")
    if isinstance(kelas, Mapping):
        nested = kelas.get("kelas_id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    raise ValueError("sesi aktif tidak memuat kelas_id")


def _session_window(session: object) -> tuple[float, float, dict[str, object]]:
    if not isinstance(session, Mapping):
        raise TypeError("setiap sesi jadwal harus berupa mapping")
    mulai = session.get("mulai")
    selesai = session.get("selesai")
    if not isinstance(mulai, str) or not isinstance(selesai, str):
        raise ValueError("sesi jadwal harus memuat mulai dan selesai berupa ISO 8601")
    try:
        start = parse_timestamp(mulai).timestamp()
        end = parse_timestamp(selesai).timestamp()
    except ValueError as exc:
        raise ValueError("mulai/selesai sesi jadwal tidak valid") from exc
    if end <= start:
        raise ValueError("selesai sesi jadwal harus setelah mulai")
    return start, end, dict(session)


def resolve_session(
    sessions: object,
    ts: str,
    pre_session_window_min: int,
) -> dict[str, object] | None:
    """Pilih sesi berjalan atau sesi berikutnya dalam jendela pra-sesi.

    Aturan SSOT §9.1: sesi berjalan selalu menang; bila tidak ada sesi
    berjalan, pakai sesi berikutnya yang mulai paling cepat dalam
    ``pre_session_window_min`` menit; selain itu kembalikan ``None``.
    """

    window_minutes = _require_int("pre_session_window_min", pre_session_window_min, minimum=0)
    if not isinstance(ts, str):
        raise TypeError("ts harus berupa string ISO 8601")
    now = parse_timestamp(ts).timestamp()
    data = sessions
    if isinstance(data, Mapping):
        data = data.get("sesi", data.get("jadwal"))
    if isinstance(data, (str, bytes)) or not isinstance(data, Sequence):
        raise TypeError("jadwal sesi harus berupa daftar mapping")

    entries = [_session_window(item) for item in data]
    active = [item for item in entries if item[0] <= now < item[1]]
    if active:
        active.sort(key=lambda item: item[0])
        return active[-1][2]

    window_seconds = window_minutes * 60.0
    upcoming = [item for item in entries if item[0] > now and item[0] - now <= window_seconds]
    if not upcoming:
        return None
    upcoming.sort(key=lambda item: item[0])
    return upcoming[0][2]


_TRUTHY_LABELS = {"ya", "y", "true", "1", "terdaftar"}
_FALSY_LABELS = {"tidak", "t", "false", "0", "tidak terdaftar"}


@dataclass(frozen=True)
class LabelRecord:
    """Satu baris ``labels.csv`` SC-02 (identitas pseudonim)."""

    waktu: str
    identitas: str
    arah: str
    terdaftar: bool


@dataclass(frozen=True)
class TrackAccuracyRow:
    """Hasil pencocokan satu prediksi lintasan terhadap label kebenaran."""

    track_id: int | None
    jenis: str
    prediksi: str
    waktu_lintas: str | None
    identitas_label: str | None
    terdaftar_label: bool | None
    benar: bool | None
    selisih_waktu_s: float | None
    catatan: str | None = None


@dataclass(frozen=True)
class LabelAccuracyReport:
    """Laporan ketepatan per lintasan terhadap ``labels.csv`` (SC-02/SC-10)."""

    rows: tuple[TrackAccuracyRow, ...]
    total_prediksi: int
    total_label_masuk: int
    cocok: int
    benar: int
    salah: int
    tanpa_label: int
    label_tanpa_prediksi: int
    ketepatan: float | None


def _parse_label_bool(value: object, *, line: int) -> bool:
    if not isinstance(value, str):
        raise ValueError(f"baris {line}: kolom terdaftar harus berupa teks")
    key = value.strip().lower()
    if key in _TRUTHY_LABELS:
        return True
    if key in _FALSY_LABELS:
        return False
    raise ValueError(f"baris {line}: nilai terdaftar tidak dikenal: {value!r}")


def parse_labels_csv(text: str) -> list[LabelRecord]:
    """Parse teks CSV berkolom ``waktu,identitas,arah,terdaftar``.

    Format mengikuti brief SC-02: waktu ISO 8601, identitas pseudonim
    ``R01..R15``/siswa_id fiktif, arah ``masuk``/``keluar``, terdaftar
    ``ya``/``tidak``. Baris kosong diabaikan.
    """

    if not isinstance(text, str):
        raise TypeError("teks labels.csv harus berupa string")
    reader = csv.DictReader(text.splitlines())
    fields = {name.strip().lower() for name in (reader.fieldnames or []) if name}
    required = {"waktu", "identitas", "arah", "terdaftar"}
    missing = required - fields
    if missing:
        raise ValueError(f"labels.csv tidak memuat kolom: {sorted(missing)}")

    records: list[LabelRecord] = []
    for line, raw in enumerate(reader, start=2):
        if raw is None:
            continue
        normalized = {
            (key.strip().lower() if isinstance(key, str) else key): value
            for key, value in raw.items()
        }
        if not any(isinstance(value, str) and value.strip() for value in normalized.values()):
            continue
        waktu_raw = normalized.get("waktu")
        identitas_raw = normalized.get("identitas")
        arah_raw = normalized.get("arah")
        terdaftar_raw = normalized.get("terdaftar")
        if not isinstance(waktu_raw, str) or not waktu_raw.strip():
            raise ValueError(f"baris {line}: waktu wajib diisi")
        try:
            waktu = format_timestamp(parse_timestamp(waktu_raw.strip()))
        except ValueError as exc:
            raise ValueError(f"baris {line}: waktu tidak valid: {waktu_raw!r}") from exc
        if not isinstance(identitas_raw, str) or not identitas_raw.strip():
            raise ValueError(f"baris {line}: identitas wajib diisi")
        if not isinstance(arah_raw, str):
            raise ValueError(f"baris {line}: arah harus berupa teks")
        arah = arah_raw.strip().lower()
        if arah not in {"masuk", "keluar"}:
            raise ValueError(f"baris {line}: arah harus masuk atau keluar")
        records.append(
            LabelRecord(
                waktu=waktu,
                identitas=identitas_raw.strip(),
                arah=arah,
                terdaftar=_parse_label_bool(terdaftar_raw, line=line),
            )
        )
    return records


def load_labels_csv(path: str | Path) -> list[LabelRecord]:
    """Baca ``labels.csv`` dari disk (hanya teks label, bukan citra)."""

    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return parse_labels_csv(handle.read())


def _decision_prediction(decision: TrackDecision) -> str:
    if decision.kind is DecisionKind.DETECTED and decision.siswa_id:
        return decision.siswa_id
    if decision.kind is DecisionKind.UNMATCHED:
        return "UNMATCHED"
    if decision.kind is DecisionKind.T1_QUALITY:
        return "T1_QUALITY"
    if decision.kind is DecisionKind.PAD_REJECT:
        return "PAD_REJECT"
    return decision.kind.value


def _judge(
    decision: TrackDecision,
    label: LabelRecord,
    expected: str | None,
) -> tuple[bool, str | None]:
    if not label.terdaftar:
        if decision.kind is DecisionKind.UNMATCHED:
            return True, None
        if decision.kind is DecisionKind.DETECTED:
            return False, "salah_identitas"
        return False, decision.kind.value.lower()
    if decision.kind is DecisionKind.DETECTED and decision.siswa_id == expected:
        return True, None
    if decision.kind is DecisionKind.DETECTED:
        return False, "salah_identitas"
    return False, decision.kind.value.lower()


def evaluate_against_labels(
    decisions: Sequence[TrackDecision],
    labels: Sequence[LabelRecord],
    *,
    identitas_map: Mapping[str, str] | None = None,
    time_tolerance_s: float = 2.0,
) -> LabelAccuracyReport:
    """Cocokkan keputusan pipeline dengan label masuk dan hitung ketepatan.

    Setiap prediksi (kecuali ``IGNORED``) dipasangkan ke label ``arah=masuk``
    terdekat dalam ``time_tolerance_s`` detik; label ``keluar`` tidak dihitung
    karena pipeline memang mengabaikannya (SSOT §9.1). Bila ``identitas_map``
    diberikan, pseudonim label (mis. ``R01``) dipetakan ke ``siswa_id``; tanpa
    peta, ``identitas`` label dianggap sama dengan ``siswa_id``.
    """

    if isinstance(decisions, (str, bytes)) or not isinstance(decisions, Sequence):
        raise TypeError("decisions harus berupa urutan TrackDecision")
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Sequence):
        raise TypeError("labels harus berupa urutan LabelRecord")
    for decision in decisions:
        if not isinstance(decision, TrackDecision):
            raise TypeError("setiap keputusan harus berupa TrackDecision")
    for label in labels:
        if not isinstance(label, LabelRecord):
            raise TypeError("setiap label harus berupa LabelRecord")
    tolerance = _require_number("time_tolerance_s", time_tolerance_s, minimum=0.0)
    if identitas_map is not None and not isinstance(identitas_map, Mapping):
        raise TypeError("identitas_map harus berupa mapping atau None")

    entry_labels = [label for label in labels if label.arah == "masuk"]
    usable: list[tuple[int, TrackDecision, float]] = []
    for decision in decisions:
        if decision.kind is DecisionKind.IGNORED:
            continue
        if decision.waktu_lintas is None:
            raise ValueError("keputusan yang dihitung harus memiliki waktu_lintas")
        usable.append((len(usable), decision, parse_timestamp(decision.waktu_lintas).timestamp()))

    used_labels: set[int] = set()
    rows: list[TrackAccuracyRow] = []
    benar = salah = tanpa_label = cocok = 0
    for _, decision, epoch in sorted(usable, key=lambda item: item[2]):
        best_index: int | None = None
        best_diff: float | None = None
        for index, label in enumerate(entry_labels):
            if index in used_labels:
                continue
            diff = abs(parse_timestamp(label.waktu).timestamp() - epoch)
            if diff <= tolerance and (best_diff is None or diff < best_diff):
                best_index = index
                best_diff = diff
        prediction = _decision_prediction(decision)
        if best_index is None:
            rows.append(
                TrackAccuracyRow(
                    track_id=decision.track_id,
                    jenis=decision.kind.value,
                    prediksi=prediction,
                    waktu_lintas=decision.waktu_lintas,
                    identitas_label=None,
                    terdaftar_label=None,
                    benar=None,
                    selisih_waktu_s=None,
                    catatan="label_tidak_ada",
                )
            )
            tanpa_label += 1
            continue
        used_labels.add(best_index)
        label = entry_labels[best_index]
        cocok += 1
        expected = (
            identitas_map.get(label.identitas, label.identitas)
            if identitas_map is not None
            else label.identitas
        )
        benar_row, catatan = _judge(decision, label, expected)
        if benar_row:
            benar += 1
        else:
            salah += 1
        rows.append(
            TrackAccuracyRow(
                track_id=decision.track_id,
                jenis=decision.kind.value,
                prediksi=prediction,
                waktu_lintas=decision.waktu_lintas,
                identitas_label=label.identitas,
                terdaftar_label=label.terdaftar,
                benar=benar_row,
                selisih_waktu_s=best_diff,
                catatan=catatan,
            )
        )

    label_tanpa_prediksi = 0
    for index, label in enumerate(entry_labels):
        if index in used_labels:
            continue
        label_tanpa_prediksi += 1
        salah += 1
        rows.append(
            TrackAccuracyRow(
                track_id=None,
                jenis="TIDAK_ADA",
                prediksi="TIDAK_ADA",
                waktu_lintas=label.waktu,
                identitas_label=label.identitas,
                terdaftar_label=label.terdaftar,
                benar=False,
                selisih_waktu_s=None,
                catatan="terlewat",
            )
        )

    total_prediksi = len(usable)
    dinilai = benar + salah
    ketepatan = (benar / dinilai) if dinilai > 0 else None
    return LabelAccuracyReport(
        rows=tuple(rows),
        total_prediksi=total_prediksi,
        total_label_masuk=len(entry_labels),
        cocok=cocok,
        benar=benar,
        salah=salah,
        tanpa_label=tanpa_label,
        label_tanpa_prediksi=label_tanpa_prediksi,
        ketepatan=ketepatan,
    )


def _parse_roster_flags(roster_data: object) -> dict[str, bool]:
    """Ubah roster ConfigSync menjadi peta siswa_id -> boleh dicocokkan."""

    flags: dict[str, bool] = {}
    if isinstance(roster_data, Mapping):
        for siswa_id, item in roster_data.items():
            if not isinstance(siswa_id, str) or not siswa_id.strip():
                raise ValueError("siswa_id roster harus berupa teks tidak kosong")
            if isinstance(item, Mapping):
                opt_in = item.get("opt_in")
                if not isinstance(opt_in, bool):
                    raise ValueError(f"opt_in roster {siswa_id!r} harus boolean")
                consent = item.get("status_consent")
                if consent is not None and consent != "AKTIF":
                    flags[siswa_id] = False
                else:
                    flags[siswa_id] = opt_in
            elif isinstance(item, bool):
                flags[siswa_id] = item
            else:
                raise ValueError(f"nilai roster {siswa_id!r} tidak valid")
        return flags

    if isinstance(roster_data, (str, bytes)) or not isinstance(roster_data, Sequence):
        raise ValueError("roster harus berupa daftar atau mapping siswa_id -> opt_in")
    for entry in roster_data:
        if not isinstance(entry, Mapping):
            raise ValueError("setiap entri roster harus berupa mapping")
        siswa_id = entry.get("siswa_id")
        if not isinstance(siswa_id, str) or not siswa_id.strip():
            raise ValueError("entri roster harus memiliki siswa_id")
        opt_in = entry.get("opt_in")
        if not isinstance(opt_in, bool):
            raise ValueError(f"opt_in roster {siswa_id!r} harus boolean")
        consent = entry.get("status_consent")
        if consent is not None and consent != "AKTIF":
            flags[siswa_id] = False
        else:
            flags[siswa_id] = opt_in
    return flags


def _validate_roster_mapping(raw: object) -> dict[str, np.ndarray]:
    if not isinstance(raw, Mapping):
        raise TypeError("template roster harus berupa mapping siswa_id -> template")
    roster: dict[str, np.ndarray] = {}
    for siswa_id, vectors in raw.items():
        if not isinstance(siswa_id, str) or not siswa_id.strip():
            raise ValueError("siswa_id roster harus berupa teks tidak kosong")
        roster[siswa_id] = np.asarray(vectors)
    return roster


def _box_iou(track: Track, box: FaceBox) -> float:
    try:
        tx1, ty1, tx2, ty2 = track.xyxy
        bx1 = float(box.x)
        by1 = float(box.y)
        bw = float(box.w)
        bh = float(box.h)
    except (TypeError, ValueError):
        return 0.0
    if not all(math.isfinite(value) for value in (bx1, by1, bw, bh)):
        return 0.0
    if bw <= 0.0 or bh <= 0.0:
        return 0.0
    bx2 = bx1 + bw
    by2 = by1 + bh
    xx1 = max(tx1, bx1)
    yy1 = max(ty1, by1)
    xx2 = min(tx2, bx2)
    yy2 = min(ty2, by2)
    inter_w = max(0.0, xx2 - xx1)
    inter_h = max(0.0, yy2 - yy1)
    inter = inter_w * inter_h
    if inter <= 0.0:
        return 0.0
    area_track = max(0.0, tx2 - tx1) * max(0.0, ty2 - ty1)
    area_box = bw * bh
    union = area_track + area_box - inter
    if union <= 0.0:
        return 0.0
    return float(inter / union)


def _associate_detections(
    tracks: Sequence[Track],
    detections: Sequence[FaceBox],
) -> dict[int, FaceBox]:
    """Pasangkan lintasan ke deteksi frame ini memakai IoU tertinggi."""

    associated: dict[int, FaceBox] = {}
    if not tracks or not detections:
        return associated
    used: set[int] = set()
    for track in sorted(tracks, key=lambda item: item.track_id):
        best_index: int | None = None
        best_iou = 0.0
        for index, box in enumerate(detections):
            if index in used:
                continue
            overlap = _box_iou(track, box)
            if overlap > best_iou:
                best_iou = overlap
                best_index = index
        if best_index is not None:
            associated[track.track_id] = detections[best_index]
            used.add(best_index)
    return associated


@dataclass
class PipelineStats:
    """Penghitung ringkas hasil pemrosesan frame."""

    frames_seen: int = 0
    frames_processed: int = 0
    detections: int = 0
    tracks: int = 0
    crossings: int = 0
    detected: int = 0
    t1_quality: int = 0
    pad_reject: int = 0
    unmatched: int = 0
    ignored: int = 0


@dataclass
class _ActiveTrack:
    track_id: int
    first_seen_s: float
    last_seen_s: float
    last_frame_index: int
    last_frame_ts: str
    crossing_ts: str | None = None
    crossing_epoch: float | None = None
    session: Mapping[str, object] | None = None
    roster: Mapping[str, np.ndarray] | None = None
    next_try_s: float = 0.0


class VisionPipeline:
    """Runner pipeline visi per frame dengan keputusan per lintasan."""

    def __init__(
        self,
        *,
        runtime: RuntimeContext,
        detector: FaceDetector,
        tracker: ByteTracker,
        gate_line: GateLine,
        quality_gate: QualityGate,
        template_store: TemplateStore,
        decider: TrackDecider,
        motion_gate: MotionGate | None = None,
        masker: PrivacyMasker | None = None,
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        pre_session_window_min: int = DEFAULT_PRE_SESSION_WINDOW_MIN,
        session_resolver: SessionResolver | None = None,
        roster_provider: RosterProvider | None = None,
        on_decision: DecisionCallback | None = None,
    ) -> None:
        if not hasattr(runtime, "active_session") or not callable(runtime.active_session):
            raise TypeError("runtime harus memiliki metode active_session(ts)")
        if not hasattr(detector, "detect") or not callable(detector.detect):
            raise TypeError("detector harus memiliki metode detect(frame)")
        if not isinstance(tracker, ByteTracker):
            raise TypeError("tracker harus berupa ByteTracker")
        if not isinstance(gate_line, GateLine):
            raise TypeError("gate_line harus berupa GateLine")
        if not isinstance(quality_gate, QualityGate):
            raise TypeError("quality_gate harus berupa QualityGate")
        if not hasattr(template_store, "roster_templates") or not callable(
            template_store.roster_templates
        ):
            raise TypeError("template_store harus memiliki metode roster_templates(kelas_id)")
        if not isinstance(decider, TrackDecider):
            raise TypeError("decider harus berupa TrackDecider")
        if session_resolver is not None and not callable(session_resolver):
            raise TypeError("session_resolver harus dapat dipanggil")
        if roster_provider is not None and not callable(roster_provider):
            raise TypeError("roster_provider harus dapat dipanggil")
        if on_decision is not None and not callable(on_decision):
            raise TypeError("on_decision harus dapat dipanggil")

        self.runtime = runtime
        self.detector = detector
        self.tracker = tracker
        self.gate_line = gate_line
        self.quality_gate = quality_gate
        self.template_store = template_store
        self.decider = decider
        self.motion_gate = motion_gate
        self.masker = masker
        self.decision_timeout_s = _require_number(
            "decision_timeout_s", decision_timeout_s, minimum=0.0
        )
        self.pre_session_window_min = _require_int(
            "pre_session_window_min", pre_session_window_min, minimum=0
        )
        self._session_resolver = session_resolver
        self._roster_provider = roster_provider
        self._on_decision = on_decision

        self._tracks: dict[int, _ActiveTrack] = {}
        self._decided: set[int] = set()
        self._finished = False
        self.stats = PipelineStats()

    @classmethod
    def from_runtime(
        cls,
        *,
        runtime: RuntimeContext,
        detector: FaceDetector,
        template_store: TemplateStore,
        emitter: Emitter,
        indicator: Indicator,
        recognizer: Recognizer,
        pad: PresentationAttackDetector,
        motion_gate: MotionGate | None = None,
        masker: PrivacyMasker | None = None,
        tracker: ByteTracker | None = None,
        quality_gate: QualityGate | None = None,
        matcher: FaceMatcher | None = None,
        parameters: Mapping[str, object] | None = None,
        session_resolver: SessionResolver | None = None,
        roster_provider: RosterProvider | None = None,
        on_decision: DecisionCallback | None = None,
    ) -> VisionPipeline:
        """Rangkai pipeline dari parameter dan profil penempatan ConfigSync."""

        if not hasattr(runtime, "placement_profile") or not callable(runtime.placement_profile):
            raise TypeError("runtime harus memiliki metode placement_profile()")
        params = _read_parameters(runtime, parameters)
        profile = runtime.placement_profile()
        if not isinstance(profile, Mapping):
            raise TypeError("placement_profile harus berupa mapping")
        hysteresis = params["gate_hysteresis_px"]
        gate_line = GateLine.from_profile(
            profile,
            gate_hysteresis_px=_require_number("gate_hysteresis_px", hysteresis, minimum=0.0),
        )
        resolved_tracker = tracker or ByteTracker.from_parameters(params)
        resolved_quality = quality_gate or QualityGate.from_parameters(params)
        resolved_matcher = matcher or FaceMatcher.from_parameters(params)
        resolved_decider = TrackDecider.from_parameters(
            params,
            emitter=emitter,
            indicator=indicator,
            recognizer=recognizer,
            pad=pad,
            matcher=resolved_matcher,
        )
        resolved_motion = (
            motion_gate if motion_gate is not None else MotionGate.from_profile(profile)
        )
        resolved_masker = masker if masker is not None else PrivacyMasker.from_profile(profile)
        return cls(
            runtime=runtime,
            detector=detector,
            tracker=resolved_tracker,
            gate_line=gate_line,
            quality_gate=resolved_quality,
            template_store=template_store,
            decider=resolved_decider,
            motion_gate=resolved_motion,
            masker=resolved_masker,
            decision_timeout_s=_require_number(
                "decision_timeout_s",
                params["decision_timeout_s"],
                minimum=0.0,
            ),
            pre_session_window_min=_require_int(
                "pre_session_window_min",
                params["pre_session_window_min"],
                minimum=0,
            ),
            session_resolver=session_resolver,
            roster_provider=roster_provider,
            on_decision=on_decision,
        )

    @property
    def active_tracks(self) -> int:
        """Jumlah lintasan yang masih dilacak pipeline."""

        return len(self._tracks)

    def _notify(self, decision: TrackDecision) -> None:
        if self._on_decision is not None:
            self._on_decision(decision)

    def _cleanup_track(self, track_id: int) -> None:
        self.gate_line.forget(track_id)
        self.quality_gate.forget(track_id)
        self._tracks.pop(track_id, None)
        self._decided.add(track_id)

    def _drop_track(self, state: _ActiveTrack) -> None:
        """Buang lintasan yang tidak pernah melintas tanpa membuat keputusan."""

        self._cleanup_track(state.track_id)

    def _discard_track(self, state: _ActiveTrack) -> TrackDecision:
        crossing_ts = state.crossing_ts
        self._cleanup_track(state.track_id)
        self.stats.ignored += 1
        decision = TrackDecision(
            track_id=state.track_id,
            kind=DecisionKind.IGNORED,
            event_type=None,
            event_id=None,
            payload=None,
            lamp_color=None,
            lamp_ms=0,
            waktu_lintas=crossing_ts,
        )
        self._notify(decision)
        return decision

    def _recognized_early(self, state: _ActiveTrack, now_epoch: float) -> bool:
        """Lampu hijau tidak menunggu siswa keluar dari gambar.

        Hanya hasil DETECTED yang dipercepat; hasil lain tetap menunggu lintasan berakhir.
        Satu penolakan PAD mematikan jalur ini agar foto tidak mendapat percobaan berulang.
        """

        if now_epoch < state.next_try_s:
            return False
        quality = self.quality_gate.finalize(state.track_id)
        if quality.t1:
            return False
        matched, attack = self.decider.would_detect(quality, state.roster or {})
        state.next_try_s = math.inf if attack else now_epoch + EARLY_RETRY_S
        return matched

    def _finalize_track(self, state: _ActiveTrack) -> TrackDecision:
        track_id = state.track_id
        crossing_ts = state.crossing_ts
        roster = state.roster if state.roster is not None else {}
        assert crossing_ts is not None
        try:
            quality = self.quality_gate.finalize(track_id)
            decision = self.decider.decide(track_id, crossing_ts, quality, roster)
        finally:
            self._cleanup_track(track_id)
        if decision.kind is DecisionKind.DETECTED:
            self.stats.detected += 1
        elif decision.kind is DecisionKind.T1_QUALITY:
            self.stats.t1_quality += 1
        elif decision.kind is DecisionKind.PAD_REJECT:
            self.stats.pad_reject += 1
        elif decision.kind is DecisionKind.UNMATCHED:
            self.stats.unmatched += 1
        self._notify(decision)
        return decision

    def _session_for(self, ts: str) -> Mapping[str, object] | None:
        session: object = None
        if self._session_resolver is not None:
            session = self._session_resolver(ts, self.pre_session_window_min)
        else:
            session = self.runtime.active_session(ts)
            if session is None:
                next_session = getattr(self.runtime, "next_session", None)
                if callable(next_session):
                    try:
                        session = next_session(ts, within_minutes=self.pre_session_window_min)
                    except TypeError:
                        session = next_session(ts, self.pre_session_window_min)
            if session is None:
                for attribute in ("jadwal", "sessions"):
                    provider = getattr(self.runtime, attribute, None)
                    if provider is None:
                        continue
                    schedule = provider() if callable(provider) else provider
                    session = resolve_session(schedule, ts, self.pre_session_window_min)
                    break
        if session is None:
            return None
        if not isinstance(session, Mapping):
            raise TypeError("active_session harus mengembalikan mapping atau None")
        return dict(session)

    def _roster_for(
        self,
        kelas_id: str,
        session: Mapping[str, object],
    ) -> dict[str, np.ndarray]:
        if self._roster_provider is not None:
            return _validate_roster_mapping(self._roster_provider(kelas_id, session))
        templates = self.template_store.roster_templates(kelas_id)
        roster = _validate_roster_mapping(templates)
        roster_data = session.get("roster")
        if roster_data is None:
            kelas = session.get("kelas")
            if isinstance(kelas, Mapping):
                roster_data = kelas.get("roster")
        if roster_data is not None:
            flags = _parse_roster_flags(roster_data)
            roster = {
                siswa_id: vectors
                for siswa_id, vectors in roster.items()
                if flags.get(siswa_id, False)
            }
        return roster

    def _apply_crossing(
        self,
        state: _ActiveTrack,
        now_ts: str,
        now_epoch: float,
    ) -> TrackDecision | None:
        state.crossing_ts = now_ts
        state.crossing_epoch = now_epoch
        self.stats.crossings += 1
        session = self._session_for(now_ts)
        if session is None:
            return self._discard_track(state)
        kelas_id = _extract_kelas_id(session)
        state.session = session
        state.roster = self._roster_for(kelas_id, session)
        return None

    def _expire_tracks(
        self,
        now_epoch: float,
        seen: set[int],
    ) -> list[TrackDecision]:
        decisions: list[TrackDecision] = []
        max_age_s = self.tracker.max_age_s
        for track_id in sorted(list(self._tracks)):
            state = self._tracks.get(track_id)
            if state is None or track_id in seen:
                continue
            if state.crossing_epoch is not None:
                deadline = state.crossing_epoch + self.decision_timeout_s
                if now_epoch >= deadline or now_epoch - state.last_seen_s > max_age_s:
                    decisions.append(self._finalize_track(state))
            elif now_epoch - state.last_seen_s > max_age_s:
                self._drop_track(state)
        return decisions

    def process_frame(self, frame: Frame) -> list[TrackDecision]:
        """Proses satu frame dan kembalikan keputusan yang terjadi pada frame ini."""

        if self._finished:
            raise RuntimeError("pipeline sudah selesai; buat instance baru untuk stream lain")
        if not isinstance(frame, Frame):
            raise TypeError("frame harus berupa Frame")
        parsed = parse_timestamp(frame.ts)
        now_epoch = parsed.timestamp()
        now_ts = format_timestamp(parsed)
        self.stats.frames_seen += 1
        self.decider.tick(now_ts)
        decisions: list[TrackDecision] = []

        if self.motion_gate is not None and not self.motion_gate.should_process(frame):
            decisions.extend(self._expire_tracks(now_epoch, set()))
            return decisions

        self.stats.frames_processed += 1
        working = self.masker.apply(frame) if self.masker is not None else frame
        detections = list(self.detector.detect(working))
        self.stats.detections += len(detections)
        tracks = list(self.tracker.update(detections, ts=frame.ts))
        associated = _associate_detections(tracks, detections)

        seen: set[int] = set()
        for track in tracks:
            track_id = track.track_id
            if track_id in self._decided:
                continue
            seen.add(track_id)
            state = self._tracks.get(track_id)
            if state is None:
                state = _ActiveTrack(
                    track_id=track_id,
                    first_seen_s=now_epoch,
                    last_seen_s=now_epoch,
                    last_frame_index=frame.index,
                    last_frame_ts=now_ts,
                )
                self._tracks[track_id] = state
                self.stats.tracks += 1
            state.last_seen_s = now_epoch
            state.last_frame_index = frame.index
            state.last_frame_ts = now_ts

            box = associated.get(track_id)
            if box is not None:
                self.quality_gate.observe(working, box, track_id=track_id)
            crossing = self.gate_line.update(track, frame_index=frame.index)
            if crossing is not None and state.crossing_ts is None:
                ignored = self._apply_crossing(state, now_ts, now_epoch)
                if ignored is not None:
                    decisions.append(ignored)
                    continue

        # Batas keputusan setelah melintas, bahkan bila lintasan masih terlihat.
        for track_id in sorted(seen):
            state = self._tracks.get(track_id)
            if state is None or state.crossing_epoch is None:
                continue
            deadline = state.crossing_epoch + self.decision_timeout_s
            if now_epoch >= deadline or self._recognized_early(state, now_epoch):
                decisions.append(self._finalize_track(state))

        decisions.extend(self._expire_tracks(now_epoch, seen))
        return decisions

    def finish(self, ts: str | None = None) -> PipelineStats:
        """Selesaikan stream: putuskan lintasan tersisa dan kirim ringkasan."""

        if self._finished:
            return self.stats
        if ts is not None:
            normalized, _ = self._normalize_ts(ts)
            self.decider.tick(normalized)
        for track_id in sorted(list(self._tracks)):
            state = self._tracks.get(track_id)
            if state is None:
                continue
            if state.crossing_epoch is not None:
                self._finalize_track(state)
            else:
                self._drop_track(state)
        self.decider.flush_unmatched()
        self._finished = True
        return self.stats

    @staticmethod
    def _normalize_ts(ts: str) -> tuple[str, float]:
        if not isinstance(ts, str):
            raise TypeError("ts harus berupa string ISO 8601")
        parsed = parse_timestamp(ts)
        return format_timestamp(parsed), parsed.timestamp()

    def run(self, frames: FrameSource | Iterable[Frame]) -> PipelineStats:
        """Jalankan pipeline sampai sumber frame habis lalu selesaikan stream."""

        iterator: Iterable[Frame]
        frames_method = getattr(frames, "frames", None)
        iterator = frames_method() if callable(frames_method) else frames
        for frame in iterator:
            self.process_frame(frame)
        return self.finish()


__all__ = [
    "DEFAULT_DECISION_TIMEOUT_S",
    "EARLY_RETRY_S",
    "DEFAULT_GATE_HYSTERESIS_PX",
    "DEFAULT_MAX_AGE_S",
    "DEFAULT_PRE_SESSION_WINDOW_MIN",
    "LabelAccuracyReport",
    "LabelRecord",
    "PipelineStats",
    "TrackAccuracyRow",
    "VisionPipeline",
    "evaluate_against_labels",
    "load_labels_csv",
    "parse_labels_csv",
    "resolve_session",
]
