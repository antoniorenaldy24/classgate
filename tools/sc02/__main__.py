"""CLI SC-02: validasi label, kunci, enkripsi, dan rekam RTSP terenkripsi."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import (
    DEFAULT_CHUNK_BYTES,
    Sc02Error,
    create_key_file,
    decrypt_file,
    encrypt_file,
    load_sc02_key,
    record_rtsp_encrypted,
    validate_attack_file,
    validate_labels_file,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.sc02",
        description=(
            "Alat SC-02: validasi labels.csv/log serangan dan rekam video C100 "
            "terenkripsi di luar repo Git."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    labels = subparsers.add_parser(
        "validate-labels",
        help="validasi labels.csv terhadap kriteria SC-02",
    )
    labels.add_argument("--file", type=Path, required=True, help="path labels.csv")
    labels.add_argument("--json", type=Path, dest="json_path", help="tulis ringkasan JSON")

    attacks = subparsers.add_parser(
        "validate-attacks",
        help="validasi log serangan foto cetak/layar HP",
    )
    attacks.add_argument("--file", type=Path, required=True, help="path log serangan CSV")
    attacks.add_argument("--json", type=Path, dest="json_path", help="tulis ringkasan JSON")

    keygen = subparsers.add_parser("keygen", help="buat kunci AES-256 32 byte (0600) di luar repo")
    keygen.add_argument("--key-file", type=Path, required=True, help="path kunci di luar repo")
    keygen.add_argument("--force", action="store_true", help="timpa kunci yang ada (hati-hati)")

    encrypt = subparsers.add_parser(
        "encrypt-file",
        help="enkripsi berkas rekaman menjadi wadah .cgv",
    )
    encrypt.add_argument("--in", dest="input_path", type=Path, required=True)
    encrypt.add_argument("--out", dest="output_path", type=Path, required=True)
    encrypt.add_argument("--key-file", type=Path, required=True)
    encrypt.add_argument("--force", action="store_true")

    decrypt = subparsers.add_parser(
        "decrypt-file",
        help="dekripsi sementara wadah .cgv ke luar repo",
    )
    decrypt.add_argument("--in", dest="input_path", type=Path, required=True)
    decrypt.add_argument("--out", dest="output_path", type=Path, required=True)
    decrypt.add_argument("--key-file", type=Path, required=True)
    decrypt.add_argument("--force", action="store_true")

    record = subparsers.add_parser(
        "record",
        help="rekam RTSP (tanpa audio) langsung ke wadah .cgv terenkripsi",
    )
    record.add_argument(
        "--source",
        required=True,
        help="URL RTSP atau env:NAMA_VARIABEL; gunakan relay lab tanpa kredensial",
    )
    record.add_argument("--out", dest="output_path", type=Path, required=True)
    record.add_argument("--key-file", type=Path, required=True)
    record.add_argument("--ffmpeg-bin", default="ffmpeg")
    record.add_argument(
        "--duration-s",
        type=float,
        default=None,
        help="batas durasi (default: rekam sampai Ctrl+C)",
    )
    record.add_argument("--catatan", default="", help="catatan sesi (tanpa nama/data asli)")
    record.add_argument("--force", action="store_true")
    return parser


def _write_json_report(path: Path, payload: dict[str, Any]) -> Path:
    target = path.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target


def _run_validate_labels(args: argparse.Namespace) -> int:
    report = validate_labels_file(args.file)
    print(f"Validasi labels.csv SC-02: {'LULUS' if report.passed else 'GAGAL'}")
    print(
        f"Baris: {report.total_rows} | masuk: {report.total_masuk} | keluar: {report.total_keluar}"
    )
    print(
        f"Relawan: {len(report.identities)} | terdaftar: {report.registered} | "
        f"tidak terdaftar: {report.unregistered}"
    )
    for item in report.identities:
        status = "terdaftar" if item.terdaftar else "tidak terdaftar"
        print(f"- {item.identitas}: masuk {item.masuk}, keluar {item.keluar} ({status})")
    for error in report.errors:
        print(f"galat: {error}")
    for warning in report.warnings:
        print(f"peringatan: {warning}")
    if args.json_path is not None:
        target = _write_json_report(args.json_path, report.to_dict())
        print(f"JSON: {target}")
    return 0 if report.passed else 2


def _run_validate_attacks(args: argparse.Namespace) -> int:
    report = validate_attack_file(args.file)
    print(f"Validasi log serangan SC-02: {'LULUS' if report.passed else 'GAGAL'}")
    print(
        f"Total: {report.total} | foto cetak: {report.foto_cetak} | "
        f"layar ponsel: {report.layar_ponsel}"
    )
    print(f"Identitas: {', '.join(report.identities) if report.identities else '-'}")
    for error in report.errors:
        print(f"galat: {error}")
    for warning in report.warnings:
        print(f"peringatan: {warning}")
    if args.json_path is not None:
        target = _write_json_report(args.json_path, report.to_dict())
        print(f"JSON: {target}")
    return 0 if report.passed else 2


def _run_keygen(args: argparse.Namespace) -> int:
    target = create_key_file(args.key_file, overwrite=args.force)
    print(f"Kunci AES-256 dibuat: {target}")
    print("Simpan kunci terpisah dari rekaman dan jangan pernah commit ke Git.")
    return 0


def _run_encrypt(args: argparse.Namespace) -> int:
    key = load_sc02_key(args.key_file)
    stats = encrypt_file(
        args.input_path,
        args.output_path,
        key,
        chunk_bytes=DEFAULT_CHUNK_BYTES,
        overwrite=args.force,
    )
    print(f"Terenkripsi: {args.output_path} ({stats.plaintext_bytes} byte, {stats.chunks} blok)")
    print("Hapus berkas plaintext sumber setelah memastikan hasil dekripsi valid.")
    return 0


def _run_decrypt(args: argparse.Namespace) -> int:
    key = load_sc02_key(args.key_file)
    stats = decrypt_file(
        args.input_path,
        args.output_path,
        key,
        overwrite=args.force,
    )
    print(f"Terdekripsi: {args.output_path} ({stats.plaintext_bytes} byte, {stats.chunks} blok)")
    print("Plaintext berada di luar repo; hapus setelah analisis selesai.")
    return 0


def _run_record(args: argparse.Namespace) -> int:
    key = load_sc02_key(args.key_file)
    result = record_rtsp_encrypted(
        args.source,
        args.output_path,
        key,
        ffmpeg=args.ffmpeg_bin,
        duration_s=args.duration_s,
        catatan=args.catatan,
        overwrite=args.force,
    )
    print(f"Rekaman: {result.path}")
    print(f"Manifest: {result.manifest_path}")
    print(f"Data: {result.plaintext_bytes} byte, {result.chunks} blok")
    print(f"Mulai: {result.mulai} | Selesai: {result.selesai}")
    if result.interrupted:
        print("Dihentikan dengan Ctrl+C; wadah terenkripsi ditutup.")
    if result.stderr:
        print(f"Diagnostik ffmpeg: {result.stderr}", file=sys.stderr)
    if not result.ok:
        print(f"error: ffmpeg berhenti dengan kode {result.returncode}", file=sys.stderr)
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate-labels":
            return _run_validate_labels(args)
        if args.command == "validate-attacks":
            return _run_validate_attacks(args)
        if args.command == "keygen":
            return _run_keygen(args)
        if args.command == "encrypt-file":
            return _run_encrypt(args)
        if args.command == "decrypt-file":
            return _run_decrypt(args)
        if args.command == "record":
            return _run_record(args)
    except (Sc02Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("dibatalkan", file=sys.stderr)
        return 130
    parser.error("perintah tidak dikenal")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
