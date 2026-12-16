"""Halaman masuk web."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["web"], include_in_schema=False)


@router.get("/login", response_class=HTMLResponse)
def staff_login_page(request: Request) -> HTMLResponse:
    """Halaman masuk staf."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "portal": False,
        },
    )


@router.get("/portal/login", response_class=HTMLResponse)
def portal_login_page(request: Request) -> HTMLResponse:
    """Halaman masuk portal wali murid/siswa."""

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "app_name": request.app.state.settings.app_name,
            "version": request.app.state.settings.app_version,
            "portal": True,
        },
    )
