"""TC-38 di SQLite: pemeriksa integritas menemukan setiap perubahan; retensi harian."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from classgate_common.enums import StatusKamera
from classgate_common.timeutil import now_wib
from classgate_hub.integrity import audit_tail, check_audit, check_events, main
from classgate_hub.models import EventNode, KesehatanPerangkat, LogAudit
from classgate_hub.retention import purge_expired
from classgate_hub.services.audit import record_audit
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session
from test_ingest import NODE, Env


@pytest.fixture
def filled(tmp_path: Path) -> Iterator[Env]:
    env = Env(tmp_path)
    env.register()
    batch = [env.node.start(), *(env.node.detected("sis-0101", now_wib()) for _ in range(4))]
    assert env.send(*batch).status_code == 200
    with env.session() as session:
        for number in range(3):
            record_audit(session, aktor=None, aksi="UJI", objek=f"uji:{number}", detail={"n": 1})
        session.commit()
    yield env
    env.app.state.db_engine.dispose()


def problems(env: Env, anchor: dict | None = None) -> list[str]:
    with env.session() as session:
        return [*check_events(session), *check_audit(session, anchor)]


def test_untouched_chains_are_valid(filled: Env) -> None:
    assert problems(filled) == []


def _event(**values: object) -> Callable[[Session], object]:
    return lambda session: session.execute(
        update(EventNode).where(EventNode.seq == 3).values(**values)
    )


def _audit(**values: object) -> Callable[[Session], object]:
    return lambda session: session.execute(
        update(LogAudit).where(LogAudit.objek == "uji:1").values(**values)
    )


@pytest.mark.parametrize(
    "tamper",
    [
        _event(payload={"siswa_id": "sis-0102"}),
        _event(ts=now_wib() - timedelta(hours=1)),
        _event(type="NODE_START"),
        _event(clock_suspect=True),
        _event(sig=b"\0" * 64),
        _event(hash="0" * 64),
        _event(event_id="01JZZZZZZZZZZZZZZZZZZZZZZZ"),
        lambda session: session.execute(delete(EventNode).where(EventNode.seq == 3)),
        lambda session: session.execute(delete(EventNode).where(EventNode.seq == 5)),
        lambda session: session.execute(text("UPDATE node SET pubkey_ed25519 = NULL")),
        _audit(aksi="LAIN"),
        _audit(detail={"n": 2}),
        _audit(pada=now_wib() - timedelta(days=1)),
        _audit(prev_hash="1" * 64),
        lambda session: session.execute(delete(LogAudit).where(LogAudit.objek == "uji:1")),
    ],
)
def test_every_change_is_detected(filled: Env, tamper: Callable[[Session], object]) -> None:
    with filled.session() as session:
        tamper(session)
        session.commit()
    assert problems(filled)


def test_cut_audit_tail_is_found_with_anchor(filled: Env) -> None:
    with filled.session() as session:
        anchor = audit_tail(session)
        session.execute(delete(LogAudit).where(LogAudit.id == anchor["id"]))
        session.commit()
    assert problems(filled) == []
    assert "jangkar" in problems(filled, anchor)[0]


def test_many_audit_rows_in_one_transaction_stay_chained(filled: Env) -> None:
    with filled.session() as session:
        hashes = [
            record_audit(session, aktor=None, aksi="UJI", objek="uji:x", detail=None).hash
            for _ in range(3)
        ]
        session.commit()
        rows = session.scalars(select(LogAudit).where(LogAudit.objek == "uji:x")).all()
    assert [row.prev_hash for row in rows][1:] == hashes[:2]
    assert problems(filled) == []


def test_command_line(
    filled: Env,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = filled.app.state.settings
    monkeypatch.setattr("classgate_hub.integrity.get_settings", lambda: settings)
    anchor = tmp_path / "jangkar.json"
    assert main(["--write-anchor", str(anchor)]) == 0
    assert main(["--anchor", anchor.read_text()]) == 0
    with filled.session() as session:
        session.execute(update(LogAudit).values(aksi="X"))
        session.commit()
    assert main([]) == 1
    assert "RUSAK log_audit" in capsys.readouterr().out


def test_health_rows_older_than_90_days_are_deleted(filled: Env) -> None:
    now = now_wib()
    with filled.session() as session:
        for days in (89, 91):
            session.add(
                KesehatanPerangkat(
                    node_id=NODE, ts=now - timedelta(days=days), status_kamera=StatusKamera.OK
                )
            )
        session.commit()
        assert purge_expired(session, now)[0] == 1
        assert len(session.scalars(select(KesehatanPerangkat)).all()) == 1
