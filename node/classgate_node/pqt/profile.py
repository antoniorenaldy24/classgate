"""Profil penempatan dan tanda tangan tepi ``ref_hash`` (SC-13).

Modul ini membentuk ``placement_profile`` yang kompatibel dengan
``contracts/config.schema.json`` (kunci tepat: ``versi``, ``roi``,
``gate_line``, ``arah_masuk``, ``masker``, ``ref_hash``) serta dokumen profil
gaya C300 Lampiran B. ``ref_hash`` dihitung dari tanda tangan tepi citra
referensi di RAM dan dapat dipakai ulang oleh HealthMonitor (ST-08) untuk
mendeteksi kamera bergeser (MOVED).
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence

import cv2
import numpy as np
from classgate_common.hashing import canonical_json
from classgate_common.timeutil import format_timestamp, parse_timestamp

from ..interfaces import Frame
from ..vision.motion import normalize_polygons
from ..vision.tracker import GateLine
from .types import SCENARIO_ORDER, PqtError, PqtEvaluation

EDGE_SIGNATURE_ALGORITHM = "canny-edge-64x36-v1"
EDGE_SIGNATURE_WIDTH = 64
EDGE_SIGNATURE_HEIGHT = 36
DEFAULT_PROFILE_VERSION = 1
DEFAULT_HISTERESIS_PX = 10.0
DEFAULT_CAMERA_REF = "env:CAMERA_RTSP_URL"
DEFAULT_RESOLUSI_PROSES = (1280, 720)
DEFAULT_FPS_PROSES = 12

STATUS_DRAF = "DRAF"
STATUS_LULUS = "LULUS"
STATUS_DICABUT = "DICABUT"
PROFILE_STATUSES = (STATUS_DRAF, STATUS_LULUS, STATUS_DICABUT)

_NODE_ID_RE = re.compile(r"^node-[a-z0-9-]{1,32}$")
_ENV_REF_RE = re.compile(r"^env:[A-Z][A-Z0-9_]*$")
_INWARD_VECTORS: dict[str, tuple[float, float]] = {
    "atas_ke_bawah": (0.0, 1.0),
    "bawah_ke_atas": (0.0, -1.0),
    "kiri_ke_kanan": (1.0, 0.0),
    "kanan_ke_kiri": (-1.0, 0.0),
}


def _require_image(image: Frame | np.ndarray) -> np.ndarray:
    array = image.image if isinstance(image, Frame) else image
    if not isinstance(array, np.ndarray):
        raise TypeError("citra harus berupa numpy.ndarray atau Frame")
    if array.size == 0:
        raise PqtError("citra kosong")
    if array.dtype != np.uint8:
        raise PqtError("citra harus bertipe uint8")
    if array.ndim == 2:
        return array
    if array.ndim == 3 and array.shape[2] == 3:
        return array
    raise PqtError("citra harus grayscale 2D atau BGR 3 kanal")


def _masked_array(image: Frame | np.ndarray, masker: object) -> np.ndarray:
    """Salin citra dan hitamkan area masker privasi sebelum analisis tepi."""

    array = _require_image(image)
    if masker is None:
        return array
    try:
        polygons = normalize_polygons(masker)
    except ValueError as exc:
        raise PqtError(f"masker tidak valid: {exc}") from exc
    if not polygons:
        return array
    masked = array.copy()
    points = [
        np.rint(np.asarray(polygon, dtype=np.float64)).astype(np.int32) for polygon in polygons
    ]
    cv2.fillPoly(masked, points, 0)
    return masked


def edge_signature(
    image: Frame | np.ndarray,
    *,
    width: int = EDGE_SIGNATURE_WIDTH,
    height: int = EDGE_SIGNATURE_HEIGHT,
    masker: object = None,
) -> np.ndarray:
    """Hitung tanda tangan tepi biner kecil dari citra referensi di RAM.

    Algoritma: masker privasi (bila ada) -> grayscale -> Gaussian blur 3x3 ->
    Canny(50, 150) -> resize INTER_AREA ke ``width x height`` -> ambang >= 16
    menjadi bit 0/1. Hasil deterministik untuk citra yang sama dan tidak
    menulis citra ke disk.
    """

    if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
        raise PqtError("width harus bilangan bulat positif")
    if isinstance(height, bool) or not isinstance(height, int) or height <= 0:
        raise PqtError("height harus bilangan bulat positif")
    array = _masked_array(image, masker)
    gray = array if array.ndim == 2 else cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(blurred, 50, 150)
    resized = cv2.resize(edges, (width, height), interpolation=cv2.INTER_AREA)
    return (resized >= 16).astype(np.uint8)


def edge_signature_hex(signature: np.ndarray) -> str:
    """Serialisasi bit tanda tangan tepi menjadi hex (untuk referensi ST-08)."""

    if not isinstance(signature, np.ndarray) or signature.ndim != 2 or signature.size == 0:
        raise PqtError("tanda tangan tepi harus array 2D tidak kosong")
    return np.packbits(signature.reshape(-1).astype(bool)).tobytes().hex()


def edge_signature_from_hex(
    text: object,
    *,
    width: int = EDGE_SIGNATURE_WIDTH,
    height: int = EDGE_SIGNATURE_HEIGHT,
) -> np.ndarray:
    """Baca kembali tanda tangan tepi dari hex hasil :func:`edge_signature_hex`."""

    if not isinstance(text, str) or not text.strip():
        raise PqtError("edge_signature_hex harus berupa teks hex tidak kosong")
    if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
        raise PqtError("width harus bilangan bulat positif")
    if isinstance(height, bool) or not isinstance(height, int) or height <= 0:
        raise PqtError("height harus bilangan bulat positif")
    try:
        raw = bytes.fromhex(text.strip())
    except ValueError as exc:
        raise PqtError("edge_signature_hex bukan hex yang valid") from exc
    expected = math.ceil(width * height / 8)
    if len(raw) != expected:
        raise PqtError(f"edge_signature_hex harus {expected} byte untuk {width}x{height}")
    bits = np.unpackbits(np.frombuffer(raw, dtype=np.uint8))[: width * height]
    return bits.reshape((height, width)).astype(np.uint8)


def _signature_sha256(signature: np.ndarray) -> str:
    payload = {
        "algoritma": EDGE_SIGNATURE_ALGORITHM,
        "lebar": int(signature.shape[1]),
        "tinggi": int(signature.shape[0]),
        "bit_hex": np.packbits(signature.reshape(-1)).tobytes().hex(),
    }
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def edge_signature_sha256(
    image: Frame | np.ndarray,
    *,
    width: int = EDGE_SIGNATURE_WIDTH,
    height: int = EDGE_SIGNATURE_HEIGHT,
    masker: object = None,
) -> str:
    """Hash SHA-256 dari tanda tangan tepi dalam format kanonik JCS."""

    signature = edge_signature(image, width=width, height=height, masker=masker)
    return _signature_sha256(signature)


def ref_hash_from_image(
    image: Frame | np.ndarray,
    *,
    width: int = EDGE_SIGNATURE_WIDTH,
    height: int = EDGE_SIGNATURE_HEIGHT,
    masker: object = None,
) -> str:
    """Alias eksplisit ``ref_hash`` profil dari citra referensi."""

    return edge_signature_sha256(image, width=width, height=height, masker=masker)


def edge_similarity(signature_a: np.ndarray, signature_b: np.ndarray) -> float:
    """Kemiripan IoU dua tanda tangan tepi biner (1.0 bila identik).

    Dipakai ST-08 untuk membandingkan tanda tangan tepi kamera saat ini dengan
    referensi tiap 60 detik; keduanya harus dihitung dengan parameter yang
    sama. Bila kedua tanda tangan kosong, dianggap identik.
    """

    if not isinstance(signature_a, np.ndarray) or not isinstance(signature_b, np.ndarray):
        raise TypeError("tanda tangan tepi harus berupa numpy.ndarray")
    if signature_a.shape != signature_b.shape:
        raise ValueError("bentuk tanda tangan tepi tidak sama")
    if signature_a.size == 0:
        raise ValueError("tanda tangan tepi kosong")
    a = signature_a.astype(bool)
    b = signature_b.astype(bool)
    union = int(np.count_nonzero(a | b))
    if union == 0:
        return 1.0
    intersection = int(np.count_nonzero(a & b))
    return intersection / union


def _polygon_lists(value: object, *, name: str, required: bool) -> list[list[list[float]]]:
    try:
        polygons = normalize_polygons(value)
    except ValueError as exc:
        raise PqtError(f"{name} tidak valid: {exc}") from exc
    if required and not polygons:
        raise PqtError(f"{name} membutuhkan minimal satu poligon")
    if len(polygons) == 1:
        return [[[point[0], point[1]] for point in polygons[0]]]
    return [[[point[0], point[1]] for point in polygon] for polygon in polygons]


def _shape_for_profile(polygons: list[list[list[float]]]) -> object:
    if not polygons:
        return []
    if len(polygons) == 1:
        return polygons[0]
    return polygons


def _privacy_mask_for_document(masker: object) -> list[list[list[float]]]:
    """Bentuk ``privacy_mask`` C300 sebagai daftar poligon (selalu list)."""

    try:
        polygons = normalize_polygons(masker)
    except ValueError as exc:
        raise PqtError(f"masker tidak valid: {exc}") from exc
    return [[[point[0], point[1]] for point in polygon] for polygon in polygons]


def _require_versi(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PqtError("versi profil harus bilangan bulat >= 0")
    return value


def _require_ref_hash(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PqtError("ref_hash harus berupa teks tidak kosong")
    text = value.strip()
    if any(character.isspace() for character in text):
        raise PqtError("ref_hash tidak boleh memuat spasi")
    return text


def build_placement_profile(
    *,
    roi: object,
    gate_line: object,
    arah_masuk: str,
    masker: object = None,
    ref_hash: object,
    versi: object = DEFAULT_PROFILE_VERSION,
    histeresis_px: float = DEFAULT_HISTERESIS_PX,
) -> dict[str, object]:
    """Bangun ``placement_profile`` dengan bentuk persis ConfigSync."""

    version = _require_versi(versi)
    roi_polygons = _polygon_lists(roi, name="roi", required=True)
    masker_polygons = _polygon_lists(masker, name="masker", required=False)
    try:
        gate = GateLine(
            gate_line,
            arah_masuk,
            gate_hysteresis_px=histeresis_px,
        )
    except (TypeError, ValueError) as exc:
        raise PqtError(f"gate_line/arah_masuk tidak valid: {exc}") from exc
    hash_value = _require_ref_hash(ref_hash)
    first, second = gate.gate_line
    return {
        "versi": version,
        "roi": _shape_for_profile(roi_polygons),
        "gate_line": [[first[0], first[1]], [second[0], second[1]]],
        "arah_masuk": gate.arah_masuk,
        "masker": _shape_for_profile(masker_polygons),
        "ref_hash": hash_value,
    }


def validate_placement_profile(profile: Mapping[str, object]) -> dict[str, object]:
    """Validasi profil ConfigSync dan kembalikan salinan ternormalisasi."""

    if not isinstance(profile, Mapping):
        raise TypeError("placement_profile harus berupa mapping")
    required = {"versi", "roi", "gate_line", "arah_masuk", "masker", "ref_hash"}
    missing = required - set(profile)
    if missing:
        raise PqtError(f"placement_profile tidak memuat: {sorted(missing)}")
    extra = set(profile) - required
    if extra:
        raise PqtError(f"placement_profile memuat kunci tidak dikenal: {sorted(extra)}")
    return build_placement_profile(
        versi=profile["versi"],
        roi=profile["roi"],
        gate_line=profile["gate_line"],
        arah_masuk=profile["arah_masuk"],  # type: ignore[arg-type]
        masker=profile["masker"],
        ref_hash=profile["ref_hash"],
    )


def _inward_normal(gate_line: Sequence[Sequence[float]], arah_masuk: str) -> list[float]:
    first = np.asarray(gate_line[0], dtype=np.float64)
    second = np.asarray(gate_line[1], dtype=np.float64)
    delta = second - first
    length = float(np.linalg.norm(delta))
    if length <= 1e-9:
        raise PqtError("gate_line membutuhkan dua titik yang berbeda")
    normal = np.asarray((delta[1], -delta[0]), dtype=np.float64) / length
    inward = np.asarray(_INWARD_VECTORS[arah_masuk], dtype=np.float64)
    if float(np.dot(normal, inward)) < 0.0:
        normal = -normal
    return [float(normal[0]), float(normal[1])]


def _validate_nonempty_text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PqtError(f"{name} harus berupa teks tidak kosong")
    return value.strip()


def _validate_camera_ref(value: object) -> str:
    text = _validate_nonempty_text("camera.rtsp_url_ref", value)
    if not _ENV_REF_RE.fullmatch(text):
        raise PqtError("camera.rtsp_url_ref harus berbentuk env:NAMA_VAR")
    return text


def _pqt_summary(evaluation: PqtEvaluation) -> dict[str, object]:
    summary: dict[str, object] = {}
    for scenario in SCENARIO_ORDER:
        result = evaluation.hasil.get(scenario)
        if result is None:
            continue
        metrics = result.metrik
        if scenario.value == "S1":
            keys = ("capture_rate", "lebar_wajah_p10_px", "catat_saat_keluar")
        elif scenario.value == "S2":
            keys = ("capture_rate", "salah_identitas")
        elif scenario.value == "S3":
            keys = ("capture_rate",)
        elif scenario.value == "S4":
            keys = ("proporsi_t1", "salah_identitas")
        elif scenario.value == "S5":
            keys = ("capture_per_kondisi", "salah_identitas")
        elif scenario.value == "S6":
            keys = (
                "capture_pagi",
                "capture_siang",
                "selisih_poin_persen",
                "salah_identitas",
            )
        else:
            keys = ("apcer", "bpcer")
        summary[scenario.value] = {key: metrics.get(key) for key in keys}
    return summary


def build_profile_document(
    *,
    profile: Mapping[str, object],
    node_id: object,
    kelas_id: object,
    tanggal: object = None,
    jumlah_relawan: object = None,
    hasil_pqt: Mapping[str, object] | None = None,
    evaluation: PqtEvaluation | None = None,
    status: object = STATUS_DRAF,
    camera_ref: object = DEFAULT_CAMERA_REF,
    resolusi_proses: Sequence[int] = DEFAULT_RESOLUSI_PROSES,
    fps_proses: int = DEFAULT_FPS_PROSES,
    histeresis_px: float = DEFAULT_HISTERESIS_PX,
    edge_signature_hex: object = None,
) -> dict[str, object]:
    """Bangun dokumen profil gaya C300 Lampiran B beserta placement_profile.

    ``edge_signature_hex`` opsional menyimpan bit tanda tangan tepi referensi
    agar HealthMonitor (ST-08) dapat menghitung kemiripan tanpa menyimpan citra
    mentah.
    """

    normalized = validate_placement_profile(profile)
    node = _validate_nonempty_text("node_id", node_id)
    if not _NODE_ID_RE.fullmatch(node):
        raise PqtError("node_id harus cocok pola node-[a-z0-9-]{1,32}")
    kelas = _validate_nonempty_text("kelas_id", kelas_id)
    camera = _validate_camera_ref(camera_ref)
    if not isinstance(status, str) or status not in PROFILE_STATUSES:
        raise PqtError(f"status profil harus salah satu dari {PROFILE_STATUSES}")
    if status == STATUS_LULUS:
        if evaluation is None:
            raise PqtError("status LULUS membutuhkan evaluasi PQT yang lulus")
        if not evaluation.lock.eligible:
            blockers = "; ".join(evaluation.lock.blockers)
            raise PqtError(f"profil belum boleh LULUS: {blockers}")

    tanggal_value: str | None = None
    if tanggal is not None:
        if not isinstance(tanggal, str) or not tanggal.strip():
            raise PqtError("tanggal harus berupa teks ISO 8601 atau None")
        try:
            tanggal_value = format_timestamp(parse_timestamp(tanggal.strip()))
        except ValueError as exc:
            raise PqtError(f"tanggal tidak valid: {tanggal!r}") from exc
    relawan_value: int | None = None
    if jumlah_relawan is not None:
        if (
            isinstance(jumlah_relawan, bool)
            or not isinstance(jumlah_relawan, int)
            or jumlah_relawan < 0
        ):
            raise PqtError("jumlah_relawan harus bilangan bulat >= 0 atau None")
        relawan_value = jumlah_relawan
    if isinstance(resolusi_proses, (str, bytes)) or not isinstance(resolusi_proses, Sequence):
        raise PqtError("resolusi_proses harus [lebar, tinggi]")
    if len(resolusi_proses) != 2 or any(
        isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in resolusi_proses
    ):
        raise PqtError("resolusi_proses harus dua bilangan bulat positif [lebar, tinggi]")
    if isinstance(fps_proses, bool) or not isinstance(fps_proses, int) or fps_proses <= 0:
        raise PqtError("fps_proses harus bilangan bulat positif")
    if isinstance(histeresis_px, bool) or not isinstance(histeresis_px, (int, float)):
        raise PqtError("histeresis_px harus berupa angka tidak negatif")
    hysteresis = float(histeresis_px)
    if not math.isfinite(hysteresis) or hysteresis < 0.0:
        raise PqtError("histeresis_px harus berupa angka tidak negatif")

    summary: Mapping[str, object] | None = hasil_pqt
    if summary is None and evaluation is not None:
        summary = _pqt_summary(evaluation)
    if summary is not None and not isinstance(summary, Mapping):
        raise PqtError("hasil_pqt harus berupa mapping atau None")

    gate_points = normalized["gate_line"]
    assert isinstance(gate_points, list)
    arah = str(normalized["arah_masuk"])
    normal = _inward_normal(gate_points, arah)
    referensi: dict[str, object] = {
        "edge_signature_sha256": normalized["ref_hash"],
    }
    if edge_signature_hex is not None:
        if not isinstance(edge_signature_hex, str) or not edge_signature_hex.strip():
            raise PqtError("edge_signature_hex harus berupa teks hex atau None")
        edge_signature_from_hex(edge_signature_hex)
        referensi["edge_signature_hex"] = edge_signature_hex.strip()
    return {
        "profile_version": normalized["versi"],
        "node_id": node,
        "kelas_id": kelas,
        "camera": {"rtsp_url_ref": camera},
        "resolusi_proses": [int(resolusi_proses[0]), int(resolusi_proses[1])],
        "fps_proses": int(fps_proses),
        "roi": normalized["roi"],
        "gate_line": {
            "p1": gate_points[0],
            "p2": gate_points[1],
            "arah_masuk": arah,
            "normal_sisi_dalam": normal,
            "histeresis_px": hysteresis,
        },
        "privacy_mask": _privacy_mask_for_document(normalized["masker"]),
        "arah_masuk": arah,
        "referensi_pergeseran": referensi,
        "pqt": {
            "tanggal": tanggal_value,
            "jumlah_relawan": relawan_value,
            "hasil": dict(summary) if summary is not None else None,
        },
        "status": status,
        "placement_profile": normalized,
    }


def _direction_from_normal(value: object) -> str:
    """Turunkan ``arah_masuk`` kanonik dari vektor ``normal_sisi_dalam``."""

    if isinstance(value, (str, bytes)):
        raise PqtError("normal_sisi_dalam harus berupa dua angka")
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise PqtError("normal_sisi_dalam harus berupa dua angka") from exc
    if array.shape != (2,) or not np.all(np.isfinite(array)):
        raise PqtError("normal_sisi_dalam harus berupa dua angka berhingga")
    length = float(np.linalg.norm(array))
    if length <= 1e-9:
        raise PqtError("normal_sisi_dalam tidak boleh nol")
    unit = array / length
    best_name = ""
    best_dot = -2.0
    for name, vector in _INWARD_VECTORS.items():
        dot = float(np.dot(unit, np.asarray(vector, dtype=np.float64)))
        if dot > best_dot:
            best_name = name
            best_dot = dot
    if best_dot < 0.999:
        raise PqtError(
            "normal_sisi_dalam harus sejajar salah satu arah: "
            "atas_ke_bawah, bawah_ke_atas, kiri_ke_kanan, kanan_ke_kiri"
        )
    return best_name


def build_profile_from_config(
    config: Mapping[str, object],
    *,
    ref_image: Frame | np.ndarray | None = None,
    ref_hash: object = None,
    evaluation: PqtEvaluation | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Bangun ``(placement_profile, profile_document)`` dari mapping konfigurasi.

    ``ref_hash`` diambil dari argumen, dari ``ref_image`` (dihitung di RAM
    dengan masker privasi), atau dari field ``ref_hash``/
    ``referensi_pergeseran.edge_signature_sha256``. Status ``LULUS`` hanya
    boleh bila ``evaluation`` layak untuk kunci profil.
    """

    if not isinstance(config, Mapping):
        raise TypeError("config harus berupa mapping")
    masker_value = config.get("masker", config.get("privacy_mask"))
    signature_hex: str | None = None
    resolved_hash = ref_hash
    if ref_image is not None:
        signature = edge_signature(ref_image, masker=masker_value)
        signature_hex = edge_signature_hex(signature)
        if resolved_hash is None:
            resolved_hash = _signature_sha256(signature)
    if resolved_hash is None:
        resolved_hash = config.get("ref_hash")
    referensi = config.get("referensi_pergeseran")
    if resolved_hash is None and isinstance(referensi, Mapping):
        resolved_hash = referensi.get("edge_signature_sha256")
    if resolved_hash is None:
        raise PqtError("ref_hash atau citra referensi wajib diberikan")
    if signature_hex is None:
        raw_hex = config.get("edge_signature_hex")
        if raw_hex is None and isinstance(referensi, Mapping):
            raw_hex = referensi.get("edge_signature_hex")
        if isinstance(raw_hex, str) and raw_hex.strip():
            edge_signature_from_hex(raw_hex)
            signature_hex = raw_hex.strip()

    gate_config = config.get("gate_line")
    hysteresis = config.get("histeresis_px", DEFAULT_HISTERESIS_PX)
    normal_value = config.get("normal_sisi_dalam")
    if isinstance(gate_config, Mapping):
        p1 = gate_config.get("p1")
        p2 = gate_config.get("p2")
        gate_line = [p1, p2]
        hysteresis = gate_config.get("histeresis_px", hysteresis)
        if config.get("arah_masuk") is None and gate_config.get("arah_masuk") is not None:
            arah_masuk = gate_config["arah_masuk"]
        else:
            arah_masuk = config.get("arah_masuk")
        if normal_value is None:
            normal_value = gate_config.get("normal_sisi_dalam")
    else:
        gate_line = gate_config
        arah_masuk = config.get("arah_masuk")
    if arah_masuk is None and normal_value is not None:
        arah_masuk = _direction_from_normal(normal_value)
    if not isinstance(arah_masuk, str):
        raise PqtError("arah_masuk wajib diisi (atau normal_sisi_dalam pada gate_line)")
    if isinstance(hysteresis, bool) or not isinstance(hysteresis, (int, float)):
        raise PqtError("histeresis_px harus berupa angka tidak negatif")
    profile = build_placement_profile(
        versi=config.get("versi", config.get("profile_version", DEFAULT_PROFILE_VERSION)),
        roi=config.get("roi"),
        gate_line=gate_line,
        arah_masuk=arah_masuk,
        masker=masker_value,
        ref_hash=resolved_hash,
        histeresis_px=hysteresis,
    )

    camera_config = config.get("camera")
    if isinstance(camera_config, Mapping):
        camera_ref = camera_config.get("rtsp_url_ref", camera_config.get("rtsp_url"))
        if camera_ref is None:
            camera_ref = DEFAULT_CAMERA_REF
        if isinstance(camera_ref, str) and not camera_ref.startswith("env:"):
            raise PqtError(
                "camera harus memakai rtsp_url_ref env:...; kredensial tidak boleh di profil publik"
            )
    else:
        camera_ref = config.get("camera_ref", DEFAULT_CAMERA_REF)
    status = config.get("status", STATUS_DRAF)
    resolved_resolusi = config.get("resolusi_proses", DEFAULT_RESOLUSI_PROSES)
    if isinstance(resolved_resolusi, (str, bytes)) or not isinstance(resolved_resolusi, Sequence):
        raise PqtError("resolusi_proses harus [lebar, tinggi]")
    document = build_profile_document(
        profile=profile,
        node_id=config.get("node_id"),
        kelas_id=config.get("kelas_id"),
        tanggal=config.get("tanggal"),
        jumlah_relawan=config.get("jumlah_relawan"),
        hasil_pqt=config.get("hasil_pqt"),  # type: ignore[arg-type]
        evaluation=evaluation,
        status=status,
        camera_ref=camera_ref,
        resolusi_proses=resolved_resolusi,
        fps_proses=config.get("fps_proses", DEFAULT_FPS_PROSES),
        histeresis_px=hysteresis,
        edge_signature_hex=signature_hex,
    )
    return profile, document


