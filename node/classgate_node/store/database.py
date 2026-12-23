"""Basis data SQLite node: mode WAL dan 7 tabel SSOT §10.2.

Pemilik: ST — ST-04.
Rujukan: SSOT §5.2, §10.2.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

SCHEMA_VERSION: Final = 1

_SCHEMA: Final = (
    """CREATE TABLE IF NOT EXISTS node_meta (
        node_id TEXT PRIMARY KEY,
        pubkey  TEXT NOT NULL,
        versi   TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS roster (
        siswa_id TEXT PRIMARY KEY,
        kelas_id TEXT NOT NULL,
        opt_in   INTEGER NOT NULL CHECK (opt_in IN (0, 1))
    )""",
    """CREATE TABLE IF NOT EXISTS template (
        siswa_id      TEXT NOT NULL,
        model_version TEXT NOT NULL,
        idx           INTEGER NOT NULL,
        nonce         BLOB NOT NULL,
        ciphertext    BLOB NOT NULL,
        PRIMARY KEY (siswa_id, model_version, idx)
    )""",
    """CREATE TABLE IF NOT EXISTS jadwal_cache (
        sesi_id       TEXT PRIMARY KEY,
        mulai         TEXT NOT NULL,
        selesai       TEXT NOT NULL,
        reset_sebelum INTEGER NOT NULL CHECK (reset_sebelum IN (0, 1)),
        isi_json      TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS parameter (
        kunci          TEXT PRIMARY KEY,
        nilai          TEXT NOT NULL,
        config_version INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS event_outbox (
        seq             INTEGER PRIMARY KEY,
        event_id        TEXT NOT NULL UNIQUE,
        envelope_json   TEXT NOT NULL,
        synced          INTEGER NOT NULL DEFAULT 0 CHECK (synced IN (0, 1)),
        dibuat_pada     TEXT NOT NULL,
        disinkron_pada  TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_event_outbox_synced ON event_outbox (synced, seq)",
    """CREATE TABLE IF NOT EXISTS checkpoint (
        seq  INTEGER PRIMARY KEY,
        hash TEXT NOT NULL,
        pada TEXT NOT NULL
    )""",
)


class NodeDatabase:
    """Satu koneksi SQLite yang aman dipakai bersama antar-thread.

    ``synchronous=FULL`` membuat event yang sudah di-commit bertahan saat listrik
    padam. ``secure_delete`` menimpa halaman template yang dihapus,
    dan ``temp_store=MEMORY`` mencegah berkas sementara di luar ``node.db``.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self._connection = sqlite3.connect(
            self.path, check_same_thread=False, isolation_level=None, timeout=30.0
        )
        self._connection.row_factory = sqlite3.Row
        for pragma in (
            "journal_mode=WAL",
            "synchronous=FULL",
            "secure_delete=ON",
            "temp_store=MEMORY",
        ):
            self._connection.execute(f"PRAGMA {pragma}")
        with self.transaction() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"skema node.db versi {version} lebih baru dari perangkat lunak")
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Transaksi tulis; pemanggilan bersarang ikut transaksi terluar."""

        with self._lock:
            if self._depth == 0:
                self._connection.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._connection
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._connection.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._connection.execute("COMMIT")

    def query(self, sql: str, parameters: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        """Jalankan SELECT dan kembalikan semua baris."""

        with self._lock:
            return self._connection.execute(sql, parameters).fetchall()

    def truncate_wal(self) -> None:
        """Pindahkan WAL ke berkas utama lalu kosongkan, agar data lama tidak tertinggal."""

        with self._lock:
            if self._depth:
                raise RuntimeError("WAL tidak dapat dikosongkan di dalam transaksi")
            self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def close(self) -> None:
        """Tutup koneksi."""

        with self._lock:
            self._connection.close()


__all__ = ["SCHEMA_VERSION", "NodeDatabase"]
