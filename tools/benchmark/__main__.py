"""CLI harness benchmark pipeline visi ClassGate (SC-01).

Contoh decode dari berkas video sintetis (tanpa model ONNX):

    python -m tools.benchmark \
        --source data/video-sintetis.mp4 \
        --machine laptop-internal \
        --label internal

Contoh dari URL RTSP (kredensial lewat variabel lingkungan, jangan ditulis
ke repo/log):

    export CLASSGATE_RTSP_URL='rtsp://user:pass@host:554/stream1'
    python -m tools.benchmark \
        --source env:CLASSGATE_RTSP_URL \
        --machine vm-node-x1 \
        --label internal \
        --yunet-model models/yunet.onnx \
        --scrfd-model models/scrfd-500m.onnx \
        --sface-model models/sface.onnx \
        --mobilefacenet-model models/mobilefacenet.onnx \
        --iresnet-model models/iresnet50.onnx \
        --pad-model models/minifasnet.onnx

Mode ``rtsp-soak`` untuk uji penerimaan Wi-Fi (default 60 menit):

    python -m tools.benchmark \
        --mode rtsp-soak \
        --source env:CLASSGATE_RTSP_URL \
        --machine vm-node-x1 \
        --label internal \
        --duration-s 3600
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tools.runlog import RunLog, interrupt_on_stop_signals

from . import (
    DEFAULT_BATCH_CROPS,
    DEFAULT_DECODE_FRAMES,
    DEFAULT_EXPECTED_FPS,
    DEFAULT_MAX_CROPS,
    DEFAULT_MODEL_FRAMES,
    DEFAULT_MODEL_ITERATIONS,
    DEFAULT_PROC_FPS,
    DEFAULT_RECONNECT_INITIAL_S,
    DEFAULT_RECONNECT_MAX_S,
    DEFAULT_SOAK_DURATION_S,
    DEFAULT_TIMEOUT_S,
    DEFAULT_WARMUP,
    LABEL_INTERNAL,
    MODE_FULL,
    MODE_SOAK,
    VALID_LABELS,
    VALID_MODES,
    BenchmarkError,
    BenchmarkReport,
    BenchmarkSettings,
    WorkloadResult,
    default_report_paths,
    resolve_source_spec,
    run_full_benchmark,
    run_soak_benchmark,
    write_report_json,
    write_report_markdown,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.benchmark",
        description=(
            "Benchmark decode video/RTSP 720p vs 1080p, detektor YuNet vs "
            "SCRFD-500M, 3 pengenal, PAD, dan mode rtsp-soak. Semua citra hanya "
            "diproses di RAM; laporan memuat metadata sumber yang disanitasi."
        ),
    )
    parser.add_argument(
        "--source",
        required=True,
        help=(
            "berkas video lokal, URL RTSP, atau env:NAMA_VARIABEL yang berisi URL "
            "(nilai variabel tidak pernah dicetak)"
        ),
    )
    parser.add_argument(
        "--source-720",
        default=None,
        help="sumber khusus decode target 720p (default: --source)",
    )
    parser.add_argument(
        "--source-1080",
        default=None,
        help="sumber khusus decode target 1080p (default: --source)",
    )
    parser.add_argument(
        "--machine",
        required=True,
        help="nama mesin untuk laporan, mis. laptop-internal atau vm-node-x1",
    )
    parser.add_argument(
        "--label",
        choices=sorted(VALID_LABELS),
        default=LABEL_INTERNAL,
        help="internal (VM/laptop) atau pc-tu (hanya untuk run PC TU asli)",
    )
    parser.add_argument(
        "--mode",
        choices=sorted(VALID_MODES),
        default=MODE_FULL,
        help="full (decode + model) atau rtsp-soak (uji putus/pulih/frame hilang)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("reports"),
        help="direktori default laporan (default: reports)",
    )
    parser.add_argument("--out-json", type=Path, default=None, help="path laporan JSON")
    parser.add_argument("--out-md", type=Path, default=None, help="path ringkasan Markdown")
    parser.add_argument(
        "--tanggal",
        default=None,
        help="tanggal laporan YYYY-MM-DD (default: hari ini WIB)",
    )
    parser.add_argument(
        "--require-pass",
        action="store_true",
        help="keluar dengan kode 2 bila mode rtsp-soak tidak lulus ambang SSOT §4.3",
    )

    model = parser.add_argument_group("model ONNX opsional (tidak di-commit)")
    model.add_argument("--yunet-model", type=Path, default=None, help="path model YuNet")
    model.add_argument("--scrfd-model", type=Path, default=None, help="path model SCRFD-500M")
    model.add_argument("--sface-model", type=Path, default=None, help="path model SFace w600k")
    model.add_argument(
        "--mobilefacenet-model",
        type=Path,
        default=None,
        help="path model MobileFaceNet w600k",
    )
    model.add_argument(
        "--iresnet-model", type=Path, default=None, help="path model IResNet-50 w600k"
    )
    model.add_argument("--pad-model", type=Path, default=None, help="path model MiniFASNet")

    bench = parser.add_argument_group("parameter benchmark")
    bench.add_argument(
        "--proc-fps", type=float, default=DEFAULT_PROC_FPS, help="batas fps proses (default 12)"
    )
    bench.add_argument(
        "--decode-frames",
        type=int,
        default=DEFAULT_DECODE_FRAMES,
        help="jumlah frame terukur per target decode (default 120)",
    )
    bench.add_argument(
        "--model-frames",
        type=int,
        default=DEFAULT_MODEL_FRAMES,
        help="jumlah frame untuk benchmark model (default 30)",
    )
    bench.add_argument(
        "--model-iterations",
        type=int,
        default=DEFAULT_MODEL_ITERATIONS,
        help="jumlah panggilan terukur per kandidat model (default 30)",
    )
    bench.add_argument(
        "--warmup",
        type=int,
        default=DEFAULT_WARMUP,
        help="jumlah panggilan pemanasan sebelum diukur (default 3)",
    )
    bench.add_argument(
        "--batch-crops",
        type=int,
        default=DEFAULT_BATCH_CROPS,
        help="jumlah crop per panggilan pengenal/PAD (default 3)",
    )
    bench.add_argument(
        "--max-crops",
        type=int,
        default=DEFAULT_MAX_CROPS,
        help="batas crop yang diekstrak dari frame model (default 30)",
    )
    bench.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help="batas waktu per sumber decode/pengumpulan frame dalam detik (default 60)",
    )

    soak = parser.add_argument_group("parameter rtsp-soak")
    soak.add_argument(
        "--duration-s",
        type=float,
        default=DEFAULT_SOAK_DURATION_S,
        help="durasi soak dalam detik (default 3600 = 60 menit)",
    )
    soak.add_argument(
        "--expected-fps",
        type=float,
        default=DEFAULT_EXPECTED_FPS,
        help="fps acuan untuk menghitung frame hilang (default 15)",
    )
    soak.add_argument(
        "--reconnect-initial-s",
        type=float,
        default=DEFAULT_RECONNECT_INITIAL_S,
        help="backoff reconnect awal dalam detik (default 0.5)",
    )
    soak.add_argument(
        "--reconnect-max-s",
        type=float,
        default=DEFAULT_RECONNECT_MAX_S,
        help="backoff reconnect maksimum dalam detik (default 5)",
    )
    return parser


def _print_workload(
    prefix: str,
    result: WorkloadResult,
    *,
    name: str | None = None,
) -> None:
    label = name or result.id
    if result.latency is not None and result.resources is not None:
        print(
            f"{prefix} {label}: median {result.latency.median_ms:.3f} ms, "
            f"p95 {result.latency.p95_ms:.3f} ms, n={result.latency.count}, "
            f"CPU {result.resources.cpu_pct_per_vcpu:.3f}% vCPU, "
            f"RSS puncak {result.resources.peak_rss_mb:.3f} MB"
        )
        return
    detail = f" — {result.detail}" if result.detail else ""
    print(f"{prefix} {label}: {result.status}{detail}")


def _print_summary(
    report: BenchmarkReport,
    *,
    json_path: Path,
    markdown_path: Path,
) -> None:
    print(f"Mode: {report.mode}")
    print(f"Label: {report.label}")
    print(f"Mesin: {report.machine}")
    print(f"Tanggal (WIB): {report.tanggal}")
    print(f"Sumber: {report.source_kind} — {report.source}")
    for key, result in report.decode.items():
        _print_workload("Decode", result, name=key)
    if report.mode == MODE_FULL:
        for result in report.detectors.values():
            _print_workload("Detektor", result)
        for result in report.recognizers.values():
            _print_workload("Pengenal", result)
        if report.pad is not None:
            _print_workload("PAD", report.pad)
    if report.soak is not None:
        soak = report.soak
        print(
            f"Soak: putus {soak.disconnect_count}, pulih maks {soak.max_recovery_s:.3f} s, "
            f"frame hilang {soak.frame_loss_pct:.3f}% "
            f"({soak.lost_frames:.1f}/{soak.expected_frames:.1f}), "
            f"lulus ambang: {'ya' if soak.passed else 'tidak'}"
        )
        if soak.loss_while_connected_pct is not None:
            print(f"Frame hilang saat tersambung: {soak.loss_while_connected_pct:.3f}%")
        if soak.received_fps is not None and soak.first_frame_after_s is not None:
            print(
                f"Diterima {soak.received_fps:.1f} fps (diharapkan {soak.expected_fps:g}); "
                f"frame pertama setelah {soak.first_frame_after_s:.1f} s"
            )
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    print("Verifikasi manusia: belum")
    for warning in report.warnings:
        print(f"peringatan: {warning}")


def _resolve_output_paths(
    args: argparse.Namespace,
) -> tuple[Path, Path]:
    default_json, default_md = default_report_paths(
        args.machine,
        tanggal=args.tanggal,
        directory=args.out_dir,
    )
    if args.out_json is not None:
        json_path = args.out_json
        markdown_path = args.out_md if args.out_md is not None else args.out_json.with_suffix(".md")
    else:
        json_path = default_json
        markdown_path = args.out_md if args.out_md is not None else default_md
    return json_path, markdown_path


def _run_full(args: argparse.Namespace) -> BenchmarkReport:
    settings = BenchmarkSettings(
        proc_fps=args.proc_fps,
        decode_frames=args.decode_frames,
        model_frames=args.model_frames,
        model_iterations=args.model_iterations,
        warmup=args.warmup,
        batch_crops=args.batch_crops,
        max_crops=args.max_crops,
    )
    detector_paths: dict[str, Path] = {}
    if args.yunet_model is not None:
        detector_paths["yunet"] = args.yunet_model
    if args.scrfd_model is not None:
        detector_paths["scrfd-500m"] = args.scrfd_model
    recognizer_paths: dict[str, Path] = {}
    if args.sface_model is not None:
        recognizer_paths["sface-w600k"] = args.sface_model
    if args.mobilefacenet_model is not None:
        recognizer_paths["mobilefacenet-w600k"] = args.mobilefacenet_model
    if args.iresnet_model is not None:
        recognizer_paths["iresnet50-w600k"] = args.iresnet_model
    return run_full_benchmark(
        source=args.source,
        source_720=args.source_720,
        source_1080=args.source_1080,
        label=args.label,
        machine=args.machine,
        detector_paths=detector_paths,
        recognizer_paths=recognizer_paths,
        pad_path=args.pad_model,
        settings=settings,
        timeout_s=args.timeout,
        tanggal=args.tanggal,
    )


def _run_soak(args: argparse.Namespace, log: RunLog) -> BenchmarkReport:
    def on_event(text: str) -> None:
        log.write(text)
        print(f"soak: {text}", file=sys.stderr, flush=True)

    log.write(f"MULAI soak {args.duration_s:.0f} s di {args.machine}")
    print(f"Catatan berjalan: {log.path}", flush=True)
    interrupt_on_stop_signals()
    return run_soak_benchmark(
        source=args.source,
        label=args.label,
        machine=args.machine,
        duration_s=args.duration_s,
        expected_fps=args.expected_fps,
        reconnect_initial_s=args.reconnect_initial_s,
        reconnect_max_s=args.reconnect_max_s,
        tanggal=args.tanggal,
        on_event=on_event,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        json_path, markdown_path = _resolve_output_paths(args)
        if args.mode == MODE_SOAK:
            if not resolve_source_spec(args.source).lower().startswith("rtsp://"):
                raise BenchmarkError("mode rtsp-soak membutuhkan URL RTSP (rtsp://...)")
            log = RunLog(json_path.resolve().with_suffix(".log"))
            report = _run_soak(args, log)
        else:
            report = _run_full(args)
        written_json = write_report_json(report, json_path)
        written_md = write_report_markdown(report, markdown_path)
    except (BenchmarkError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.mode == MODE_SOAK and report.soak is not None:
        log.write("SELESAI" if report.soak.completed else "TERHENTI, laporan sebagian ditulis")
    _print_summary(report, json_path=written_json, markdown_path=written_md)
    if args.require_pass and report.soak is not None and not report.soak.passed:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
