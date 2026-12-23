"""Penyimpanan hasil StatusDeriver dan pembaca input hub."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from classgate_common.enums import Aal, StatusHadir, StatusIzin, SumberStatus
from classgate_common.status_rules import (
    DerivedStatus,
    DetectedInput,
    LeaveInput,
    OverrideInput,
    SessionInput,
    StudentInput,
    derive_statuses,
)
from classgate_common.timeutil import now_wib
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from classgate_hub.models import (
    EventNode,
    KehadiranSesi,
    KoreksiKehadiran,
    PengajuanIzin,
    Sesi,
    Siswa,
)
from classgate_hub.services.leave_coverage import covers

WIB = ZoneInfo("Asia/Jakarta")


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=WIB)


_FIELDS = (
    "status_hadir",
    "sumber_status",
    "aal",
    "event_ref",
    "waktu_lintas",
    "skor_match",
    "skor_pad",
)


def _same(stored: object, new: object) -> bool:
    """Bandingkan nilai kolom dengan hasil hitung, terlepas dari tipe kolomnya."""

    if isinstance(stored, datetime) and isinstance(new, datetime):
        # SQLite mengembalikan waktu tanpa zona; nilainya disimpan dalam WIB.
        left, right = (
            item if item.tzinfo is not None else item.replace(tzinfo=WIB) for item in (stored, new)
        )
        return left == right
    if isinstance(stored, Decimal) and isinstance(new, (int, float, Decimal)):
        return abs(float(stored) - float(new)) < 10 ** float(stored.as_tuple().exponent) / 2
    return stored == new


class StatusDeriver:
    """Hitung ulang status dan simpan ke kehadiran_sesi."""

    def __init__(
        self,
        session: Session,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self._now = now or now_wib

    def derive_for_session(self, sesi_id: str) -> list[DerivedStatus]:
        """Hitung ulang satu sesi; sesi lain di kelas/hari sama ikut diperbarui."""

        self.session.flush()
        target = self.session.get(Sesi, sesi_id)
        if target is None:
            raise KeyError(f"Sesi tidak ditemukan: {sesi_id}")
        sessions = list(
            self.session.scalars(
                select(Sesi).where(
                    Sesi.kelas_id == target.kelas_id,
                    Sesi.tanggal == target.tanggal,
                )
            ).all()
        )
        derived = self._derive(sessions)
        return [item for item in derived if item.sesi_id == sesi_id]

    def derive_for_date(self, tanggal: date) -> list[DerivedStatus]:
        """Hitung ulang semua sesi pada satu tanggal."""

        self.session.flush()
        sessions = list(self.session.scalars(select(Sesi).where(Sesi.tanggal == tanggal)).all())
        return self._derive(sessions)

    def derive_for_sessions(self, sesi_ids: Iterable[str]) -> list[DerivedStatus]:
        """Hitung ulang kelas/hari dari sesi yang diminta."""

        self.session.flush()
        ids = tuple(dict.fromkeys(sesi_ids))
        if not ids:
            return []
        targets = list(self.session.scalars(select(Sesi).where(Sesi.id.in_(ids))).all())
        pairs = {(session.kelas_id, session.tanggal) for session in targets}
        if not pairs:
            return []
        sessions: list[Sesi] = []
        for kelas_id, tanggal in pairs:
            sessions.extend(
                self.session.scalars(
                    select(Sesi).where(
                        Sesi.kelas_id == kelas_id,
                        Sesi.tanggal == tanggal,
                    )
                ).all()
            )
        derived = self._derive(sessions)
        target_ids = set(ids)
        return [item for item in derived if item.sesi_id in target_ids]

    def _derive(self, sessions: Sequence[Sesi]) -> list[DerivedStatus]:
        if not sessions:
            return []
        session_inputs = [
            SessionInput(
                sesi_id=session.id,
                kelas_id=session.kelas_id,
                mulai=session.mulai,
                selesai=session.selesai,
                reset_sebelum=session.reset_sebelum,
                status_sesi=session.status_sesi,
                cakupan=session.cakupan,
                terverifikasi_pada=session.terverifikasi_pada,
            )
            for session in sessions
        ]
        class_ids = {session.kelas_id for session in sessions}
        students = list(
            self.session.scalars(
                select(Siswa).where(
                    Siswa.kelas_id.in_(class_ids),
                    Siswa.aktif.is_(True),
                )
            ).all()
        )
        student_inputs = [
            StudentInput(siswa_id=student.id, kelas_id=student.kelas_id, opt_in=student.opt_in)
            for student in students
        ]
        student_ids = {student.id for student in students}
        days = {session.tanggal for session in sessions}
        events = [
            DetectedInput(
                event_id=event.event_id,
                siswa_id=str(event.payload["siswa_id"]),
                ts=event.ts,
                waktu_lintas=(
                    _time(str(event.payload["waktu_lintas"]))
                    if event.payload.get("waktu_lintas")
                    else None
                ),
                clock_suspect=event.clock_suspect,
                diterima_pada=event.diterima_pada,
                skor_match=event.payload.get("skor_match"),
                skor_pad=event.payload.get("skor_pad"),
            )
            for event in self.session.scalars(
                select(EventNode).where(
                    EventNode.type == "DETECTED",
                    # Lebih satu hari di tiap sisi untuk zona waktu dan jam node yang meleset.
                    EventNode.ts >= _midnight(min(days)) - timedelta(days=1),
                    EventNode.ts < _midnight(max(days)) + timedelta(days=2),
                    EventNode.payload["siswa_id"].as_string().in_(student_ids),
                )
            ).all()
        ]
        leaves = [
            LeaveInput(
                siswa_id=leave.siswa_id,
                kategori_izin=leave.kategori_izin,
                status_izin=leave.status_izin,
                sesi_ids=tuple(item.id for item in sessions if covers(leave, item)),
                diputuskan_pada=leave.diputuskan_pada,
            )
            for leave in self.session.scalars(
                select(PengajuanIzin).where(
                    PengajuanIzin.status_izin == StatusIzin.DISETUJUI,
                    PengajuanIzin.siswa_id.in_(student_ids),
                )
            ).all()
        ]
        session_ids = {session.id for session in sessions}
        overrides: list[OverrideInput] = []
        for correction in self.session.scalars(
            select(KoreksiKehadiran).where(KoreksiKehadiran.sesi_id.in_(session_ids))
        ).all():
            overrides.append(
                OverrideInput(
                    siswa_id=correction.siswa_id,
                    sesi_id=correction.sesi_id,
                    status_hadir=StatusHadir(correction.ke),
                    sumber_status=SumberStatus.MANUAL,
                    aal=Aal.AAL1,
                    pada=correction.pada,
                    alasan=correction.alasan,
                )
            )
        for row in self.session.scalars(
            select(KehadiranSesi).where(
                KehadiranSesi.sesi_id.in_(session_ids),
                or_(
                    KehadiranSesi.sumber_status.in_(
                        [
                            SumberStatus.MANUAL,
                            SumberStatus.KOREKSI_AIG,
                            SumberStatus.IZIN,
                        ]
                    ),
                    KehadiranSesi.audit_ada.is_not(None),
                    KehadiranSesi.status_hadir == StatusHadir.T1_KONFIRMASI,
                ),
            )
        ).all():
            overrides.append(
                OverrideInput(
                    siswa_id=row.siswa_id,
                    sesi_id=row.sesi_id,
                    status_hadir=row.status_hadir,
                    sumber_status=row.sumber_status,
                    aal=row.aal,
                    pada=row.diperbarui_pada,
                )
            )
        derived = derive_statuses(
            students=student_inputs,
            sessions=session_inputs,
            events=events,
            leaves=leaves,
            overrides=overrides,
        )
        self._persist(derived)
        return derived

    def _persist(self, statuses: Sequence[DerivedStatus]) -> None:
        """Tulis hanya baris yang berubah; layar guru memanggil ini di setiap muat."""

        now = self._now()
        ids = {status.sesi_id for status in statuses}
        rows = {
            (row.sesi_id, row.siswa_id): row
            for row in self.session.scalars(
                select(KehadiranSesi).where(KehadiranSesi.sesi_id.in_(ids))
            )
        }
        for status in statuses:
            row = rows.get((status.sesi_id, status.siswa_id))
            if row is None:
                row = KehadiranSesi(sesi_id=status.sesi_id, siswa_id=status.siswa_id)
                self.session.add(row)
            elif all(_same(getattr(row, name), getattr(status, name)) for name in _FIELDS):
                continue
            for name in _FIELDS:
                setattr(row, name, getattr(status, name))
            row.diperbarui_pada = now
        self.session.commit()


def derive_session(session: Session, sesi_id: str) -> list[DerivedStatus]:
    """Pintu ringkas untuk pemanggil ingest/koreksi/izin/resolusi kasus."""

    return StatusDeriver(session).derive_for_session(sesi_id)
