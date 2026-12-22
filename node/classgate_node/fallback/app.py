"""FallbackAPI: layar verifikasi lokal di port 8443.

Pemilik: ST — ST-11.
Rujukan: SSOT §9.4, §9.10, §11, §12.1; C300 §5.3.

Semua halaman kecuali masuk dan ``/healthz`` memakai ``require_teacher``. Akun
berasal dari ConfigSync dan hanya mencakup pengampu serta wali kelas ini.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final

import uvicorn
from classgate_common.enums import StatusHadir
from classgate_common.passwords import hash_password, verify_password
from fastapi import Depends, FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from classgate_node.sync.runtime import NodeRuntimeContext

from .service import LocalVerification, VerificationForm, VerificationRejected

COOKIE: Final = "classgate_node"
PORT: Final = 8443
SESSION_S: Final = 30 * 60
MAX_ATTEMPTS: Final = 5
LOCK_S: Final = 15 * 60
MAX_BODY: Final = 64 * 1024

STATUS_LABELS: Final = {
    StatusHadir.HADIR: "Hadir",
    StatusHadir.TERLAMBAT: "Terlambat",
    StatusHadir.T1_KONFIRMASI: "Perlu Konfirmasi",
    StatusHadir.BELUM_DIKETAHUI: "Belum Tercatat",
    StatusHadir.ALFA: "Alfa",
}

logger = logging.getLogger("classgate_node.fallback")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@dataclass
class Login:
    """Sesi masuk satu guru; hanya disimpan di RAM."""

    guru_id: str
    password_hash: str
    csrf: str
    expires: float


class LoginManager:
    """Masuk dengan hash sandi hub, kunci 15 menit setelah 5 kali gagal."""

    def __init__(
        self, runtime: NodeRuntimeContext, *, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self.runtime = runtime
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._sessions: dict[str, Login] = {}
        self._failures: dict[str, tuple[int, float]] = {}
        self._dummy_hash = hash_password(secrets.token_urlsafe(16))

    def login(self, username: str, password: str) -> str | None:
        """Token sesi baru, atau None bila gagal atau terkunci."""

        # Satu per satu: Argon2 memakai 64 MB per pemeriksaan.
        with self._lock:
            now = self._monotonic()
            self._failures = {key: value for key, value in self._failures.items() if value[1] > now}
            count, _ = self._failures.get(username, (0, 0.0))
            if count >= MAX_ATTEMPTS:
                return None
            teacher = next(
                (item for item in self.runtime.teachers() if item["username"] == username), None
            )
            stored = teacher["password_hash"] if teacher else self._dummy_hash
            if not verify_password(stored, password) or teacher is None:
                self._failures[username] = (count + 1, now + LOCK_S)
                return None
            self._failures.pop(username, None)
            self._sessions = {
                key: value for key, value in self._sessions.items() if value.expires > now
            }
            token = secrets.token_urlsafe(32)
            self._sessions[token] = Login(
                teacher["guru_id"], stored, secrets.token_urlsafe(32), now + SESSION_S
            )
            return token

    def get(self, token: str | None) -> Login | None:
        """Sesi yang masih berlaku; berakhir juga bila akun dicabut atau sandi diganti."""

        with self._lock:
            login = self._sessions.get(token or "")
            if login is None:
                return None
            valid = login.expires > self._monotonic() and any(
                item["guru_id"] == login.guru_id and item["password_hash"] == login.password_hash
                for item in self.runtime.teachers()
            )
            if not valid:
                self._sessions.pop(token or "", None)
                return None
            login.expires = self._monotonic() + SESSION_S
            return login

    def logout(self, token: str | None) -> None:
        """Hapus sesi."""

        with self._lock:
            self._sessions.pop(token or "", None)


class NotLoggedIn(Exception):
    """Diarahkan ke halaman masuk."""


def require_teacher(request: Request) -> Login:
    """Dependensi RBAC: hanya guru kelas ini yang sudah masuk."""

    login: Login | None = request.app.state.logins.get(request.cookies.get(COOKIE))
    if login is None:
        raise NotLoggedIn
    return login


Teacher = Annotated[Login, Depends(require_teacher)]


async def teacher_form(request: Request, login: Teacher) -> dict[str, str]:
    """Isi formulir setelah token CSRF cocok."""

    form = {key: str(value) for key, value in (await request.form()).items()}
    if not hmac.compare_digest(form.get("csrf", "").encode(), login.csrf.encode()):
        raise HTTPException(403, "Formulir kedaluwarsa. Muat ulang halaman.")
    return form


TeacherForm = Annotated[dict[str, str], Depends(teacher_form)]


def _parse(form: dict[str, str]) -> VerificationForm:
    def answers(prefix: str) -> dict[str, bool]:
        return {
            key.removeprefix(prefix): value == "ya"
            for key, value in form.items()
            if key.startswith(prefix) and value in {"ya", "tidak"}
        }

    text = form.get("hitung_kepala", "").strip()
    if not text.isdecimal() or len(text) > 3:
        raise VerificationRejected(("Isi hitung kepala dengan angka.",))
    return VerificationForm(
        hitung_kepala=int(text),
        audit=answers("audit:"),
        konfirmasi=answers("hadir:"),
        tidak_hadir=frozenset(answers("absen:")),
        konfirmasi_awal=form.get("konfirmasi_awal") == "ya",
    )


def create_fallback_app(
    runtime: NodeRuntimeContext,
    verification: LocalVerification,
    *,
    logins: LoginManager | None = None,
) -> FastAPI:
    """Aplikasi verifikasi lokal; tanpa dokumentasi API terbuka."""

    app = FastAPI(title="ClassGate node", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.logins = logins or LoginManager(runtime)

    def page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
        context |= {"kelas": runtime.class_name(), "label": STATUS_LABELS}
        return templates.TemplateResponse(request, name, context, status_code=status)

    @app.middleware("http")
    async def harden(request: Request, call_next: Any) -> Response:
        length = request.headers.get("content-length", "0")
        chunked = "transfer-encoding" in request.headers
        if chunked or not length.isdecimal() or int(length) > MAX_BODY:
            return Response(status_code=413)
        response: Response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self';"
            " frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(NotLoggedIn)
    async def to_login(_: Request, __: NotLoggedIn) -> Response:
        return RedirectResponse("/masuk", status_code=303)

    @app.exception_handler(HTTPException)
    async def show_error(request: Request, exc: HTTPException) -> Response:
        return page(request, "pesan.html", exc.status_code, pesan=str(exc.detail))

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/masuk")
    def login_page(request: Request) -> HTMLResponse:
        return page(request, "masuk.html", galat=None)

    @app.post("/masuk")
    def login(
        request: Request, username: Annotated[str, Form()], password: Annotated[str, Form()]
    ) -> Response:
        token = app.state.logins.login(username.strip(), password)
        if token is None:
            text = "Nama pengguna atau sandi salah, atau akun terkunci 15 menit."
            return page(request, "masuk.html", 401, galat=text)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict")
        return response

    @app.post("/keluar")
    def logout(request: Request, _: TeacherForm) -> Response:
        app.state.logins.logout(request.cookies.get(COOKIE))
        response = RedirectResponse("/masuk", status_code=303)
        response.delete_cookie(COOKIE)
        return response

    @app.get("/")
    def home(request: Request, login: Teacher) -> HTMLResponse:
        sessions = verification.sessions(login.guru_id)
        return page(request, "beranda.html", sesi=sessions, csrf=login.csrf)

    def show(
        request: Request,
        login: Login,
        sesi_id: str,
        *,
        form: dict[str, str] | None = None,
        reasons: tuple[str, ...] = (),
    ) -> HTMLResponse:
        try:
            view = verification.view(sesi_id, login.guru_id)
        except KeyError as exc:
            raise HTTPException(404, "Sesi tidak ditemukan atau belum dimulai.") from exc
        return page(
            request,
            "sesi.html",
            409 if reasons else 200,
            sesi=view,
            isian=form or {},
            syarat=reasons,
            csrf=login.csrf,
            hadir=view.count(StatusHadir.HADIR),
            terlambat=view.count(StatusHadir.TERLAMBAT),
        )

    @app.get("/sesi/{sesi_id}")
    def session_page(request: Request, sesi_id: str, login: Teacher) -> HTMLResponse:
        return show(request, login, sesi_id)

    @app.post("/sesi/{sesi_id}")
    def save(request: Request, sesi_id: str, login: Teacher, form: TeacherForm) -> Response:
        try:
            verification.verify(sesi_id, login.guru_id, _parse(form))
        except VerificationRejected as exc:
            return show(request, login, sesi_id, form=form, reasons=exc.reasons)
        except KeyError as exc:
            raise HTTPException(404, "Sesi tidak ditemukan atau belum dimulai.") from exc
        return RedirectResponse("/", status_code=303)

    return app


class FallbackServer:
    """Jalankan aplikasi dengan TLS di satu thread."""

    def __init__(
        self, app: FastAPI, certificate: Path, key: Path, *, host: str = "0.0.0.0", port: int = PORT
    ) -> None:
        self._server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=host,
                port=port,
                ssl_certfile=str(certificate),
                ssl_keyfile=str(key),
                log_config=None,
                access_log=False,
                server_header=False,
            )
        )
        self._thread = threading.Thread(target=self._run, name="fallback", daemon=True)

    def _run(self) -> None:
        try:
            self._server.run()
        except SystemExit:
            # Uvicorn keluar bila port terpakai; pencatatan kehadiran tetap jalan.
            logger.error("FallbackAPI tidak dapat dibuka; periksa port 8443")

    @property
    def ready(self) -> bool:
        """True setelah port terbuka."""

        return self._server.started

    def start(self) -> None:
        """Mulai melayani."""

        self._thread.start()

    def stop(self) -> None:
        """Hentikan server dan tunggu thread selesai."""

        self._server.should_exit = True
        self._thread.join(timeout=5)


__all__ = ["FallbackServer", "LoginManager", "create_fallback_app", "require_teacher"]
