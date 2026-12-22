"""Titik masuk layanan node.

Pemilik: ST — ST-18.
Rujukan: SSOT §5.2, §7.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading

from .runner import ConfigurationError, NodeService, NodeSettings, PipelineStuck

EXIT_CONFIG = 78
"""Unit systemd tidak memulai ulang untuk kode ini."""


def main() -> int:
    """Jalankan node sampai SIGTERM/SIGINT; kode keluar bukan nol berarti gagal."""

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    try:
        NodeService(NodeSettings.from_env()).run(stop)
    except ConfigurationError as exc:
        print(f"Konfigurasi node salah: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except PipelineStuck as exc:
        print(f"Node dimulai ulang: {exc}", file=sys.stderr)
        sys.stderr.flush()
        # Thread OpenCV yang macet dapat menahan proses keluar.
        os._exit(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
