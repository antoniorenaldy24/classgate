"""Halaman masuk, pengalihan beranda per peran, dan ganti sandi."""

from __future__ import annotations

from typing import Annotated, Any

from classgate_common.enums import Peran
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    get_current_user,
    get_session_user,
)

router = APIRouter(tags=["web"], include_in_schema=False)


def render(request: Request, name: str, **context: Any) -> HTMLResponse:
    """Render templat dengan nama dan versi aplikasi."""

    settings = request.app.state.settings
    base = {"app_name": settings.app_name, "version": settings.app_version}
    response: HTMLResponse = request.app.state.templates.TemplateResponse(
        request=request, name=name, context=base | context
    )
    return response


def home_for(roles: tuple[Peran, ...]) -> str:
    """Layar pertama setelah masuk."""

    if Peran.ADMIN_TI in roles:
        return "/admin/perangkat"
    if {Peran.GURU, Peran.WALI_KELAS} & set(roles):
        return "/guru"
    if {Peran.WALI_MURID, Peran.SISWA} & set(roles):
        return "/portal"
    return "/ess"


@router.get("/login", response_class=HTMLResponse)
def staff_login_page(request: Request) -> HTMLResponse:
    """Halaman masuk staf."""

    return render(request, "login.html", portal=False)


@router.get("/portal/login", response_class=HTMLResponse)
def portal_login_page(request: Request) -> HTMLResponse:
    """Halaman masuk portal wali murid/siswa."""

    return render(request, "login.html", portal=True)


@router.get("/beranda")
def home(user: Annotated[CurrentUser, Depends(get_current_user)]) -> RedirectResponse:
    """Arahkan ke layar pertama sesuai peran."""

    return RedirectResponse(home_for(user.roles), status_code=303)


@router.get("/akun/sandi", response_class=HTMLResponse)
def password_page(
    request: Request, user: Annotated[CurrentUser, Depends(get_session_user)]
) -> HTMLResponse:
    """Ganti sandi sendiri."""

    return render(
        request,
        "akun_sandi.html",
        username=user.username,
        wajib=bool(request.session.get("wajib_ganti_sandi")),
        csrf_token=ensure_csrf_token(request),
    )
