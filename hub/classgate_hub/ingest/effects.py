"""Efek event yang sudah tersimpan: status kehadiran, verifikasi, dan metadata.

Pemilik: ST — ST-06.
Rujukan: SSOT §8.4, §9.4, §9.9.

Event sudah di-commit sebelum fungsi ini berjalan. Kegagalan satu efek dicatat di
log audit dan tidak membatalkan penerimaan, karena event mentah tetap tersimpan.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import date, datetime, time

from classgate_common.enums import StatusKamera, StatusSesi
from classgate_common.timeutil import WIB, now_wib, parse_timestamp
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from classgate_hub.aig import AigEngine
from classgate_hub.deriver import StatusDeriver
from classgate_hub.models import EventNode, KesehatanPerangkat, Node, Sesi, TemplateMeta
from classgate_hub.pnc import PncEngine
from classgate_hub.scheduler.service import SchedulerHooks, SessionScheduler
from classgate_hub.services.audit import record_audit
from classgate_hub.verification.local import process_local_verify

from .coverage import WINDOW_AFTER, to_wib, update_coverage
from .service import open_ticket

logger = logging.getLogger("classgate_hub.ingest")


def _crossing_date(event: EventNode) -> date:
    if event.clock_suspect:
        return to_wib(event.diterima_pada).date()
    return parse_timestamp(event.payload["waktu_lintas"]).astimezone(WIB).date()


class EventEffects:
    """Terapkan efek satu batch event.

    Setiap efek aman diulang: bila hub mati setelah menyimpan event tetapi sebelum
    efeknya selesai, node mengirim ulang batch itu dan efeknya dijalankan lagi.
    """

    def __init__(self, session: Session, *, hooks: SchedulerHooks | None = None) -> None:
        self.session = session
        self.scheduler = SessionScheduler(hooks=hooks)

    def apply(self, node_id: str, events: Sequence[EventNode]) -> None:
        """Jalankan efek; metadata dulu, lalu status, lalu verifikasi lokal."""

        for event in events:
            handler = {
                "HEARTBEAT": self._health,
                "CAMERA_STATUS": self._health,
                "ENROLLED": self._enrolled,
                "TEMPLATE_DELETED": self._template_deleted,
                "NODE_START": self._started,
            }.get(event.type)
            if handler is not None:
                self._guard(event, handler)
        detected = {_crossing_date(event): event for event in events if event.type == "DETECTED"}
        verifications = [event for event in events if event.type == "LOCAL_VERIFY"]
        days = set(detected) | {to_wib(event.ts).date() for event in verifications}
        for day in sorted(days):
            self._prepare_sessions(node_id, day)
        for day, event in sorted(detected.items()):
            self._guard(event, lambda _, day=day: self._derive(node_id, day))
        health = {
            to_wib(event.ts).date(): event
            for event in events
            if event.type in {"HEARTBEAT", "CAMERA_STATUS"}
        }
        for day, event in sorted(health.items()):
            self._guard(event, lambda _, day=day: self._refresh_coverage(node_id, day))
        for event in verifications:
            self._guard(event, lambda item: process_local_verify(self.session, item))

    def _guard(self, event: EventNode, action: Callable[[EventNode], object]) -> None:
        event_id, seq, node_id = event.event_id, event.seq, event.node_id
        try:
            action(event)
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            logger.exception("efek event gagal", extra={"event_id": event_id})
            record_audit(
                self.session,
                aktor=None,
                aksi="EVENT_EFEK_GAGAL",
                objek=f"event:{event_id}",
                detail={"node_id": node_id, "seq": seq, "galat": type(exc).__name__},
            )
            self.session.commit()

    def _prepare_sessions(self, node_id: str, day: date) -> None:
        """Buat dan majukan sesi kelas ini bila hub sempat mati melewati hari itu."""

        node = self.session.get(Node, node_id)
        if node is None or node.kelas_id is None:
            return
        kelas_id = node.kelas_id
        now = now_wib()
        moment = max(datetime.combine(day, time(5, 0), tzinfo=WIB), min(now, _end_of(day)))
        try:
            self.scheduler.create_daily_sessions(self.session, moment, kelas_id=kelas_id)
            self.session.flush()
            self.scheduler.apply_transitions(self.session, now, kelas_id=kelas_id)
            self.session.commit()
        except Exception:
            # Efek lain tetap dijalankan; penjadwal mengulang transisi tiap menit.
            self.session.rollback()
            logger.exception("penyiapan sesi gagal", extra={"node_id": node_id})

    def _derive(self, node_id: str, day: date) -> None:
        node = self.session.get(Node, node_id)
        sessions = self.session.scalars(
            select(Sesi)
            .where(Sesi.kelas_id == (node.kelas_id if node else None), Sesi.tanggal == day)
            .order_by(Sesi.mulai)
        ).all()
        if not sessions:
            return
        StatusDeriver(self.session).derive_for_session(sessions[0].id)
        for sesi in sessions:
            if sesi.status_sesi == StatusSesi.FINAL:
                PncEngine(self.session).recheck_verification(sesi.id)

    def _health(self, event: EventNode) -> None:
        if self.session.scalar(
            select(KesehatanPerangkat.id).where(
                KesehatanPerangkat.node_id == event.node_id, KesehatanPerangkat.ts == event.ts
            )
        ):
            return  # kiriman ulang
        previous = self.session.scalar(
            select(KesehatanPerangkat.status_kamera)
            .where(KesehatanPerangkat.node_id == event.node_id)
            .order_by(KesehatanPerangkat.ts.desc(), KesehatanPerangkat.id.desc())
            .limit(1)
        )
        data = event.payload
        row = KesehatanPerangkat(node_id=event.node_id, ts=event.ts)
        if event.type == "CAMERA_STATUS":
            row.status_kamera = StatusKamera(data["status"])
        else:
            row.status_kamera = previous or StatusKamera.OK
            row.cpu = data["cpu_pct"]
            row.ram_mb = round(data["ram_mb"])
            row.disk_free_mb = round(data["disk_free_mb"])
            row.fps = data["fps"]
            row.skew_ms = data["skew_ms"]
        self.session.add(row)
        if row.status_kamera != StatusKamera.OK and event.type == "CAMERA_STATUS":
            open_ticket(
                self.session,
                event.node_id,
                "PERANGKAT",
                f"Kamera {event.node_id} berstatus {row.status_kamera.value}.",
            )
        self.session.flush()

    def _refresh_coverage(self, node_id: str, day: date) -> None:
        """Hitung ulang cakupan; sesi FINAL yang berubah dievaluasi ulang."""

        node = self.session.get(Node, node_id)
        now = now_wib()
        for sesi in self.session.scalars(
            select(Sesi).where(
                Sesi.kelas_id == (node.kelas_id if node else None),
                Sesi.tanggal == day,
                Sesi.status_sesi != StatusSesi.DIBATALKAN,
            )
        ).all():
            if to_wib(sesi.mulai) + WINDOW_AFTER > now:
                continue
            if update_coverage(self.session, sesi) and sesi.status_sesi == StatusSesi.FINAL:
                self.session.commit()
                AigEngine(self.session).evaluate_session(sesi.id)
                PncEngine(self.session).evaluate_session(sesi.id)
                PncEngine(self.session).recheck_verification(sesi.id)

    def _enrolled(self, event: EventNode) -> None:
        data = event.payload
        key = (data["siswa_id"], event.node_id, data["model_version"])
        row = self.session.get(TemplateMeta, key)
        if row is None:
            row = TemplateMeta(siswa_id=key[0], node_id=key[1], model_version=key[2])
            self.session.add(row)
        row.jumlah = data["jumlah_template"]
        row.dibuat_pada = event.ts
        row.dihapus_pada = None

    def _template_deleted(self, event: EventNode) -> None:
        self.session.execute(
            update(TemplateMeta)
            .where(
                TemplateMeta.siswa_id == event.payload["siswa_id"],
                TemplateMeta.node_id == event.node_id,
                TemplateMeta.dihapus_pada.is_(None),
            )
            .values(dihapus_pada=event.ts)
        )

    def _started(self, event: EventNode) -> None:
        node = self.session.get(Node, event.node_id)
        if node is not None:
            node.versi_software = event.payload["versi_software"][:64]


def _end_of(day: date) -> datetime:
    return datetime.combine(day, time(23, 59), tzinfo=WIB)


__all__ = ["EventEffects"]
