"""Putar ulang klip relawan lewat pipeline node, lalu hitung akurasi dan usulan ambang (SC-19)."""

from __future__ import annotations

import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import cv2
import numpy as np
from classgate_common.timeutil import format_timestamp, parse_timestamp
from classgate_node.enroll import DEFAULT_MAX_RETAKES, EnrollmentMode
from classgate_node.interfaces import FaceBox, Frame, Recognizer
from classgate_node.vision.decide import DecisionKind, TrackDecider, TrackDecision
from classgate_node.vision.models import VisionModels
from classgate_node.vision.pipeline import VisionPipeline
from classgate_node.vision.quality import QualityGate, QualityResult
from classgate_node.vision.recognize import FaceMatcher, align_candidates
from classgate_node.vision.tracker import ByteTracker, GateLine

from tools.calibrate import (
    MATCH_LABEL_GENUINE,
    MATCH_LABEL_IMPOSTOR,
    PAD_LABEL_ATTACK,
    PAD_LABEL_BONA_FIDE,
    MatchCalibration,
    MatchSample,
    PadSample,
    calibrate_match,
    calibrate_pad,
)
from tools.face_trial import DIRECTIONS, MAIN_MODEL, CachedDetector, MemoryTemplates
from tools.sc02 import MIN_LINTASAN_KELUAR, MIN_LINTASAN_MASUK, MIN_RELAWAN, MIN_SERANGAN

from . import ATTACKS, ENROLL, ENTER, LEAVE, PAIR, Clip, Person, Store, placement, read_clip

TAU_MATCH: Final = 0.65
DELTA_MARGIN: Final = 0.05
TAU_PAD: Final = 0.70
MIN_SPOTS: Final = 5
STILL_PX: Final = 60
GROWTH: Final = 1.3
TARGET_FMR: Final = 0.01
TARGET_FRR: Final = 0.05
TARGET_LATENCY_S: Final = 0.75
MASK: Final = "masker"
SWEEP: Final = (0.36, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70)
FACE, PHOTO, UNKNOWN, UNCLEAR, NO_CROSSING = (
    "DIKENALI",
    "DITOLAK SEBAGAI FOTO",
    "TIDAK DIKENALI",
    "PERLU KONFIRMASI",
    "TIDAK MELEWATI GARIS",
)
Scores = dict[str, dict[str, float]]
Templates = Mapping[str, Mapping[str, np.ndarray]]


@dataclass(frozen=True)
class Look:
    """Satu penilaian node: skor keaslian dan skor tiap model ke tiap orang terdaftar."""

    pad: float
    scores: Scores


@dataclass
class Track:
    """Semua penilaian satu lintasan yang melewati garis."""

    crossed: str = ""
    early: list[Look] = field(default_factory=list)
    final: Look | None = None


@dataclass(frozen=True)
class Outcome:
    result: str
    person: str | None = None


@dataclass(frozen=True)
class Spot:
    """Letak satu wajah pada satu gambar (piksel gambar 1280x720)."""

    track: int
    x: float
    y: float
    w: float


@dataclass
class ClipResult:
    clip: Clip
    tracks: list[Track]
    whole: Look | None
    """Penilaian wajah terbaik di seluruh klip, tanpa syarat melewati garis."""
    path: list[list[Spot]] = field(default_factory=list)


class _Runtime:
    def __init__(self, profile: Mapping[str, object]) -> None:
        self._profile = dict(profile)

    def active_session(self, ts: str) -> dict[str, object]:
        return {"kelas_id": "uji"}

    def placement_profile(self) -> dict[str, object]:
        return self._profile


class _Silent:
    def emit(self, type: str, payload: Mapping[str, object]) -> str:
        return "uji"

    def show(self, color: str, ms: int) -> None:
        return None


class Judge:
    """Menilai potongan wajah yang sama dengan semua model dan mencatat lamanya."""

    def __init__(
        self, models: VisionModels, recognizers: Mapping[str, Recognizer], templates: Templates
    ) -> None:
        self.pad, self.recognizers, self.templates = models.pad, recognizers, templates
        self._matcher = FaceMatcher()
        self.seconds: dict[str, list[float]] = {name: [] for name in recognizers}

    def look(self, quality: QualityResult) -> Look:
        started = time.perf_counter()
        pad = float(self.pad.score(quality.pad_crops))
        aligned = align_candidates(quality.selected)
        shared = time.perf_counter() - started
        scores: Scores = {}
        for name, recognizer in self.recognizers.items():
            started = time.perf_counter()
            match = self._matcher.match_crops(recognizer, aligned, self.templates[name])
            self.seconds[name].append(shared + time.perf_counter() - started)
            scores[name] = dict(match.peringkat)
        return Look(pad, scores)


