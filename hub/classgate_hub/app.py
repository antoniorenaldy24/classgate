"""Aplikasi FastAPI hub ClassGate."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from zlib import crc32

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from classgate_hub.aig import AigEngine
from classgate_hub.api.admin import router as admin_router
from classgate_hub.api.aig import router as aig_router
from classgate_hub.api.auth import router as auth_router
from classgate_hub.api.console import router as console_router
from classgate_hub.api.ess import router as ess_router
from classgate_hub.api.health import router as health_router
from classgate_hub.api.leave import router as leave_router
from classgate_hub.api.nodes import router as nodes_router
from classgate_hub.api.portal import router as portal_router
from classgate_hub.api.reports import router as reports_router
from classgate_hub.api.sesi import router as sesi_router
from classgate_hub.api.verification import router as verification_router
from classgate_hub.api.web import router as web_router
from classgate_hub.api.webhooks import router as webhooks_router
from classgate_hub.db import create_engine_for, create_session_factory
from classgate_hub.errors import register_exception_handlers
from classgate_hub.labels import ISTILAH, istilah
from classgate_hub.logging_config import configure_logging
from classgate_hub.pnc import PncEngine
from classgate_hub.scheduler.background import start_background_scheduler
from classgate_hub.scheduler.service import SchedulerHooks
from classgate_hub.settings import Settings, get_settings

_HUB_DIR = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = _HUB_DIR / "templates"
BOOTSTRAP_CDN = "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css"
"""Hanya untuk pengembangan; image hub membawa berkasnya sendiri."""
STATIC_DIR = _HUB_DIR / "static"

logger = logging.getLogger("classgate_hub.access")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Buat aplikasi hub; dapat dipanggil ulang oleh pengujian."""

    active_settings = settings or get_settings()
    configure_logging(active_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.settings.scheduler_enabled:
            app.state.scheduler = start_background_scheduler(app)
        try:
            yield
        finally:
            scheduler = getattr(app.state, "scheduler", None)
            if scheduler is not None:
                scheduler.shutdown(wait=False)

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description="API hub ClassGate (SSOT §8.8).",
        openapi_url="/api/v1/openapi.json",
        docs_url=None if active_settings.environment == "production" else "/docs",
        redoc_url=None,
        openapi_tags=[{"name": "healthz", "description": "Kesehatan proses dan basis data."}],
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.db_engine = create_engine_for(active_settings)
    app.state.session_factory = create_session_factory(app.state.db_engine)
    register_exception_handlers(app)
    app.add_middleware(
        SessionMiddleware,
        secret_key=active_settings.session_secret.get_secret_value(),
        session_cookie="classgate_session",
        max_age=active_settings.session_max_age_minutes * 60,
        same_site="lax",
        https_only=active_settings.session_cookie_secure,
    )
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    vendored = STATIC_DIR / "vendor" / "bootstrap.min.css"
    templates.env.globals["bootstrap_css"] = (
        "/static/vendor/bootstrap.min.css" if vendored.exists() else BOOTSTRAP_CDN
    )
    # Isi berkas ikut di alamatnya supaya peramban tidak memakai gaya atau skrip versi lama.
    templates.env.globals["aset"] = {
        name: f"/static/{name}?v={crc32((STATIC_DIR / name).read_bytes()):08x}"
        for name in ("app.css", "app.js", "ikon.svg")
    }
    templates.env.globals["ISTILAH"] = ISTILAH
    templates.env.filters["istilah"] = istilah
    app.state.templates = templates

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(console_router)
    app.include_router(sesi_router)
    app.include_router(verification_router)
    app.include_router(web_router)
    app.include_router(leave_router)
    app.include_router(aig_router)
    app.include_router(ess_router)
    app.include_router(reports_router)
    app.include_router(portal_router)
    app.include_router(nodes_router)
    app.include_router(webhooks_router)
    app.state.scheduler_hooks = SchedulerHooks(
        on_aig=lambda session, sesi: AigEngine(session).evaluate_session(sesi.id),
        on_pnc=lambda session, sesi: PncEngine(session).evaluate_session(sesi.id),
    )

    @app.middleware("http")
    async def log_request(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        logger.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    @app.get("/", include_in_schema=False)
    def index(request: Request) -> Response:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "app_name": active_settings.app_name,
                "version": active_settings.app_version,
                "notify_mode": active_settings.notify_mode,
            },
        )

    return app


app = create_app()
