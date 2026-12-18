"""Mode enrolmen tiga pose wajah siswa.

Pemilik: SC — SC-11.
Rujukan: SSOT §5.2, §8.4, §8.5, §8.7, §9.1, §13, §14.2 (TC-02, TC-36).

Modul ini menangani perintah ``ENROLL_START {siswa_id}`` dari ConfigSync.
Selama sesi enrolmen, node menangkap satu crop terbaik untuk setiap pose:

- frontal (yaw 0°),
- yaw kiri (−15°),
- yaw kanan (+15°).

Setiap pose harus lolos QualityGate (lebar wajah, yaw/pitch, ketajaman) dan
PAD (skor rata-rata >= ``tau_pad``). Setelah ketiga pose terkumpul, node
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

from ..interfaces import (
    Emitter,
    FaceBox,
    FaceDetector,
    Frame,
    FrameSource,
    PresentationAttackDetector,
    Recognizer,
    TemplateStore,
)
from ..vision.quality import CropQuality, QualityGate
from ..vision.recognize import align_face

DEFAULT_TAU_PAD = 0.70
DEFAULT_POSE_TOLERANCE_DEG = 5.0
TARGET_YAW_DEG = 15.0
EVENT_ENROLLED = "ENROLLED"
COMMAND_ENROLL_START = "ENROLL_START"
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


def _extract_crop_and_landmarks(
    image: np.ndarray,
    box: FaceBox,
) -> tuple[np.ndarray, tuple[tuple[float, float], ...]]:
    """Ambil crop mentah dan landmark relatif di RAM untuk satu kotak layak."""

    height, width = image.shape[:2]
    x1 = max(0, int(math.floor(float(box.x))))
    y1 = max(0, int(math.floor(float(box.y))))
    x2 = min(width, int(math.ceil(float(box.x) + float(box.w))))
    y2 = min(height, int(math.ceil(float(box.y) + float(box.h))))
    if x2 <= x1 or y2 <= y1:
        raise ValueError("crop wajah kosong")
    crop = image[y1:y2, x1:x2].copy()
    relative: list[tuple[float, float]] = []
    for point in box.landmarks:
        coords = point.tolist() if isinstance(point, np.ndarray) else point
        if isinstance(coords, (str, bytes)) or not isinstance(coords, Sequence) or len(coords) != 2:
            raise ValueError("landmark wajah harus berupa lima titik [x, y]")
        relative.append((float(coords[0]) - x1, float(coords[1]) - y1))
    return crop, tuple(relative)


class EnrollmentSession:
    """Satu sesi enrolmen untuk satu siswa; hanya menyimpan vektor di RAM."""

    def __init__(self, mode: EnrollmentMode, siswa_id: str) -> None:
        self._mode = mode
        self.siswa_id = siswa_id
        self.model_version = mode.model_version
        self._vectors: dict[Pose, np.ndarray] = {}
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

        return tuple(pose for pose in POSE_ORDER if pose in self._vectors)

    @property
    def missing_poses(self) -> tuple[Pose, ...]:
        """Pose yang belum berhasil ditangkap."""

        return tuple(pose for pose in POSE_ORDER if pose not in self._vectors)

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

    def _finish_enrollment(self) -> EnrollmentResult:
        vectors = np.stack(
            [self._vectors[pose] for pose in POSE_ORDER],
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
        )
        # Vektor tidak perlu ditahan lagi di RAM setelah disimpan terenkripsi.
        self._vectors.clear()
        self._result = result
        self._closed = True
        return result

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
        quality = self._mode.quality_gate.assess(frame.image, box)
        pose = _pose_for_quality(quality, self._mode.pose_tolerance_deg)
        if pose is None or pose in self._vectors:
            return None

        crop, landmarks = _extract_crop_and_landmarks(frame.image, box)
        raw_score = self._mode.pad.score([crop])
        skor_pad = _require_number("skor_pad", raw_score, minimum=0.0, maximum=1.0)
        if skor_pad < self._mode.tau_pad:
            return None

        aligned = align_face(crop, landmarks)
        self._vectors[pose] = self._embed(aligned)
        if len(self._vectors) == len(POSE_ORDER):
            return self._finish_enrollment()
        return None

    def finish(self) -> EnrollmentResult:
        """Tutup sesi; sesi tidak lengkap tidak menyimpan template atau event."""

        if self._result is not None:
            return self._result
        captured = self.captured_poses
        missing = self.missing_poses
        self._vectors.clear()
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
