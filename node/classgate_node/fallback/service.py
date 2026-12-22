"""Verifikasi sesi di node saat hub tidak terjangkau.

Pemilik: ST — ST-11.
Rujukan: SSOT §8.4, §9.2, §9.4; C300 §5.3.

Status dihitung dengan ``status_rules`` dan syarat simpan dengan
``verification_rules``, yaitu kode yang sama dengan hub. Node hanya mengenal event
miliknya sendiri; izin dan koreksi yang dibuat di hub diterapkan hub saat sinkron.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final

from classgate_common.enums import Aal, StatusHadir, StatusSesi, SumberStatus
from classgate_common.events import EventType
from classgate_common.status_rules import (
    DetectedInput,
    OverrideInput,
    SessionInput,
    StudentInput,
    derive_statuses,
)
from classgate_common.timeutil import WIB, now_wib, parse_timestamp
from classgate_common.verification_rules import headcount_blockers, select_audit_students

from classgate_node.interfaces import Emitter
from classgate_node.store import NodeDatabase
from classgate_node.sync.runtime import NodeRuntimeContext

EARLY: Final = timedelta(minutes=10)
ABSENT_REASON: Final = "Tidak ada saat hitung kepala (verifikasi lokal)."


class VerificationRejected(Exception):
    """Syarat simpan belum terpenuhi; ``reasons`` ditampilkan ke guru."""

    def __init__(self, reasons: tuple[str, ...]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class StudentRow:
    """Satu baris daftar siswa pada layar G-03."""

    siswa_id: str
    nama: str
    opt_in: bool
    status: StatusHadir
    sumber: SumberStatus | None
    audit: bool


@dataclass(frozen=True)
class SessionView:
    """Isi layar verifikasi satu sesi."""

    sesi_id: str
    mapel: str
    mulai: datetime
    selesai: datetime
    terverifikasi_pada: datetime | None
    terlalu_awal: bool
    siswa: tuple[StudentRow, ...]

    def count(self, status: StatusHadir) -> int:
        """Jumlah siswa berstatus ``status``."""

        return sum(1 for item in self.siswa if item.status == status)


@dataclass(frozen=True)
class VerificationForm:
    """Jawaban guru; daftar siswa berupa ``siswa_id -> hadir``."""

    hitung_kepala: int
    audit: Mapping[str, bool] = field(default_factory=dict)
    konfirmasi: Mapping[str, bool] = field(default_factory=dict)
    tidak_hadir: frozenset[str] = frozenset()
    konfirmasi_awal: bool = False


class LocalVerification:
    """Baca event dan jadwal lokal, lalu tulis satu event ``LOCAL_VERIFY``."""

    def __init__(
        self,
        database: NodeDatabase,
        runtime: NodeRuntimeContext,
        emitter: Emitter,
        *,
        now: Callable[[], datetime] = now_wib,
    ) -> None:
        self.database = database
        self.runtime = runtime
        self.emitter = emitter
        self._now = now

    def _today(self) -> list[dict[str, Any]]:
        today = self._now().astimezone(WIB).date()
        return [
            item
            for item in self.runtime.sessions()
            if parse_timestamp(item["mulai"]).astimezone(WIB).date() == today
        ]

    def sessions(self, guru_id: str) -> list[SessionView]:
        """Sesi hari ini yang sudah mulai dan menjadi tanggung jawab guru."""

        now = self._now()
        views = []
        for item in self._today():
            if guru_id in item["guru_ids"] and parse_timestamp(item["mulai"]) <= now:
                views.append(self.view(item["sesi_id"], guru_id))
        return views

    def view(self, sesi_id: str, guru_id: str) -> SessionView:
        """Status terbaru satu sesi; ``KeyError`` bila bukan milik guru."""

        now = self._now()
        item = next(
            (
                entry
                for entry in self._today()
                if entry["sesi_id"] == sesi_id and guru_id in entry["guru_ids"]
            ),
            None,
        )
        if item is None or parse_timestamp(item["mulai"]) > now:
            raise KeyError(sesi_id)
        events = self._events(now.astimezone(WIB).date())
        statuses = self._statuses(events)
        eligible = [
            siswa_id
            for siswa_id, (status, sumber) in statuses[sesi_id].items()
            if status == StatusHadir.HADIR
            and sumber in {SumberStatus.KAMERA, SumberStatus.LANJUTAN}
        ]
        chosen = set(select_audit_students(sesi_id, eligible))
        names = self.runtime.student_names()
        rows = tuple(
            sorted(
                (
                    StudentRow(
                        siswa_id=siswa_id,
                        nama=names.get(siswa_id, siswa_id),
                        opt_in=opt_in,
                        status=statuses[sesi_id][siswa_id][0],
                        sumber=statuses[sesi_id][siswa_id][1],
                        audit=siswa_id in chosen,
                    )
                    for siswa_id, opt_in in self._roster().items()
                ),
                key=lambda row: (row.nama, row.siswa_id),
            )
        )
        verified = [
            parse_timestamp(event["ts"])
            for event in events
            if event["type"] == EventType.LOCAL_VERIFY.value
            and event["payload"]["sesi_id"] == sesi_id
        ]
        start = parse_timestamp(item["mulai"])
        return SessionView(
            sesi_id=sesi_id,
            mapel=item["mapel"],
            mulai=start,
            selesai=parse_timestamp(item["selesai"]),
            terverifikasi_pada=max(verified, default=None),
            terlalu_awal=now < start + EARLY,
            siswa=rows,
        )

    def verify(self, sesi_id: str, guru_id: str, form: VerificationForm) -> str:
        """Periksa syarat SSOT §9.4 lalu simpan ``LOCAL_VERIFY``."""

        with self.database.transaction():
            view = self.view(sesi_id, guru_id)
            rows = {row.siswa_id: row for row in view.siswa}
            given = {*form.audit, *form.konfirmasi, *form.tidak_hadir}
            if given - rows.keys():
                raise VerificationRejected(("Ada siswa yang bukan anggota kelas ini.",))
            final = {row.siswa_id: row.status for row in view.siswa}
            problems: list[str] = []
            audited = {row.siswa_id for row in view.siswa if row.audit}
            if set(form.audit) != audited:
                problems.append("Jawab pemeriksaan acak untuk setiap siswa yang ditandai.")
            if view.terlalu_awal and not form.konfirmasi_awal:
                problems.append("Sesi baru dimulai. Centang konfirmasi untuk tetap menyimpan.")
            for siswa_id, present in form.audit.items():
                if not present:
                    final[siswa_id] = StatusHadir.BELUM_DIKETAHUI
            for siswa_id, present in form.konfirmasi.items():
                final[siswa_id] = StatusHadir.HADIR if present else StatusHadir.ALFA
            absent = sorted(form.tidak_hadir - form.audit.keys())
            for siswa_id in absent:
                final[siswa_id] = StatusHadir.ALFA
            open_statuses = {StatusHadir.BELUM_DIKETAHUI, StatusHadir.T1_KONFIRMASI}
            problems.extend(
                headcount_blockers(
                    hadir_sistem=sum(1 for item in final.values() if item == StatusHadir.HADIR),
                    hitung_kepala=form.hitung_kepala,
                    t1_tersisa=sum(
                        1 for item in final.values() if item == StatusHadir.T1_KONFIRMASI
                    ),
                    opt_out_tersisa=sum(
                        1
                        for row in view.siswa
                        if not row.opt_in and final[row.siswa_id] in open_statuses
                    ),
                )
            )
            if problems:
                raise VerificationRejected(tuple(problems))
            return self.emitter.emit(
                EventType.LOCAL_VERIFY.value,
                {
                    "sesi_id": sesi_id,
                    "guru_id": guru_id,
                    "hitung_kepala": form.hitung_kepala,
                    "audit": [
                        {"siswa_id": key, "ada": value} for key, value in sorted(form.audit.items())
                    ],
                    "konfirmasi": [
                        {"siswa_id": key, "hadir": value}
                        for key, value in sorted(form.konfirmasi.items())
                    ],
                    "koreksi": [
                        {
                            "siswa_id": key,
                            "status_hadir": StatusHadir.ALFA.value,
                            "alasan": ABSENT_REASON,
                        }
                        for key in absent
                    ],
                },
            )

    def _roster(self) -> dict[str, bool]:
        rows = self.database.query("SELECT siswa_id, opt_in FROM roster ORDER BY siswa_id")
        return {row["siswa_id"]: bool(row["opt_in"]) for row in rows}

    def _events(self, day: date) -> list[dict[str, Any]]:
        rows = self.database.query(
            "SELECT envelope_json FROM event_outbox WHERE dibuat_pada >= ? ORDER BY seq",
            (day.isoformat(),),
        )
        events = [json.loads(row["envelope_json"]) for row in rows]
        return [
            event
            for event in events
            if parse_timestamp(event["ts"]).astimezone(WIB).date() == day
            and event["type"] in {EventType.DETECTED.value, EventType.LOCAL_VERIFY.value}
        ]

    def _statuses(
        self, events: list[dict[str, Any]]
    ) -> dict[str, dict[str, tuple[StatusHadir, SumberStatus | None]]]:
        derived = derive_statuses(
            students=[
                StudentInput(siswa_id=siswa_id, kelas_id="", opt_in=opt_in)
                for siswa_id, opt_in in self._roster().items()
            ],
            sessions=[
                SessionInput(
                    sesi_id=item["sesi_id"],
                    kelas_id="",
                    mulai=parse_timestamp(item["mulai"]),
                    selesai=parse_timestamp(item["selesai"]),
                    reset_sebelum=item["reset_sebelum"],
                    status_sesi=StatusSesi.BERJALAN,
                )
                for item in self._today()
            ],
            events=[
                DetectedInput(
                    event_id=event["event_id"],
                    siswa_id=event["payload"]["siswa_id"],
                    ts=parse_timestamp(event["ts"]),
                    waktu_lintas=parse_timestamp(event["payload"]["waktu_lintas"]),
                )
                for event in events
                if event["type"] == EventType.DETECTED.value
            ],
            overrides=[
                item
                for event in events
                if event["type"] == EventType.LOCAL_VERIFY.value
                for item in _overrides(event)
            ],
        )
        result: dict[str, dict[str, tuple[StatusHadir, SumberStatus | None]]] = {}
        for item in derived:
            result.setdefault(item.sesi_id, {})[item.siswa_id] = (
                item.status_hadir,
                item.sumber_status,
            )
        for session in self._today():
            result.setdefault(session["sesi_id"], {})
        return result


def _overrides(event: dict[str, Any]) -> list[OverrideInput]:
    """Jawaban guru dari ``LOCAL_VERIFY`` sebelumnya, setara proses di hub."""

    data, moment = event["payload"], parse_timestamp(event["ts"])
    choices: list[tuple[str, StatusHadir, SumberStatus | None]] = [
        (item["siswa_id"], StatusHadir.BELUM_DIKETAHUI, None)
        for item in data["audit"]
        if not item["ada"]
    ]
    choices += [
        (
            item["siswa_id"],
            StatusHadir.HADIR if item["hadir"] else StatusHadir.ALFA,
            SumberStatus.MANUAL,
        )
        for item in data["konfirmasi"]
    ]
    choices += [
        (item["siswa_id"], StatusHadir(item["status_hadir"]), SumberStatus.MANUAL)
        for item in data["koreksi"]
    ]
    return [
        OverrideInput(
            siswa_id=siswa_id,
            sesi_id=data["sesi_id"],
            status_hadir=status,
            sumber_status=sumber,
            aal=Aal.AAL1 if sumber is not None else None,
            pada=moment,
        )
        for siswa_id, status, sumber in choices
    ]


__all__ = [
    "LocalVerification",
    "SessionView",
    "StudentRow",
    "VerificationForm",
    "VerificationRejected",
]