class _RecordingDecider(TrackDecider):
    """Mencatat setiap penilaian tanpa pernah memutuskan lebih awal.

    Dengan begitu hasil untuk ambang mana pun bisa dihitung dari satu kali putar ulang.
    """

    def __init__(self, judge: Judge, models: VisionModels) -> None:
        super().__init__(
            emitter=_Silent(),
            indicator=_Silent(),
            recognizer=models.recognizer,
            pad=models.pad,
            matcher=FaceMatcher(),
        )
        self.judge = judge
        self.tracks: dict[int, Track] = {}

    def would_detect(
        self, quality: QualityResult, roster: Mapping[str, np.ndarray]
    ) -> tuple[bool, bool]:
        if not quality.t1 and quality.selected:
            track = self.tracks.setdefault(quality.track_id, Track())
            track.early.append(self.judge.look(quality))
        return False, False

    def decide(
        self,
        track_id: int,
        crossing_ts: str,
        quality: QualityResult,
        roster: Mapping[str, np.ndarray],
    ) -> TrackDecision:
        track = self.tracks.setdefault(track_id, Track())
        track.crossed = crossing_ts
        if not quality.t1 and quality.selected:
            track.final = self.judge.look(quality)
        return TrackDecision(
            track_id=track_id,
            kind=DecisionKind.UNMATCHED,
            event_type=None,
            event_id=None,
            payload=None,
            lamp_color=None,
            lamp_ms=0,
            waktu_lintas=crossing_ts,
        )


def _best(scores: Mapping[str, float], tau_match: float, delta: float) -> str | None:
    """Aturan FaceMatcher: skor tertinggi melewati ambang dan cukup jauh dari yang kedua."""

    ranking = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    if not ranking:
        return None
    second = ranking[1][1] if len(ranking) > 1 else 0.0
    if ranking[0][1] >= tau_match and ranking[0][1] - second >= delta:
        return ranking[0][0]
    return None


def outcome(
    track: Track,
    model: str,
    *,
    tau_match: float = TAU_MATCH,
    delta: float = DELTA_MARGIN,
    tau_pad: float = TAU_PAD,
) -> Outcome:
    """Keputusan node (SSOT §9.1) untuk ambang tertentu, dari penilaian yang tercatat."""

    for look in track.early:
        if look.pad < tau_pad:
            break  # satu penolakan PAD mematikan jalur cepat
        person = _best(look.scores[model], tau_match, delta)
        if person is not None:
            return Outcome(FACE, person)
    if track.final is None:
        return Outcome(UNCLEAR)
    if track.final.pad < tau_pad:
        return Outcome(PHOTO)
    person = _best(track.final.scores[model], tau_match, delta)
    return Outcome(UNKNOWN) if person is None else Outcome(FACE, person)


# --- putar ulang ------------------------------------------------------------------


def enroll(
    frames: Sequence[Frame], code: str, models: VisionModels, recognizer: Recognizer
) -> np.ndarray | None:
    """Template dari klip pendaftaran, dengan aturan pendaftaran node."""

    for retakes in (DEFAULT_MAX_RETAKES, 0):
        # Pengulangan di klip mengikuti model utama; model lain mungkin tidak punya gambarnya.
        store = MemoryTemplates()
        mode = EnrollmentMode(
            roster=[{"siswa_id": code, "opt_in": True}],
            detector=models.detector,
            recognizer=recognizer,
            pad=models.pad,
            template_store=store,  # type: ignore[arg-type]
            emitter=_Silent(),
            max_retakes=retakes,
        )
        mode.enroll({"type": "ENROLL_START", "args": {"siswa_id": code}}, frames)
        if code in store.vectors:
            return store.vectors[code]
    return None


def replay(
    clip: Clip,
    frames: Sequence[Frame],
    models: VisionModels,
    judge: Judge,
    line: tuple[float, str] | None = None,
) -> ClipResult:
    fraction, direction = line or (clip.garis, clip.arah)
    detector = CachedDetector(models.detector)
    decider = _RecordingDecider(judge, models)
    base = VisionPipeline.from_runtime(
        runtime=_Runtime(placement(fraction, direction)),  # type: ignore[arg-type]
        detector=detector,
        recognizer=models.recognizer,
        pad=models.pad,
        template_store=MemoryTemplates(),  # type: ignore[arg-type]
        emitter=_Silent(),
        indicator=_Silent(),
    )
    base.decider = decider
    whole = QualityGate()
    tracker = ByteTracker()
    path = []
    for frame in frames:
        base.process_frame(frame)
        boxes = detector.detect(frame)
        seen = tracker.update(boxes, ts=frame.ts)
        path.append([Spot(track.track_id, *track.center, track.w) for track in seen])
        if boxes:
            whole.observe(frame, max(boxes, key=lambda box: box.w), track_id=1)
    base.finish()
    quality = whole.finalize(1)
    look = None if quality.t1 or not quality.selected else judge.look(quality)
    return ClipResult(clip, list(decider.tracks.values()), look, path)


