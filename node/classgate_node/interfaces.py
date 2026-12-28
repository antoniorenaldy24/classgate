"""Antarmuka Python node ClassGate (SSOT §8.5).

Pemilik: SC (visi) dan ST (penyimpanan/sinkronisasi).
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class Frame:
    """Satu frame kamera; hanya berada di RAM."""

    image: np.ndarray
    ts: str
    index: int
    dropped_before: int
    late: bool = False
    """Gambar terlambat terus-menerus; sumber akan menyambung ulang."""
    full: np.ndarray | None = None
    """Gambar asli kamera bila ``image`` hasil pengecilan; dipakai memotong wajah."""


@dataclass(frozen=True)
class FaceBox:
    """Kotak wajah dan lima titik landmark."""

    x: float
    y: float
    w: float
    h: float
    score: float
    landmarks: tuple[tuple[float, float], ...]


class FrameSource(Protocol):
    """Sumber frame RTSP, berkas video, atau webcam."""

    def frames(self) -> Iterator[Frame]: ...

    def healthy(self) -> bool: ...


class FaceDetector(Protocol):
    """Detektor wajah pada satu frame."""

    def detect(self, frame: Frame) -> list[FaceBox]: ...


class Recognizer(Protocol):
    """Embedder wajah dengan model yang versinya ikut dicatat."""

    model_version: str

    def embed(self, aligned_crops: Sequence[np.ndarray]) -> np.ndarray: ...


class PresentationAttackDetector(Protocol):
    """Skor keaslian wajah 0..1; makin tinggi makin asli."""

    # crops: potongan 2,7 kali kotak wajah (vision.quality.context_crop), bukan wajah rapat.
    def score(self, crops: Sequence[np.ndarray]) -> float: ...


class TemplateStore(Protocol):
    """Penyimpanan template wajah terenkripsi di node."""

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]: ...

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None: ...

    def delete(self, siswa_id: str, alasan: str) -> None: ...


class Emitter(Protocol):
    """Pembuat event bertanda tangan; mengembalikan event_id."""

    def emit(self, type: str, payload: dict) -> str: ...


class Indicator(Protocol):
    """Kontrol lampu indikator; tidak boleh melempar galat."""

    def show(self, color: str, ms: int = 1500) -> None: ...


class RuntimeContext(Protocol):
    """Konteks runtime yang berasal dari ConfigSync."""

    def active_session(self, ts: str) -> dict | None: ...

    def param(self, key: str) -> float | int | str: ...

    def placement_profile(self) -> dict: ...
