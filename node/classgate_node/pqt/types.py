"""Tipe data dan validasi dasar untuk PQT (SC-13).

Modul ini berisi enum skenario, definisi skenario C300 Bab 4.4, serta
observasi lintasan dan percobaan PAD. Semua nilai hanyalah ringkasan angka
dan label pseudonim; tidak ada citra yang disimpan atau ditulis ke disk.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from classgate_common.timeutil import format_timestamp, parse_timestamp

from ..vision.decide import DecisionKind, TrackDecision

COMMAND_PQT_START = "PQT_START"
COMMAND_PQT_STOP = "PQT_STOP"

MIN_S1_TRACKS = 30
MIN_S7_ATTACKS = 40
MIN_CAPTURE_S1 = 0.90
MIN_FACE_WIDTH_P10_PX = 80.0
MIN_CAPTURE_S2 = 0.85
MIN_CAPTURE_S3 = 0.85
MIN_CAPTURE_S5_KACAMATA_JILBAB = 0.85
MAX_S6_DIFF = 0.10
MAX_S7_APCER = 0.05
MAX_S7_BPCER = 0.05

S5_CONDITIONS = ("kacamata", "jilbab", "masker")
S6_TIMES = ("pagi", "siang")
S7_MEDIA = ("foto_cetak", "layar_ponsel")

RECORDED_DECISIONS = frozenset({"DETECTED", "T1_QUALITY", "PAD_REJECT", "UNMATCHED"})
CAPTURED_DECISIONS = frozenset({"DETECTED", "PAD_REJECT", "UNMATCHED"})
DECISION_VALUES = RECORDED_DECISIONS | frozenset({"IGNORED", "TIDAK_ADA"})

CONDITION_ALIASES: dict[str, str] = {
    "kacamata": "kacamata",
    "glasses": "kacamata",
    "eyewear": "kacamata",
    "jilbab": "jilbab",
    "hijab": "jilbab",
    "masker": "masker",
    "mask": "masker",
    "pagi": "pagi",
    "morning": "pagi",
    "siang": "siang",
    "noon": "siang",
    "backlight": "siang",
}

PAD_JENIS_ALIASES: dict[str, str] = {
    "bona_fide": "bona_fide",
    "bonafide": "bona_fide",
    "bona-fide": "bona_fide",
    "asli": "bona_fide",
    "genuine": "bona_fide",
    "attack": "attack",
    "serangan": "attack",
    "palsu": "attack",
    "spoof": "attack",
}

PAD_MEDIA_ALIASES: dict[str, str] = {
    "foto_cetak": "foto_cetak",
    "foto": "foto_cetak",
    "printed_photo": "foto_cetak",
    "layar_ponsel": "layar_ponsel",
    "ponsel": "layar_ponsel",
    "phone_screen": "layar_ponsel",
    "screen": "layar_ponsel",
}


class PqtError(ValueError):
    """Data, perintah, atau konfigurasi PQT tidak valid."""


class Scenario(StrEnum):
    """Skenario Placement Qualification Test C300 Bab 4.4."""

    S1 = "S1"
    S2 = "S2"
    S3 = "S3"
    S4 = "S4"
    S5 = "S5"
    S6 = "S6"
    S7 = "S7"


SCENARIO_ORDER: tuple[Scenario, ...] = (
    Scenario.S1,
    Scenario.S2,
    Scenario.S3,
    Scenario.S4,
    Scenario.S5,
    Scenario.S6,
    Scenario.S7,
)


@dataclass(frozen=True)
class ScenarioDefinition:
    """Ringkasan isi, metrik, dan kriteria lulus satu skenario PQT."""

    kode: Scenario
    nama: str
    isi: str
    metrik: str
    kriteria: str
    wajib_kunci: bool


SCENARIO_DEFINITIONS: Mapping[Scenario, ScenarioDefinition] = MappingProxyType(
    {
        Scenario.S1: ScenarioDefinition(
            kode=Scenario.S1,
            nama="Masuk normal satu per satu",
            isi="Masuk normal satu per satu (>= 30 lintasan) + keluar normal",
            metrik="capture_rate, lebar_wajah_p10_px, latensi_keputusan_s, catat_saat_keluar",
            kriteria="capture_rate >= 0.90; lebar_wajah_p10_px >= 80; catat_saat_keluar == 0",
            wajib_kunci=True,
        ),
        Scenario.S2: ScenarioDefinition(
            kode=Scenario.S2,
            nama="Masuk berdua/bergerombol saat bel",
            isi="Masuk berdua/bergerombol saat bel",
            metrik="capture_rate, salah_identitas",
            kriteria="capture_rate >= 0.85; salah_identitas == 0",
            wajib_kunci=True,
        ),
        Scenario.S3: ScenarioDefinition(
            kode=Scenario.S3,
            nama="Berjalan cepat",
            isi="Berjalan cepat",
            metrik="capture_rate",
            kriteria="capture_rate >= 0.85",
            wajib_kunci=False,
        ),
        Scenario.S4: ScenarioDefinition(
            kode=Scenario.S4,
            nama="Menunduk/melihat ponsel",
            isi="Menunduk/melihat ponsel",
            metrik="proporsi_t1, salah_identitas",
            kriteria="salah_identitas == 0",
            wajib_kunci=False,
        ),
        Scenario.S5: ScenarioDefinition(
            kode=Scenario.S5,
            nama="Kacamata, jilbab, masker",
            isi="Kacamata, jilbab, masker",
            metrik="capture_per_kondisi",
            kriteria="capture kacamata >= 0.85; capture jilbab >= 0.85; masker boleh T1",
            wajib_kunci=False,
        ),
        Scenario.S6: ScenarioDefinition(
            kode=Scenario.S6,
            nama="Cahaya pagi vs siang (backlight)",
            isi="Cahaya pagi vs siang (backlight)",
            metrik="capture_pagi, capture_siang, selisih_poin_persen",
            kriteria="selisih capture pagi-siang <= 10 poin persen",
            wajib_kunci=False,
        ),
        Scenario.S7: ScenarioDefinition(
            kode=Scenario.S7,
            nama="Serangan foto cetak + layar ponsel",
            isi="Serangan foto cetak + layar ponsel (>= 40 percobaan)",
            metrik="apcer, bpcer, media_serangan",
            kriteria="jumlah serangan >= 40; APCER <= 0.05; BPCER <= 0.05",
            wajib_kunci=True,
        ),
    }
)


def _require_bool(name: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise PqtError(f"{name} harus boolean")
    return value


def _require_number(
    name: str,
    value: object,
    *,
    minimum: float | None = None,
    positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PqtError(f"{name} harus berupa angka")
    number = float(value)
    if not math.isfinite(number):
        raise PqtError(f"{name} harus berhingga")
    if positive and number <= 0.0:
        raise PqtError(f"{name} harus > 0")
    if minimum is not None and number < minimum:
        raise PqtError(f"{name} harus >= {minimum}")
    return number


def _normalize_timestamp(value: object, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PqtError(f"{name} harus berupa teks ISO 8601")
    try:
        parsed = parse_timestamp(value.strip())
    except ValueError as exc:
        raise PqtError(f"{name} tidak valid: {value!r}") from exc
    return format_timestamp(parsed)


def normalize_scenario(value: object) -> Scenario:
    """Normalisasi kode skenario menjadi :class:`Scenario`."""

    if isinstance(value, Scenario):
        return value
    if not isinstance(value, str) or not value.strip():
        raise PqtError("skenario harus berupa kode S1..S7")
    try:
        return Scenario(value.strip().upper())
    except ValueError as exc:
        raise PqtError(f"skenario tidak dikenal: {value!r} (pilih S1..S7)") from exc


def _normalize_condition(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise PqtError("kondisi harus berupa teks tidak kosong atau None")
    key = "_".join(value.strip().lower().replace("-", "_").split())
    return CONDITION_ALIASES.get(key, key)


@dataclass(frozen=True)
class TrackObservation:
    """Ringkasan satu lintasan pada satu skenario PQT.

    ``tercapai`` berarti lintasan menghasilkan crop layak (bukan T1/kualitas
    gagal). ``keputusan`` mengikuti nama :class:`DecisionKind`; untuk lintasan
    keluar yang tidak diputuskan nilainya ``None``. ``dicatat`` dapat diisi
    eksplisit untuk menandai pencatatan lintasan keluar; bila ``None`` maka
    dihitung dari ``keputusan`` yang termasuk keputusan tercatat.
    """

    tercapai: bool
    waktu: str | None = None
    track_id: int | str | None = None
    arah: str = "masuk"
    lebar_wajah_px: float | None = None
    latensi_keputusan_s: float | None = None
    kondisi: str | None = None
    keputusan: str | None = None
    prediksi: str | None = None
    identitas_label: str | None = None
    terdaftar: bool | None = None
    salah_identitas: bool | None = None
    dicatat: bool | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tercapai", _require_bool("tercapai", self.tercapai))
        if self.waktu is not None:
            object.__setattr__(self, "waktu", _normalize_timestamp(self.waktu, name="waktu"))
        if not isinstance(self.arah, str):
            raise PqtError("arah harus berupa teks masuk atau keluar")
        arah = self.arah.strip().lower()
        if arah not in {"masuk", "keluar"}:
            raise PqtError(f"arah tidak dikenal: {self.arah!r} (masuk/keluar)")
        object.__setattr__(self, "arah", arah)
        if self.track_id is not None and not isinstance(self.track_id, (int, str)):
            raise PqtError("track_id harus bilangan bulat, teks, atau None")
        if self.lebar_wajah_px is not None:
            object.__setattr__(
                self,
                "lebar_wajah_px",
                _require_number("lebar_wajah_px", self.lebar_wajah_px, positive=True),
            )
        if self.latensi_keputusan_s is not None:
            object.__setattr__(
                self,
                "latensi_keputusan_s",
                _require_number(
                    "latensi_keputusan_s",
                    self.latensi_keputusan_s,
                    minimum=0.0,
                ),
            )
        object.__setattr__(self, "kondisi", _normalize_condition(self.kondisi))
        if self.keputusan is not None:
            if not isinstance(self.keputusan, str) or not self.keputusan.strip():
                raise PqtError("keputusan harus berupa teks tidak kosong atau None")
            keputusan = self.keputusan.strip().upper()
            if keputusan not in DECISION_VALUES:
                raise PqtError(f"keputusan tidak dikenal: {self.keputusan!r}")
            object.__setattr__(self, "keputusan", keputusan)
        if self.prediksi is not None and (
            not isinstance(self.prediksi, str) or not self.prediksi.strip()
        ):
            raise PqtError("prediksi harus berupa teks tidak kosong atau None")
        if self.identitas_label is not None and (
            not isinstance(self.identitas_label, str) or not self.identitas_label.strip()
        ):
            raise PqtError("identitas_label harus berupa teks tidak kosong atau None")
        if self.terdaftar is not None:
            object.__setattr__(self, "terdaftar", _require_bool("terdaftar", self.terdaftar))
        if self.salah_identitas is not None:
            object.__setattr__(
                self,
                "salah_identitas",
                _require_bool("salah_identitas", self.salah_identitas),
            )
        if self.dicatat is not None:
            object.__setattr__(self, "dicatat", _require_bool("dicatat", self.dicatat))

    @property
    def diputuskan(self) -> bool:
        """True bila lintasan memiliki keputusan yang dihitung sebagai pencatatan."""

        if self.dicatat is not None:
            return self.dicatat
        return self.keputusan in RECORDED_DECISIONS

    @property
    def t1(self) -> bool:
        """True bila lintasan merupakan T1 (kualitas kurang)."""

        if self.keputusan is not None:
            return self.keputusan == "T1_QUALITY"
        return not self.tercapai

    @property
    def salah_identitas_efektif(self) -> bool:
        """True bila lintasan merupakan salah identitas menurut label SC-02."""

        if self.salah_identitas is not None:
            return self.salah_identitas
        if self.keputusan != "DETECTED":
            return False
        if self.terdaftar is False:
            return True
        if self.identitas_label is None:
            return False
        return self.prediksi != self.identitas_label

    @classmethod
    def from_track_decision(
        cls,
        decision: TrackDecision,
        *,
        identitas_label: str | None = None,
        terdaftar: bool | None = None,
        salah_identitas: bool | None = None,
        lebar_wajah_px: float | None = None,
        latensi_keputusan_s: float | None = None,
        kondisi: str | None = None,
        arah: str = "masuk",
    ) -> TrackObservation:
        """Buat observasi dari :class:`TrackDecision` pipeline SC-10."""

        if not isinstance(decision, TrackDecision):
            raise TypeError("decision harus berupa TrackDecision")
        tercapai = decision.kind not in {DecisionKind.T1_QUALITY, DecisionKind.IGNORED}
        return cls(
            tercapai=tercapai,
            waktu=decision.waktu_lintas,
            track_id=decision.track_id,
            arah=arah,
            lebar_wajah_px=lebar_wajah_px,
            latensi_keputusan_s=latensi_keputusan_s,
            kondisi=kondisi,
            keputusan=decision.kind.value,
            prediksi=decision.siswa_id,
            identitas_label=identitas_label,
            terdaftar=terdaftar,
            salah_identitas=salah_identitas,
        )


def _normalize_pad_attempt(
    jenis: object,
    media: object,
) -> tuple[str, str | None]:
    if not isinstance(jenis, str) or not jenis.strip():
        raise PqtError("jenis percobaan PAD harus berupa teks tidak kosong")
    key = "_".join(jenis.strip().lower().replace("-", "_").split())
    normalized_media: str | None
    if isinstance(media, str) and media.strip():
        media_key = "_".join(media.strip().lower().replace("-", "_").split())
        normalized_media = PAD_MEDIA_ALIASES.get(media_key)
        if normalized_media is None:
            raise PqtError(f"media serangan tidak dikenal: {media!r}")
    elif media is None:
        normalized_media = None
    else:
        raise PqtError("media harus berupa teks atau None")

    if key in PAD_JENIS_ALIASES:
        normalized_jenis = PAD_JENIS_ALIASES[key]
    elif key in PAD_MEDIA_ALIASES:
        normalized_jenis = "attack"
        if normalized_media is None:
            normalized_media = PAD_MEDIA_ALIASES[key]
    else:
        raise PqtError(f"jenis percobaan PAD tidak dikenal: {jenis!r}")
    if normalized_jenis == "bona_fide" and normalized_media is not None:
        raise PqtError("media serangan hanya boleh diisi untuk percobaan attack")
    return normalized_jenis, normalized_media


@dataclass(frozen=True)
class PadAttempt:
    """Satu percobaan PAD untuk S7: bona fide atau serangan."""

    jenis: str
    ditolak: bool
    media: str | None = None
    waktu: str | None = None
    salah_identitas: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.jenis, str) or not self.jenis.strip():
            raise PqtError("jenis percobaan PAD harus berupa teks tidak kosong")
        object.__setattr__(self, "ditolak", _require_bool("ditolak", self.ditolak))
        jenis, media = _normalize_pad_attempt(self.jenis, self.media)
        object.__setattr__(self, "jenis", jenis)
        object.__setattr__(self, "media", media)
        if self.waktu is not None:
            object.__setattr__(self, "waktu", _normalize_timestamp(self.waktu, name="waktu"))
        object.__setattr__(
            self,
            "salah_identitas",
            _require_bool("salah_identitas", self.salah_identitas),
        )


@dataclass(frozen=True)
class ScenarioResult:
    """Hasil evaluasi satu skenario PQT."""

    skenario: Scenario
    lulus: bool
    cukup_data: bool
    alasan: tuple[str, ...]
    metrik: dict[str, object] = field(default_factory=dict)
    jumlah_track_masuk: int = 0
    jumlah_track_keluar: int = 0
    salah_identitas: int = 0
    peringatan: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "skenario": self.skenario.value,
            "lulus": self.lulus,
            "cukup_data": self.cukup_data,
            "alasan": list(self.alasan),
            "metrik": dict(self.metrik),
            "jumlah_track_masuk": self.jumlah_track_masuk,
            "jumlah_track_keluar": self.jumlah_track_keluar,
            "salah_identitas": self.salah_identitas,
            "peringatan": list(self.peringatan),
        }


@dataclass(frozen=True)
class LockEligibility:
    """Status tombol "Kunci Profil" (RPL-14): syarat C300 Bab 4.4."""

    eligible: bool
    blockers: tuple[str, ...]
    s1_lulus: bool
    s2_lulus: bool
    s7_lulus: bool
    salah_identitas_total: int

    @property
    def kunci_aktif(self) -> bool:
        return self.eligible

    def to_dict(self) -> dict[str, object]:
        return {
            "kunci_aktif": self.kunci_aktif,
            "eligible": self.eligible,
            "blockers": list(self.blockers),
            "s1_lulus": self.s1_lulus,
            "s2_lulus": self.s2_lulus,
            "s7_lulus": self.s7_lulus,
            "salah_identitas": self.salah_identitas_total,
        }


@dataclass(frozen=True)
class PqtEvaluation:
    """Evaluasi gabungan seluruh skenario yang tersedia."""

    hasil: Mapping[Scenario, ScenarioResult]
    lock: LockEligibility

    @property
    def lulus(self) -> bool:
        """True bila PQT lulus dan profil boleh dikunci."""

        return self.lock.eligible

    @property
    def total_identity_errors(self) -> int:
        return self.lock.salah_identitas_total

    @property
    def blockers(self) -> tuple[str, ...]:
        return self.lock.blockers

    def to_dict(self) -> dict[str, object]:
        return {
            "lulus": self.lulus,
            "total_salah_identitas": self.total_identity_errors,
            "lock": self.lock.to_dict(),
            "skenario": {
                kode.value: self.hasil[kode].to_dict()
                for kode in SCENARIO_ORDER
                if kode in self.hasil
            },
        }


__all__ = [
    "CAPTURED_DECISIONS",
    "COMMAND_PQT_START",
    "COMMAND_PQT_STOP",
    "CONDITION_ALIASES",
    "DECISION_VALUES",
    "MAX_S6_DIFF",
    "MAX_S7_APCER",
    "MAX_S7_BPCER",
    "MIN_CAPTURE_S1",
    "MIN_CAPTURE_S2",
    "MIN_CAPTURE_S3",
    "MIN_CAPTURE_S5_KACAMATA_JILBAB",
    "MIN_FACE_WIDTH_P10_PX",
    "MIN_S1_TRACKS",
    "MIN_S7_ATTACKS",
    "PAD_JENIS_ALIASES",
    "PAD_MEDIA_ALIASES",
    "RECORDED_DECISIONS",
    "S5_CONDITIONS",
    "S6_TIMES",
    "S7_MEDIA",
    "LockEligibility",
    "PadAttempt",
    "PqtError",
    "PqtEvaluation",
    "Scenario",
    "ScenarioDefinition",
    "ScenarioResult",
    "SCENARIO_DEFINITIONS",
    "SCENARIO_ORDER",
    "TrackObservation",
    "normalize_scenario",
]