@dataclass
class Dataset:
    results: list[ClipResult]
    models: tuple[str, ...]
    registered: dict[str, tuple[str, ...]]
    seconds: dict[str, list[float]]
    people: dict[str, Person]


def run(
    store: Store,
    models: VisionModels,
    compare: Mapping[str, Recognizer],
    *,
    line: tuple[float, str] | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> Dataset:
    recognizers = {MAIN_MODEL: models.recognizer, **compare}
    templates: dict[str, dict[str, np.ndarray]] = {name: {} for name in recognizers}
    for clip in store.clips:
        if clip.jenis != ENROLL:
            continue
        code = clip.orang[0]
        frames = list(read_clip(store.path(clip), store.key))
        for name, recognizer in recognizers.items():
            vectors = enroll(frames, code, models, recognizer)
            if vectors is not None:
                templates[name][code] = vectors
        progress(f"pendaftaran {code}")
    judge = Judge(models, recognizers, templates)
    results = []
    passages = [clip for clip in store.clips if clip.jenis != ENROLL]
    for number, clip in enumerate(passages, 1):
        frames = list(read_clip(store.path(clip), store.key))
        results.append(replay(clip, frames, models, judge, line))
        progress(f"klip {number}/{len(passages)}")
    return Dataset(
        results=results,
        models=tuple(recognizers),
        registered={name: tuple(sorted(item)) for name, item in templates.items()},
        seconds=judge.seconds,
        people=dict(store.people),
    )


# --- angka --------------------------------------------------------------------------


def _single(data: Dataset, kind: str = ENTER) -> list[ClipResult]:
    return [r for r in data.results if r.clip.jenis == kind and len(r.clip.orang) == 1]


def clip_outcome(result: ClipResult, model: str, **limits: float) -> Outcome:
    """Satu hasil per klip: dikenali bila salah satu lintasan pelacaknya dikenali."""

    found = [outcome(track, model, **limits) for track in result.tracks]
    order = (FACE, PHOTO, UNKNOWN, UNCLEAR)
    return min(found, key=lambda item: order.index(item.result), default=Outcome(NO_CROSSING))


def tally(data: Dataset, model: str, **limits: float) -> dict[str, int]:
    """Hasil lintasan masuk satu orang; masker dilaporkan terpisah."""

    count: Counter[str] = Counter()
    for result in _single(data):
        if result.clip.variasi == MASK:
            continue
        code = result.clip.orang[0]
        got = clip_outcome(result, model, **limits)
        if code in data.registered[model]:
            count["terdaftar"] += 1
            if got.result == FACE:
                count["benar" if got.person == code else "salah_orang"] += 1
            else:
                count["gagal"] += 1
        elif not data.people[code].terdaftar:
            count["tak_terdaftar"] += 1
            count["asing_dikenali"] += got.result == FACE
    names = ("terdaftar", "benar", "salah_orang", "gagal", "tak_terdaftar", "asing_dikenali")
    return {name: count[name] for name in names}


def match_samples(data: Dataset, model: str) -> list[MatchSample]:
    """Skor terbaik tiap lintasan ke tiap orang terdaftar, karena node mencoba berkali-kali."""

    samples = []
    for result in _single(data):
        code = result.clip.orang[0]
        looks = [
            look
            for track in result.tracks
            for look in (*track.early, *([track.final] if track.final else []))
        ]
        if not looks:
            continue
        for person in data.registered[model]:
            score = max(look.scores[model].get(person, 0.0) for look in looks)
            if person != code:
                samples.append(MatchSample(score, MATCH_LABEL_IMPOSTOR, None, code))
            elif result.clip.variasi != MASK:
                samples.append(MatchSample(score, MATCH_LABEL_GENUINE, None, code))
    return samples


def pad_samples(data: Dataset) -> list[PadSample]:
    samples = []
    for result in data.results:
        if result.whole is None or len(result.clip.orang) != 1:
            continue
        if result.clip.jenis in ATTACKS:
            samples.append(PadSample(result.whole.pad, PAD_LABEL_ATTACK, result.clip.jenis))
        elif result.clip.jenis == ENTER:
            samples.append(PadSample(result.whole.pad, PAD_LABEL_BONA_FIDE, result.clip.variasi))
    return samples


def match_calibration(data: Dataset, model: str) -> MatchCalibration | None:
    samples = match_samples(data, model)
    if len({sample.label for sample in samples}) < 2:
        return None
    return calibrate_match(samples, target_fmr=TARGET_FMR)


def labels_csv(data: Dataset) -> str:
    """``labels.csv`` SC-02; waktu = saat melewati garis, atau tengah klip bila tidak ada."""

    rows = []
    for result in data.results:
        clip = result.clip
        if clip.jenis not in (ENTER, LEAVE):
            continue
        times = sorted(track.crossed for track in result.tracks if track.crossed)
        start, end = parse_timestamp(clip.mulai), parse_timestamp(clip.selesai)
        middle = format_timestamp(start + (end - start) / 2)
        for index, code in enumerate(clip.orang):
            when = times[min(index, len(times) - 1)] if times else middle
            known = "ya" if data.people[code].terdaftar else "tidak"
            rows.append(f"{when},{code},{clip.jenis},{known}")
    return "\n".join(["waktu,identitas,arah,terdaftar", *sorted(rows)]) + "\n"


def attacks_csv(data: Dataset) -> str:
    rows = [
        f"{r.clip.mulai},{r.clip.orang[0]},{ATTACKS[r.clip.jenis]},"
        for r in data.results
        if r.clip.jenis in ATTACKS
    ]
    return "\n".join(["waktu,identitas,media,catatan", *sorted(rows)]) + "\n"


# --- laporan ------------------------------------------------------------------------


def _rate(part: int, total: int) -> str:
    if not total:
        return "–"
    return f"{part}/{total} ({100 * part / total:.1f}%)".replace(".", ",")


def _number(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(row) + " |" for row in rows),
        "",
    ]


