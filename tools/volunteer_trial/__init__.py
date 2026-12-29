"""Uji relawan SC-02: satu klip terenkripsi per lintasan, dilabeli operator.

Rujukan: SSOT §15.1, §17; docs/sc02/README.md. Rekaman hanya untuk orang dewasa yang sudah
menandatangani persetujuan. Klip ditulis terenkripsi di luar repo; tidak ada gambar polos di disk.
Label berasal dari operator, bukan dari hasil pengenalan, supaya sistem tidak menilai dirinya.
"""

from __future__ import annotations

import io
import json
import os
import struct
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Final

import cv2
import numpy as np
from classgate_common.timeutil import parse_timestamp
from classgate_node.enroll import EnrollmentMode, EnrollmentSession
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.models import VisionModels
from classgate_node.vision.quality import QualityGate
from classgate_node.vision.tracker import ByteTracker, GateLine

from tools.face_trial import DIRECTIONS, POSE_HINTS, CachedDetector, MemoryTemplates, Sight
from tools.sc02 import (
    MIN_LINTASAN_KELUAR,
    MIN_LINTASAN_MASUK,
    EncryptedWriter,
    Sc02Error,
    decrypt_stream,
)

ENROLL: Final = "daftar"
ENTER: Final = "masuk"
LEAVE: Final = "keluar"
ATTACKS: Final = {"foto cetak": "foto_cetak", "layar HP": "layar_ponsel"}
KINDS: Final = (ENTER, LEAVE, *ATTACKS)
VARIATIONS: Final = (
    "jalan biasa",
    "jalan cepat",
    "menunduk",
    "membawa tas",
    "kacamata",
    "masker",
    "berdua",
)
PAIR: Final = "berdua"
SIZE: Final = (1280, 720)
JPEG_QUALITY: Final = 95
GONE_S: Final = 2.0
BREAK_S: Final = 1.0
PASSAGE_LIMIT_S: Final = 15.0
ENROLL_LIMIT_S: Final = 60.0
MIN_FACE_PX: Final = 80


class TrialError(ValueError):
    """Permintaan operator yang tidak bisa dijalankan; pesannya aman ditampilkan."""


@dataclass(frozen=True)
class Person:
    """Satu relawan; nama asli hanya ada di formulir kertas."""

    kode: str
    terdaftar: bool
    hijab: bool = False
    kacamata: bool = False
    tim: bool = False
    boleh_tampil: bool = False


@dataclass(frozen=True)
class Clip:
    """Satu klip dan labelnya."""

    berkas: str
    mulai: str
    selesai: str
    jenis: str
    orang: tuple[str, ...]
    variasi: str
    garis: float
    arah: str
    gambar: int
    wajah: int
    lebar_maks: int
    melewati_garis: bool


def gate_points(fraction: float, direction: str) -> tuple[tuple[float, float], tuple[float, float]]:
    """Garis pintu pada gambar 1280x720."""

    width, height = SIZE
    if direction in ("turun", "naik"):
        return (0.0, height * fraction), (float(width), height * fraction)
    return (width * fraction, 0.0), (width * fraction, float(height))


def placement(fraction: float, direction: str) -> dict[str, object]:
    width, height = SIZE
    return {
        "versi": 1,
        "roi": [[0, 0], [width, 0], [width, height], [0, height]],
        "gate_line": [list(point) for point in gate_points(fraction, direction)],
        "arah_masuk": DIRECTIONS[direction],
        "masker": [],
    }


# --- klip terenkripsi ---------------------------------------------------------


