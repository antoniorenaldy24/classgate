"""Mode enrolmen tiga pose wajah siswa.

Pemilik: SC — SC-11.
Rujukan: SSOT §5.2, §8.4, §8.5, §8.7, §9.1, §13, §14.2 (TC-02, TC-36).

Modul ini menangani perintah ``ENROLL_START {siswa_id}`` dari ConfigSync.
Selama sesi enrolmen, node menangkap ``candidates_per_pose`` gambar untuk setiap pose,
memilih ``frames_per_pose`` yang tajam dan paling mirip satu sama lain, lalu merata-ratakan
vektornya, agar gambar yang buruk tidak menjadi acuan:

- frontal (yaw 0°),
- yaw kiri (−15°),
- yaw kanan (+15°).

Setiap pose harus lolos QualityGate (lebar wajah, yaw/pitch, ketajaman) dan
PAD (skor rata-rata >= ``tau_pad``). Setelah ketiga pose terkumpul, acuannya diperiksa
silang; pose yang lemah direkam ulang paling banyak ``max_retakes`` kali. Lalu node
menyimpan tiga vektor template lewat ``TemplateStore.put()`` lalu mengirim
event ``ENROLLED`` berisi ``siswa_id``, ``model_version``, dan
``jumlah_template``.

Consent diperiksa ulang di node dari roster: siswa hanya boleh didaftarkan bila
``opt_in`` bernilai ``true`` dan, bila tersedia, ``status_consent`` adalah
``AKTIF`` (INV-14, TC-02). Perintah untuk siswa opt-out ditolak tanpa memanggil
detektor, tidak menyimpan template, dan tidak mengirim event.

Semua citra hanya diproses di RAM. Modul ini tidak menulis citra ke disk, tidak
membuat berkas sementara, dan tidak menyimpan crop setelah pemrosesan satu
frame (INV-01, TC-36).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from classgate_common.timeutil import parse_timestamp

from ..interfaces import (
    Emitter,
    FaceDetector,
    Frame,
    FrameSource,
    PresentationAttackDetector,
    Recognizer,
    TemplateStore,
)
from ..vision.quality import CropQuality, QualityGate, context_crop, full_view
from ..vision.recognize import DEFAULT_TAU_MATCH, align_face

DEFAULT_TAU_PAD = 0.70
DEFAULT_POSE_TOLERANCE_DEG = 5.0
TARGET_YAW_DEG = 15.0
EVENT_ENROLLED = "ENROLLED"
COMMAND_ENROLL_START = "ENROLL_START"
DEFAULT_FRAMES_PER_POSE = 5
"""Template tiap pose adalah rata-rata sebanyak ini gambar, bukan satu gambar pertama."""
DEFAULT_CANDIDATES_PER_POSE = 10
"""Gambar yang direkam per pose sebelum dipilih."""
DEFAULT_SAMPLE_INTERVAL_S = 0.15
"""Jarak antargambar, supaya sepuluh gambar tidak berasal dari satu gerakan yang sama."""
DEFAULT_MAX_RETAKES = 2
_SHARP_SHARE = 0.8
_EPS = 1e-12


class Pose(StrEnum):
    """Pose yang harus ditangkap saat enrolmen."""

    FRONTAL = "frontal"
    YAW_KIRI = "yaw_kiri"
    YAW_KANAN = "yaw_kanan"


POSE_ORDER: tuple[Pose, ...] = (Pose.FRONTAL, Pose.YAW_KIRI, Pose.YAW_KANAN)
POSE_TARGET_YAW_DEG: dict[Pose, float] = {
    Pose.FRONTAL: 0.0,
    Pose.YAW_KIRI: -TARGET_YAW_DEG,
    Pose.YAW_KANAN: TARGET_YAW_DEG,
}


class EnrollmentError(Exception):
    """Kesalahan umum mode enrolmen."""


class EnrollmentConsentError(EnrollmentError):
    """Siswa tidak berhak didaftarkan karena consent tidak AKTIF."""

    def __init__(self, siswa_id: str, reason: str | None = None) -> None:
        self.siswa_id = siswa_id
        detail = reason or "siswa tidak opt-in atau status consent tidak AKTIF"
        super().__init__(f"enrolmen ditolak untuk {siswa_id}: {detail}")


class EnrollmentStatus(StrEnum):
    """Status akhir satu sesi enrolmen."""

    ENROLLED = "ENROLLED"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True)
class EnrollmentResult:
    """Hasil satu sesi enrolmen; tidak memuat citra maupun vektor."""

    siswa_id: str
    status: EnrollmentStatus
    model_version: str
    poses: tuple[Pose, ...]
    missing_poses: tuple[Pose, ...]
    jumlah_template: int
    frames_seen: int
    event_id: str | None = None
    payload: dict[str, object] | None = None
    retakes: int = 0
    weak_poses: tuple[Pose, ...] = ()
    """Pose yang acuannya masih lemah walau sudah direkam ulang."""

    @property
    def enrolled(self) -> bool:
        """True bila ketiga pose lengkap dan event ``ENROLLED`` terkirim."""

        return self.status is EnrollmentStatus.ENROLLED


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} harus berhingga")
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} harus >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{name} harus <= {maximum}")
    return number


def _validate_model_version(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("recognizer.model_version harus berupa teks tidak kosong")
    return value.strip()


def _parse_roster_entry(siswa_id: object, opt_in: object, consent: object) -> tuple[str, bool]:
    if not isinstance(siswa_id, str) or not siswa_id.strip():
        raise ValueError("entri roster harus memiliki siswa_id berupa teks tidak kosong")
    if not isinstance(opt_in, bool):
        raise ValueError(f"opt_in roster {siswa_id!r} harus boolean")
    if consent is not None and not isinstance(consent, str):
        raise ValueError(f"status_consent roster {siswa_id!r} harus berupa teks")
    consent_ok = consent is None or consent == "AKTIF"
    return siswa_id.strip(), bool(opt_in and consent_ok)


def _parse_roster_list(entries: Sequence[object]) -> dict[str, bool]:
    flags: dict[str, bool] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("setiap entri roster harus berupa mapping")
        siswa_id, allowed = _parse_roster_entry(
            entry.get("siswa_id"),
            entry.get("opt_in"),
            entry.get("status_consent"),
        )
        flags[siswa_id] = allowed
    return flags


def _parse_roster(roster: object) -> dict[str, bool]:
    """Ubah roster ConfigSync/fixture menjadi peta siswa_id -> boleh enrolmen."""

    if isinstance(roster, Mapping):
        for wrapper_key in ("siswa", "roster"):
            wrapped = roster.get(wrapper_key)
            if isinstance(wrapped, Sequence) and not isinstance(wrapped, (str, bytes)):
                return _parse_roster_list(wrapped)
        flags: dict[str, bool] = {}
        for siswa_id, item in roster.items():
            if not isinstance(siswa_id, str) or not siswa_id.strip():
                raise ValueError("siswa_id roster harus berupa teks tidak kosong")
            if isinstance(item, bool):
                flags[siswa_id.strip()] = item
            elif isinstance(item, Mapping):
                key, allowed = _parse_roster_entry(
                    siswa_id,
                    item.get("opt_in"),
                    item.get("status_consent"),
                )
                flags[key] = allowed
            else:
                raise ValueError(f"nilai roster {siswa_id!r} tidak valid")
        return flags
    if isinstance(roster, (str, bytes)) or not isinstance(roster, Sequence):
        raise ValueError("roster harus berupa daftar atau mapping siswa_id -> opt_in")
    return _parse_roster_list(roster)


def _parse_enroll_command(command: object) -> str:
    if not isinstance(command, Mapping):
        raise TypeError("perintah harus berupa mapping")
    command_type = command.get("type")
    if not isinstance(command_type, str) or not command_type.strip():
        raise ValueError("perintah harus memiliki type berupa teks")
    if command_type != COMMAND_ENROLL_START:
        raise ValueError(f"perintah bukan {COMMAND_ENROLL_START}: {command_type!r}")
    args = command.get("args")
    if not isinstance(args, Mapping):
        raise ValueError("perintah ENROLL_START harus memiliki args berupa mapping")
    siswa_id = args.get("siswa_id")
    if not isinstance(siswa_id, str) or not siswa_id.strip():
        raise ValueError("perintah ENROLL_START harus memuat siswa_id")
    return siswa_id.strip()


def _pose_for_quality(quality: CropQuality, tolerance: float) -> Pose | None:
    if not quality.eligible or quality.yaw_deg is None:
        return None
    yaw = quality.yaw_deg
    if not math.isfinite(yaw):
        return None
    distances = {pose: abs(yaw - POSE_TARGET_YAW_DEG[pose]) for pose in POSE_ORDER}
    best = min(POSE_ORDER, key=lambda pose: (distances[pose], POSE_ORDER.index(pose)))
    if distances[best] <= tolerance + 1e-9:
        return best
    return None


def _average(vectors: Sequence[np.ndarray]) -> np.ndarray:
    """Satu template per pose dari beberapa gambar, dinormalisasi L2."""

    mean = np.mean(np.stack(vectors), axis=0, dtype=np.float64)
    norm = float(np.linalg.norm(mean))
    if norm <= _EPS:
        raise ValueError("rata-rata embedding bernorma nol")
    return (mean / norm).astype(np.float32)


@dataclass(frozen=True)
class _Sample:
    vector: np.ndarray
    sharpness: float


@dataclass(frozen=True)
class _Reference:
    """Acuan satu pose; ``agreement`` adalah kemiripan rata-rata antargambar pembentuknya."""

    vector: np.ndarray
    agreement: float


def _choose(samples: Sequence[_Sample], keep: int) -> _Reference:
    """Buang gambar paling kabur, lalu rata-ratakan ``keep`` gambar yang paling mirip."""

    share = max(keep, math.ceil(_SHARP_SHARE * len(samples)))
    sharp = sorted(samples, key=lambda item: item.sharpness, reverse=True)[:share]
    vectors = np.stack([item.vector for item in sharp]).astype(np.float64)
    similar = vectors @ vectors.T
    best, agreement = list(range(keep)), -math.inf
    for row in similar:
        group = np.argsort(-row, kind="stable")[:keep]
        block = similar[np.ix_(group, group)]
        pairs = keep * (keep - 1)
        score = 1.0 if pairs == 0 else float((block.sum() - np.trace(block)) / pairs)
        if score > agreement:
            best, agreement = list(group), score
    return _Reference(_average([vectors[index] for index in best]), agreement)


class EnrollmentSession:
    """Satu sesi enrolmen untuk satu siswa; hanya menyimpan vektor di RAM."""

    def __init__(self, mode: EnrollmentMode, siswa_id: str) -> None:
        self._mode = mode
        self.siswa_id = siswa_id
        self.model_version = mode.model_version
        self._samples: dict[Pose, list[_Sample]] = {}
        self._references: dict[Pose, _Reference] = {}
        self._replaced: dict[Pose, _Reference] = {}
        self._last_sample_s: float | None = None
        self.retakes = 0
        self._frames_seen = 0
        self._result: EnrollmentResult | None = None
        self._closed = False

    @property
    def frames_seen(self) -> int:
        """Jumlah frame yang sudah dilihat sesi ini."""

        return self._frames_seen

    @property
    def captured_poses(self) -> tuple[Pose, ...]:
        """Pose yang sudah berhasil ditangkap, dalam urutan kanonik."""

        return tuple(pose for pose in POSE_ORDER if self._complete(pose))

    @property
    def missing_poses(self) -> tuple[Pose, ...]:
        """Pose yang belum berhasil ditangkap."""

        return tuple(pose for pose in POSE_ORDER if not self._complete(pose))

    def _complete(self, pose: Pose) -> bool:
        return pose in self._references or self._full(pose)

    def _full(self, pose: Pose) -> bool:
        return len(self._samples.get(pose, ())) >= self._mode.candidates_per_pose

    def progress(self, pose: Pose) -> float:
        """Bagian gambar yang sudah terkumpul untuk satu pose, 0..1."""

        if pose in self._references:
            return 1.0
        return min(1.0, len(self._samples.get(pose, ())) / self._mode.candidates_per_pose)

    @property
    def done(self) -> bool:
        """True bila sesi sudah selesai baik lengkap maupun tidak."""

        return self._closed

    @property
    def result(self) -> EnrollmentResult | None:
        """Hasil akhir sesi bila sudah selesai."""

        return self._result

    def _embed(self, aligned_crop: np.ndarray) -> np.ndarray:
        raw = self._mode.recognizer.embed([aligned_crop])
        array = np.asarray(raw, dtype=np.float64)
        if array.ndim == 2 and array.shape[0] == 1:
            vector = array[0]
        elif array.ndim == 1:
            vector = array
        else:
            raise ValueError("recognizer.embed harus mengembalikan matriks (1, d)")
        if vector.size == 0:
            raise ValueError("recognizer.embed mengembalikan vektor kosong")
        if not np.all(np.isfinite(vector)):
            raise ValueError("embedding mengandung nilai tidak berhingga")
        norm = float(np.linalg.norm(vector))
        if norm <= _EPS:
            raise ValueError("embedding bernorma nol")
        return (vector / norm).astype(np.float32)

    def _weak_poses(self, references: Mapping[Pose, _Reference]) -> tuple[Pose, ...]:
        """Pose yang acuannya tidak konsisten.

        Gambar satu pose harus saling dikenali pada ``tau_match``. Wajah depan berada di antara
        kiri dan kanan, jadi harus lebih mirip ke keduanya daripada kiri ke kanan.
        """

        weak = {pose for pose, item in references.items() if item.agreement < self._mode.tau_match}
        front, left, right = (references[pose].vector for pose in POSE_ORDER)
        # Selisih sekecil beda antargambar pada pose yang sama bukan tanda acuan lemah.
        spread = 1.0 - min(item.agreement for item in references.values())
        slack = max(0.0, spread) + 1e-6
        if min(float(front @ left), float(front @ right)) < float(left @ right) - slack:
            weak.add(Pose.FRONTAL)
        return tuple(pose for pose in POSE_ORDER if pose in weak)

    def _review(self) -> EnrollmentResult | None:
        """Pilih acuan tiap pose; rekam ulang yang lemah, atau selesaikan pendaftaran."""

        for pose, samples in self._samples.items():
            fresh = _choose(samples, self._mode.frames_per_pose)
            old = self._replaced.pop(pose, None)
            if old is not None:
                others = [self._references[other].vector for other in self._references]
                fresh = max(
                    (fresh, old),
                    key=lambda item: (
                        item.agreement >= self._mode.tau_match,
                        sum(float(item.vector @ vector) for vector in others),
                    ),
                )
            self._references[pose] = fresh
        self._samples.clear()
        weak = self._weak_poses(self._references)
        if weak and self.retakes < self._mode.max_retakes:
            self.retakes += 1
            for pose in weak:
                self._replaced[pose] = self._references.pop(pose)
            return None
        return self._finish_enrollment(weak)

    @property
    def repeating(self) -> tuple[Pose, ...]:
        """Pose yang sedang direkam ulang karena acuannya lemah."""

        return tuple(pose for pose in POSE_ORDER if pose in self._replaced)

    def _finish_enrollment(self, weak: tuple[Pose, ...]) -> EnrollmentResult:
        vectors = np.stack(
            [self._references[pose].vector for pose in POSE_ORDER],
            axis=0,
        ).astype(np.float32)
        self._mode.template_store.put(
            self.siswa_id,
            self.model_version,
            vectors,
        )
        payload: dict[str, object] = {
            "siswa_id": self.siswa_id,
            "model_version": self.model_version,
            "jumlah_template": int(vectors.shape[0]),
        }
        event_id = self._mode.emitter.emit(EVENT_ENROLLED, payload)
        result = EnrollmentResult(
            siswa_id=self.siswa_id,
            status=EnrollmentStatus.ENROLLED,
            model_version=self.model_version,
            poses=POSE_ORDER,
            missing_poses=(),
            jumlah_template=int(vectors.shape[0]),
            frames_seen=self._frames_seen,
            event_id=event_id,
            payload=dict(payload),
            retakes=self.retakes,
            weak_poses=weak,
        )
        # Vektor tidak perlu ditahan lagi di RAM setelah disimpan terenkripsi.
        self._clear()
        self._result = result
        self._closed = True
        return result

    def _clear(self) -> None:
        self._samples.clear()
        self._references.clear()
        self._replaced.clear()

    def process_frame(self, frame: Frame) -> EnrollmentResult | None:
        """Proses satu frame; kembalikan hasil hanya saat ketiga pose lengkap."""

        if self._closed:
            raise RuntimeError("sesi enrolmen sudah selesai")
        if not isinstance(frame, Frame):
            raise TypeError("frame harus berupa Frame")

        self._frames_seen += 1
        detections = self._mode.detector.detect(frame)
        if isinstance(detections, (str, bytes)) or not isinstance(detections, Sequence):
            raise TypeError("detector.detect harus mengembalikan urutan FaceBox")
        if len(detections) != 1:
            # Jangan menebak wajah ketika ada lebih dari satu orang di frame.
            return None
        box = detections[0]
        quality = self._mode.quality_gate.assess(frame, box)
        pose = _pose_for_quality(quality, self._mode.pose_tolerance_deg)
        if pose is None or self._complete(pose):
            return None
        now = parse_timestamp(frame.ts).timestamp()
        interval = self._mode.sample_interval_s
        # Jam yang mundur (sinkronisasi waktu) tidak boleh menghentikan perekaman.
        if self._last_sample_s is not None and 0 <= now - self._last_sample_s < interval:
            return None

        image, box = full_view(frame, box)
        context, _ = context_crop(image, box)
        raw_score = self._mode.pad.score([context])
        skor_pad = _require_number("skor_pad", raw_score, minimum=0.0, maximum=1.0)
        if skor_pad < self._mode.tau_pad:
            return None

        aligned = align_face(image, box.landmarks)
        sample = _Sample(self._embed(aligned), float(quality.sharpness))
        self._samples.setdefault(pose, []).append(sample)
        self._last_sample_s = now
        return None if self.missing_poses else self._review()

    def finish(self) -> EnrollmentResult:
        """Tutup sesi; sesi tidak lengkap tidak menyimpan template atau event."""

        if self._result is not None:
            return self._result
        captured = self.captured_poses
        missing = self.missing_poses
        self._clear()
        result = EnrollmentResult(
            siswa_id=self.siswa_id,
            status=EnrollmentStatus.INCOMPLETE,
            model_version=self.model_version,
            poses=captured,
            missing_poses=missing,
            jumlah_template=0,
            frames_seen=self._frames_seen,
        )
        self._result = result
        self._closed = True
        return result


class EnrollmentMode:
    """Pengendali perintah ``ENROLL_START`` dan sesi enrolmen tiga pose."""

    def __init__(
        self,
        *,
        roster: object,
        detector: FaceDetector,
        recognizer: Recognizer,
        pad: PresentationAttackDetector,
        template_store: TemplateStore,
        emitter: Emitter,
        quality_gate: QualityGate | None = None,
        tau_pad: object = DEFAULT_TAU_PAD,
        pose_tolerance_deg: object = DEFAULT_POSE_TOLERANCE_DEG,
        frames_per_pose: int = DEFAULT_FRAMES_PER_POSE,
        candidates_per_pose: int = DEFAULT_CANDIDATES_PER_POSE,
        sample_interval_s: float = DEFAULT_SAMPLE_INTERVAL_S,
        max_retakes: int = DEFAULT_MAX_RETAKES,
        tau_match: object = DEFAULT_TAU_MATCH,
    ) -> None:
        if not hasattr(detector, "detect") or not callable(detector.detect):
            raise TypeError("detector harus memiliki metode detect(frame)")
        if not hasattr(recognizer, "embed") or not callable(recognizer.embed):
            raise TypeError("recognizer harus memiliki metode embed()")
        self.model_version = _validate_model_version(getattr(recognizer, "model_version", None))
        if not hasattr(pad, "score") or not callable(pad.score):
            raise TypeError("pad harus memiliki metode score(crops)")
        if not hasattr(template_store, "put") or not callable(template_store.put):
            raise TypeError("template_store harus memiliki metode put()")
        if not hasattr(emitter, "emit") or not callable(emitter.emit):
            raise TypeError("emitter harus memiliki metode emit(type, payload)")
        if quality_gate is not None and not isinstance(quality_gate, QualityGate):
            raise TypeError("quality_gate harus berupa QualityGate atau None")

        self.roster = _parse_roster(roster)
        self.detector = detector
        self.recognizer = recognizer
        self.pad = pad
        self.template_store = template_store
        self.emitter = emitter
        self.quality_gate = quality_gate if quality_gate is not None else QualityGate()
        self.tau_pad = _require_number("tau_pad", tau_pad, minimum=0.0, maximum=1.0)
        self.pose_tolerance_deg = _require_number(
            "pose_tolerance_deg",
            pose_tolerance_deg,
            minimum=0.0,
        )
        if (
            isinstance(frames_per_pose, bool)
            or not isinstance(frames_per_pose, int)
            or frames_per_pose < 1
        ):
            raise ValueError("frames_per_pose harus bilangan bulat >= 1")
        if candidates_per_pose < frames_per_pose:
            raise ValueError("candidates_per_pose harus >= frames_per_pose")
        self.frames_per_pose = frames_per_pose
        self.candidates_per_pose = candidates_per_pose
        self.sample_interval_s = _require_number(
            "sample_interval_s", sample_interval_s, minimum=0.0
        )
        self.max_retakes = max_retakes
        self.tau_match = _require_number("tau_match", tau_match, minimum=0.0, maximum=1.0)

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, object],
        *,
        detector: FaceDetector,
        recognizer: Recognizer,
        pad: PresentationAttackDetector,
        template_store: TemplateStore,
        emitter: Emitter,
        quality_gate: QualityGate | None = None,
        tau_pad: object = None,
        pose_tolerance_deg: object = DEFAULT_POSE_TOLERANCE_DEG,
        frames_per_pose: int = DEFAULT_FRAMES_PER_POSE,
        candidates_per_pose: int = DEFAULT_CANDIDATES_PER_POSE,
        sample_interval_s: float = DEFAULT_SAMPLE_INTERVAL_S,
        max_retakes: int = DEFAULT_MAX_RETAKES,
    ) -> EnrollmentMode:
        """Buat mode enrolmen dari dokumen konfigurasi ConfigSync."""

        if not isinstance(config, Mapping):
            raise TypeError("config harus berupa mapping")
        roster = config.get("roster")
        if roster is None:
            raise ValueError("config tidak memuat roster")
        parameters = config.get("parameter")
        if parameters is not None and not isinstance(parameters, Mapping):
            raise TypeError("parameter config harus berupa mapping")
        param_map: Mapping[str, object] = parameters if isinstance(parameters, Mapping) else {}
        resolved_gate = quality_gate
        if resolved_gate is None:
            resolved_gate = QualityGate.from_parameters(param_map)
        resolved_tau = param_map.get("tau_pad", DEFAULT_TAU_PAD) if tau_pad is None else tau_pad
        return cls(
            roster=roster,
            detector=detector,
            recognizer=recognizer,
            pad=pad,
            template_store=template_store,
            emitter=emitter,
            quality_gate=resolved_gate,
            tau_pad=resolved_tau,
            pose_tolerance_deg=pose_tolerance_deg,
            frames_per_pose=frames_per_pose,
            candidates_per_pose=candidates_per_pose,
            sample_interval_s=sample_interval_s,
            max_retakes=max_retakes,
            tau_match=param_map.get("tau_match", DEFAULT_TAU_MATCH),
        )

    def is_eligible(self, siswa_id: str) -> bool:
        """True bila siswa ada di roster dan consent-nya AKTIF/opt-in."""

        if not isinstance(siswa_id, str) or not siswa_id.strip():
            return False
        return self.roster.get(siswa_id.strip(), False)

    def begin(self, command: Mapping[str, object]) -> EnrollmentSession:
        """Validasi perintah ``ENROLL_START`` dan buat sesi enrolmen."""

        siswa_id = _parse_enroll_command(command)
        if not self.is_eligible(siswa_id):
            raise EnrollmentConsentError(siswa_id)
        return EnrollmentSession(self, siswa_id)

    def enroll(
        self,
        command: Mapping[str, object],
        frames: FrameSource | Iterable[Frame],
    ) -> EnrollmentResult:
        """Jalankan perintah sampai tiga pose lengkap atau frame habis."""

        session = self.begin(command)
        iterator: Iterable[Frame]
        frames_method = getattr(frames, "frames", None)
        iterator = frames_method() if callable(frames_method) else frames
        for frame in iterator:
            result = session.process_frame(frame)
            if result is not None:
                return result
        return session.finish()


__all__ = [
    "COMMAND_ENROLL_START",
    "DEFAULT_POSE_TOLERANCE_DEG",
    "DEFAULT_TAU_PAD",
    "EVENT_ENROLLED",
    "POSE_ORDER",
    "POSE_TARGET_YAW_DEG",
    "TARGET_YAW_DEG",
    "EnrollmentConsentError",
    "EnrollmentError",
    "EnrollmentMode",
    "EnrollmentResult",
    "EnrollmentSession",
    "EnrollmentStatus",
    "Pose",
]
