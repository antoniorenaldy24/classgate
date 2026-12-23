"""ConfigSync: tarik konfigurasi, terapkan atomik, dan jalankan perintah hub.

Pemilik: ST — ST-05.
Rujukan: SSOT §8.6, §8.7, §12.2.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from typing import Any, Final

from classgate_common.config import NodeCommand, NodeConfig
from classgate_common.events import EventType

from classgate_node.identity import NodeIdentity
from classgate_node.interfaces import Emitter, TemplateStore
from classgate_node.pqt.profile import validate_placement_profile
from classgate_node.store import NodeDatabase

from .client import ClockMonitor
from .runtime import (
    KEY_CAMERA,
    KEY_CLASS,
    KEY_COMMANDS,
    KEY_NAMES,
    KEY_PROFILE,
    KEY_REFERENCE,
    KEY_TEACHERS,
    NodeRuntimeContext,
    write_value,
)
from .transport import HubTransport, TransportError

DEFERRED: Final = object()
"""Dikembalikan handler yang selesai nanti lewat ``ConfigSync.complete()``."""

CommandHandler = Callable[[NodeCommand], object]

logger = logging.getLogger("classgate_node.sync")


def template_delete_handler(store: TemplateStore) -> CommandHandler:
    """Handler ``TEMPLATE_DELETE``: hapus template lalu catat ``TEMPLATE_DELETED``."""

    def handle(command: NodeCommand) -> None:
        store.delete(str(command.args["siswa_id"]), str(command.args["alasan"]))

    return handle


class ConfigSync:
    """Konfigurasi tidak sah ditolak utuh; konfigurasi lama tetap berlaku."""

    def __init__(
        self,
        database: NodeDatabase,
        identity: NodeIdentity,
        transport: HubTransport,
        emitter: Emitter,
        runtime: NodeRuntimeContext,
        *,
        handlers: Mapping[str, CommandHandler] | None = None,
        clock_monitor: ClockMonitor | None = None,
        on_applied: Callable[[], None] | None = None,
    ) -> None:
        self.database = database
        self.identity = identity
        self.transport = transport
        self.emitter = emitter
        self.runtime = runtime
        self.handlers = dict(handlers or {})
        self.clock_monitor = clock_monitor or ClockMonitor()
        self.on_applied = on_applied
        self._synced_since_start = False
        self._running: set[str] = set()

    def pull(self) -> bool:
        """Satu putaran tarik + ack; False bila hub tidak terjangkau atau menolak.

        Tarikan pertama setelah start selalu lengkap (tanpa ``since``) supaya
        perintah yang terputus oleh restart dijalankan lagi.
        """

        path = f"/api/v1/nodes/{self.identity.node_id}/config"
        version = self.runtime.config_version if self._synced_since_start else None
        query = "" if version is None else f"?since={version}"
        try:
            response = self.transport.request(
                "GET", path + query, headers=self.identity.request_headers(path)
            )
        except TransportError as exc:
            logger.warning("tarik konfigurasi gagal: %s", exc)
            return False
        self.clock_monitor.observe(response)
        if response.status == 200:
            try:
                config = NodeConfig.model_validate_json(response.body)
                self.apply(config)
            except (ValueError, sqlite3.IntegrityError) as exc:
                logger.error("konfigurasi hub ditolak: %s", type(exc).__name__)
                return False
            self._synced_since_start = True
            self._run(config.commands)
        elif response.status != 304:
            logger.warning("hub menolak tarik konfigurasi", extra={"status": response.status})
            return False
        return self._send_acks()

    def apply(self, config: NodeConfig) -> None:
        """Ganti roster, jadwal, parameter, dan profil dalam satu transaksi."""

        if config.node_id != self.identity.node_id:
            raise ValueError("konfigurasi untuk node lain")
        profile = config.placement_profile.model_dump(mode="json")
        reference = profile.pop("edge_signature_hex")
        if config.placement_profile.versi > 0:
            validate_placement_profile(profile)
        version = config.config_version
        active = {command.cmd_id for command in config.commands}
        results = {key: value for key, value in self._results().items() if key in active}
        with self.database.transaction() as connection:
            connection.execute("DELETE FROM roster")
            connection.executemany(
                "INSERT INTO roster (siswa_id, kelas_id, opt_in) VALUES (?, ?, ?)",
                [
                    (item.siswa_id, config.kelas.kelas_id, int(item.opt_in))
                    for item in config.roster
                ],
            )
            connection.execute("DELETE FROM jadwal_cache")
            connection.executemany(
                "INSERT INTO jadwal_cache (sesi_id, mulai, selesai, reset_sebelum, isi_json)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        item.sesi_id,
                        item.mulai,
                        item.selesai,
                        int(item.reset_sebelum),
                        item.model_dump_json(),
                    )
                    for item in config.jadwal
                ],
            )
            connection.execute("DELETE FROM parameter")
            values = {
                **config.parameter.model_dump(mode="json"),
                KEY_CLASS: config.kelas.model_dump(mode="json"),
                KEY_PROFILE: profile,
                KEY_REFERENCE: reference,
                KEY_CAMERA: config.camera.model_dump(mode="json"),
                KEY_COMMANDS: results,
                KEY_NAMES: {item.siswa_id: item.nama for item in config.roster},
                KEY_TEACHERS: [item.model_dump(mode="json") for item in config.guru],
            }
            for key, value in values.items():
                write_value(connection, key, value, version)
            if version != self.runtime.config_version:
                self.emitter.emit(
                    EventType.CONFIG_APPLIED.value,
                    {
                        "config_version": version,
                        "profil_version": config.placement_profile.versi,
                    },
                )
        self.runtime.reload()
        if self.on_applied is not None:
            self.on_applied()

    def _results(self) -> dict[str, dict[str, Any]]:
        rows = self.database.query("SELECT nilai FROM parameter WHERE kunci = ?", (KEY_COMMANDS,))
        return json.loads(rows[0]["nilai"]) if rows else {}

    def _update_results(self, cmd_id: str, **values: object) -> None:
        with self.database.transaction() as connection:
            results = self._results()
            results[cmd_id] = {**results.get(cmd_id, {}), **values}
            write_value(connection, KEY_COMMANDS, results, self.runtime.config_version or 0)

    def _run(self, commands: list[NodeCommand]) -> None:
        done = self._results()
        for command in commands:
            if command.cmd_id in done or command.cmd_id in self._running:
                continue
            handler = self.handlers.get(command.type)
            if handler is None:
                self.complete(command.cmd_id, "GAGAL", "perintah belum didukung node ini")
                continue
            self._running.add(command.cmd_id)
            try:
                outcome = handler(command)
            except Exception as exc:
                logger.exception("perintah hub gagal", extra={"type": command.type})
                self.complete(command.cmd_id, "GAGAL", str(exc)[:500] or type(exc).__name__)
                continue
            if outcome is not DEFERRED:
                self.complete(command.cmd_id, "SELESAI")

    def complete(self, cmd_id: str, status: str, detail: str | None = None) -> None:
        """Catat hasil perintah; dikirim ke hub pada putaran berikutnya."""

        self._update_results(cmd_id, status=status, detail=detail, terkirim=False)
        self._running.discard(cmd_id)

    def _send_acks(self) -> bool:
        for cmd_id, result in self._results().items():
            if result["terkirim"]:
                continue
            path = f"/api/v1/nodes/{self.identity.node_id}/commands/{cmd_id}/ack"
            body = json.dumps({"status": result["status"], "detail": result["detail"]}).encode()
            headers = {**self.identity.request_headers(path), "Content-Type": "application/json"}
            try:
                response = self.transport.request("POST", path, headers=headers, body=body)
            except TransportError as exc:
                logger.warning("ack perintah gagal: %s", exc)
                return False
            if response.status not in {204, 404}:
                logger.warning("hub menolak ack", extra={"status": response.status})
                return False
            self._update_results(cmd_id, terkirim=True)
        return True


__all__ = ["DEFERRED", "CommandHandler", "ConfigSync", "template_delete_handler"]
