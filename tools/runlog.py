"""Catatan uji lab yang tetap tersimpan walau proses dihentikan di tengah jalan.

Pemilik: ST dan SC. ID tugas: J-06, SC-01.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path
from types import FrameType

from classgate_common.timeutil import now_wib

_STOP_SIGNALS = [
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
]


def _interrupt(_signum: int, _frame: FrameType | None) -> None:
    # uv meneruskan sinyal ke anaknya dan Ctrl+C sering ditekan dua kali;
    # sinyal kedua tidak boleh memotong penulisan ringkasan dan laporan.
    for number in _STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)
    raise KeyboardInterrupt


def interrupt_on_stop_signals() -> None:
    """Perlakukan ``kill`` dan terminal yang ditutup seperti satu kali Ctrl+C.

    Sinyal yang sengaja diabaikan induknya (``nohup``, proses latar) tetap diabaikan.
    """

    for number in _STOP_SIGNALS:
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, _interrupt)


class RunLog:
    """Berkas teks; tiap baris berjam WIB dan langsung ditulis ke disk.

    Membuat berkas di konstruktor, sehingga folder yang tidak bisa ditulis
    menggagalkan uji di awal, bukan setelah 60 menit.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._warned = False
        with path.open("a", encoding="utf-8"):
            pass

    def write(self, text: str) -> None:
        clock = f"{now_wib():%Y-%m-%d %H:%M:%S}"
        lines = "".join(f"{clock} {line}\n" for line in text.rstrip("\n").split("\n"))
        with self._lock:
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(lines)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                if not self._warned:
                    self._warned = True
                    print(f"PERINGATAN: catatan gagal ditulis: {exc.strerror}", file=sys.stderr)


__all__ = ["RunLog", "interrupt_on_stop_signals"]