class ClipWriter:
    """Tulis gambar (JPEG mutu tinggi) langsung ke wadah AES-256-GCM."""

    def __init__(self, target: Path, key: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        self.target = target
        self._part = target.with_name(target.name + ".part")
        self._sink = self._part.open("wb")
        self._writer = EncryptedWriter(self._sink, key)
        self.count = 0

    def add(self, frame: Frame) -> Frame:
        """Simpan gambar dan kembalikan persis seperti yang nanti diputar ulang."""

        image = frame.full if frame.full is not None else frame.image
        ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            raise TrialError("gambar tidak dapat disandikan")
        head = json.dumps(
            {"ts": frame.ts, "index": frame.index, "dropped": frame.dropped_before}
        ).encode()
        blob = data.tobytes()
        self._writer.write(struct.pack(">II", len(head), len(blob)) + head + blob)
        self.count += 1
        return _frame(json.loads(head), blob)

    def close(self) -> None:
        self._writer.finish()
        self._sink.close()
        os.replace(self._part, self.target)

    def discard(self) -> None:
        self._sink.close()
        self._part.unlink(missing_ok=True)


def _frame(head: dict[str, object], blob: bytes) -> Frame:
    image = cv2.imdecode(np.frombuffer(blob, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise Sc02Error("gambar dalam klip rusak")
    small = image
    if (image.shape[1], image.shape[0]) != SIZE:
        small = cv2.resize(image, SIZE, interpolation=cv2.INTER_AREA)
    return Frame(
        image=small,
        ts=str(head["ts"]),
        index=int(str(head["index"])),
        dropped_before=int(str(head["dropped"])),
        full=image if image.shape[1] > SIZE[0] else None,
    )


def read_clip(path: Path, key: bytes) -> Iterator[Frame]:
    """Putar ulang satu klip; isi terbuka hanya di RAM."""

    plain = io.BytesIO()
    with path.open("rb") as source:
        decrypt_stream(source, plain, key)
    data = plain.getbuffer()
    offset = 0
    while offset < len(data):
        head_size, blob_size = struct.unpack_from(">II", data, offset)
        offset += 8
        head = json.loads(bytes(data[offset : offset + head_size]))
        offset += head_size
        yield _frame(head, bytes(data[offset : offset + blob_size]))
        offset += blob_size


# --- penyimpanan ----------------------------------------------------------------


class Store:
    """Daftar relawan dan klip di satu folder di luar repo."""

    def __init__(self, root: Path, key: bytes) -> None:
        self.root, self.key = root, key
        # Sisa program yang terhenti di tengah rekaman; tidak punya label, jadi tidak berguna.
        for leftover in (root / "klip").glob("*.part"):
            leftover.unlink()
        self.people: dict[str, Person] = {}
        self.clips: list[Clip] = []
        self._index = root / "data.json"
        if self._index.exists():
            data = json.loads(self._index.read_text(encoding="utf-8"))
            self.people = {item["kode"]: Person(**item) for item in data["relawan"]}
            self.clips = [Clip(**{**item, "orang": tuple(item["orang"])}) for item in data["klip"]]

    def _save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = {
            "versi": 1,
            "relawan": [asdict(person) for person in self.people.values()],
            "klip": [asdict(clip) for clip in self.clips],
        }
        part = self._index.with_name(self._index.name + ".part")
        part.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(part, self._index)

    def next_code(self) -> str:
        used = {int(code[1:]) for code in self.people}
        return f"R{next(number for number in range(1, 100) if number not in used):02d}"

    def add_person(self, *, signed: bool, **traits: bool) -> Person:
        """Relawan baru; tanpa formulir bertanda tangan tidak ada yang direkam."""

        if not signed:
            raise TrialError("Formulir persetujuan harus ditandatangani dulu.")
        person = Person(kode=self.next_code(), **traits)
        self.people[person.kode] = person
        self._save()
        return person

    def set_consent(self, code: str, *, signed: bool, tim: bool, boleh_tampil: bool) -> None:
        """Perbarui izin B dan C sesuai formulir; peran terdaftar tidak boleh berubah."""

        if code not in self.people:
            raise TrialError("Pilih relawan dulu.")
        if not signed:
            raise TrialError("Formulir persetujuan harus ditandatangani dulu.")
        self.people[code] = replace(self.people[code], tim=tim, boleh_tampil=boleh_tampil)
        self._save()

    def path(self, clip: Clip) -> Path:
        return self.root / "klip" / clip.berkas

    def new_path(self, people: Sequence[str], kind: str) -> Path:
        stem = f"{'+'.join(people)}-{kind.replace(' ', '_')}"
        numbers = [
            int(clip.berkas.removesuffix(".cgv").rsplit("-", 1)[1])
            for clip in self.clips
            if clip.berkas.startswith(stem + "-")
        ]
        return self.root / "klip" / f"{stem}-{max(numbers, default=0) + 1:03d}.cgv"

    def add_clip(self, clip: Clip) -> None:
        if clip.jenis == ENROLL:
            # Pendaftaran baru menggantikan yang lama, seperti di node.
            for old in [c for c in self.clips if c.jenis == ENROLL and c.orang == clip.orang]:
                self._drop(old)
        self.clips.append(clip)
        self._save()

    def _drop(self, clip: Clip) -> None:
        self.path(clip).unlink(missing_ok=True)
        self.clips.remove(clip)

    def remove_last(self) -> Clip | None:
        if not self.clips:
            return None
        clip = self.clips[-1]
        self._drop(clip)
        self._save()
        return clip

    def withdraw(self, code: str) -> int:
        """Relawan mundur: hapus dia dan semua klip yang memuatnya."""

        mine = [clip for clip in self.clips if code in clip.orang]
        for clip in mine:
            self._drop(clip)
        (self.root / "bukti" / f"{code}.jpg").unlink(missing_ok=True)
        self.people.pop(code, None)
        self._save()
        return len(mine)

    def count(self, code: str, *kinds: str) -> int:
        return sum(clip.jenis in kinds and code in clip.orang for clip in self.clips)

    def enrolled(self, code: str) -> bool:
        return self.count(code, ENROLL) > 0


# --- perekaman ------------------------------------------------------------------


@dataclass
class _Recording:
    kind: str
    people: tuple[str, ...]
    variation: str
    writer: ClipWriter
    started: float
    last_frame: float
    first_ts: str = ""
    last_ts: str = ""
    faces: int = 0
    widest: float = 0.0
    last_face: float | None = None
    boxes: list[tuple[str, int, list[FaceBox]]] = field(default_factory=list)


class _NoEvents:
    def emit(self, type: str, payload: dict[str, object]) -> str:
        return "uji"


class VolunteerTrial:
    """Alur operator: pilih relawan, daftarkan wajah, lalu rekam tiap lintasan."""

    live = False

    def __init__(self, models: VisionModels, store: Store) -> None:
        self.models, self.store = models, store
        self.detector = CachedDetector(models.detector)
        self.gate = QualityGate()
        self.line_fraction = 0.55
        self.direction = "turun"
        self.message = "Tambah atau pilih relawan."
        self.good = False
        self._session: EnrollmentSession | None = None
        self._recording: _Recording | None = None

    @property
    def enrolling(self) -> bool:
        return self._session is not None

    @property
    def recording(self) -> bool:
        return self._recording is not None

    def gate_line(self) -> tuple[tuple[float, float], tuple[float, float]]:
        return gate_points(self.line_fraction, self.direction)

    def set_line(self, fraction: float, direction: str) -> None:
        if direction not in DIRECTIONS:
            raise TrialError("Arah tidak dikenal.")
        if self.recording:
            raise TrialError("Selesaikan rekaman ini dulu.")
        self.line_fraction = min(0.9, max(0.1, fraction))
        self.direction = direction

    def _person(self, code: str) -> Person:
        if code not in self.store.people:
            raise TrialError("Pilih relawan dulu.")
        return self.store.people[code]

    def _open(self, kind: str, people: tuple[str, ...], variation: str, now: float) -> None:
        if self.recording:
            raise TrialError("Rekaman lain masih berjalan.")
        writer = ClipWriter(self.store.new_path(people, kind), self.store.key)
        self._recording = _Recording(kind, people, variation, writer, now, now)
        self.good = False

    def start_enrollment(self, code: str, now: float) -> None:
        """Rekam tiga pose; template dihitung ulang dari klip saat laporan dibuat."""

        if not self._person(code).terdaftar:
            raise TrialError(f"{code} sengaja tidak didaftarkan.")
        self._open(ENROLL, (code,), "-", now)
        mode = EnrollmentMode(
            roster=[{"siswa_id": code, "opt_in": True}],
            detector=self.detector,
            recognizer=self.models.recognizer,
            pad=self.models.pad,
            template_store=MemoryTemplates(),  # type: ignore[arg-type]
            emitter=_NoEvents(),
        )
        self._session = mode.begin({"type": "ENROLL_START", "args": {"siswa_id": code}})

    def start_passage(
        self, kind: str, code: str, variation: str, now: float, partner: str = ""
    ) -> None:
        if kind not in KINDS or variation not in VARIATIONS:
            raise TrialError("Jenis atau variasi lintasan tidak dikenal.")
        people = (code,)
        if variation == PAIR and kind not in ATTACKS:
            if partner == code or partner not in self.store.people:
                raise TrialError("Untuk 'berdua', pilih relawan kedua yang berbeda.")
            people = tuple(sorted((code, partner)))
        for item in people:
            if self._person(item).terdaftar and not self.store.enrolled(item):
                raise TrialError(f"Daftarkan wajah {item} dulu.")
        if kind in ATTACKS and not self._person(code).tim:
            raise TrialError("Foto palsu hanya memakai wajah anggota tim yang setuju.")
        self._open(kind, people, variation, now)
        self.message = "Merekam. Silakan berjalan."

    def feed(self, frame: Frame, now: float) -> Sight:
        """Proses satu gambar kamera."""

        recording = self._recording
        if recording is not None:
            try:
                frame = self._record(recording, frame, now)
            except (OSError, TrialError) as exc:
                self._abort(f"Klip gagal disimpan ({type(exc).__name__}). Ulangi.")
        boxes = self.detector.detect(frame)
        sight = Sight(boxes=boxes, message=self.message, good=self.good)
        if boxes:
            sight.quality = self.gate.assess(frame, max(boxes, key=lambda box: box.w))
        return sight

    def _record(self, recording: _Recording, frame: Frame, now: float) -> Frame:
        if recording.writer.count and now - recording.last_frame > BREAK_S:
            # Klip yang bolong akan terhitung sebagai kegagalan pengenalan, padahal jaringannya.
            self._abort("Kamera sempat terputus, rekaman dibuang. Ulangi.")
            return frame
        if parse_timestamp(frame.ts) < parse_timestamp(recording.last_ts or frame.ts):
            self._abort("Jam komputer berubah, rekaman dibuang. Ulangi.")
            return frame
        recording.last_frame = now
        boxes = self.detector.detect(frame)
        if recording.kind == ENROLL and len(boxes) != 1:
            # Pendaftaran mengabaikan gambar ini juga, jadi tidak perlu disimpan.
            self.message = "Harus tepat satu wajah di gambar."
            if now - recording.started >= ENROLL_LIMIT_S:
                self._abort("Pendaftaran belum lengkap. Ulangi.")
            return frame
        frame = recording.writer.add(frame)
        self.detector.forget()
        boxes = self.detector.detect(frame)
        recording.first_ts = recording.first_ts or frame.ts
        recording.last_ts = frame.ts
        recording.boxes.append((frame.ts, frame.index, boxes))
        if boxes:
            recording.last_face = now
            recording.faces += 1
            widest = max(self.gate.assess(frame, box).width_px for box in boxes)
            recording.widest = max(recording.widest, widest)
        if self._session is not None:
            self._enroll(self._session, recording, frame, now)
        else:
            gone = recording.last_face is not None and now - recording.last_face >= GONE_S
            if gone or now - recording.started >= PASSAGE_LIMIT_S:
                self._save(recording)
        return frame

    def _enroll(
        self, session: EnrollmentSession, recording: _Recording, frame: Frame, now: float
    ) -> None:
        result = session.process_frame(frame)
        if result is not None:
            weak = " Hasilnya lemah, sebaiknya diulang." if result.weak_poses else ""
            self._save(recording)
            self.message += weak
            self.good = not weak
            return
        if now - recording.started >= ENROLL_LIMIT_S:
            self._abort("Pendaftaran belum lengkap. Ulangi.")
            return
        pose = session.missing_poses[0]
        again = "Hasilnya kurang bagus, ulangi: " if session.repeating else ""
        self.message = f"{again}{POSE_HINTS[pose]} ({session.progress(pose):.0%})"

    def stop(self) -> None:
        """Operator menyudahi rekaman; pendaftaran yang belum lengkap dibuang."""

        if self._recording is None:
            return
        if self._session is not None or not self._recording.writer.count:
            self._abort("Rekaman dibatalkan.")
        else:
            self._save(self._recording)

    def discard(self) -> None:
        """Buang rekaman yang sedang berjalan, misalnya saat jendela ditutup."""

        self._abort("Rekaman dibuang.")

    def _abort(self, message: str) -> None:
        if self._recording is not None:
            self._recording.writer.discard()
        self._recording = self._session = None
        self.message, self.good = message, False

    def _save(self, recording: _Recording) -> None:
        recording.writer.close()
        crossed = self._crossed(recording)
        clip = Clip(
            berkas=recording.writer.target.name,
            mulai=recording.first_ts,
            selesai=recording.last_ts,
            jenis=recording.kind,
            orang=recording.people,
            variasi=recording.variation,
            garis=self.line_fraction,
            arah=self.direction,
            gambar=recording.writer.count,
            wajah=recording.faces,
            lebar_maks=round(recording.widest),
            melewati_garis=crossed,
        )
        self.store.add_clip(clip)
        self._recording = self._session = None
        self.message, self.good = self._summary(clip)

    def _summary(self, clip: Clip) -> tuple[str, bool]:
        who = " dan ".join(clip.orang)
        if clip.jenis == ENROLL:
            return f"Wajah {who} tersimpan.", True
        code = clip.orang[0]
        targets = {ENTER: MIN_LINTASAN_MASUK, LEAVE: MIN_LINTASAN_KELUAR}
        total = f"/{targets[clip.jenis]}" if clip.jenis in targets else ""
        text = f"{who} {clip.jenis} {self.store.count(code, clip.jenis)}{total} tersimpan"
        if clip.jenis == ENTER:
            if not clip.wajah or clip.lebar_maks < MIN_FACE_PX:
                return f"{text}, tetapi wajah terlalu kecil atau tidak terlihat.", False
            if not clip.melewati_garis:
                return f"{text}, tetapi wajah tidak melewati garis biru.", False
        return f"{text}.", True

    def _crossed(self, recording: _Recording) -> bool:
        """Periksa cepat apakah ada wajah yang melewati garis ke arah masuk."""

        line = GateLine.from_profile(placement(self.line_fraction, self.direction))
        tracker = ByteTracker()
        for ts, index, boxes in recording.boxes:
            for track in tracker.update(boxes, ts=ts):
                if line.update(track, frame_index=index) is not None:
                    return True
        return False


def duration_s(clip: Clip) -> float:
    return (parse_timestamp(clip.selesai) - parse_timestamp(clip.mulai)).total_seconds()
