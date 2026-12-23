"""IndicatorDriver: perintah lampu ke ESP32 tanpa menahan pipeline.

Pemilik: ST — ST-10.
Rujukan: SSOT §5.2, §8.9; contracts/led.md.
"""

from __future__ import annotations

import http.client
import json
import logging
import threading
from typing import Final
from urllib.parse import urlsplit

TIMEOUT_S: Final = 0.3
COLORS: Final = frozenset({"G", "Y", "R"})
MAX_MS: Final = 10_000

logger = logging.getLogger("classgate_node.indicator")


class NullIndicator:
    """Dipakai bila node tidak memiliki modul lampu."""

    errors = 0

    def show(self, color: str, ms: int = 1500) -> None:
        """Tidak melakukan apa pun."""

    def close(self) -> None:
        """Tidak ada yang perlu ditutup."""


class IndicatorDriver:
    """Kirim perintah lewat satu thread; hanya perintah terbaru yang menunggu.

    ``show`` tidak melakukan I/O dan tidak pernah melempar galat, sehingga ESP32
    yang mati hanya menaikkan ``errors``.
    """

    def __init__(self, url: str, token: str, *, timeout_s: float = TIMEOUT_S) -> None:
        parts = urlsplit(url)
        if parts.scheme != "http" or not parts.hostname:
            raise ValueError("alamat lampu harus berbentuk http://<esp32>")
        if not token:
            raise ValueError("token lampu wajib diisi")
        self._host, self._port = parts.hostname, parts.port or 80
        self._path = parts.path.rstrip("/") + "/led"
        self._token = token
        self._timeout_s = timeout_s
        self._wake = threading.Condition()
        self._pending: tuple[str, int] | None = None
        self._closed = False
        self._failing = False
        self.sent = 0
        self.errors = 0
        self._thread = threading.Thread(target=self._run, name="indicator", daemon=True)
        self._thread.start()

    def show(self, color: str, ms: int = 1500) -> None:
        """Antrekan perintah; menggantikan perintah lama yang belum terkirim."""

        with self._wake:
            if color not in COLORS or not isinstance(ms, int) or not 0 < ms <= MAX_MS:
                self.errors += 1
                return
            if not self._closed:
                self._pending = (color, ms)
                self._wake.notify()

    def close(self) -> None:
        """Hentikan thread; perintah yang belum terkirim dibuang."""

        with self._wake:
            self._closed = True
            self._wake.notify()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        while True:
            with self._wake:
                while self._pending is None and not self._closed:
                    self._wake.wait()
                if self._closed:
                    return
                command, self._pending = self._pending, None
            assert command is not None
            try:
                self._post(*command)
            except (OSError, http.client.HTTPException) as exc:
                self.errors += 1
                if not self._failing:
                    logger.warning("lampu tidak menjawab: %s", type(exc).__name__)
                self._failing = True
            else:
                self.sent += 1
                if self._failing:
                    logger.info("lampu pulih setelah %d galat", self.errors)
                self._failing = False

    def _post(self, color: str, ms: int) -> None:
        connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout_s)
        try:
            body = json.dumps({"c": color, "ms": ms, "t": self._token})
            connection.request("POST", self._path, body, {"Content-Type": "application/json"})
            status = connection.getresponse().status
            if status != 204:
                raise http.client.HTTPException(f"status {status}")
        finally:
            connection.close()


def build_indicator(url: str | None, token: str | None) -> IndicatorDriver | NullIndicator:
    """Driver nyata bila alamat diisi; ``NullIndicator`` bila tidak ada modul lampu."""

    if not url:
        return NullIndicator()
    return IndicatorDriver(url, token or "")


__all__ = ["IndicatorDriver", "NullIndicator", "build_indicator"]
