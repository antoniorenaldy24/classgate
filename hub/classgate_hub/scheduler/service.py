"""SessionScheduler dan mesin status sesi SSOT §9.3."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from classgate_common.enums import Peran, StatusSesi
from classgate_common.timeutil import now_wib
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from classgate_hub.ingest.coverage import update_coverage
from classgate_hub.models import Jadwal, Sesi
from classgate_hub.services.holidays import holidays

WIB = ZoneInfo("Asia/Jakarta")
CREATE_HOUR = time(5, 0)
REMINDER = timedelta(minutes=20)
ESCALATE_AT = time(15, 0)
CANCEL_ROLES = frozenset({Peran.KESISWAAN, Peran.ADMIN_TI})


def _local(value: datetime | None) -> datetime:
    if value is None:
        return now_wib()
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def session_id(tanggal: date, kelas_id: str, jam_ke: int) -> str:
    """ID sesi harian; dipakai juga untuk jadwal yang dikirim ke node."""

    return f"ses-{tanggal:%Y%m%d}-{kelas_id}-{jam_ke}"


def _noop(_session: Session, _sesi: Sesi) -> None:
    return None


@dataclass
class SchedulerHooks:
    """Titik integrasi ke notifikasi dan mesin AIG/PNC."""

    on_reminder: Callable[[Session, Sesi], None] = _noop
    on_escalation: Callable[[Session, Sesi], None] = _noop
    on_aig: Callable[[Session, Sesi], None] = _noop
    on_pnc: Callable[[Session, Sesi], None] = _noop


@dataclass
class TickReport:
    """Hasil satu putaran scheduler."""

    created: int = 0
    berjalan: int = 0
    menunggu: int = 0
    final: int = 0
    reminders: list[str] = field(default_factory=list)
    escalations: list[str] = field(default_factory=list)


class SessionScheduler:
    """Scheduler dengan jam yang dapat diinjeksi dan hook untuk AIG/PNC."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        hooks: SchedulerHooks | None = None,
    ) -> None:
        self._clock = clock or now_wib
        self.hooks = hooks or SchedulerHooks()
        self._reminded: set[str] = set()
        self._escalated: set[str] = set()

    def _now(self, now: datetime | None) -> datetime:
        return _local(now if now is not None else self._clock())

    def create_daily_sessions(
        self, session: Session, now: datetime | None = None, *, kelas_id: str | None = None
    ) -> int:
        """Buat sesi hari itu sesudah pukul 05.00 tanpa duplikasi.

        Aman bila penjadwal dan beberapa node memanggilnya bersamaan.
        """

        current = self._now(now)
        if current.time() < CREATE_HOUR:
            return 0
        today = current.date()
        if today in holidays(session):
            return 0
        schedules = session.scalars(
            select(Jadwal).where(
                Jadwal.hari == today.isoweekday(),
                Jadwal.berlaku_dari <= today,
                Jadwal.berlaku_sampai >= today,
                Jadwal.kelas_id == kelas_id if kelas_id is not None else sa.true(),
            )
        ).all()
        created = 0
        for jadwal in schedules:
            exists = session.scalar(
                select(Sesi.id).where(
                    Sesi.jadwal_id == jadwal.id,
                    Sesi.tanggal == today,
                )
            )
            if exists is not None:
                continue
            start = datetime.combine(today, jadwal.mulai, tzinfo=WIB)
            if (
                session.scalar(
                    select(Sesi.id).where(
                        Sesi.kelas_id == jadwal.kelas_id,
                        Sesi.mulai == start,
                    )
                )
                is not None
            ):
                continue
            end = datetime.combine(today, jadwal.selesai, tzinfo=WIB)
            row = Sesi(
                id=session_id(today, jadwal.kelas_id, jadwal.jam_ke),
                jadwal_id=jadwal.id,
                kelas_id=jadwal.kelas_id,
                tanggal=today,
                mulai=start,
                selesai=end,
                reset_sebelum=jadwal.reset_sebelum,
                status_sesi=StatusSesi.TERJADWAL,
            )
            try:
                with session.begin_nested():
                    session.add(row)
            except IntegrityError:
                continue  # baru saja dibuat permintaan lain
            created += 1
        return created

    def _finalize(self, session: Session, sesi: Sesi, now: datetime) -> None:
        sesi.status_sesi = StatusSesi.FINAL
        sesi.final_pada = now
        update_coverage(session, sesi)
        self.hooks.on_aig(session, sesi)
        self.hooks.on_pnc(session, sesi)

    def apply_transitions(
        self, session: Session, now: datetime | None = None, *, kelas_id: str | None = None
    ) -> TickReport:
        """Jalankan baris transisi berbasis waktu SSOT §9.3."""

        current = self._now(now)
        report = TickReport()
        rows = session.scalars(
            select(Sesi)
            .where(
                Sesi.status_sesi.in_(
                    [StatusSesi.TERJADWAL, StatusSesi.BERJALAN, StatusSesi.MENUNGGU_VERIFIKASI]
                ),
                Sesi.kelas_id == kelas_id if kelas_id is not None else sa.true(),
            )
            .with_for_update(skip_locked=True)
        ).all()
        for sesi in rows:
            start = _local(sesi.mulai)
            end = _local(sesi.selesai)
            if sesi.status_sesi == StatusSesi.TERJADWAL:
                if current >= end:
                    if sesi.terverifikasi_pada is not None:
                        self._finalize(session, sesi, current)
                        report.final += 1
                    else:
                        sesi.status_sesi = StatusSesi.MENUNGGU_VERIFIKASI
                        report.menunggu += 1
                elif current >= start:
                    sesi.status_sesi = StatusSesi.BERJALAN
                    report.berjalan += 1
            elif sesi.status_sesi == StatusSesi.BERJALAN:
                if current >= end:
                    if sesi.terverifikasi_pada is not None:
                        self._finalize(session, sesi, current)
                        report.final += 1
                    else:
                        sesi.status_sesi = StatusSesi.MENUNGGU_VERIFIKASI
                        report.menunggu += 1
            elif (
                sesi.status_sesi == StatusSesi.MENUNGGU_VERIFIKASI
                and sesi.terverifikasi_pada is not None
            ):
                self._finalize(session, sesi, current)
                report.final += 1
        return report

    def verify_session(self, session: Session, sesi: Sesi, now: datetime | None = None) -> Sesi:
        """Verifikasi guru/wali kelas; MENUNGGU langsung FINAL."""

        current = self._now(now)
        if current.date() > sesi.tanggal:
            raise ValueError("Verifikasi tidak boleh melewati akhir hari sesi.")
        if sesi.status_sesi == StatusSesi.FINAL:
            return sesi
        if sesi.status_sesi == StatusSesi.DIBATALKAN:
            raise ValueError("Sesi yang dibatalkan tidak dapat diverifikasi.")
        if sesi.status_sesi == StatusSesi.TERJADWAL:
            raise ValueError("Sesi belum berjalan.")
        if sesi.terverifikasi_pada is None:
            sesi.terverifikasi_pada = current
        if current >= _local(sesi.selesai):
            self._finalize(session, sesi, current)
        session.commit()
        return sesi

    def finalize_session(self, session: Session, sesi: Sesi, now: datetime | None = None) -> Sesi:
        """Finalisasi eksplisit sesi yang sudah terverifikasi."""

        current = self._now(now)
        if sesi.terverifikasi_pada is None:
            raise ValueError("Sesi belum terverifikasi.")
        if sesi.status_sesi == StatusSesi.FINAL:
            return sesi
        if sesi.status_sesi == StatusSesi.DIBATALKAN:
            raise ValueError("Sesi yang dibatalkan tidak dapat difinalisasi.")
        self._finalize(session, sesi, current)
        session.commit()
        return sesi

    def cancel_session(
        self,
        session: Session,
        sesi: Sesi,
        *,
        reason: str,
        now: datetime | None = None,
        roles: Collection[Peran] | None = None,
    ) -> Sesi:
        """Batalkan TERJADWAL/BERJALAN dengan alasan wajib."""

        if not reason.strip():
            raise ValueError("Alasan pembatalan wajib diisi.")
        if roles is not None and not set(roles) & CANCEL_ROLES:
            raise PermissionError("Hanya Kesiswaan/Admin TI yang dapat membatalkan sesi.")
        if sesi.status_sesi not in {StatusSesi.TERJADWAL, StatusSesi.BERJALAN}:
            raise ValueError("Hanya sesi TERJADWAL/BERJALAN yang dapat dibatalkan.")
        sesi.status_sesi = StatusSesi.DIBATALKAN
        sesi.alasan_pembatalan = reason.strip()
        session.commit()
        return sesi

    def send_reminders(self, session: Session, now: datetime | None = None) -> list[str]:
        """Pengingat guru pada mulai + 20 menit bila belum verifikasi."""

        current = self._now(now)
        rows = session.scalars(
            select(Sesi).where(
                Sesi.tanggal == current.date(),
                Sesi.terverifikasi_pada.is_(None),
                Sesi.status_sesi.in_([StatusSesi.BERJALAN, StatusSesi.MENUNGGU_VERIFIKASI]),
            )
        ).all()
        reminded: list[str] = []
        for sesi in rows:
            if current < _local(sesi.mulai) + REMINDER:
                continue
            if sesi.id in self._reminded:
                continue
            self._reminded.add(sesi.id)
            self.hooks.on_reminder(session, sesi)
            reminded.append(sesi.id)
        return reminded

    def escalate(self, session: Session, now: datetime | None = None) -> list[str]:
        """Eskalasi wali kelas pada 15.00 untuk sesi yang belum terverifikasi."""

        current = self._now(now)
        if current.time() < ESCALATE_AT:
            return []
        rows = session.scalars(
            select(Sesi).where(
                Sesi.tanggal == current.date(),
                Sesi.terverifikasi_pada.is_(None),
                Sesi.status_sesi.in_([StatusSesi.BERJALAN, StatusSesi.MENUNGGU_VERIFIKASI]),
            )
        ).all()
        escalated: list[str] = []
        for sesi in rows:
            if _local(sesi.mulai).time() > ESCALATE_AT:
                continue
            if sesi.id in self._escalated:
                continue
            self._escalated.add(sesi.id)
            self.hooks.on_escalation(session, sesi)
            escalated.append(sesi.id)
        return escalated

    def tick(self, session: Session, now: datetime | None = None) -> TickReport:
        """Satu putaran lengkap: buat sesi, transisi, pengingat, eskalasi."""

        current = self._now(now)
        report = TickReport()
        report.created = self.create_daily_sessions(session, current)
        transitions = self.apply_transitions(session, current)
        report.berjalan = transitions.berjalan
        report.menunggu = transitions.menunggu
        report.final = transitions.final
        report.reminders = self.send_reminders(session, current)
        report.escalations = self.escalate(session, current)
        session.commit()
        return report
