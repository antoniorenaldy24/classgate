"""Aturan derivasi status K-1..K-6 (fungsi murni), dipakai hub dan FallbackAPI node.

Pemilik: RPL — RPL-06; dipindah ke shared untuk ST-11.
Rujukan: SSOT §9.2.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .enums import (
    Aal,
    Cakupan,
    KategoriIzin,
    StatusHadir,
    StatusIzin,
    StatusSesi,
    SumberStatus,
)

WIB = ZoneInfo("Asia/Jakarta")
PRE_START = timedelta(minutes=15)
LATE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class StudentInput:
    """Siswa dan hak kamera."""

    siswa_id: str
    kelas_id: str
    opt_in: bool = True


@dataclass(frozen=True)
class SessionInput:
    """Sesi yang akan dihitung statusnya."""

    sesi_id: str
    kelas_id: str
    mulai: datetime
    selesai: datetime
    reset_sebelum: bool = False
    status_sesi: StatusSesi = StatusSesi.TERJADWAL
    cakupan: Cakupan | None = None
    terverifikasi_pada: datetime | None = None


@dataclass(frozen=True)
class DetectedInput:
    """Event DETECTED; waktu efektif mengikuti aturan clock_suspect."""

    event_id: str
    siswa_id: str
    ts: datetime
    waktu_lintas: datetime | None = None
    clock_suspect: bool = False
    diterima_pada: datetime | None = None
    skor_match: float | None = None
    skor_pad: float | None = None

    @property
    def effective_time(self) -> datetime:
        if self.clock_suspect and self.diterima_pada is not None:
            return self.diterima_pada
        return self.waktu_lintas or self.ts


@dataclass(frozen=True)
class LeaveInput:
    """Izin yang sudah diputuskan; hanya DISETUJUI yang menimpa kamera."""

    siswa_id: str
    kategori_izin: KategoriIzin
    status_izin: StatusIzin
    sesi_ids: tuple[str, ...]
    diputuskan_pada: datetime | None = None


@dataclass(frozen=True)
class OverrideInput:
    """Koreksi manual, AIG, audit, atau konfirmasi guru."""

    siswa_id: str
    sesi_id: str
    status_hadir: StatusHadir
    sumber_status: SumberStatus | None = None
    aal: Aal | None = None
    pada: datetime | None = None
    alasan: str | None = None


@dataclass(frozen=True)
class DerivedStatus:
    """Status akhir satu siswa pada satu sesi."""

    sesi_id: str
    siswa_id: str
    status_hadir: StatusHadir
    sumber_status: SumberStatus | None = None
    aal: Aal | None = None
    event_ref: str | None = None
    waktu_lintas: datetime | None = None
    skor_match: float | None = None
    skor_pad: float | None = None

    def to_dict(self) -> dict[str, str]:
        """Bentuk status_akhir J-03; field kosong tidak ditulis."""

        result = {
            "sesi_id": self.sesi_id,
            "siswa_id": self.siswa_id,
            "status_hadir": self.status_hadir.value,
        }
        if self.sumber_status is not None:
            result["sumber_status"] = self.sumber_status.value
        if self.aal is not None:
            result["aal"] = self.aal.value
        return result


@dataclass(frozen=True)
class _HumanChoice:
    status: StatusHadir
    sumber: SumberStatus | None
    aal: Aal | None
    at: datetime | None
    order: int


@dataclass(frozen=True)
class _CameraChoice:
    status: StatusHadir
    event: DetectedInput
    at: datetime


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def _time_key(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=WIB)
    return _aware(value)


def _latest_human(choices: list[_HumanChoice]) -> _HumanChoice:
    return max(choices, key=lambda choice: (_time_key(choice.at), choice.order))


def _find_session(event: DetectedInput, sessions: Sequence[SessionInput]) -> SessionInput | None:
    crossing = _aware(event.effective_time)
    candidates = [session for session in sessions if session.status_sesi != StatusSesi.DIBATALKAN]
    active = [
        session
        for session in candidates
        if _aware(session.mulai) <= crossing < _aware(session.selesai)
    ]
    if active:
        return min(active, key=lambda session: _aware(session.mulai))
    upcoming = [
        session
        for session in candidates
        if _aware(session.mulai) - PRE_START <= crossing < _aware(session.mulai)
    ]
    if upcoming:
        return min(upcoming, key=lambda session: _aware(session.mulai))
    return None


def _previous_sessions(sessions: Sequence[SessionInput]) -> dict[str, str]:
    previous: dict[str, str] = {}
    ordered = sorted(sessions, key=lambda session: _aware(session.mulai))
    last: SessionInput | None = None
    for session in ordered:
        if (
            last is not None
            and not session.reset_sebelum
            and _aware(session.mulai).date() == _aware(last.mulai).date()
        ):
            previous[session.sesi_id] = last.sesi_id
        last = session
    return previous


def _build_human_choices(
    leaves: Iterable[LeaveInput],
    overrides: Iterable[OverrideInput],
) -> dict[tuple[str, str], list[_HumanChoice]]:
    choices: dict[tuple[str, str], list[_HumanChoice]] = defaultdict(list)
    order = 0
    for leave in leaves:
        if leave.status_izin != StatusIzin.DISETUJUI:
            continue
        status = StatusHadir(leave.kategori_izin.value)
        for sesi_id in leave.sesi_ids:
            choices[(sesi_id, leave.siswa_id)].append(
                _HumanChoice(
                    status=status,
                    sumber=SumberStatus.IZIN,
                    aal=None,
                    at=leave.diputuskan_pada,
                    order=order,
                )
            )
            order += 1
    for override in overrides:
        order += 1
        choices[(override.sesi_id, override.siswa_id)].append(
            _HumanChoice(
                status=override.status_hadir,
                sumber=override.sumber_status,
                aal=override.aal,
                at=override.pada,
                order=order,
            )
        )
    return choices


def _camera_choices(
    events: Iterable[DetectedInput],
    students: dict[str, StudentInput],
    sessions_by_class: dict[str, list[SessionInput]],
) -> dict[tuple[str, str], _CameraChoice]:
    unique: dict[str, DetectedInput] = {}
    for event in events:
        unique.setdefault(event.event_id, event)
    result: dict[tuple[str, str], _CameraChoice] = {}
    for event in sorted(
        unique.values(), key=lambda item: (_aware(item.effective_time), item.event_id)
    ):
        student = students.get(event.siswa_id)
        if student is None or not student.opt_in:
            continue
        session = _find_session(event, sessions_by_class.get(student.kelas_id, []))
        if session is None:
            continue
        crossing = _aware(event.effective_time)
        status = (
            StatusHadir.HADIR
            if crossing <= _aware(session.mulai) + LATE_AFTER
            else StatusHadir.TERLAMBAT
        )
        key = (session.sesi_id, event.siswa_id)
        if key not in result:
            result[key] = _CameraChoice(status=status, event=event, at=crossing)
    return result


def _finish(
    status: DerivedStatus,
    session: SessionInput,
) -> DerivedStatus:
    if session.status_sesi == StatusSesi.FINAL and status.status_hadir in {
        StatusHadir.BELUM_DIKETAHUI,
        StatusHadir.T1_KONFIRMASI,
    }:
        return DerivedStatus(
            sesi_id=status.sesi_id,
            siswa_id=status.siswa_id,
            status_hadir=StatusHadir.ALFA,
        )
    return status


def derive_statuses(
    *,
    students: Sequence[StudentInput],
    sessions: Sequence[SessionInput],
    events: Iterable[DetectedInput] = (),
    leaves: Iterable[LeaveInput] = (),
    overrides: Iterable[OverrideInput] = (),
) -> list[DerivedStatus]:
    """Hitung status semua siswa pada sesi yang diberikan tanpa efek samping."""

    students_by_id = {student.siswa_id: student for student in students}
    students_by_class: dict[str, list[StudentInput]] = defaultdict(list)
    for student in students:
        students_by_class[student.kelas_id].append(student)
    sessions_by_class: dict[str, list[SessionInput]] = defaultdict(list)
    for session in sessions:
        sessions_by_class[session.kelas_id].append(session)

    human_choices = _build_human_choices(leaves, overrides)
    camera_choices = _camera_choices(events, students_by_id, sessions_by_class)
    output: list[DerivedStatus] = []

    for kelas_id, class_sessions in sessions_by_class.items():
        ordered = sorted(class_sessions, key=lambda session: _aware(session.mulai))
        previous_map = _previous_sessions(ordered)
        for student in sorted(students_by_class.get(kelas_id, []), key=lambda item: item.siswa_id):
            previous_status: DerivedStatus | None = None
            previous_sesi_id: str | None = None
            for session in ordered:
                if session.status_sesi == StatusSesi.DIBATALKAN:
                    previous_status = None
                    previous_sesi_id = session.sesi_id
                    continue

                human_list = human_choices.get((session.sesi_id, student.siswa_id))
                camera = camera_choices.get((session.sesi_id, student.siswa_id))

                if human_list:
                    human = _latest_human(human_list)
                    current = DerivedStatus(
                        sesi_id=session.sesi_id,
                        siswa_id=student.siswa_id,
                        status_hadir=human.status,
                        sumber_status=human.sumber,
                        aal=human.aal,
                    )
                elif camera is not None:
                    current = DerivedStatus(
                        sesi_id=session.sesi_id,
                        siswa_id=student.siswa_id,
                        status_hadir=camera.status,
                        sumber_status=SumberStatus.KAMERA,
                        aal=Aal.AAL2,
                        event_ref=camera.event.event_id,
                        waktu_lintas=camera.event.waktu_lintas,
                        skor_match=camera.event.skor_match,
                        skor_pad=camera.event.skor_pad,
                    )
                elif (
                    previous_map.get(session.sesi_id) == previous_sesi_id
                    and previous_status is not None
                    and previous_status.status_hadir in {StatusHadir.HADIR, StatusHadir.TERLAMBAT}
                ):
                    current = DerivedStatus(
                        sesi_id=session.sesi_id,
                        siswa_id=student.siswa_id,
                        status_hadir=StatusHadir.HADIR,
                        sumber_status=SumberStatus.LANJUTAN,
                        aal=previous_status.aal,
                    )
                else:
                    current = DerivedStatus(
                        sesi_id=session.sesi_id,
                        siswa_id=student.siswa_id,
                        status_hadir=(
                            StatusHadir.ALFA
                            if session.status_sesi == StatusSesi.FINAL
                            else StatusHadir.BELUM_DIKETAHUI
                        ),
                    )

                current = _finish(current, session)
                output.append(current)
                previous_status = current
                previous_sesi_id = session.sesi_id

    time_by_session = {session.sesi_id: _aware(session.mulai) for session in sessions}
    output.sort(
        key=lambda item: (
            time_by_session.get(item.sesi_id, datetime.min.replace(tzinfo=WIB)),
            item.siswa_id,
        )
    )
    return output


__all__ = [
    "DerivedStatus",
    "DetectedInput",
    "LeaveInput",
    "OverrideInput",
    "SessionInput",
    "StudentInput",
    "derive_statuses",
]
