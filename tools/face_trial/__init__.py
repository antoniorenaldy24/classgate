"""Uji pengenalan wajah dengan satu orang dewasa yang setuju, sebelum SC-02.

Pemilik: SC (diambil alih). Rujukan: SSOT §3 (INV-01), §9.1, §15.1, §17.

Memakai detektor, gerbang kualitas, PAD, pengenal, dan pipeline node yang asli. Citra dan
vektor wajah hanya ada di RAM; catatan uji hanya berisi angka. Hasilnya gambaran awal,
bukan angka akurasi: satu orang tidak dapat menunjukkan salah kenal antarorang.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import numpy as np
from classgate_node.enroll import (
    COMMAND_ENROLL_START,
    DEFAULT_FRAMES_PER_POSE,
    POSE_ORDER,
    EnrollmentMode,
    EnrollmentSession,
    Pose,
)
from classgate_node.interfaces import FaceBox, FaceDetector, Frame, Recognizer
from classgate_node.vision.decide import DecisionKind, TrackDecision
from classgate_node.vision.models import VisionModels
from classgate_node.vision.pipeline import EARLY_RETRY_S, VisionPipeline
from classgate_node.vision.quality import (
    DEFAULT_MIN_FACE_PX,
    DEFAULT_N_MIN,
    CropQuality,
    QualityGate,
    context_crop,
    full_view,
)
from classgate_node.vision.recognize import (
    FaceMatcher,
    aggregate_embeddings,
    align_candidates,
    align_face,
)

PERSON: Final = "R01"
KELAS: Final = "uji"
LABELS: Final = (
    "biasa",
    "kacamata",
    "masker",
    "menunduk",
    "jalan cepat",
    "foto cetak",
    "layar HP",
    "orang lain",
)
ATTACKS: Final = frozenset({"foto cetak", "layar HP"})
DIRECTIONS: Final = {
    "turun": "atas_ke_bawah",
    "naik": "bawah_ke_atas",
    "ke kanan": "kiri_ke_kanan",
    "ke kiri": "kanan_ke_kiri",
}
POSE_HINTS: Final = {
    Pose.FRONTAL: "lihat lurus ke kamera",
    Pose.YAW_KIRI: "tengok pelan ke satu sisi",
    Pose.YAW_KANAN: "tengok pelan ke sisi lainnya",
}
REASONS: Final = {
    "lebar_wajah_kurang": "terlalu jauh",
    "yaw_berlebih": "terlalu menoleh",
    "pitch_berlebih": "terlalu menunduk/mendongak",
    "kurang_tajam": "gambar kabur",
}
RESULTS: Final = {
    DecisionKind.DETECTED: "DIKENALI",
    DecisionKind.UNMATCHED: "TIDAK DIKENALI",
    DecisionKind.PAD_REJECT: "DITOLAK SEBAGAI FOTO",
    DecisionKind.T1_QUALITY: "WAJAH KURANG JELAS",
}
SCORE_TEXT: Final = {
    "skor_kenal": "kenal",
    "skor_kenal_720p": "kenal 720p",
    "skor_asli": "asli",
    "skor_asli_720p": "asli 720p",
}
LIVE_SCORES: Final = {"skor_kenal": "skor", "skor_kenal_1_gambar": "cara daftar lama"}
DISTANCES_M: Final = (1.0, 1.5, 2.0, 3.0)
FIRST_MOVE_S: Final = 12.0
NEXT_MOVE_S: Final = 7.0
MEASURE_S: Final = 4.0
FRAME_COLUMNS: Final = (
    "kemunculan,jenis,layak,detik,lebar_px,menoleh,menunduk,ketajaman,asli,"
    "kenal_depan,kenal_kiri,kenal_kanan"
)
LIVE_GAP_S: Final = 0.8
# Percobaan berikutnya mulai sendiri, jadi wajah atau kamera tidak perlu ditutup.
MAIN_MODEL: Final = "sface"
TRY_COLUMNS: Final = "percobaan,jenis,model,detik,kenal,asli"
LIVE_LIMIT_S: Final = 5.0
LIVE_PAUSE_S: Final = 3.0
TAU_PAD: Final = 0.70
Record = dict[str, Any]


class CachedDetector:
    """Satu deteksi per frame walau dipakai layar, pendaftaran, dan pipeline."""

    def __init__(self, detector: FaceDetector) -> None:
        self._detector = detector
        self._last: tuple[int, list[FaceBox]] | None = None

    def detect(self, frame: Frame) -> list[FaceBox]:
        if self._last is None or self._last[0] != frame.index:
            self._last = (frame.index, list(self._detector.detect(frame)))
        return self._last[1]


class MemoryTemplates:
    """Template hanya di RAM; hilang saat program ditutup."""

    def __init__(self) -> None:
        self.vectors: dict[str, np.ndarray] = {}

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None:
        self.vectors[siswa_id] = vectors

    def delete(self, siswa_id: str) -> None:
        self.vectors.pop(siswa_id, None)

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]:
        return dict(self.vectors)


class _Silent:
    """Tidak ada event atau lampu yang keluar dari uji ini."""

    def emit(self, event_type: str, payload: Mapping[str, object]) -> str:
        return "uji"

    def show(self, color: str, ms: int) -> None:
        return None


class _Runtime:
    def __init__(self, profile: Mapping[str, object]) -> None:
        self._profile = dict(profile)

    def active_session(self, ts: str) -> dict[str, object]:
        return {"kelas_id": KELAS}

    def placement_profile(self) -> dict[str, object]:
        return self._profile


@dataclass
class Sight:
    """Yang terlihat pada frame terakhir, untuk ditampilkan di layar."""

    boxes: Sequence[FaceBox] = ()
    quality: CropQuality | None = None
    pad: float | None = None
    message: str = ""
    good: bool = False


@dataclass
class _Trace:
    """Angka kualitas wajah selama satu lintasan."""

    frames: int = 0
    eligible: int = 0
    widths: list[float] = field(default_factory=list)
    reasons: Counter[str] = field(default_factory=Counter)

    def add(self, quality: CropQuality) -> None:
        self.frames += 1
        self.eligible += quality.eligible
        self.widths.append(quality.width_px)
        self.reasons.update(quality.reasons)

    def numbers(self) -> Record:
        return {
            "frame_wajah": self.frames,
            "frame_layak": self.eligible,
            "lebar_wajah_px": [round(min(self.widths)), round(max(self.widths))]
            if self.widths
            else None,
            "alasan_tidak_layak": dict(self.reasons),
        }

    def cause(self) -> str:
        """Sebab utama wajah kurang jelas."""

        if self.frames < DEFAULT_N_MIN:
            return "wajah terlihat terlalu singkat"
        reason = self.reasons.most_common(1)[0][0] if self.reasons else ""
        return REASONS.get(reason, reason)


class TracingGate(QualityGate):
    """QualityGate node apa adanya, ditambah catatan angka per lintasan pelacak."""

    def __init__(self) -> None:
        super().__init__()
        self.traces: dict[int, _Trace] = {}

    def observe(
        self, image_or_frame: Frame | np.ndarray, box: FaceBox, *, track_id: int
    ) -> CropQuality:
        quality = super().observe(image_or_frame, box, track_id=track_id)
        self.traces.setdefault(track_id, _Trace()).add(quality)
        return quality


@dataclass
class _Passage:
    """Wajah yang terlihat sejak keputusan terakhir, apa pun lintasan pelacaknya."""

    label: str
    last_seen: float = 0.0
    seen: int = 0
    decided: bool = False
    trace: _Trace = field(default_factory=_Trace)
    pad: list[float] = field(default_factory=list)


@dataclass
class _Try:
    """Satu kali penilaian: potongan wajah (hanya di RAM), waktu, dan skornya."""

    faces: list[np.ndarray]
    seconds: float
    score: float
    real: float


@dataclass
class _Appearance:
    """Satu percobaan uji langsung: sampai ada hasil, atau sampai wajah hilang."""

    number: int
    label: str
    started: float
    last_seen: float
    gate: QualityGate = field(default_factory=QualityGate)
    trace: _Trace = field(default_factory=_Trace)
    clear_at: float | None = None
    next_try: float = 0.0
    scores: Record = field(default_factory=dict)
    recognized_s: float | None = None
    done_at: float | None = None
    outcome: str = ""
    center: tuple[float, float] | None = None
    speeds: list[float] = field(default_factory=list)
    tries: list[_Try] = field(default_factory=list)

    def move(self, box: FaceBox, now: float) -> None:
        """Kecepatan wajah dalam lebar wajah per detik; 0 berarti diam."""

        center = (box.x + box.w / 2, box.y + box.h / 2)
        if self.center is not None and now > self.last_seen:
            step = float(np.hypot(center[0] - self.center[0], center[1] - self.center[1]))
            self.speeds.append(step / box.w / (now - self.last_seen))
        self.center, self.last_seen = center, now


@dataclass
class _Ruler:
    """Pengukuran lebar wajah di beberapa jarak, dipandu bunyi."""

    until: float
    step: int = 0
    measuring: bool = False
    frames: int = 0
    seen: list[CropQuality] = field(default_factory=list)
    scores: dict[str, list[float]] = field(default_factory=dict)


def _median(values: Sequence[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


class FaceTrial:
    """Pendaftaran tiga pose, lalu keputusan tiap lintasan memakai pipeline node."""

    def __init__(
        self,
        models: VisionModels,
        *,
        size: tuple[int, int] = (1280, 720),
        on_record: Callable[[Record], None] = lambda _: None,
        on_cue: Callable[[str], None] = lambda _: None,
        on_frame: Callable[[str], None] = lambda _: None,
        idle_s: float = 2.5,
        live: bool = False,
        compare: Mapping[str, Recognizer] | None = None,
        on_try: Callable[[str], None] = lambda _: None,
        background: Executor | None = None,
    ) -> None:
        self.models = models
        self.size = size
        self.on_record = on_record
        self.on_cue = on_cue
        self.on_frame = on_frame
        # Model pembanding menilai potongan wajah yang sama; keputusan tetap dari model utama.
        self.compare = dict(compare or {})
        self.on_try = on_try
        self.background = background
        self.others = {name: MemoryTemplates() for name in self.compare}
        self._other_sessions: list[EnrollmentSession] = []
        self._appearances = 0
        self.idle_s = idle_s
        self.live = live
        self.matcher = FaceMatcher()
        self.detector = CachedDetector(models.detector)
        self.templates = MemoryTemplates()
        self.single = MemoryTemplates()  # cara lama: satu gambar per pose, untuk pembanding
        self.gate = QualityGate()
        self.label = LABELS[0]
        self.records: list[Record] = []
        self.line_fraction = 0.55
        self.direction = "turun"
        self.enroll_check_pad = True
        self._session: EnrollmentSession | None = None
        self._single_session: EnrollmentSession | None = None
        self._appearance: _Appearance | None = None
        self._pipeline: VisionPipeline | None = None
        self._tracing = TracingGate()
        self._passage: _Passage | None = None
        self._ruler: _Ruler | None = None
        self.start_enrollment()

    # --- pendaftaran ------------------------------------------------------

    @property
    def enrolling(self) -> bool:
        return self._session is not None

    @property
    def missing_poses(self) -> tuple[Pose, ...]:
        return self._session.missing_poses if self._session else ()

    def start_enrollment(self) -> None:
        """Hapus template lama dan mulai pendaftaran dari awal."""

        self._reset_passages()
        self._session = self._begin(self.templates, DEFAULT_FRAMES_PER_POSE)
        self._single_session = self._begin(self.single, 1)
        self._other_sessions = [
            self._begin(self.others[name], DEFAULT_FRAMES_PER_POSE, recognizer)
            for name, recognizer in self.compare.items()
        ]

    def _begin(
        self, store: MemoryTemplates, frames_per_pose: int, recognizer: Recognizer | None = None
    ) -> EnrollmentSession:
        store.delete(PERSON)
        mode = EnrollmentMode(
            roster={PERSON: True},
            detector=self.detector,
            recognizer=recognizer or self.models.recognizer,
            pad=self.models.pad,
            template_store=store,
            emitter=_Silent(),
            tau_pad=TAU_PAD if self.enroll_check_pad else 0.0,
            frames_per_pose=frames_per_pose,
        )
        return mode.begin({"type": COMMAND_ENROLL_START, "args": {"siswa_id": PERSON}})

    def _reset_passages(self) -> None:
        self._pipeline = None
        self._passage = None
        self._appearance = None

    def set_live(self, live: bool) -> None:
        """Uji langsung menilai tiap kemunculan wajah; tanpa itu garis pintu yang dipakai."""

        self.live = live
        self._reset_passages()

    # --- lintasan ---------------------------------------------------------

    def gate_line(self) -> tuple[tuple[float, float], tuple[float, float]]:
        width, height = self.size
        if self.direction in ("turun", "naik"):
            y = height * self.line_fraction
            return (0.0, y), (float(width), y)
        x = width * self.line_fraction
        return (x, 0.0), (x, float(height))

    def set_line(self, *, fraction: float | None = None, direction: str | None = None) -> None:
        """Ubah garis pintu; lintasan yang sedang berjalan diabaikan."""

        if fraction is not None:
            self.line_fraction = min(0.9, max(0.1, fraction))
        if direction is not None:
            if direction not in DIRECTIONS:
                raise ValueError(f"arah tidak dikenal: {direction}")
            self.direction = direction
        self._pipeline = None

    def set_label(self, label: str) -> None:
        """Jenis lintasan berikutnya; sisa lintasan sebelumnya dibuang agar tidak tertukar."""

        if label not in LABELS:
            raise ValueError(f"jenis lintasan tidak dikenal: {label}")
        self.label = label
        self._reset_passages()

    def _build_pipeline(self) -> VisionPipeline:
        width, height = self.size
        profile = {
            "versi": 1,
            "roi": [[0, 0], [width, 0], [width, height], [0, height]],
            "gate_line": [list(point) for point in self.gate_line()],
            "arah_masuk": DIRECTIONS[self.direction],
            "masker": [],
        }
        self._tracing = TracingGate()
        return VisionPipeline.from_runtime(
            runtime=_Runtime(profile),  # type: ignore[arg-type]
            detector=self.detector,
            recognizer=self.models.recognizer,
            pad=self.models.pad,
            template_store=self.templates,
            emitter=_Silent(),
            indicator=_Silent(),
            quality_gate=self._tracing,
            on_decision=self._decided,
        )

    # --- jarak ------------------------------------------------------------

    def start_distances(self, now: float) -> None:
        """Ukur lebar wajah di ``DISTANCES_M``; pendaftaran dan lintasan menunggu."""

        self._ruler = _Ruler(until=now + FIRST_MOVE_S)
        self._reset_passages()

    def _scores(self, frame: Frame, box: FaceBox) -> dict[str, float]:
        """Skor dari gambar asli kamera dan, sebagai pembanding, dari gambar 720p."""

        views = {"": full_view(frame, box)}
        if frame.full is not None:
            views["_720p"] = (frame.image, box)
        templates = self.templates.vectors.get(PERSON)
        scores: dict[str, float] = {}
        for suffix, (image, scaled) in views.items():
            context, _ = context_crop(image, scaled)
            scores["skor_asli" + suffix] = float(self.models.pad.score([context]))
            if templates is not None:
                face = align_face(image, scaled.landmarks)
                vector = self.models.recognizer.embed([face])[0]
                scores["skor_kenal" + suffix] = float(np.max(templates @ vector))
        return scores

    def _measure(self, frame: Frame, sight: Sight, now: float) -> None:
        ruler = self._ruler
        assert ruler is not None
        distance = DISTANCES_M[ruler.step]
        if ruler.measuring:
            ruler.frames += 1
            if sight.quality is not None:
                ruler.seen.append(sight.quality)
                if not set(sight.quality.reasons) - {"lebar_wajah_kurang"}:
                    for name, value in self._scores(frame, sight.boxes[0]).items():
                        ruler.scores.setdefault(name, []).append(value)
            sight.message = f"Mengukur di {distance:g} m. Diam dan lihat ke kamera."
        else:
            sight.message = f"Berdiri di {distance:g} m, tunggu bunyi panjang."
        if now < ruler.until:
            return
        if not ruler.measuring:
            ruler.measuring, ruler.until = True, now + MEASURE_S
            self.on_cue("mulai")
            return
        self._record(
            {
                "jenis": "jarak",
                "hasil": f"{distance:g} m",
                "jarak_m": distance,
                "lebar_wajah_px": _median([item.width_px for item in ruler.seen]),
                "persen_wajah_terlihat": round(100 * len(ruler.seen) / ruler.frames),
                "persen_layak": round(
                    100 * sum(item.eligible for item in ruler.seen) / ruler.frames
                ),
                "alasan_tidak_layak": dict(
                    Counter(reason for item in ruler.seen for reason in item.reasons)
                ),
            }
            | {name: _median(values) for name, values in sorted(ruler.scores.items())}
        )
        if ruler.step + 1 < len(DISTANCES_M):
            self._ruler = _Ruler(until=now + NEXT_MOVE_S, step=ruler.step + 1)
            self.on_cue("pindah")
        else:
            self._ruler = None
            sight.message = "Pengukuran jarak selesai."
            self.on_cue("selesai")

    # --- per frame --------------------------------------------------------

    def feed(self, frame: Frame, now: float) -> Sight:
        """Proses satu frame; hasil lintasan keluar lewat ``on_record``."""

        boxes = self.detector.detect(frame)
        sight = Sight(boxes=boxes)
        if len(boxes) == 1:
            sight.quality = self.gate.assess(frame, boxes[0])
            if sight.quality.eligible and self._ruler is None:
                context, _ = context_crop(*full_view(frame, boxes[0]))
                sight.pad = float(self.models.pad.score([context]))
        if self._ruler is not None:
            self._measure(frame, sight, now)
            return sight
        if self._session is not None:
            self._enroll(frame, sight)
            return sight
        if self.live:
            self._recognize(frame, sight, now)
            return sight
        self._observe(sight, now)
        if self._pipeline is None:
            self._pipeline = self._build_pipeline()
        self._pipeline.process_frame(frame)
        self._close_passage(now)
        return sight

    # --- uji langsung -----------------------------------------------------

    def _recognize(self, frame: Frame, sight: Sight, now: float) -> None:
        """Nilai wajah secepat node, tanpa garis pintu; diulang sendiri setelah tiap hasil."""

        seen = self._appearance
        if seen is not None and now - seen.last_seen > LIVE_GAP_S:
            self._close_appearance(seen)
            seen = None
        if seen is not None and seen.done_at is not None and now - seen.done_at >= LIVE_PAUSE_S:
            self._compare_models(seen)
            seen = self._appearance = None
        if sight.quality is None:
            if len(sight.boxes) > 1:
                sight.message = "Lebih dari satu wajah. Uji satu orang dulu."
            elif seen is None:
                sight.message = "Siap. Silakan lewat di depan kamera."
            return
        if seen is None:
            self._appearances += 1
            seen = self._appearance = _Appearance(self._appearances, self.label, now, now)
        box = sight.boxes[0]
        seen.move(box, now)
        self._log_frame(frame, box, sight, seen, now)
        if seen.done_at is not None and self.compare and seen.clear_at is not None:
            # Model lain dinilai dari seluruh lintasan, bukan hanya sampai SFace berhasil.
            seen.gate.observe(frame, box, track_id=0)
            if seen.next_try <= now < seen.clear_at + LIVE_LIMIT_S:
                self._score(seen, now)
        if seen.done_at is None:
            seen.trace.add(seen.gate.observe(frame, box, track_id=0))
            if seen.clear_at is None and sight.quality.eligible:
                seen.clear_at = now
            if now >= seen.next_try:
                self._try(seen, now)
            if (
                seen.done_at is None
                and seen.clear_at is not None
                and now - seen.clear_at >= LIVE_LIMIT_S
            ):
                self._conclude(seen, now)
        score = seen.scores.get("skor_kenal")
        if seen.done_at is not None:
            wait = max(0.0, LIVE_PAUSE_S - (now - seen.done_at))
            sight.good = seen.recognized_s is not None
            sight.message = f"{seen.outcome}. Ulang dalam {np.ceil(wait):.0f} detik"
        elif sight.quality.eligible and score is not None:
            sight.message = f"Belum dikenali: skor {score:.2f}, perlu {self.matcher.tau_match:.2f}"
        elif not sight.quality.eligible:
            sight.message = "Belum jelas: " + ", ".join(
                REASONS.get(reason, reason) for reason in sight.quality.reasons
            )
        else:
            sight.message = "Mengenali..."

    def _log_frame(
        self, frame: Frame, box: FaceBox, sight: Sight, seen: _Appearance, now: float
    ) -> None:
        """Angka per gambar, untuk membandingkan cara memilih gambar tanpa menyimpan wajah."""

        quality = sight.quality
        assert quality is not None
        if quality.yaw_deg is None or quality.pitch_deg is None:
            return
        image, scaled = full_view(frame, box)
        vector = self.models.recognizer.embed([align_face(image, scaled.landmarks)])[0]
        numbers = (
            now - seen.started,
            quality.width_px,
            quality.yaw_deg,
            quality.pitch_deg,
            quality.sharpness,
            -1.0 if sight.pad is None else sight.pad,
            *(templates @ vector for templates in self.templates.vectors[PERSON]),
        )
        self.on_frame(
            f"{seen.number},{seen.label},{int(quality.eligible)},"
            + ",".join(f"{float(value):.3f}" for value in numbers)
        )

    def _score(self, seen: _Appearance, now: float) -> _Try | None:
        """Nilai potongan terbaik saat ini dengan model utama; None bila belum cukup jelas."""

        quality = seen.gate.finalize(0)
        if quality.t1:
            return None
        assert seen.clear_at is not None
        seen.next_try = now + EARLY_RETRY_S
        faces = align_candidates(quality.selected)
        match = self.matcher.match_crops(self.models.recognizer, faces, self.templates.vectors)
        real = float(self.models.pad.score(quality.pad_crops))
        attempt = _Try(faces, now - seen.clear_at, match.skor_match, real)
        if self.compare:
            seen.tries.append(attempt)
        return attempt

    def _compare_models(self, seen: _Appearance) -> None:
        """Serahkan potongan satu kemunculan ke model pembanding, lalu lupakan."""

        tries, seen.tries = seen.tries, []
        if not tries:
            return
        rosters = {name: dict(store.vectors) for name, store in self.others.items()}
        if self.background is None:
            self._score_others(seen.number, seen.label, tries, rosters)
        else:
            self.background.submit(self._score_others, seen.number, seen.label, tries, rosters)

    def _score_others(
        self,
        number: int,
        label: str,
        tries: list[_Try],
        rosters: Mapping[str, Mapping[str, np.ndarray]],
    ) -> None:
        # Model utama tidak dipanggil di sini: objek OpenCV tidak aman dipakai dua utas.
        scores = {MAIN_MODEL: [attempt.score for attempt in tries]}
        for name, recognizer in self.compare.items():
            known: dict[bytes, np.ndarray] = {}
            rows = scores[name] = []
            for attempt in tries:
                for face in attempt.faces:
                    if face.tobytes() not in known:
                        known[face.tobytes()] = recognizer.embed([face])[0]
                mean = aggregate_embeddings([known[face.tobytes()] for face in attempt.faces])
                rows.append(self.matcher.match_embedding(mean, rosters[name]).skor_match)
        for name, values in scores.items():
            for attempt, value in zip(tries, values, strict=True):
                self.on_try(
                    f"{number},{label},{name},{attempt.seconds:.3f},{value:.3f},{attempt.real:.3f}"
                )
        best = {name: round(max(values), 3) for name, values in scores.items()}
        self._record({"jenis": "perbandingan", "hasil": "-", "label": label, "skor": best})

    def _try(self, seen: _Appearance, now: float) -> None:
        attempt = self._score(seen, now)
        if attempt is None:
            return
        real = attempt.real
        single = self.matcher.match_crops(
            self.models.recognizer, attempt.faces, self.single.vectors
        )
        if attempt.score >= seen.scores.get("skor_kenal", -1.0):
            seen.scores = {
                "skor_kenal": round(attempt.score, 3),
                "skor_kenal_1_gambar": round(single.skor_match, 3),
                "skor_asli": round(real, 3),
            }
        # Hanya satu orang terdaftar, jadi selisih ke orang kedua tidak berlaku.
        if attempt.score >= self.matcher.tau_match and real >= TAU_PAD:
            assert seen.clear_at is not None
            seen.recognized_s = now - seen.clear_at
            self._conclude(seen, now)

    def _close_appearance(self, seen: _Appearance) -> None:
        self._appearance = None
        if seen.done_at is None and seen.trace.frames >= DEFAULT_N_MIN:
            self._conclude(seen, seen.last_seen)
        self._compare_models(seen)

    def _conclude(self, seen: _Appearance, now: float) -> None:
        seen.done_at = now
        score = seen.scores.get("skor_kenal", 0.0)
        if seen.recognized_s is not None:
            seen.outcome = f"DIKENALI dalam {seen.recognized_s:.1f} detik (skor {score:.2f})"
            self._record_appearance(seen, "DIKENALI")
        elif not seen.scores:
            seen.outcome = f"Wajah kurang jelas: {seen.trace.cause()}"
            self._record_appearance(seen, "WAJAH KURANG JELAS")
        elif seen.scores["skor_asli"] < TAU_PAD:
            seen.outcome = f"Dikira foto (skor asli {seen.scores['skor_asli']:.2f})"
            self._record_appearance(seen, "DITOLAK SEBAGAI FOTO")
        else:
            seen.outcome = f"Tidak dikenali (skor {score:.2f})"
            self._record_appearance(seen, "TIDAK DIKENALI")

    def _record_appearance(self, seen: _Appearance, result: str) -> None:
        record: Record = {"jenis": "langsung", "hasil": result, "label": seen.label}
        if result == "WAJAH KURANG JELAS":
            record["sebab"] = seen.trace.cause()
        if seen.recognized_s is not None:
            record["detik_sejak_jelas"] = round(seen.recognized_s, 2)
            record["detik_sejak_terlihat"] = round(seen.last_seen - seen.started, 2)
        speed = {"kecepatan_wajah": _median(seen.speeds)}
        self._record(record | seen.scores | seen.trace.numbers() | speed)

    def _enroll(self, frame: Frame, sight: Sight) -> None:
        assert self._session is not None
        if self._single_session is not None and not self._single_session.done:
            self._single_session.process_frame(frame)
        for session in self._other_sessions:
            if not session.done:
                session.process_frame(frame)
        before = len(self._session.missing_poses)
        result = self._session.process_frame(frame)
        missing = self._session.missing_poses
        if result is not None:
            self._session = None
            self._record({"jenis": "pendaftaran", "hasil": "SELESAI", "frame": result.frames_seen})
            sight.message = "Pendaftaran selesai. Silakan berjalan melewati kamera."
            return
        if len(missing) < before:
            self._record({"jenis": "pendaftaran", "hasil": f"sisa {len(missing)} pose"})
        if len(sight.boxes) > 1:
            sight.message = "Lebih dari satu wajah. Hanya satu orang saat pendaftaran."
        elif sight.quality is None:
            sight.message = "Wajah belum terlihat. Berdiri di depan kamera."
        elif not sight.quality.eligible:
            sight.message = "Belum pas: " + ", ".join(
                REASONS.get(reason, reason) for reason in sight.quality.reasons
            )
        elif sight.pad is not None and self.enroll_check_pad and sight.pad < TAU_PAD:
            sight.message = f"Dikira foto (skor {sight.pad:.2f}, minimal 0,70)."
        elif Pose.FRONTAL in missing:
            sight.message = "Pose 1 dari 3: " + self._hint(Pose.FRONTAL)
        else:
            done = len(POSE_ORDER) - len(missing)
            sight.message = f"Pose {done + 1} dari 3: " + self._hint(missing[0])

    def _hint(self, pose: Pose) -> str:
        assert self._session is not None
        return f"{POSE_HINTS[pose]} ({self._session.progress(pose):.0%})"

    def _observe(self, sight: Sight, now: float) -> None:
        if not sight.boxes:
            return
        if self._passage is None:
            self._passage = _Passage(self.label)
        passage = self._passage
        passage.last_seen = now
        passage.seen += 1
        if sight.quality is not None:
            passage.trace.add(sight.quality)
        if sight.pad is not None:
            passage.pad.append(sight.pad)

    def _decided(self, decision: TrackDecision) -> None:
        if decision.kind not in RESULTS:
            return
        scores = {
            "skor_kenal": decision.skor_match,
            "skor_asli": decision.skor_pad,
        }
        # Angka lintasan yang diputuskan saja, bukan seluruh waktu berdiri di depan kamera.
        trace = self._tracing.traces.pop(decision.track_id, _Trace())
        record: Record = {"jenis": "lintasan", "hasil": RESULTS[decision.kind]}
        if decision.kind is DecisionKind.T1_QUALITY:
            record["sebab"] = trace.cause()
        self._record(
            record
            | {k: None if v is None else round(v, 3) for k, v in scores.items()}
            | {"label": self._passage.label if self._passage else self.label}
            | trace.numbers()
            | {
                "lintasan_terputus": sum(
                    t.frames >= DEFAULT_N_MIN for t in self._tracing.traces.values()
                )
            }
        )
        self._tracing.traces.clear()
        # Orangnya masih terlihat setelah diputuskan; sisa itu bukan lintasan baru.
        last_seen = self._passage.last_seen if self._passage else 0.0
        self._passage = _Passage(self.label, last_seen=last_seen, decided=True)

    def _close_passage(self, now: float) -> None:
        """Wajah sudah pergi tanpa keputusan: garis tidak terlewati."""

        passage = self._passage
        if passage is None or now - passage.last_seen < self.idle_s:
            return
        if passage.seen >= 5 and not passage.decided:
            self._record(
                {"jenis": "tidak melewati garis", "hasil": "-", "label": passage.label}
                | passage.trace.numbers()
                | {"skor_asli_median": _median(passage.pad)}
            )
        self._tracing.traces.clear()
        self._passage = None

    def _record(self, record: Record) -> None:
        self.records.append(record)
        self.on_record(record)


def summarize(records: Sequence[Record]) -> list[str]:
    """Ringkasan per jenis lintasan untuk layar dan akhir catatan."""

    lines: list[str] = []
    passages = [item for item in records if item["jenis"] == "lintasan"]
    for label in LABELS:
        rows = [item for item in passages if item["label"] == label]
        if not rows:
            continue
        counts = Counter(str(item["hasil"]) for item in rows)
        known = [item["skor_kenal"] for item in rows if item["skor_kenal"] is not None]
        real = [item["skor_asli"] for item in rows if item["skor_asli"] is not None]
        text = f"{label}: {len(rows)} lintasan; " + ", ".join(
            f"{name.lower()} {count}" for name, count in counts.most_common()
        )
        if known:
            text += f"; skor kenal {min(known):.2f}-{max(known):.2f}"
        if real:
            text += f"; skor asli {min(real):.2f}-{max(real):.2f}"
        lines.append(text)
    for label in LABELS:
        rows = [item for item in records if item["jenis"] == "langsung" and item["label"] == label]
        if not rows:
            continue
        known = [item["detik_sejak_jelas"] for item in rows if "detik_sejak_jelas" in item]
        text = f"uji langsung {label}: dikenali {len(known)} dari {len(rows)}"
        if known:
            text += f", median {statistics.median(known):.1f} detik sejak wajah jelas"
        for key, name in LIVE_SCORES.items():
            values = [item[key] for item in rows if key in item]
            if values:
                text += f"; {name} {min(values):.2f}-{max(values):.2f}"
                text += f" (median {statistics.median(values):.2f})"
        lines.append(text)
    compared = [item for item in records if item["jenis"] == "perbandingan"]
    for name in compared[0]["skor"] if compared else ():
        parts = []
        for label in LABELS:
            values = [item["skor"][name] for item in compared if item["label"] == label]
            if values:
                parts.append(
                    f"{label} {min(values):.2f}-{max(values):.2f}"
                    f" (median {statistics.median(values):.2f}, n={len(values)})"
                )
        lines.append(f"model {name}: " + "; ".join(parts))
    missed = sum(item["jenis"] == "tidak melewati garis" for item in records)
    if missed:
        lines.append(f"wajah terlihat tetapi tidak melewati garis: {missed}")
    measured = [item for item in records if item["jenis"] == "jarak"]
    for item in measured:
        width = item["lebar_wajah_px"]
        lines.append(
            f"jarak {item['hasil']}: lebar wajah {'-' if width is None else round(width)} px, "
            f"terlihat {item['persen_wajah_terlihat']}%, layak {item['persen_layak']}%"
            + "".join(
                f", {text} {item[key]:.2f}"
                for key, text in SCORE_TEXT.items()
                if item.get(key) is not None
            )
        )
    # Lebar wajah berbanding terbalik dengan jarak.
    products = [
        item["jarak_m"] * item["lebar_wajah_px"] for item in measured if item["lebar_wajah_px"]
    ]
    if products:
        limit = statistics.median(products) / DEFAULT_MIN_FACE_PX
        lines.append(f"perkiraan jarak terjauh untuk {DEFAULT_MIN_FACE_PX} px: {limit:.1f} m")
    return lines or ["belum ada lintasan"]


def record_line(record: Record) -> str:
    """Satu baris catatan; menolak apa pun selain angka dan teks pendek (INV-01)."""

    text = json.dumps(record, ensure_ascii=False)
    if len(text) > 1000:
        raise ValueError("catatan uji hanya boleh berisi angka ringkas")
    return text


def write_log(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


__all__ = [
    "ATTACKS",
    "DIRECTIONS",
    "DISTANCES_M",
    "FRAME_COLUMNS",
    "LABELS",
    "MAIN_MODEL",
    "PERSON",
    "TRY_COLUMNS",
    "CachedDetector",
    "FaceTrial",
    "MemoryTemplates",
    "Sight",
    "TracingGate",
    "record_line",
    "summarize",
    "write_log",
]