def shortfalls(data: Dataset) -> list[str]:
    """Kekurangan data terhadap target SC-02; tidak disembunyikan di laporan."""

    notes = []
    counts: Counter[tuple[str, str]] = Counter()
    for result in data.results:
        for code in result.clip.orang:
            counts[code, result.clip.jenis] += 1
    active = sorted({code for code, _ in counts})
    if len(active) < MIN_RELAWAN:
        notes.append(f"Relawan {len(active)} dari target {MIN_RELAWAN}.")
    for kind, target in ((ENTER, MIN_LINTASAN_MASUK), (LEAVE, MIN_LINTASAN_KELUAR)):
        short = [code for code in active if counts[code, kind] < target]
        if short:
            notes.append(f"Lintasan {kind} kurang dari {target}: {', '.join(short)}.")
    if all(data.people[code].terdaftar for code in active):
        notes.append("Belum ada orang tidak terdaftar.")
    attacks = sum(result.clip.jenis in ATTACKS for result in data.results)
    if attacks < MIN_SERANGAN:
        notes.append(f"Percobaan foto palsu {attacks} dari target {MIN_SERANGAN}.")
    return notes


def report(data: Dataset, *, machine: str, today: str) -> tuple[str, dict[str, Any]]:
    """Laporan Markdown dan ringkasan JSON; hanya kode relawan dan angka."""

    entries = _single(data)
    known = sum(person.terdaftar for person in data.people.values())
    summary: dict[str, Any] = {"tanggal": today, "mesin": machine, "model": {}}
    lines = [
        "# Akurasi internal (SC-19)",
        "",
        "> **Internal, bukan lapangan.** Dibuat otomatis dari klip relawan terenkripsi oleh",
        "> `python -m tools.volunteer_trial laporan`. Verifikasi manusia: belum.",
        "",
        f"- Tanggal: {today}",
        f"- Mesin: {machine}",
        f"- Relawan: {len(data.people)}, terdaftar {known}",
        f"- Lintasan masuk satu orang: {len(entries)}",
        "",
        "## Kekurangan data",
        "",
        *([f"- {note}" for note in shortfalls(data)] or ["- Target SC-02 terpenuhi."]),
        "- Perbandingan antarorang berasal dari orang yang sama berkali-kali, jadi tidak",
        "  sepenuhnya bebas satu sama lain. Batas aturan tiga di bawah ini bersifat optimistis.",
        "",
        "## Perbandingan model",
        "",
        "Ambang usulan adalah ambang terendah yang menolak semua skor orang lain pada data ini.",
        "",
    ]
    rows = []
    for name in data.models:
        calibration = match_calibration(data, name)
        spent = data.seconds[name]
        latency = statistics.median(spent) if spent else 0.0
        entry: dict[str, Any] = {"latensi_median_s": round(latency, 4)}
        entry["ambang_sekarang"] = tally(data, name)
        if calibration is None:
            rows.append([name, "–", "–", "–", "–", _number(latency * 1000, 0) + " ms"])
        else:
            tau = calibration.tau_match.threshold
            counts = tally(data, name, tau_match=tau)
            target = calibration.tau_match_target
            entry |= {
                "ambang_usulan": tau,
                "ambang_fmr_target": target.threshold,
                "pembanding_orang_lain": calibration.impostor_count,
                "aturan_tiga": calibration.tau_match.metrics.rule_of_three_ok,
                "hasil_usulan": counts,
            }
            rows.append(
                [
                    name,
                    _number(tau, 3),
                    _rate(counts["terdaftar"] - counts["benar"], counts["terdaftar"]),
                    _rate(counts["asing_dikenali"], counts["tak_terdaftar"]),
                    f"{calibration.impostor_count}"
                    f" ({'cukup' if calibration.tau_match.metrics.rule_of_three_ok else 'kurang'})",
                    _number(latency * 1000, 0) + " ms",
                ]
            )
        summary["model"][name] = entry
    lines += _table(
        (
            "Model",
            "Ambang usulan",
            "Terdaftar tidak dikenali benar",
            "Tak terdaftar salah dikenali",
            "Pembanding orang lain",
            "Lama per penilaian",
        ),
        rows,
    )
    lines += _sweep(data)
    lines += _captures(data)
    lines += _line_analysis(data, summary)
    lines += _variations(data)
    lines += _leaving(data)
    lines += _attacks(data, summary)
    lines += _advice(data, summary)
    return "\n".join(lines).rstrip() + "\n", summary


