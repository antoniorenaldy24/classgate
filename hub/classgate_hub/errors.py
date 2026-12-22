"""Format galat seragam SSOT §8.8."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

MESSAGES: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "Permintaan tidak valid."),
    401: ("UNAUTHORIZED", "Autentikasi diperlukan."),
    403: ("FORBIDDEN", "Akses ditolak."),
    404: ("NOT_FOUND", "Sumber daya tidak ditemukan."),
    405: ("METHOD_NOT_ALLOWED", "Metode tidak diizinkan."),
    409: ("CONFLICT", "Terjadi konflik data."),
    422: ("VALIDATION_ERROR", "Data permintaan tidak valid."),
    500: ("INTERNAL_ERROR", "Terjadi kesalahan pada server."),
}


class ApiError(Exception):
    """Galat aplikasi dengan kode dan pesan yang stabil untuk API."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail or {}


def error_payload(code: str, message: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    """Bentuk body galat SSOT §8.8."""

    return {"error": {"code": code, "message": message, "detail": detail or {}}}


def _http_error(status_code: int, detail: Any) -> tuple[str, str, dict[str, Any]]:
    code, message = MESSAGES.get(status_code, ("HTTP_ERROR", "Permintaan gagal."))
    if isinstance(detail, dict):
        return code, message, detail
    return code, message, {}


def _login_page(request: Request, exc: ApiError) -> str | None:
    """Halaman web tujuan bila browser membuka layar tanpa sesi yang sah."""

    path = request.url.path
    if (
        request.method != "GET"
        or path.startswith("/api/")
        or "text/html" not in request.headers.get("accept", "")
    ):
        return None
    if exc.code == "GANTI_SANDI_WAJIB":
        return "/akun/sandi"
    if exc.status_code == 401:
        return "/portal/login" if path.startswith("/portal") else "/login"
    return None


def register_exception_handlers(app: FastAPI) -> None:
    """Daftarkan handler galat HTTP, validasi, aplikasi, dan tak terduga."""

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> Response:
        target = _login_page(request, exc)
        if target is not None:
            return RedirectResponse(target, status_code=303)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, exc.detail),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message, detail = _http_error(exc.status_code, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message, detail),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_payload(
                "VALIDATION_ERROR",
                MESSAGES[422][1],
                {"errors": jsonable_encoder(exc.errors())},
            ),
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=error_payload("INTERNAL_ERROR", MESSAGES[500][1]),
        )
