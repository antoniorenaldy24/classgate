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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import numpy as np
from classgate_node.enroll import (
    COMMAND_ENROLL_START,
    POSE_ORDER,
    EnrollmentMode,
    EnrollmentSession,
    Pose,
)
from classgate_node.interfaces import FaceBox, FaceDetector, Frame
from classgate_node.vision.decide import DecisionKind, TrackDecision
from classgate_node.vision.models import VisionModels
from classgate_node.vision.pipeline import VisionPipeline
from classgate_node.vision.quality import (
    DEFAULT_MIN_FACE_PX,
    CropQuality,
    QualityGate,
    context_crop,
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
DISTANCES_M: Final = (1.0, 1.5, 2.0, 3.0)
FIRST_MOVE_S: Final = 12.0
NEXT_MOVE_S: Final = 7.0
MEASURE_S: Final = 4.0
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


@dataclass
class _Passage:
    """Ringkasan wajah yang terlihat sejak keputusan terakhir."""

    label: str
    last_seen: float = 0.0
    frames: int = 0
    eligible: int = 0
    widths: list[float] = field(default_factory=list)
    pad: list[float] = field(default_factory=list)
    pad_tight: list[float] = field(default_factory=list)
    reasons: Counter[str] = field(default_factory=Counter)


@dataclass
class _Ruler:
    """Pengukuran lebar wajah di beberapa jarak, dipandu bunyi."""

    until: float
    step: int = 0
    measuring: bool = False
    frames: int = 0
    seen: list[CropQuality] = field(default_factory=list)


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
        idle_s: float = 2.5,
    ) -> None:
        self.models = models
        self.size = size
        self.on_record = on_record
        self.on_cue = on_cue
        self.idle_s = idle_s
        self.detector = CachedDetector(models.detector)
        self.templates = MemoryTemplates()
        self.gate = QualityGate()
        self.label = LABELS[0]
        self.records: list[Record] = []
        self.line_fraction = 0.55
        self.direction = "turun"
        self.enroll_check_pad = True
        self._session: EnrollmentSession | None = None
        self._pipeline: VisionPipeline | None = None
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

        self.templates.delete(PERSON)
        self._pipeline = None
        self._passage = None
        mode = EnrollmentMode(
            roster={PERSON: True},
            detector=self.detector,
            recognizer=self.models.recognizer,
            pad=self.models.pad,
            template_store=self.templates,
            emitter=_Silent(),
            tau_pad=0.70 if self.enroll_check_pad else 0.0,
        )
        self._session = mode.begin({"type": COMMAND_ENROLL_START, "args": {"siswa_id": PERSON}})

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
        self._passage = None
        self._pipeline = None

    def _build_pipeline(self) -> VisionPipeline:
        width, height = self.size
        profile = {
            "versi": 1,
            "roi": [[0, 0], [width, 0], [width, height], [0, height]],
            "gate_line": [list(point) for point in self.gate_line()],
            "arah_masuk": DIRECTIONS[self.direction],
            "masker": [],
        }
        return VisionPipeline.from_runtime(
            runtime=_Runtime(profile),  # type: ignore[arg-type]
            detector=self.detector,
            recognizer=self.models.recognizer,
            pad=self.models.pad,
            template_store=self.templates,
            emitter=_Silent(),
            indicator=_Silent(),
            on_decision=self._decided,
        )

    # --- jarak ------------------------------------------------------------

    def start_distances(self, now: float) -> None:
        """Ukur lebar wajah di ``DISTANCES_M``; pendaftaran dan lintasan menunggu."""

        self._ruler = _Ruler(until=now + FIRST_MOVE_S)
        self._passage = None
        self._pipeline = None

    def _measure(self, sight: Sight, now: float) -> None:
        ruler = self._ruler
        assert ruler is not None
        distance = DISTANCES_M[ruler.step]
        if ruler.measuring:
            ruler.frames += 1
            if sight.quality is not None:
                ruler.seen.append(sight.quality)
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
            sight.quality = self.gate.assess(frame.image, boxes[0])
            if sight.quality.eligible:
                context, _ = context_crop(frame.image, boxes[0])
                sight.pad = float(self.models.pad.score([context]))
        if self._ruler is not None:
            self._measure(sight, now)
            return sight
        if self._session is not None:
            self._enroll(frame, sight)
            return sight
        self._observe(frame, sight, now)
        if self._pipeline is None:
            self._pipeline = self._build_pipeline()
        self._pipeline.process_frame(frame)
        self._close_passage(now)
        return sight

    def _enroll(self, frame: Frame, sight: Sight) -> None:
        assert self._session is not None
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
        elif sight.pad is not None and self.enroll_check_pad and sight.pad < 0.70:
            sight.message = f"Dikira foto (skor {sight.pad:.2f}, minimal 0,70)."
        elif Pose.FRONTAL in missing:
            sight.message = "Pose 1 dari 3: " + POSE_HINTS[Pose.FRONTAL]
        else:
            done = len(POSE_ORDER) - len(missing)
            sight.message = f"Pose {done + 1} dari 3: " + POSE_HINTS[missing[0]]

    def _observe(self, frame: Frame, sight: Sight, now: float) -> None:
        if not sight.boxes:
            return
        if self._passage is None:
            self._passage = _Passage(self.label)
        passage = self._passage
        passage.last_seen = now
        passage.frames += 1
        if sight.quality is None:
            return
        passage.widths.append(sight.quality.width_px)
        passage.reasons.update(sight.quality.reasons)
        if sight.pad is None:
            return
        passage.eligible += 1
        passage.pad.append(sight.pad)
        box = sight.boxes[0]
        tight = frame.image[
            max(0, int(box.y)) : int(box.y + box.h) + 1, max(0, int(box.x)) : int(box.x + box.w) + 1
        ]
        passage.pad_tight.append(float(self.models.pad.score([tight.copy()])))

    def _summary(self) -> Record:
        passage = self._passage or _Passage(self.label)
        return {
            "label": passage.label,
            "frame_wajah": passage.frames,
            "frame_layak": passage.eligible,
            "lebar_wajah_px": [round(min(passage.widths)), round(max(passage.widths))]
            if passage.widths
            else None,
            "alasan_tidak_layak": dict(passage.reasons),
            "pad_median": _median(passage.pad),
            "pad_potongan_rapat_median": _median(passage.pad_tight),
        }

    def _decided(self, decision: TrackDecision) -> None:
        if decision.kind not in RESULTS:
            return
        scores = {
            "skor_kenal": decision.skor_match,
            "skor_asli": decision.skor_pad,
        }
        self._record(
            {"jenis": "lintasan", "hasil": RESULTS[decision.kind]}
            | {k: None if v is None else round(v, 3) for k, v in scores.items()}
            | self._summary()
        )
        self._passage = None

    def _close_passage(self, now: float) -> None:
        """Wajah sudah pergi tanpa keputusan: garis tidak terlewati."""

        passage = self._passage
        if passage is None or now - passage.last_seen < self.idle_s:
            return
        if passage.frames >= 5:
            self._record({"jenis": "tidak melewati garis", "hasil": "-"} | self._summary())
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
    missed = sum(item["jenis"] == "tidak melewati garis" for item in records)
    if missed:
        lines.append(f"wajah terlihat tetapi tidak melewati garis: {missed}")
    measured = [item for item in records if item["jenis"] == "jarak"]
    for item in measured:
        width = item["lebar_wajah_px"]
        lines.append(
            f"jarak {item['hasil']}: lebar wajah {'-' if width is None else round(width)} px, "
            f"terlihat {item['persen_wajah_terlihat']}%, layak {item['persen_layak']}%"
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
    "LABELS",
    "PERSON",
    "CachedDetector",
    "FaceTrial",
    "MemoryTemplates",
    "Sight",
    "record_line",
    "summarize",
    "write_log",
]