def _sweep(data: Dataset) -> list[str]:
    rows = []
    for tau in SWEEP:
        counts = tally(data, MAIN_MODEL, tau_match=tau)
        label = _number(tau) + (" (sekarang)" if tau == TAU_MATCH else "")
        rows.append(
            [
                label,
                _rate(counts["benar"], counts["terdaftar"]),
                _rate(counts["salah_orang"], counts["terdaftar"]),
                _rate(counts["asing_dikenali"], counts["tak_terdaftar"]),
            ]
        )
    return [
        f"## Pengaruh ambang pada {MAIN_MODEL}",
        "",
        *_table(
            ("Ambang", "Dikenali benar", "Tertukar orang", "Tak terdaftar salah dikenali"), rows
        ),
    ]


def _captures(data: Dataset) -> list[str]:
    """Rincian hasil lintasan masuk satu orang pada ambang sekarang."""

    counts = Counter(clip_outcome(result, MAIN_MODEL).result for result in _single(data))
    total = sum(counts.values())
    meaning = {
        FACE: "orang terdaftar ditemukan",
        UNKNOWN: "wajah jelas, tetapi skor kurang",
        PHOTO: "pemeriksa foto menolak",
        UNCLEAR: "melewati garis, gambar layak kurang dari lima (T1)",
        NO_CROSSING: "wajah tidak terlihat melewati garis",
    }
    rows = [[name.lower(), _rate(counts[name], total), text] for name, text in meaning.items()]
    return [
        "## Rincian lintasan masuk",
        "",
        f"Model {MAIN_MODEL}, ambang {_number(TAU_MATCH)}, semua relawan.",
        "",
        *_table(("Hasil", "Jumlah", "Arti"), rows),
    ]


# --- garis pintu --------------------------------------------------------------------


def crosses(result: ClipResult, fraction: float, direction: str) -> bool:
    """Apakah ada wajah yang melewati garis ini ke arah masuk, dengan aturan node."""

    line = GateLine.from_profile(placement(fraction, direction))
    return any(
        line.observe(spot.track, (spot.x, spot.y), frame_index=index) is not None
        for index, spots in enumerate(result.path)
        for spot in spots
    )


def _longest(result: ClipResult) -> list[Spot]:
    tracks: dict[int, list[Spot]] = {}
    for spots in result.path:
        for spot in spots:
            tracks.setdefault(spot.track, []).append(spot)
    return max(tracks.values(), key=len, default=[])


def _ends(spots: Sequence[Spot]) -> tuple[Spot, Spot]:
    """Letak awal dan akhir, masing-masing median tiga gambar agar tahan getaran."""

    def middle(part: Sequence[Spot]) -> Spot:
        return Spot(
            part[0].track,
            statistics.median(spot.x for spot in part),
            statistics.median(spot.y for spot in part),
            statistics.median(spot.w for spot in part),
        )

    return middle(spots[:3]), middle(spots[-3:])


