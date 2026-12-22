"""Uji penyimpanan node ST-04."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from classgate_common.crypto import generate_key
from classgate_common.signing import generate_private_key
from classgate_common.timeutil import WIB
from classgate_node.fakes import (
    FakeEmitter,
    FakeIndicator,
    FakeRuntimeContext,
    FakeTemplateStore,
)
from classgate_node.interfaces import Emitter, Indicator, RuntimeContext, TemplateStore
from classgate_node.store import EncryptedTemplateStore, EventStore, NodeDatabase, StoreEmitter
from cryptography.exceptions import InvalidTag

SEED = bytes(range(32))
NODE = "node-x1"
START = {"versi_software": "0.0.0", "alasan": "uji"}

WRITER = """
import sys
from classgate_common.signing import generate_private_key
from classgate_node.store import EventStore, NodeDatabase
store = EventStore(NodeDatabase(sys.argv[1]), "node-x1", generate_private_key(bytes(range(32))))
while store.last_seq < int(sys.argv[2]):
    store.append("NODE_START", {"versi_software": "0.0.0", "alasan": "uji"})
    print(store.last_seq, flush=True)
"""


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 28, 7, 0, tzinfo=WIB)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture()
def database(tmp_path: Path) -> Iterator[NodeDatabase]:
    item = NodeDatabase(tmp_path / "node.db")
    yield item
    item.close()


@pytest.fixture()
def store(database: NodeDatabase) -> EventStore:
    return EventStore(database, NODE, generate_private_key(SEED), clock=Clock())


def test_schema_has_seven_tables_in_wal(database: NodeDatabase) -> None:
    names = {
        row["name"] for row in database.query("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert names == {
        "node_meta",
        "roster",
        "template",
        "jadwal_cache",
        "parameter",
        "event_outbox",
        "checkpoint",
    }
    assert database.query("PRAGMA journal_mode")[0][0] == "wal"


def test_chain_starts_at_genesis_and_is_gapless(store: EventStore) -> None:
    events = [store.append("NODE_START", START) for _ in range(5)]
    assert [event["seq"] for event in events] == [1, 2, 3, 4, 5]
    assert [event["prev_hash"] for event in events[1:]] == [event["hash"] for event in events[:-1]]
    report = store.verify_chain()
    assert (report.valid, report.checked, report.last_seq) == (True, 5, 5)


def test_invalid_payload_does_not_consume_seq(store: EventStore) -> None:
    store.append("NODE_START", START)
    with pytest.raises(ValueError):
        store.append("DETECTED", {"siswa_id": "sis-0101"})
    assert store.append("NODE_START", START)["seq"] == 2


def test_rollback_does_not_leave_gap(store: EventStore) -> None:
    with pytest.raises(RuntimeError), store.database.transaction():
        store.append("NODE_START", START)
        raise RuntimeError("batal")
    assert store.append("NODE_START", START)["seq"] == 1
    assert store.verify_chain().valid


def test_tampering_is_detected(store: EventStore) -> None:
    for _ in range(3):
        store.append("NODE_START", START)
    with store.database.transaction() as connection:
        connection.execute(
            "UPDATE event_outbox SET envelope_json = replace(envelope_json, 'uji', 'ubah')"
            " WHERE seq = 2"
        )
    report = store.verify_chain()
    assert not report.valid
    assert report.error == "hash seq 2 tidak cocok"


def test_kill_while_writing_1000_events_keeps_chain(tmp_path: Path) -> None:
    """Kriteria terima ST-04: proses dibunuh, lalu dilanjutkan tanpa celah."""

    path = tmp_path / "kill.db"
    command = [sys.executable, "-c", WRITER, str(path), "1000"]
    killed_at: list[int] = []
    for target in (150, 500):
        process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
        assert process.stdout is not None
        for line in process.stdout:
            if int(line) >= target:
                break
        process.kill()
        process.stdout.close()
        process.wait(timeout=30)
        database = NodeDatabase(path)
        report = EventStore(database, NODE, generate_private_key(SEED)).verify_chain()
        database.close()
        assert report.valid, report.error
        assert target <= report.last_seq < 1000
        killed_at.append(report.last_seq)
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, timeout=120)
    database = NodeDatabase(path)
    report = EventStore(database, NODE, generate_private_key(SEED)).verify_chain()
    database.close()
    assert killed_at[0] < killed_at[1]
    assert (report.valid, report.checked, report.last_seq) == (True, 1000, 1000)


def test_outbox_ack_and_rewind(store: EventStore) -> None:
    for _ in range(205):
        store.append("NODE_START", START)
    batch = store.pending()
    assert [event["seq"] for event in batch] == list(range(1, 201))
    store.mark_synced(200)
    assert [event["seq"] for event in store.pending()] == [201, 202, 203, 204, 205]
    assert store.rewind(150)
    assert store.pending_count() == 56
    assert not store.rewind(999)


def test_purge_keeps_chain_verifiable(store: EventStore) -> None:
    clock = store._clock
    assert isinstance(clock, Clock)
    for _ in range(4):
        store.append("NODE_START", START)
    store.mark_synced(3)
    clock.now += timedelta(days=30)
    assert store.purge() == 0
    clock.now += timedelta(seconds=1)
    assert store.purge() == 3
    assert [event["seq"] for event in store.pending()] == [4]
    store.mark_synced(4)
    clock.now += timedelta(days=31)
    assert store.purge() == 1
    assert store.append("NODE_START", START)["seq"] == 5
    assert store.verify_chain().valid


def _roster(database: NodeDatabase, *rows: tuple[str, str, int]) -> None:
    with database.transaction() as connection:
        connection.executemany("INSERT INTO roster VALUES (?, ?, ?)", rows)


def test_templates_are_encrypted_and_roundtrip(database: NodeDatabase, store: EventStore) -> None:
    _roster(
        database, ("sis-0101", "kls-x1", 1), ("sis-0102", "kls-x1", 0), ("sis-0103", "kls-x2", 1)
    )
    templates = EncryptedTemplateStore(database, generate_key(), StoreEmitter(store))
    vectors = np.random.default_rng(1).normal(size=(3, 128)).astype(np.float32)
    for siswa_id in ("sis-0101", "sis-0102", "sis-0103"):
        templates.put(siswa_id, "sface-v1", vectors)
    result = templates.roster_templates("kls-x1")
    assert list(result) == ["sis-0101"]
    np.testing.assert_array_equal(result["sis-0101"], vectors)
    database.truncate_wal()
    assert vectors[0].tobytes() not in database.path.read_bytes()


def test_swapped_template_rows_fail(database: NodeDatabase, store: EventStore) -> None:
    _roster(database, ("sis-0101", "kls-x1", 1))
    templates = EncryptedTemplateStore(database, generate_key(), StoreEmitter(store))
    templates.put("sis-0102", "sface-v1", np.ones((1, 4), dtype=np.float32))
    with database.transaction() as connection:
        connection.execute("UPDATE template SET siswa_id = 'sis-0101'")
    with pytest.raises(InvalidTag):
        templates.roster_templates("kls-x1")


def test_delete_template_records_event_and_removes_bytes(
    database: NodeDatabase, store: EventStore
) -> None:
    templates = EncryptedTemplateStore(database, generate_key(), StoreEmitter(store))
    templates.put("sis-0101", "sface-v1", np.ones((3, 8), dtype=np.float32))
    ciphertext = bytes(database.query("SELECT ciphertext FROM template")[0]["ciphertext"])
    templates.delete("sis-0101", "consent dicabut")
    assert database.query("SELECT * FROM template") == []
    assert ciphertext not in database.path.read_bytes()
    assert store.pending()[0]["payload"] == {"siswa_id": "sis-0101", "alasan": "consent dicabut"}


def test_mixed_model_versions_require_choice(database: NodeDatabase, store: EventStore) -> None:
    _roster(database, ("sis-0101", "kls-x1", 1))
    templates = EncryptedTemplateStore(database, generate_key(), StoreEmitter(store))
    templates.put("sis-0101", "v1", np.ones((1, 4), dtype=np.float32))
    templates.put("sis-0101", "v2", np.ones((1, 8), dtype=np.float32))
    with pytest.raises(ValueError, match="model_version"):
        templates.roster_templates("kls-x1")
    templates.model_version = "v2"
    assert templates.roster_templates("kls-x1")["sis-0101"].shape == (1, 8)


def test_emitter_marks_clock_suspect_and_survives_callback_error(store: EventStore) -> None:
    def fail(_: str) -> None:
        raise RuntimeError("uji")

    emitter = StoreEmitter(store, clock_suspect=lambda: True, on_emit=fail)
    event_id = emitter.emit("NODE_START", START)
    event = store.pending()[0]
    assert event["event_id"] == event_id
    assert event["clock_suspect"] is True


def test_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "baru.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version=99")
    connection.close()
    with pytest.raises(RuntimeError, match="lebih baru"):
        NodeDatabase(path)


def test_fakes_follow_interfaces() -> None:
    emitter: Emitter = FakeEmitter()
    templates: TemplateStore = FakeTemplateStore({"sis-0101": "kls-x1"})
    indicator: Indicator = FakeIndicator()
    session = {"mulai": "2026-12-28T07:00:00.000+07:00", "selesai": "2026-12-28T07:45:00.000+07:00"}
    runtime: RuntimeContext = FakeRuntimeContext(sessions=[session], params={"n_min": 5})
    assert emitter.emit("NODE_START", START)
    with pytest.raises(ValueError):
        emitter.emit("DETECTED", {})
    templates.put("sis-0101", "v1", np.ones((1, 4)))
    assert templates.roster_templates("kls-x1")["sis-0101"].shape == (1, 4)
    indicator.show("HIJAU")
    assert runtime.active_session("2026-12-28T07:10:00.000+07:00") == session
    assert runtime.active_session("2026-12-28T07:45:00.000+07:00") is None
    assert runtime.param("n_min") == 5
