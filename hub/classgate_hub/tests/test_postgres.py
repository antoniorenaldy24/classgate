"""Uji yang memerlukan PostgreSQL: migrasi, append-only, peran, dan kunci audit.

Dijalankan bila ``CLASSGATE_TEST_PG_URL`` menunjuk basis data uji yang boleh
dikosongkan; CI menyediakannya. Nama basis data wajib berakhiran ``_uji``.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from classgate_common.enums import Peran
from classgate_common.pairing import pairing_key, pairing_proof
from classgate_common.signing import generate_private_key, public_key_base64
from classgate_common.timeutil import now_wib
from classgate_hub.auth.service import create_user
from classgate_hub.db import create_session_factory
from classgate_hub.dbroles import APP_ROLE, RETENTION_ROLE, apply_roles
from classgate_hub.ingest.pairing import issue_code, pair_node
from classgate_hub.ingest.rules import set_parameter
from classgate_hub.integrity import check_audit
from classgate_hub.models import Base, EventNode, LogAudit, Node
from classgate_hub.services.accounts import staff_accounts, update_account
from classgate_hub.services.audit import record_audit
from classgate_hub.services.consent import activation_letters, grant_consent, revoke_consent
from classgate_hub.services.importer import import_csv_files
from classgate_hub.settings import get_settings

URL = os.environ.get("CLASSGATE_TEST_PG_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="CLASSGATE_TEST_PG_URL kosong")
PASSWORD = "sandi-peran-hanya-uji"


@pytest.fixture(scope="module")
def owner() -> Iterator[sa.Engine]:
    url = sa.make_url(URL)
    assert (url.database or "").endswith("_uji"), "hanya untuk basis data uji"
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    patch = pytest.MonkeyPatch()
    patch.setenv("DATABASE_URL", URL)
    get_settings.cache_clear()
    try:
        command.upgrade(Config(Path(__file__).parents[2] / "alembic.ini"), "head")
        with engine.begin() as connection:
            for _ in range(2):
                apply_roles(connection, app_password=PASSWORD, retention_password=PASSWORD)
            connection.execute(sa.insert(Node).values(id="node-x1", last_seq=1))
            connection.execute(
                sa.insert(EventNode).values(
                    event_id="01J00000000000000000000001",
                    node_id="node-x1",
                    seq=1,
                    type="NODE_START",
                    ts=now_wib(),
                    payload={},
                    prev_hash="0",
                    hash="0",
                    sig=b"0",
                )
            )
        yield engine
    finally:
        patch.undo()
        get_settings.cache_clear()
        engine.dispose()


def _as(role: str) -> sa.Engine:
    return sa.create_engine(sa.make_url(URL).set(username=role, password=PASSWORD))


def test_migrations_match_models(owner: sa.Engine) -> None:
    with owner.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


@pytest.mark.parametrize("role", [None, APP_ROLE])
@pytest.mark.parametrize("table", ["event_node", "log_audit"])
def test_append_only(owner: sa.Engine, role: str | None, table: str) -> None:
    """Pemilik ditolak trigger; akun aplikasi ditolak hak akses."""

    with create_session_factory(owner)() as session:
        record_audit(session, aktor=None, aksi="UJI", objek="uji", detail=None)
        session.commit()
    engine = _as(role) if role else owner
    column = "type" if table == "event_node" else "aksi"
    for statement in (
        f"UPDATE {table} SET {column} = 'X'",
        f"DELETE FROM {table}",
        f"TRUNCATE {table}",
    ):
        with engine.connect() as connection, pytest.raises(sa.exc.DBAPIError) as caught:
            connection.exec_driver_sql(statement)
        # 0A000: TRUNCATE event_node sudah ditolak lebih dulu oleh foreign key.
        assert caught.value.orig.sqlstate in {"42501", "0A000"}


def test_app_role_cannot_disable_trigger_but_can_append(owner: sa.Engine) -> None:
    engine = _as(APP_ROLE)
    with engine.connect() as connection, pytest.raises(sa.exc.ProgrammingError):
        connection.exec_driver_sql("ALTER TABLE event_node DISABLE TRIGGER ALL")
    with create_session_factory(engine)() as session:
        record_audit(session, aktor=None, aksi="UJI", objek="uji", detail=None)
        session.commit()
    engine.dispose()


def test_retention_role_may_only_delete(owner: sa.Engine) -> None:
    engine = _as(RETENTION_ROLE)
    with engine.connect() as connection, pytest.raises(sa.exc.ProgrammingError):
        connection.exec_driver_sql("UPDATE event_node SET type = 'X'")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("DELETE FROM event_node").rowcount == 1
        connection.rollback()
    engine.dispose()


def test_parallel_audit_writers_keep_one_chain(owner: sa.Engine) -> None:
    factory = create_session_factory(owner)
    errors: list[Exception] = []

    def write() -> None:
        try:
            for _ in range(10):
                with factory() as session:
                    record_audit(session, aktor=None, aksi="UJI", objek="paralel", detail=None)
                    session.commit()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=write) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with factory() as session:
        assert list(check_audit(session)) == []
        count = sa.select(sa.func.count()).where(LogAudit.objek == "paralel")
        assert session.scalar(count) == 80


def test_install_day_as_app_role(owner: sa.Engine) -> None:
    """Impor contoh, akun, persetujuan, dan pasang node berjalan tanpa hak pemilik."""

    samples = Path(__file__).resolve().parents[2] / "static" / "contoh-impor"
    engine = _as(APP_ROLE)
    with create_session_factory(engine)() as session:
        admin = create_user(
            session, username="admin-pg", password=PASSWORD, nama="Admin", roles=[Peran.ADMIN_TI]
        ).id
        files = {
            "wali" if path.stem == "wali_murid" else path.stem: path.read_bytes()
            for path in samples.glob("*.csv")
        }
        result = import_csv_files(session, files)
        assert result.gagal == [] and len(result.akun) == 5
        staff = next(item for item in staff_accounts(session) if item.username == "bk.contoh")
        update_account(session, staff.id, aktif=True, roles=[Peran.KESISWAAN], actor=admin)
        assert grant_consent(session, ["sis-0101", "sis-0102"], actor=admin) == 2
        assert len(activation_letters(session, "kls-x1", actor=admin)) == 2
        key = public_key_base64(generate_private_key().public_key())
        values = {"fingerprint": "ab" * 32, "pubkey": key, "nonce": "0" * 32}
        paired = []
        for replace in (False, True):  # pemasangan pertama, lalu sambung ulang
            code = issue_code(session, "kls-x1", replace=replace, actor=admin)
            proof = pairing_proof(pairing_key(code.kode), "node", **values)
            paired.append(pair_node(session, proof=proof, **values).node_id)
        assert paired[0] == paired[1]
        assert revoke_consent(session, "sis-0101", alasan="uji", actor=admin)
        assert set_parameter(session, "occluded_max_mean", None, actor=admin) is None
        assert list(check_audit(session)) == []
    engine.dispose()