def movement(result: ClipResult) -> str:
    """Gerak wajah terlama di layar, dalam kata."""

    spots = _longest(result)
    if not spots:
        return "wajah tidak terlihat"
    if len(spots) < MIN_SPOTS:
        return f"terlihat kurang dari {MIN_SPOTS} gambar"
    first, last = _ends(spots)
    dx, dy = last.x - first.x, last.y - first.y
    if max(abs(dx), abs(dy)) < STILL_PX:
        return "hampir diam di layar"
    if abs(dy) >= abs(dx):
        return "turun" if dy > 0 else "naik"
    return "ke kanan" if dx > 0 else "ke kiri"


def approaches(result: ClipResult) -> bool:
    """Wajah membesar, yaitu mendekati kamera; calon pengganti garis, belum dipakai node."""

    spots = _longest(result)
    if len(spots) < MIN_SPOTS:
        return False
    first, last = _ends(spots)
    return last.w >= GROWTH * first.w


def best_lines(data: Dataset) -> list[tuple[str, float, int, int]]:
    """Letak garis terbaik tiap arah: (arah, letak, masuk tercatat, keluar ikut tercatat)."""

    entering = [r for r in data.results if r.clip.jenis == ENTER]
    leaving = [r for r in data.results if r.clip.jenis == LEAVE]
    found = []
    for direction in DIRECTIONS:
        options = []
        for percent in range(10, 95, 5):
            fraction = percent / 100
            right = sum(crosses(result, fraction, direction) for result in entering)
            wrong = sum(crosses(result, fraction, direction) for result in leaving)
            score = right / max(1, len(entering)) - wrong / max(1, len(leaving))
            options.append((score, -abs(fraction - 0.5), fraction, right, wrong))
        _, _, fraction, right, wrong = max(options)
        found.append((direction, fraction, right, wrong))
    rates = max(1, len(entering)), max(1, len(leaving))
    return sorted(found, key=lambda item: item[3] / rates[1] - item[2] / rates[0])


def _anywhere(result: ClipResult, tau_match: float) -> str | None:
    """Orang yang dikenali dari wajah terbaik di klip, di mana pun letaknya."""

    look = result.whole
    if look is None or look.pad < TAU_PAD:
        return None
    return _best(look.scores[MAIN_MODEL], tau_match, DELTA_MARGIN)


def _line_analysis(data: Dataset, summary: dict[str, Any]) -> list[str]:
    entering = [r for r in data.results if r.clip.jenis == ENTER]
    leaving = [r for r in data.results if r.clip.jenis == LEAVE]
    used: dict[tuple[str, str, float], list[bool]] = {}
    moves: dict[str, Counter[bool]] = {}
    for result in entering:
        clip = result.clip
        crossed = crosses(result, clip.garis, clip.arah)
        used.setdefault((clip.mulai[:10], clip.arah, clip.garis), []).append(crossed)
        moves.setdefault(movement(result), Counter())[crossed] += 1
    lines = ["## Garis pintu", "", "Garis yang dipakai saat merekam:", ""]
    lines += _table(
        ("Tanggal", "Arah masuk", "Letak", "Lintasan masuk yang melewati garis"),
        [
            [day, direction, f"{fraction:.0%}", _rate(sum(hits), len(hits))]
            for (day, direction, fraction), hits in sorted(used.items())
        ],
    )
    lines += ["Gerak wajah di layar pada lintasan masuk:", ""]
    lines += _table(
        ("Gerak", "Melewati garis", "Tidak melewati"),
        [
            [name, str(counts[True]), str(counts[False])]
            for name, counts in sorted(moves.items(), key=lambda i: -sum(i[1].values()))
        ],
    )
    options = best_lines(data)
    lines += ["Letak terbaik tiap arah bila garis dipindah, dihitung dari rekaman yang sama:", ""]
    rows = [
        [name, f"{fraction:.0%}", _rate(right, len(entering)), _rate(wrong, len(leaving))]
        for name, fraction, right, wrong in options
    ]
    near = sum(map(approaches, entering)), sum(map(approaches, leaving))
    rows.append(
        ["(tanpa garis) wajah membesar", "–", _rate(near[0], len(entering))]
        + [_rate(near[1], len(leaving))]
    )
    lines += _table(("Arah masuk", "Letak", "Masuk tercatat", "Keluar ikut tercatat"), rows)
    lines += [
        "Pilihan ini memakai data yang sama untuk mencari dan menilai, jadi hasilnya optimistis.",
        "Baris terakhir adalah calon aturan baru dan belum dipakai node.",
        "",
        f"Pengenalan {MAIN_MODEL} bila garis tidak disyaratkan:",
        "",
    ]
    singles = [r for r in _single(data) if r.clip.variasi != MASK]
    known = [r for r in singles if r.clip.orang[0] in data.registered[MAIN_MODEL]]
    strangers = [r for r in singles if not data.people[r.clip.orang[0]].terdaftar]
    rows = []
    free = {}
    for tau in SWEEP:
        right = sum(_anywhere(r, tau) == r.clip.orang[0] for r in known)
        wrong = sum(_anywhere(r, tau) is not None for r in strangers)
        out = sum(_anywhere(r, tau) is not None for r in leaving)
        free[f"{tau:.2f}"] = [right, len(known), wrong, len(strangers), out, len(leaving)]
        rows.append(
            [_number(tau), _rate(right, len(known)), _rate(wrong, len(strangers))]
            + [_rate(out, len(leaving))]
        )
    lines += _table(
        (
            "Ambang",
            "Terdaftar dikenali benar",
            "Tak terdaftar salah dikenali",
            "Dikenali saat keluar",
        ),
        rows,
    )
    summary["garis"] = {
        "terbaik": [list(option) for option in options],
        "wajah_membesar": list(near),
        "jumlah": [len(entering), len(leaving)],
        "tanpa_garis": free,
    }
    return lines


