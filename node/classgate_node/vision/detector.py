"""FaceDetector YuNet dan SCRFD-500M.

Pemilik: SC — SC-05.
Rujukan: SSOT §5.2, §8.5, §13, §15.

Model ONNX tidak di-commit dan hanya dimuat dari path yang diberikan pemanggil.
Keduanya mengembalikan `FaceBox` dengan koordinat pada ruang frame asli
(sudah dikembalikan dari ukuran input model). Semua operasi di RAM.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from ..interfaces import FaceBox, Frame

MODEL_YUNET = "yunet"
MODEL_SCRFD = "scrfd"

DEFAULT_YUNET_SCORE_THRESHOLD = 0.6
DEFAULT_YUNET_NMS_THRESHOLD = 0.3
DEFAULT_YUNET_TOP_K = 5000

DEFAULT_SCRFD_SCORE_THRESHOLD = 0.5
DEFAULT_SCRFD_NMS_THRESHOLD = 0.4
DEFAULT_SCRFD_INPUT_SIZE = (640, 640)
DEFAULT_SCRFD_STRIDES = (8, 16, 32)
DEFAULT_SCRFD_NUM_ANCHORS = 2


def _validate_threshold(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} harus di antara 0 dan 1")


def _validate_size(name: str, value: tuple[int, int]) -> tuple[int, int]:
    if len(value) != 2:
        raise ValueError(f"{name} harus (lebar, tinggi)")
    width, height = value
    if isinstance(width, bool) or isinstance(height, bool):
        raise ValueError(f"{name} harus bilangan bulat positif")
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        raise ValueError(f"{name} harus bilangan bulat positif")
    return width, height


def _require_bgr(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray):
        raise TypeError("citra harus berupa numpy.ndarray")
    if image.size == 0:
        raise ValueError("citra kosong")
    if image.dtype != np.uint8:
        raise ValueError("citra harus bertipe uint8")
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.ndim == 3 and image.shape[2] == 3:
        return image
    raise ValueError("citra harus grayscale 2D atau BGR 3 kanal")


def _frame_image(frame: Frame) -> np.ndarray:
    if not isinstance(frame, Frame):
        raise TypeError("detect membutuhkan Frame")
    return _require_bgr(frame.image)


def _resize_for_input(
    image: np.ndarray, input_size: tuple[int, int] | None
) -> tuple[np.ndarray, tuple[int, int]]:
    height, width = image.shape[:2]
    if input_size is None or (width, height) == input_size:
        return image, (width, height)
    in_w, in_h = input_size
    interpolation = cv2.INTER_AREA if in_w * in_h < width * height else cv2.INTER_LINEAR
    return cv2.resize(image, (in_w, in_h), interpolation=interpolation), (in_w, in_h)


def _clip_box(
    x: float, y: float, w: float, h: float, frame_size: tuple[int, int]
) -> tuple[float, float, float, float] | None:
    frame_w, frame_h = frame_size
    x1 = max(0.0, min(float(frame_w), x))
    y1 = max(0.0, min(float(frame_h), y))
    x2 = max(0.0, min(float(frame_w), x + w))
    y2 = max(0.0, min(float(frame_h), y + h))
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2 - x1, y2 - y1


def decode_yunet_output(
    raw: object,
    *,
    frame_size: tuple[int, int],
    input_size: tuple[int, int] | None = None,
    score_threshold: float = 0.0,
) -> list[FaceBox]:
    """Parse keluaran FaceDetectorYN (N baris × 15 kolom) ke `FaceBox`.

    `frame_size` dan `input_size` memakai urutan (lebar, tinggi). Koordinat
    keluaran model pada `input_size` diskalakan kembali ke `frame_size`.
    """

    _validate_threshold("score_threshold", score_threshold)
    frame_w, frame_h = _validate_size("frame_size", frame_size)
    in_w, in_h = _validate_size("input_size", input_size or frame_size)
    if raw is None:
        return []

    array = np.asarray(raw, dtype=np.float64)
    if array.size == 0:
        return []
    if array.ndim == 1:
        array = array.reshape(1, -1)
    if array.ndim != 2 or array.shape[1] < 15:
        raise ValueError("keluaran YuNet harus berbentuk (N, 15)")

    scale_x = frame_w / in_w
    scale_y = frame_h / in_h
    boxes: list[FaceBox] = []
    for row in array:
        values = row[:15]
        if not np.all(np.isfinite(values)):
            raise ValueError("keluaran YuNet mengandung nilai tidak berhingga")
        score = float(values[14])
        if score < score_threshold:
            continue
        clipped = _clip_box(
            float(values[0]) * scale_x,
            float(values[1]) * scale_y,
            float(values[2]) * scale_x,
            float(values[3]) * scale_y,
            (frame_w, frame_h),
        )
        if clipped is None:
            continue
        x, y, w, h = clipped
        landmarks = tuple(
            (float(values[4 + 2 * i]) * scale_x, float(values[5 + 2 * i]) * scale_y)
            for i in range(5)
        )
        boxes.append(FaceBox(x=x, y=y, w=w, h=h, score=score, landmarks=landmarks))
    boxes.sort(key=lambda box: box.score, reverse=True)
    return boxes


class YuNetBackend(Protocol):
    """Adaptor kecil untuk cv2.FaceDetectorYN."""

    def set_input_size(self, size: tuple[int, int]) -> None: ...

    def detect(self, image: np.ndarray) -> np.ndarray | None: ...


class _OpenCVYuNetBackend:
    def __init__(
        self,
        model_path: str | Path,
        input_size: tuple[int, int],
        score_threshold: float,
        nms_threshold: float,
        top_k: int,
    ) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"berkas model YuNet tidak ditemukan: {path}")
        try:
            self._detector = cv2.FaceDetectorYN.create(
                str(path),
                "",
                input_size,
                score_threshold,
                nms_threshold,
                top_k,
            )
        except cv2.error as exc:
            raise RuntimeError(f"gagal memuat model YuNet: {path}") from exc

    def set_input_size(self, size: tuple[int, int]) -> None:
        self._detector.setInputSize(size)

    def detect(self, image: np.ndarray) -> np.ndarray | None:
        _, faces = self._detector.detect(image)
        return faces


class YuNetFaceDetector:
    """Implementasi `FaceDetector` untuk YuNet (OpenCV FaceDetectorYN)."""

    model_version = MODEL_YUNET

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        score_threshold: float = DEFAULT_YUNET_SCORE_THRESHOLD,
        nms_threshold: float = DEFAULT_YUNET_NMS_THRESHOLD,
        top_k: int = DEFAULT_YUNET_TOP_K,
        input_size: tuple[int, int] | None = None,
        backend: YuNetBackend | None = None,
    ) -> None:
        _validate_threshold("score_threshold", score_threshold)
        _validate_threshold("nms_threshold", nms_threshold)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError("top_k harus bilangan bulat positif")
        self.score_threshold = float(score_threshold)
        self.nms_threshold = float(nms_threshold)
        self.top_k = top_k
        self.input_size = _validate_size("input_size", input_size) if input_size else None

        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend YuNet tidak diberikan")
            backend = _OpenCVYuNetBackend(
                model_path,
                self.input_size or (1280, 720),
                self.score_threshold,
                self.nms_threshold,
                self.top_k,
            )
        self._backend = backend
        self._backend_size: tuple[int, int] | None = None

    def detect(self, frame: Frame) -> list[FaceBox]:
        image = _frame_image(frame)
        height, width = image.shape[:2]
        work_image, (in_w, in_h) = _resize_for_input(image, self.input_size)
        if self._backend_size != (in_w, in_h):
            self._backend.set_input_size((in_w, in_h))
            self._backend_size = (in_w, in_h)
        raw = self._backend.detect(work_image)
        return decode_yunet_output(
            raw,
            frame_size=(width, height),
            input_size=(in_w, in_h),
            score_threshold=self.score_threshold,
        )


def _nms_indices(boxes: np.ndarray, scores: np.ndarray, threshold: float) -> list[int]:
    order = [int(index) for index in np.argsort(-scores, kind="stable")]
    kept: list[int] = []
    while order:
        best = order[0]
        kept.append(best)
        if len(order) == 1:
            break
        rest = np.asarray(order[1:], dtype=np.intp)
        xx1 = np.maximum(boxes[best, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[best, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[best, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[best, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        area_best = (boxes[best, 2] - boxes[best, 0]) * (boxes[best, 3] - boxes[best, 1])
        area_rest = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        union = area_best + area_rest - inter
        iou = np.divide(inter, union, out=np.zeros_like(inter), where=union > 0)
        order = [int(index) for index in rest[iou <= threshold]]
    return kept


def _split_scrfd_outputs(
    outputs: Sequence[np.ndarray],
) -> tuple[list[np.ndarray], list[np.ndarray], list[np.ndarray]]:
    score_groups: list[np.ndarray] = []
    bbox_groups: list[np.ndarray] = []
    kps_groups: list[np.ndarray] = []

    for output in outputs:
        array = np.asarray(output, dtype=np.float64)
        if array.size == 0:
            continue
        if array.ndim == 1:
            array = array.reshape(1, -1)
        elif array.ndim >= 2:
            array = array.reshape(-1, int(array.shape[-1]))
        else:
            raise ValueError("keluaran SCRFD harus berupa array minimal 1D")
        channels = int(array.shape[-1])
        if channels == 1:
            score_groups.append(array.reshape(-1))
        elif channels == 4:
            bbox_groups.append(array)
        elif channels == 10:
            kps_groups.append(array)
        else:
            raise ValueError(f"kanal keluaran SCRFD tidak dikenal: {channels}")

    score_groups.sort(key=lambda group: group.shape[0], reverse=True)
    bbox_groups.sort(key=lambda group: group.shape[0], reverse=True)
    kps_groups.sort(key=lambda group: group.shape[0], reverse=True)
    return score_groups, bbox_groups, kps_groups


def _anchor_centers(input_size: tuple[int, int], stride: int, num_anchors: int) -> np.ndarray:
    in_w, in_h = input_size
    grid_w, grid_h = in_w // stride, in_h // stride
    if grid_w <= 0 or grid_h <= 0:
        return np.empty((0, 2), dtype=np.float64)
    ys, xs = np.mgrid[0:grid_h, 0:grid_w]
    centers = np.stack((xs, ys), axis=-1).astype(np.float64).reshape(-1, 2) * stride
    if num_anchors > 1:
        centers = np.repeat(centers, num_anchors, axis=0)
    return centers


def decode_scrfd_outputs(
    outputs: Sequence[np.ndarray],
    *,
    frame_size: tuple[int, int],
    input_size: tuple[int, int],
    strides: Sequence[int] = DEFAULT_SCRFD_STRIDES,
    num_anchors: int = DEFAULT_SCRFD_NUM_ANCHORS,
    score_threshold: float = DEFAULT_SCRFD_SCORE_THRESHOLD,
    nms_threshold: float = DEFAULT_SCRFD_NMS_THRESHOLD,
    use_kps: bool = True,
) -> list[FaceBox]:
    """Decode keluaran SCRFD (anchor, distance bbox, dan 5 landmark) ke `FaceBox`."""

    _validate_threshold("score_threshold", score_threshold)
    _validate_threshold("nms_threshold", nms_threshold)
    frame_w, frame_h = _validate_size("frame_size", frame_size)
    in_w, in_h = _validate_size("input_size", input_size)
    if not strides or any(stride <= 0 for stride in strides):
        raise ValueError("strides harus berisi bilangan positif")
    if num_anchors < 1:
        raise ValueError("num_anchors harus positif")

    score_groups, bbox_groups, kps_groups = _split_scrfd_outputs(outputs)
    if len(score_groups) != len(strides) or len(bbox_groups) != len(strides):
        raise ValueError(
            f"jumlah keluaran SCRFD tidak cocok untuk {len(strides)} stride: "
            f"{len(score_groups)} skor, {len(bbox_groups)} bbox"
        )
    if use_kps and len(kps_groups) != len(strides):
        raise ValueError(f"SCRFD butuh {len(strides)} keluaran landmark, dapat {len(kps_groups)}")

    scale_x = frame_w / in_w
    scale_y = frame_h / in_h
    all_boxes_xyxy: list[tuple[float, float, float, float]] = []
    all_scores: list[float] = []
    all_landmarks: list[tuple[tuple[float, float], ...]] = []

    for index, stride in enumerate(strides):
        scores = np.asarray(score_groups[index], dtype=np.float64).reshape(-1)
        bbox_raw = np.asarray(bbox_groups[index], dtype=np.float64).reshape(-1, 4)
        kps_raw = (
            np.asarray(kps_groups[index], dtype=np.float64).reshape(-1, 10)
            if len(kps_groups) == len(strides)
            else None
        )
        grid_size = (in_h // stride) * (in_w // stride)
        if grid_size <= 0:
            continue
        if len(scores) % grid_size != 0:
            raise ValueError("jumlah anchor SCRFD tidak habis dibagi ukuran grid")
        anchors = len(scores) // grid_size
        centers = _anchor_centers((in_w, in_h), stride, anchors)
        if len(centers) != len(scores) or len(bbox_raw) != len(scores):
            raise ValueError("panjang keluaran skor/bbox SCRFD tidak konsisten")
        if kps_raw is not None and len(kps_raw) != len(scores):
            raise ValueError("panjang keluaran landmark SCRFD tidak konsisten")

        mask = np.isfinite(scores) & (scores >= score_threshold)
        if not np.any(mask):
            continue
        pos = np.nonzero(mask)[0]
        selected_scores = scores[pos]
        selected_centers = centers[pos]
        selected_bbox = bbox_raw[pos] * stride
        x1 = (selected_centers[:, 0] - selected_bbox[:, 0]) * scale_x
        y1 = (selected_centers[:, 1] - selected_bbox[:, 1]) * scale_y
        x2 = (selected_centers[:, 0] + selected_bbox[:, 2]) * scale_x
        y2 = (selected_centers[:, 1] + selected_bbox[:, 3]) * scale_y

        selected_landmarks: list[tuple[tuple[float, float], ...]] = []
        if kps_raw is not None:
            selected_kps = kps_raw[pos] * stride
            for k in range(len(pos)):
                selected_landmarks.append(
                    tuple(
                        (
                            float(selected_centers[k, 0] + selected_kps[k, 2 * j]) * scale_x,
                            float(selected_centers[k, 1] + selected_kps[k, 2 * j + 1]) * scale_y,
                        )
                        for j in range(5)
                    )
                )
        else:
            selected_landmarks = [() for _ in pos]

        for item in range(len(pos)):
            clipped = _clip_box(
                float(x1[item]),
                float(y1[item]),
                float(x2[item] - x1[item]),
                float(y2[item] - y1[item]),
                (frame_w, frame_h),
            )
            if clipped is None:
                continue
            clipped_x, clipped_y, clipped_w, clipped_h = clipped
            all_boxes_xyxy.append(
                (
                    clipped_x,
                    clipped_y,
                    clipped_x + clipped_w,
                    clipped_y + clipped_h,
                )
            )
            all_scores.append(float(selected_scores[item]))
            if selected_landmarks[item]:
                landmarks = tuple(
                    (float(point[0]), float(point[1])) for point in selected_landmarks[item]
                )
            elif use_kps:
                landmarks = ()
            else:
                landmarks = ()
            all_landmarks.append(landmarks)

    if not all_boxes_xyxy:
        return []

    boxes_array = np.asarray(all_boxes_xyxy, dtype=np.float64)
    scores_array = np.asarray(all_scores, dtype=np.float64)
    keep = _nms_indices(boxes_array, scores_array, nms_threshold)
    result: list[FaceBox] = []
    for index in keep:
        x1, y1, x2, y2 = boxes_array[index]
        result.append(
            FaceBox(
                x=float(x1),
                y=float(y1),
                w=float(x2 - x1),
                h=float(y2 - y1),
                score=float(scores_array[index]),
                landmarks=all_landmarks[index],
            )
        )
    return result


class ScrfdBackend(Protocol):
    """Adaptor kecil inferensi SCRFD ONNX."""

    def infer(self, blob: np.ndarray) -> Sequence[np.ndarray]: ...


class _OpenCVScrfdBackend:
    def __init__(self, model_path: str | Path) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"berkas model SCRFD tidak ditemukan: {path}")
        try:
            self._net = cv2.dnn.readNetFromONNX(str(path))
        except cv2.error as exc:
            raise RuntimeError(f"gagal memuat model SCRFD: {path}") from exc
        self._output_names = list(self._net.getUnconnectedOutLayersNames())

    def infer(self, blob: np.ndarray) -> Sequence[np.ndarray]:
        self._net.setInput(blob)
        raw = self._net.forward(self._output_names) if self._output_names else self._net.forward()
        if isinstance(raw, np.ndarray):
            return [raw]
        if isinstance(raw, (list, tuple)):
            return [np.asarray(item) for item in raw]
        return [np.asarray(raw)]


class ScrfdFaceDetector:
    """Implementasi `FaceDetector` untuk SCRFD-500M (ONNX via OpenCV DNN)."""

    model_version = "scrfd-500m"

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        score_threshold: float = DEFAULT_SCRFD_SCORE_THRESHOLD,
        nms_threshold: float = DEFAULT_SCRFD_NMS_THRESHOLD,
        input_size: tuple[int, int] = DEFAULT_SCRFD_INPUT_SIZE,
        strides: Sequence[int] = DEFAULT_SCRFD_STRIDES,
        num_anchors: int = DEFAULT_SCRFD_NUM_ANCHORS,
        use_kps: bool = True,
        backend: ScrfdBackend | None = None,
    ) -> None:
        _validate_threshold("score_threshold", score_threshold)
        _validate_threshold("nms_threshold", nms_threshold)
        self.score_threshold = float(score_threshold)
        self.nms_threshold = float(nms_threshold)
        self.input_size = _validate_size("input_size", input_size)
        if not strides or any(
            isinstance(stride, bool) or not isinstance(stride, int) or stride <= 0
            for stride in strides
        ):
            raise ValueError("strides harus berisi bilangan bulat positif")
        if isinstance(num_anchors, bool) or not isinstance(num_anchors, int) or num_anchors < 1:
            raise ValueError("num_anchors harus bilangan bulat positif")
        self.strides = tuple(int(stride) for stride in strides)
        self.num_anchors = num_anchors
        self.use_kps = use_kps

        if backend is None:
            if model_path is None:
                raise ValueError("model_path wajib bila backend SCRFD tidak diberikan")
            backend = _OpenCVScrfdBackend(model_path)
        self._backend = backend

    def detect(self, frame: Frame) -> list[FaceBox]:
        image = _frame_image(frame)
        height, width = image.shape[:2]
        resized, (in_w, in_h) = _resize_for_input(image, self.input_size)
        blob = cv2.dnn.blobFromImage(
            resized,
            scalefactor=1.0 / 128.0,
            size=(in_w, in_h),
            mean=(127.5, 127.5, 127.5),
            swapRB=True,
        )
        outputs = self._backend.infer(blob)
        return decode_scrfd_outputs(
            outputs,
            frame_size=(width, height),
            input_size=(in_w, in_h),
            strides=self.strides,
            num_anchors=self.num_anchors,
            score_threshold=self.score_threshold,
            nms_threshold=self.nms_threshold,
            use_kps=self.use_kps,
        )


class FakeFaceDetector:
    """Detektor palsu untuk uji pipeline tanpa model atau citra wajah."""

    model_version = "fake"

    def __init__(
        self,
        boxes: Sequence[FaceBox] = (),
        *,
        callback: Callable[[Frame], Sequence[FaceBox]] | None = None,
    ) -> None:
        self._boxes = list(boxes)
        self._callback = callback
        self.calls: list[int] = []

    def detect(self, frame: Frame) -> list[FaceBox]:
        if not isinstance(frame, Frame):
            raise TypeError("detect membutuhkan Frame")
        self.calls.append(frame.index)
        if self._callback is not None:
            return list(self._callback(frame))
        return list(self._boxes)


def _normalize_model_name(model: str) -> str:
    if not isinstance(model, str) or not model.strip():
        raise ValueError("nama model detektor harus berupa teks")
    key = model.strip().lower().replace("_", "-")
    if key in {"yunet", "yunet-face", "face-yunet"}:
        return MODEL_YUNET
    if key in {"scrfd", "scrfd-500m", "scrfd500m", "scrfd-500"}:
        return MODEL_SCRFD
    raise ValueError(
        f"model detektor tidak dikenal: {model!r}; pilih '{MODEL_YUNET}' atau '{MODEL_SCRFD}'"
    )


def create_detector(
    model: str = MODEL_YUNET,
    *,
    model_path: str | Path | None = None,
    **kwargs: object,
) -> YuNetFaceDetector | ScrfdFaceDetector:
    """Pilih implementasi `FaceDetector` lewat parameter `model`."""

    kind = _normalize_model_name(model)
    if kind == MODEL_YUNET:
        return YuNetFaceDetector(model_path, **kwargs)  # type: ignore[arg-type]
    return ScrfdFaceDetector(model_path, **kwargs)  # type: ignore[arg-type]


__all__ = [
    "DEFAULT_SCRFD_INPUT_SIZE",
    "DEFAULT_SCRFD_NMS_THRESHOLD",
    "DEFAULT_SCRFD_SCORE_THRESHOLD",
    "DEFAULT_YUNET_NMS_THRESHOLD",
    "DEFAULT_YUNET_SCORE_THRESHOLD",
    "FakeFaceDetector",
    "MODEL_SCRFD",
    "MODEL_YUNET",
    "ScrfdBackend",
    "ScrfdFaceDetector",
    "YuNetBackend",
    "YuNetFaceDetector",
    "create_detector",
    "decode_scrfd_outputs",
    "decode_yunet_output",
]
