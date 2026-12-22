"""Klien Graph API WhatsApp. Satu-satunya jalur keluar ke WhatsApp (INV-07).

Pemilik: ST — ST-13.
Rujukan: SSOT §9.6; C300 §8.4.
"""

from __future__ import annotations

import re
from typing import Final

import httpx

GRAPH_URL: Final = "https://graph.facebook.com"
TEMPLATE: Final = "classgate_alfa_v1"
TIMEOUT_S: Final = 10.0

_NOT_SENT: Final = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_GATEWAY_STATUS: Final = frozenset({502, 504})


class SendRejected(Exception):
    """Pesan pasti tidak terkirim; aman dicoba lagi."""


class SendUnknown(Exception):
    """Tidak jelas terkirim atau tidak; tidak boleh dicoba lagi (INV-07)."""


def normalize_phone(value: str | None) -> str | None:
    """Nomor internasional tanpa ``+``; None bila tidak valid."""

    digits = re.sub(r"[\s().-]", "", value or "").removeprefix("+")
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    return digits if re.fullmatch(r"[1-9][0-9]{7,14}", digits) else None


class GraphApiClient:
    """Kirim templat ``classgate_alfa_v1``."""

    def __init__(
        self,
        *,
        token: str,
        phone_number_id: str,
        version: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._path = f"/{version}/{phone_number_id}/messages"
        self._http = httpx.Client(
            base_url=GRAPH_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=TIMEOUT_S,
            transport=transport,
        )

    def close(self) -> None:
        """Tutup koneksi."""

        self._http.close()

    def send(self, to: str, parameters: list[str]) -> str:
        """Kirim satu pesan dan kembalikan ``wa_message_id``."""

        body = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {
                "name": TEMPLATE,
                "language": {"code": "id"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": " ".join(item.split())} for item in parameters
                        ],
                    }
                ],
            },
        }
        try:
            response = self._http.post(self._path, json=body)
        except _NOT_SENT as exc:
            raise SendRejected(type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise SendUnknown(type(exc).__name__) from exc
        if response.status_code in _GATEWAY_STATUS:
            raise SendUnknown(f"HTTP {response.status_code}")
        if not response.is_success:
            raise SendRejected(f"HTTP {response.status_code}")
        try:
            message_id = response.json()["messages"][0]["id"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise SendUnknown("balasan tanpa id pesan") from exc
        return str(message_id)


__all__ = ["GraphApiClient", "SendRejected", "SendUnknown", "normalize_phone"]