def profile_to_flat_yaml_data(profile: Mapping[str, object]) -> dict[str, object]:
    """Salinan flat ``placement_profile`` untuk unggahan ConfigSync."""

    return validate_placement_profile(profile)


def with_profile_status(
    document: Mapping[str, object],
    *,
    status: str,
    evaluation: PqtEvaluation | None = None,
    hasil_pqt: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Kembalikan salinan dokumen profil dengan status (dan hasil) diperbarui."""

    copied = dict(document)
    if status not in PROFILE_STATUSES:
        raise PqtError(f"status profil harus salah satu dari {PROFILE_STATUSES}")
    if status == STATUS_LULUS and (evaluation is None or not evaluation.lock.eligible):
        blockers = (
            "; ".join(evaluation.lock.blockers)
            if evaluation is not None
            else "evaluasi PQT belum tersedia"
        )
        raise PqtError(f"profil belum boleh LULUS: {blockers}")
    copied["status"] = status
    if hasil_pqt is not None:
        pqt = copied.get("pqt")
        pqt_map = dict(pqt) if isinstance(pqt, Mapping) else {}
        pqt_map["hasil"] = dict(hasil_pqt)
        copied["pqt"] = pqt_map
    if evaluation is not None:
        pqt = copied.get("pqt")
        pqt_map = dict(pqt) if isinstance(pqt, Mapping) else {}
        pqt_map["hasil"] = _pqt_summary(evaluation)
        copied["pqt"] = pqt_map
    return copied


__all__ = [
    "DEFAULT_CAMERA_REF",
    "DEFAULT_FPS_PROSES",
    "DEFAULT_HISTERESIS_PX",
    "DEFAULT_PROFILE_VERSION",
    "DEFAULT_RESOLUSI_PROSES",
    "EDGE_SIGNATURE_ALGORITHM",
    "EDGE_SIGNATURE_HEIGHT",
    "EDGE_SIGNATURE_WIDTH",
    "PROFILE_STATUSES",
    "STATUS_DICABUT",
    "STATUS_DRAF",
    "STATUS_LULUS",
    "build_placement_profile",
    "build_profile_document",
    "build_profile_from_config",
    "edge_signature",
    "edge_signature_from_hex",
    "edge_signature_hex",
    "edge_signature_sha256",
    "edge_similarity",
    "profile_to_flat_yaml_data",
    "ref_hash_from_image",
    "validate_placement_profile",
    "with_profile_status",
]
