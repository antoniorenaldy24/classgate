"""RuntimeContext dari konfigurasi yang tersimpan di node.db.

Pemilik: ST — ST-05.
Rujukan: SSOT §8.5, §8.7, §10.2.

Konfigurasi terakhir tetap tersedia setelah restart tanpa jaringan. Selain
parameter §13, tabel ``parameter`` memuat kunci berawalan ``_`` untuk kelas,
profil penempatan, kamera, dan hasil perintah.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Final

from classgate_common.timeutil import parse_timestamp

from classgate_node.store import NodeDatabase

KEY_CLASS: Final = "_kelas"
KEY_PROFILE: Final = "_placement_profile"
KEY_REFERENCE: Final = "_edge_signature"
KEY_CAMERA: Final = "_camera"
KEY_COMMANDS: Final = "_perintah"
KEY_NAMES: Final = "_nama_siswa"
KEY_TEACHERS: Final = "_guru"


def write_value(connection: sqlite3.Connection, key: str, value: object, version: int) -> None:
    """Simpan satu nilai JSON di tabel ``parameter``."""

    connection.execute(
        "INSERT OR REPLACE INTO parameter (kunci, nilai, config_version) VALUES (?, ?, ?)",
        (key, json.dumps(value, ensure_ascii=False), version),
    )


class NodeRuntimeContext:
    """Sesi, parameter, dan profil penempatan yang sedang berlaku."""

    def __init__(self, database: NodeDatabase) -> None:
        self._database = database
        self.reload()

    def reload(self) -> None:
        """Muat ulang dari basis data; dipanggil setelah konfigurasi diterapkan."""

        with self._database.transaction():
            values = self._database.query("SELECT kunci, nilai, config_version FROM parameter")
            schedule = self._database.query("SELECT isi_json FROM jadwal_cache ORDER BY mulai")
        data = {row["kunci"]: json.loads(row["nilai"]) for row in values}
        sessions = []
        for row in schedule:
            item = json.loads(row["isi_json"])
            sessions.append(
                (parse_timestamp(item["mulai"]), parse_timestamp(item["selesai"]), item)
            )
        self.config_version: int | None = next(
            (int(row["config_version"]) for row in values if row["kunci"] == KEY_CLASS), None
        )
        self._data, self._sessions = data, sessions

    def _view(self, item: dict[str, Any]) -> dict[str, Any]:
        kelas = self._data[KEY_CLASS]
        return {**item, "kelas_id": kelas["kelas_id"], "kelas": dict(kelas)}

    def active_session(self, ts: str) -> dict[str, Any] | None:
        """Sesi yang berjalan pada ``ts``, atau None."""

        moment = parse_timestamp(ts)
        for start, end, item in self._sessions:
            if start <= moment < end:
                return self._view(item)
        return None

    def next_session(self, ts: str, within_minutes: int = 0) -> dict[str, Any] | None:
        """Sesi terdekat yang mulai dalam ``within_minutes`` menit setelah ``ts``."""

        moment: datetime = parse_timestamp(ts)
        limit = moment + timedelta(minutes=within_minutes)
        for start, _, item in self._sessions:
            if moment <= start <= limit:
                return self._view(item)
        return None

    def sessions(self) -> list[dict[str, Any]]:
        """Semua sesi tersimpan, urut waktu mulai."""

        return [dict(item) for _, _, item in self._sessions]

    def class_name(self) -> str:
        """Nama rombel kelas ini."""

        return str(self._data.get(KEY_CLASS, {}).get("nama", ""))

    def student_names(self) -> dict[str, str]:
        """Nama siswa untuk layar verifikasi lokal."""

        return dict(self._data.get(KEY_NAMES, {}))

    def teachers(self) -> list[dict[str, str]]:
        """Akun guru yang boleh masuk ke FallbackAPI."""

        return [dict(item) for item in self._data.get(KEY_TEACHERS, [])]

    def param(self, key: str) -> float | int | str:
        """Parameter SSOT §13; KeyError bila belum ada atau belum dikalibrasi."""

        value = self.optional_param(key)
        if value is None:
            raise KeyError(key)
        return value

    def optional_param(self, key: str) -> float | int | str | None:
        """Seperti ``param``, tetapi None untuk ambang yang belum dikalibrasi."""

        if key.startswith("_"):
            raise KeyError(key)
        value: float | int | str | None = self._data.get(key)
        return value

    def placement_profile(self) -> dict[str, Any]:
        """Profil penempatan; ``versi = 0`` berarti belum ada profil dari PQT."""

        return dict(self._data[KEY_PROFILE])

    def edge_reference(self) -> str | None:
        """Tanda tangan tepi referensi PQT dalam heks, bila ada."""

        value: str | None = self._data.get(KEY_REFERENCE)
        return value


__all__ = ["NodeRuntimeContext"]