def _groups(data: Dataset, clip: Clip, code: str) -> list[str]:
    person = data.people[code]
    hour = parse_timestamp(clip.mulai).hour
    names = [clip.variasi, "waktu: pagi (sebelum 11.00)" if hour < 11 else "waktu: siang"]
    names.append("berhijab" if person.hijab else "tanpa hijab")
    if person.kacamata:
        names.append("relawan berkacamata")
    return names


def _variations(data: Dataset) -> list[str]:
    totals: Counter[str] = Counter()
    right: Counter[str] = Counter()
    reasons: dict[str, Counter[str]] = {}
    for result in data.results:
        if result.clip.jenis != ENTER:
            continue
        found = {
            got.person
            for got in (outcome(track, MAIN_MODEL) for track in result.tracks)
            if got.result == FACE
        }
        for code in result.clip.orang:
            if code not in data.registered[MAIN_MODEL]:
                continue
            for name in _groups(data, result.clip, code):
                totals[name] += 1
                right[name] += code in found
                if code not in found:
                    why = clip_outcome(result, MAIN_MODEL).result.lower()
                    reasons.setdefault(name, Counter())[why] += 1
    rows = []
    for name in sorted(totals):
        causes = reasons.get(name, Counter()).most_common()
        why = ", ".join(f"{text} {number}" for text, number in causes)
        rows.append([name, _rate(right[name], totals[name]), why or "–"])
    return [
        "## Hasil per variasi",
        "",
        f"Hanya orang terdaftar, model {MAIN_MODEL}, ambang {_number(TAU_MATCH)}."
        f" Untuk '{PAIR}', tiap orang dihitung sendiri.",
        "",
        *_table(("Variasi", "Dikenali benar", "Sebab gagal"), rows),
    ]


def _leaving(data: Dataset) -> list[str]:
    clips = [r for r in data.results if r.clip.jenis == LEAVE]
    wrong = sum(any(outcome(t, MAIN_MODEL).result == FACE for t in r.tracks) for r in clips)
    text = f"Tercatat hadir saat keluar: {_rate(wrong, len(clips))}."
    return ["## Lintasan keluar", "", text, ""]


def _attacks(data: Dataset, summary: dict[str, Any]) -> list[str]:
    lines = ["## Foto palsu", ""]
    samples = pad_samples(data)
    real = [s for s in samples if s.label == PAD_LABEL_BONA_FIDE]
    fake = [s for s in samples if s.label == PAD_LABEL_ATTACK]
    rows = []
    for kind in ATTACKS:
        clips = [r for r in data.results if r.clip.jenis == kind]
        scored = [r.whole for r in clips if r.whole is not None]
        passed = sum(look.pad >= TAU_PAD for look in scored)
        full = sum(
            look.pad >= TAU_PAD
            and _best(look.scores[MAIN_MODEL], TAU_MATCH, DELTA_MARGIN) is not None
            for look in scored
        )
        rows.append([kind, str(len(clips)), _rate(passed, len(scored)), _rate(full, len(scored))])
    lines += _table(
        ("Jenis", "Percobaan", "Lolos pemeriksa foto", "Lolos dan dikenali sebagai orangnya"), rows
    )
    rejected = sum(s.score < TAU_PAD for s in real)
    lines += [f"Orang asli yang ditolak sebagai foto: {_rate(rejected, len(real))}.", ""]
    if real and fake:
        calibration = calibrate_pad(samples)
        tau = calibration.tau_pad.threshold
        summary["tau_pad_usulan"] = tau
        lines += [
            f"`tau_pad` {_number(tau, 3)} memenuhi target foto lolos ≤ 5% pada data ini,"
            f" dengan orang asli tertolak"
            f" {_number(100 * calibration.tau_pad.metrics.false_reject_rate, 1)}%.",
            "",
        ]
    return lines


