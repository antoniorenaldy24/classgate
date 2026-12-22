"""Akun Admin TI pertama dibuat dari terminal server hub."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from classgate_common.enums import Peran
from classgate_hub.app import create_app
from classgate_hub.auth.service import authenticate
from classgate_hub.create_admin import main
from classgate_hub.models import Base, LogAudit
from classgate_hub.settings import Settings
from sqlalchemy import select

PASSWORD = "sandi-uji-admin-pertama"


@pytest.fixture
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'hub.db'}",
        environment="test",
        log_level="CRITICAL",
        session_cookie_secure=False,
    )
    monkeypatch.setattr("classgate_hub.create_admin.get_settings", lambda: settings)
    app = create_app(settings)
    Base.metadata.create_all(app.state.db_engine)
    yield app.state.session_factory
    app.state.db_engine.dispose()


def answer(monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
    replies = iter(answers)
    monkeypatch.setattr("classgate_hub.create_admin.getpass", lambda _: next(replies))


def test_first_admin_only_once(factory, monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, PASSWORD, PASSWORD)
    assert main(["admin-ti", "Admin TI"]) == 0
    with factory() as session:
        user = authenticate(session, username="admin-ti", password=PASSWORD)
        assert user.roles == (Peran.ADMIN_TI,)
        row = session.scalar(select(LogAudit).where(LogAudit.aksi == "ADMIN_PERTAMA_DIBUAT"))
        assert row is not None and PASSWORD not in str(row.detail)
    assert main(["admin-lain", "Admin Lain"]) == 1


@pytest.mark.parametrize("answers", [("pendek", "pendek"), (PASSWORD, PASSWORD + "x")])
def test_weak_or_mistyped_password_is_refused(
    factory, monkeypatch: pytest.MonkeyPatch, answers: tuple[str, str]
) -> None:
    answer(monkeypatch, *answers)
    assert main(["admin-ti", "Admin TI"]) == 1
    with factory() as session:
        assert session.scalar(select(LogAudit)) is None
