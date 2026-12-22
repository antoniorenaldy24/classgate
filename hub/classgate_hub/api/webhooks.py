"""Webhook WhatsApp dari Meta.

Pemilik: ST — ST-13.
Rujukan: SSOT §8.8, §9.6; C300 §6.

Pemanggilnya bukan pengguna, jadi pengganti RBAC adalah token tantangan (GET)
dan tanda tangan ``X-Hub-Signature-256`` atas isi mentah (POST).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import SecretStr
from sqlalchemy.orm import Session

from classgate_hub.db import get_db
from classgate_hub.dispatcher import apply_webhook
from classgate_hub.errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["webhooks"])

MAX_BODY = 256 * 1024


def _secret(value: SecretStr | None) -> bytes:
    return value.get_secret_value().encode() if value is not None else b""


async def require_meta_signature(
    request: Request, x_hub_signature_256: Annotated[str, Header()] = ""
) -> bytes:
    """Isi mentah yang tanda tangannya cocok dengan app secret; selain itu 401."""

    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise ApiError("ISI_TERLALU_BESAR", "Isi webhook terlalu besar.", status_code=413)
    secret = _secret(request.app.state.settings.whatsapp_app_secret)
    expected = "sha256=" + hmac.new(secret, bytes(body), hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(expected.encode(), x_hub_signature_256.encode()):
        raise ApiError("TANDA_TANGAN_SALAH", "Tanda tangan webhook salah.", status_code=401)
    return bytes(body)


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify_webhook(
    request: Request,
    mode: Annotated[str, Query(alias="hub.mode")] = "",
    token: Annotated[str, Query(alias="hub.verify_token")] = "",
    challenge: Annotated[str, Query(alias="hub.challenge", max_length=256)] = "",
) -> str:
    """Jawab tantangan pendaftaran webhook."""

    expected = _secret(request.app.state.settings.whatsapp_verify_token)
    valid = bool(expected) and hmac.compare_digest(expected, token.encode())
    if mode != "subscribe" or not valid:
        raise ApiError("TOKEN_SALAH", "Token verifikasi salah.", status_code=403)
    return challenge


@router.post("/webhooks/whatsapp")
def receive_status(
    body: Annotated[bytes, Depends(require_meta_signature)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, int]:
    """Perbarui status kirim pesan."""

    try:
        payload: Any = json.loads(body)
    except ValueError as exc:
        raise ApiError("JSON_TIDAK_VALID", "Isi webhook bukan JSON.", status_code=400) from exc
    return {"diperbarui": apply_webhook(db, payload)}


__all__ = ["router"]