def _advice(data: Dataset, summary: dict[str, Any]) -> list[str]:
    """Usulan yang diminta SC-19 bila target tidak tercapai."""

    lines = ["## Usulan", ""]
    main = summary["model"][MAIN_MODEL]
    counts = main.get("hasil_usulan", main["ambang_sekarang"])
    total = counts["terdaftar"]
    missed = (total - counts["benar"]) / total if total else 0.0
    if not total:
        lines.append("- Belum ada lintasan orang terdaftar, jadi belum ada usulan.")
    elif missed > TARGET_FRR:
        lines += [
            f"- Orang terdaftar yang tidak dikenali {_number(100 * missed, 1)}% (target ≤ 5%)."
            " Periksa dulu sebab gagal per variasi:",
            "  wajah kecil atau menoleh → dekatkan atau luruskan kamera; tidak dikenali →"
            " bandingkan model lain.",
        ]
    else:
        lines.append(
            f"- Orang terdaftar yang tidak dikenali {_number(100 * missed, 1)}%;"
            " memenuhi target ≤ 5% pada data ini."
        )
    if main["latensi_median_s"] > TARGET_LATENCY_S:
        lines.append("- Lama penilaian melebihi 0,75 s; kurangi `k_best` atau pakai model kecil.")
    lines += [
        "- Ambang di laporan ini adalah usulan awal. `tau_match` di SSOT §13 tidak berubah"
        " sampai diputuskan manusia dan diulang di sekolah.",
        "- Lama penilaian diukur di mesin di atas, bukan PC TU. Dampak Wi-Fi putus ada di"
        " [soak-c100.md](../lab/soak-c100.md).",
        "",
    ]
    return lines


# --- gambar bukti -------------------------------------------------------------------


def _blur(image: np.ndarray, box: FaceBox, scale: float) -> None:
    pad = 0.35
    x0, y0 = int((box.x - pad * box.w) * scale), int((box.y - pad * box.h) * scale)
    x1 = int((box.x + (1 + pad) * box.w) * scale)
    y1 = int((box.y + (1 + pad) * box.h) * scale)
    part = image[max(0, y0) : y1, max(0, x0) : x1]
    if part.size:
        tiny = cv2.resize(part, (6, 6), interpolation=cv2.INTER_AREA)
        part[:] = cv2.resize(tiny, (part.shape[1], part.shape[0]), interpolation=cv2.INTER_NEAREST)


def evidence(store: Store, models: VisionModels, target: Path) -> list[Path]:
    """Satu gambar per relawan; wajah diburamkan kecuali ia mengizinkan tampil di laporan."""

    target.mkdir(parents=True, exist_ok=True)
    written = []
    for code, person in store.people.items():
        best: tuple[float, Frame, FaceBox] | None = None
        clips = [c for c in store.clips if c.jenis == ENTER and c.orang == (code,)]
        for clip in clips[:3]:
            for frame in read_clip(store.path(clip), store.key):
                boxes = models.detector.detect(frame)
                # Orang lain di latar tidak pernah ikut, jadi hanya gambar berisi satu wajah.
                if len(boxes) == 1 and (best is None or boxes[0].w > best[0]):
                    best = (boxes[0].w, frame, boxes[0])
        if best is None:
            continue
        _, frame, box = best
        image = (frame.full if frame.full is not None else frame.image).copy()
        scale = image.shape[1] / frame.image.shape[1]
        if not person.boleh_tampil:
            _blur(image, box, scale)
        corner = (int(box.x * scale), int(box.y * scale))
        end = (int((box.x + box.w) * scale), int((box.y + box.h) * scale))
        cv2.rectangle(image, corner, end, (90, 220, 90), 3)
        cv2.putText(
            image,
            code,
            (corner[0], max(30, corner[1] - 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.2,
            (90, 220, 90),
            3,
        )
        ok, data = cv2.imencode(".jpg", image)
        if ok:
            path = target / f"{code}.jpg"
            path.write_bytes(data.tobytes())
            written.append(path)
    return written
