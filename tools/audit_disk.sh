#!/usr/bin/env bash
# ST-19 / TC-36: pastikan disk node bebas citra dan template hanya berisi ciphertext.
#   sudo tools/audit_disk.sh                 # lokasi bawaan node
#   tools/audit_disk.sh /folder [...]        # folder tertentu
# Kode keluar 0 = bersih, 1 = ada temuan, 2 = tidak semua lokasi dapat dibaca.
# Hanya membaca. Rujukan: SSOT §3 (INV-01, INV-02), NF-10.
set -euo pipefail
exec python3 -I - "$@" <<'PY'
import array, math, os, re, sqlite3, sys
from pathlib import Path

DEFAULT = ["/var/lib/classgate", "/opt/classgate", "/tmp", "/var/tmp", "/var/crash",
           "/var/lib/systemd/coredump", "/home", "/root"]
SKIP = {".venv", ".git", "node_modules"}
STATIC = ("/opt/classgate/hub/static", "/opt/classgate/docs")
SUFFIX = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tif", ".tiff", ".mp4", ".avi",
          ".mkv", ".mov", ".webm", ".h264", ".264", ".hevc", ".ts", ".npy", ".npz", ".raw"}
HEADER = re.compile(rb"\xff\xd8\xff|\x89PNG\r\n|BM.{4}\0\0\0\0|GIF8|II\*\0|MM\0\*|RIFF.{4}(WEBP|AVI )"
                    rb"|.{4}ftyp|\x1aE\xdf\xa3|\0\0\0\x01[\x67\x40\x42]|\x93NUMPY|\x7fELF.{12}\x04\0", re.S)
INSIDE = re.compile(rb"\xff\xd8\xff[\xe0\xe1]..(JFIF|Exif)|\x89PNG\r\n\x1a\n|RIF[F].{4}WEBPVP8|\x93NUMPY", re.S)
findings, unread, files, vectors = [], [], 0, 0

def scan_file(path):
    global files
    files += 1
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
            if path.suffix.lower() in SUFFIX or HEADER.match(head):
                findings.append(f"berkas citra/video/dump: {path}")
                return
            tail, block = b"", head
            while block:
                if INSIDE.search(tail + block):
                    findings.append(f"citra di dalam berkas: {path}")
                    return
                tail, block = block[-32:], handle.read(1 << 20)
        if head.startswith(b"SQLite format 3\0"):
            scan_templates(path)
    except OSError as exc:
        unread.append(f"{path}: {exc.strerror}")

def looks_plain(blob):
    """Vektor float32/float64 wajar; ciphertext acak hampir pasti memuat nilai ekstrem."""
    for code, size in (("f", 4), ("d", 8)):
        for cut in {len(blob), len(blob) - 16, len(blob) - 28}:
            if cut >= 16 * size and cut % size == 0:
                values = array.array(code, blob[:cut])
                if all(math.isfinite(v) and abs(v) <= 100 for v in values):
                    return True
    return False

def scan_templates(path):
    global vectors
    try:
        base = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        tables = [r[0] for r in base.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            for row in base.execute(f"PRAGMA table_info('{table}')").fetchall():
                column, kind = row[1], row[2].upper()
                if kind == "BLOB" and (table, column) not in {("template", "nonce"), ("template", "ciphertext")}:
                    findings.append(f"kolom biner tak dikenal: {path} {table}.{column}")
        if "template" in tables:
            for siswa, idx, nonce, blob in base.execute("SELECT siswa_id, idx, nonce, ciphertext FROM template"):
                vectors += 1
                if len(nonce) != 12 or len(blob) <= 16 or looks_plain(blob):
                    findings.append(f"template tidak terenkripsi: {path} {siswa} #{idx}")
        base.close()
    except sqlite3.Error as exc:
        unread.append(f"{path}: {exc}")

roots = [Path(item) for item in (sys.argv[1:] or DEFAULT)]
for root in roots:
    if not root.exists():
        if sys.argv[1:]:
            unread.append(f"{root}: tidak ada")
        continue
    for folder, names, entries in os.walk(root, onerror=lambda e: unread.append(f"{e.filename}: {e.strerror}")):
        names[:] = [n for n in names if n not in SKIP and not os.path.join(folder, n).startswith(STATIC)]
        for entry in entries:
            path = Path(folder, entry)
            if path.is_file() and not path.is_symlink():
                scan_file(path)
for item in findings:
    print("TEMUAN", item)
for item in unread:
    print("TIDAK TERBACA", item)
print(f"{files} berkas diperiksa, {vectors} template, {len(findings)} temuan, {len(unread)} tidak terbaca.")
sys.exit(1 if findings else 2 if unread else 0)
PY
