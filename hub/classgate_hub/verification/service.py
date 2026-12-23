"""Layanan verifikasi sesi SSOT §9.4."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from classgate_common.enums import Aal, Peran, StatusHadir, StatusSesi, SumberStatus
from classgate_common.events import LocalVerifyPayload
from classgate_common.timeutil import now_wib
from classgate_common.verification_rules import (
    AUDIT_COUNT,
    headcount_blockers,
    select_audit_students,
)
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.deriver import StatusDeriver
from classgate_hub.errors import ApiError
from classgate_hub.models import (
    EventNode,
    Guru,
    Jadwal,
    KehadiranSesi,
    Kelas,
    KesehatanPerangkat,
    KoreksiKehadiran,
    LogAudit,
    Node,
    Sesi,
    Siswa,
)
from classgate_hub.scheduler.service import SessionScheduler
from classgate_hub.services.audit import record_audit
from classgate_hub.verification.models import (
    AuditAnswer,
    Confirmation,
    Correction,
    VerificationInput,
)

WIB = ZoneInfo("Asia/Jakarta")
TEACHER_ROLES = frozenset({Peran.GURU, Peran.WALI_KELAS})


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


class VerificationService:
    """Verifikasi sesi milik guru/wali kelas."""

    def __init__(
        self,
        session: Session,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self._now = now or now_wib

    def _current(self) -> datetime:
        return _aware(self._now())

    def _teacher(self, user: CurrentUser) -> Guru:
        if not set(user.roles) & TEACHER_ROLES:
            raise ApiError(
                "FORBIDDEN", "Hanya guru/wali kelas yang dapat mengakses.", status_code=403
            )
        guru = self.session.scalar(select(Guru).where(Guru.pengguna_id == user.id))
        if guru is None:
            raise ApiError("GURU_NOT_FOUND", "Profil guru tidak ditemukan.", status_code=403)
        return guru

    def _owned(
        self,
        sesi_id: str,
        user: CurrentUser,
    ) -> tuple[Sesi, Jadwal, Kelas, Guru]:
        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None:
            raise ApiError("SESI_NOT_FOUND", "Sesi tidak ditemukan.", status_code=404)
        guru = self._teacher(user)
        jadwal = self.session.get(Jadwal, sesi.jadwal_id)
        kelas = self.session.get(Kelas, sesi.kelas_id)
        if jadwal is None or kelas is None:
            raise ApiError("SESI_INVALID", "Data sesi tidak lengkap.", status_code=409)
        if jadwal.guru_id != guru.id and kelas.wali_kelas_id != guru.id:
            raise ApiError("FORBIDDEN", "Sesi bukan milik Anda.", status_code=403)
        return sesi, jadwal, kelas, guru

    def _active_sessions(self, guru: Guru) -> list[Sesi]:
        return list(
            self.session.scalars(
                select(Sesi)
                .join(Jadwal, Sesi.jadwal_id == Jadwal.id)
                .join(Kelas, Sesi.kelas_id == Kelas.id)
                .where(
                    Sesi.status_sesi.in_([StatusSesi.BERJALAN, StatusSesi.MENUNGGU_VERIFIKASI]),
                    or_(Jadwal.guru_id == guru.id, Kelas.wali_kelas_id == guru.id),
                )
                .order_by(Sesi.mulai)
            ).all()
        )

    def _badges(self, kelas: Kelas, current: datetime) -> dict[str, str]:
        if not kelas.node_id:
            return {"jaringan": "OFFLINE", "kamera": "TIDAK_DIKETAHUI"}
        node = self.session.get(Node, kelas.node_id)
        if node is None:
            return {"jaringan": "OFFLINE", "kamera": "TIDAK_DIKETAHUI"}
        online = (
            node.terakhir_terlihat is not None
            and (current - _aware(node.terakhir_terlihat)).total_seconds() <= 60
        )
        latest = self.session.scalar(
            select(KesehatanPerangkat)
            .where(KesehatanPerangkat.node_id == node.id)
            .order_by(KesehatanPerangkat.ts.desc())
            .limit(1)
        )
        camera = "TIDAK_DIKETAHUI"
        if latest is not None:
            camera = "OK" if latest.status_kamera.value == "OK" else "GANGGUAN"
        return {"jaringan": "ONLINE" if online else "OFFLINE", "kamera": camera}

    def _rows(self, sesi_id: str, kelas_id: str) -> list[tuple[Siswa, KehadiranSesi]]:
        students = list(
            self.session.scalars(
                select(Siswa)
                .where(Siswa.kelas_id == kelas_id, Siswa.aktif.is_(True))
                .order_by(Siswa.nama, Siswa.id)
            ).all()
        )
        rows = {
            row.siswa_id: row
            for row in self.session.scalars(
                select(KehadiranSesi).where(KehadiranSesi.sesi_id == sesi_id)
            ).all()
        }
        result: list[tuple[Siswa, KehadiranSesi]] = []
        for student in students:
            row = rows.get(student.id)
            if row is None:
                row = KehadiranSesi(
                    sesi_id=sesi_id,
                    siswa_id=student.id,
                    status_hadir=StatusHadir.BELUM_DIKETAHUI,
                    sumber_status=None,
                    audit_acak=False,
                )
                self.session.add(row)
                rows[student.id] = row
            result.append((student, row))
        return result

    def _ensure_audit(self, sesi_id: str) -> list[KehadiranSesi]:
        selected = list(
            self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id == sesi_id,
                    KehadiranSesi.audit_acak.is_(True),
                )
            ).all()
        )
        if selected:
            return sorted(selected, key=lambda row: row.siswa_id)
        eligible = [
            row.siswa_id
            for row in self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id == sesi_id,
                    KehadiranSesi.status_hadir == StatusHadir.HADIR,
                    KehadiranSesi.sumber_status.in_([SumberStatus.KAMERA, SumberStatus.LANJUTAN]),
                )
            ).all()
        ]
        chosen = set(select_audit_students(sesi_id, eligible))
        if not chosen:
            return []
        rows = list(
            self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id == sesi_id,
                    KehadiranSesi.siswa_id.in_(chosen),
                )
            ).all()
        )
        for row in rows:
            row.audit_acak = True
        self.session.commit()
        return sorted(rows, key=lambda row: row.siswa_id)

    def _adopt_node_audit(self, sesi_id: str, chosen: set[str]) -> None:
        """Pakai siswa audit yang dipilih node.

        Node memakai aturan yang sama, tetapi daftar hadirnya bisa berbeda dari hub
        saat jaringan putus. Pilihan hub yang belum dijawab dilepas.
        """

        for row in self.session.scalars(
            select(KehadiranSesi).where(KehadiranSesi.sesi_id == sesi_id)
        ).all():
            if row.siswa_id in chosen:
                row.audit_acak = True
            elif row.audit_ada is None:
                row.audit_acak = False
        self.session.flush()

    def _on_leave(self, sesi_id: str) -> set[str]:
        """Siswa dengan izin disetujui; guru tidak melihatnya saat hub mati."""

        self._derive(sesi_id)
        return set(
            self.session.scalars(
                select(KehadiranSesi.siswa_id).where(
                    KehadiranSesi.sesi_id == sesi_id,
                    KehadiranSesi.sumber_status == SumberStatus.IZIN,
                )
            ).all()
        )

    def _derive(self, sesi_id: str) -> None:
        StatusDeriver(self.session, now=self._now).derive_for_session(sesi_id)

    def active_sessions(self, user: CurrentUser) -> list[dict[str, object]]:
        """Daftar sesi berjalan/menunggu yang dimiliki guru."""

        guru = self._teacher(user)
        current = self._current()
        result: list[dict[str, object]] = []
        for sesi in self._active_sessions(guru):
            jadwal = self.session.get(Jadwal, sesi.jadwal_id)
            kelas = self.session.get(Kelas, sesi.kelas_id)
            if jadwal is None or kelas is None:
                continue
            result.append(
                {
                    "sesi_id": sesi.id,
                    "kelas_id": sesi.kelas_id,
                    "kelas": kelas.nama_rombel,
                    "mapel": jadwal.mapel,
                    "tanggal": sesi.tanggal.isoformat(),
                    "mulai": _aware(sesi.mulai).isoformat(),
                    "selesai": _aware(sesi.selesai).isoformat(),
                    "status_sesi": sesi.status_sesi.value,
                    "terverifikasi_pada": (
                        _aware(sesi.terverifikasi_pada).isoformat()
                        if sesi.terverifikasi_pada
                        else None
                    ),
                    "lencana": self._badges(kelas, current),
                }
            )
        return result

    def attendance(self, sesi_id: str, user: CurrentUser) -> dict[str, object]:
        """Ringkasan + daftar status verifikasi."""

        self._owned(sesi_id, user)
        self._derive(sesi_id)
        return self._attendance_view(sesi_id)

    def _attendance_view(self, sesi_id: str) -> dict[str, object]:
        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None:
            raise ApiError("SESI_NOT_FOUND", "Sesi tidak ditemukan.", status_code=404)
        jadwal = self.session.get(Jadwal, sesi.jadwal_id)
        kelas = self.session.get(Kelas, sesi.kelas_id)
        if jadwal is None or kelas is None:
            raise ApiError("SESI_INVALID", "Data sesi tidak lengkap.", status_code=409)
        pairs = self._rows(sesi.id, sesi.kelas_id)
        current = self._current()
        counts = {status: 0 for status in StatusHadir}
        for _, row in pairs:
            counts[row.status_hadir] += 1
        t1 = counts[StatusHadir.T1_KONFIRMASI]
        opt_out = sum(1 for student, _ in pairs if not student.opt_in)
        opt_out_open = sum(
            1
            for student, row in pairs
            if not student.opt_in
            and row.status_hadir in {StatusHadir.BELUM_DIKETAHUI, StatusHadir.T1_KONFIRMASI}
        )
        hadir = counts[StatusHadir.HADIR]
        indonesian = {
            "hadir": hadir,
            "terlambat": counts[StatusHadir.TERLAMBAT],
            "izin": (
                counts[StatusHadir.SAKIT]
                + counts[StatusHadir.IZIN]
                + counts[StatusHadir.DISPENSASI]
            ),
            "t1": t1,
            "opt_out": opt_out,
            "belum_tercatat": counts[StatusHadir.BELUM_DIKETAHUI],
            "alfa": counts[StatusHadir.ALFA],
        }
        siswa_rows = [
            {
                "siswa_id": student.id,
                "nama": student.nama,
                "nisn": student.nisn,
                "opt_in": student.opt_in,
                "status_hadir": row.status_hadir.value,
                "sumber_status": row.sumber_status.value if row.sumber_status else None,
                "aal": row.aal.value if row.aal else None,
                "audit_acak": row.audit_acak,
                "audit_ada": row.audit_ada,
            }
            for student, row in pairs
        ]
        return {
            "sesi": {
                "sesi_id": sesi.id,
                "kelas_id": sesi.kelas_id,
                "kelas": kelas.nama_rombel,
                "mapel": jadwal.mapel,
                "tanggal": sesi.tanggal.isoformat(),
                "mulai": _aware(sesi.mulai).isoformat(),
                "selesai": _aware(sesi.selesai).isoformat(),
                "status_sesi": sesi.status_sesi.value,
                "cakupan": sesi.cakupan.value if sesi.cakupan else None,
                "terverifikasi_pada": (
                    _aware(sesi.terverifikasi_pada).isoformat() if sesi.terverifikasi_pada else None
                ),
                "lencana": self._badges(kelas, current),
            },
            "ringkasan": indonesian,
            "syarat": {
                "hadir_sistem": hadir,
                "t1_tersisa": t1,
                "opt_out_tersisa": opt_out_open,
                "perlu_konfirmasi_ulang": (
                    sesi.status_sesi == StatusSesi.BERJALAN
                    and current < _aware(sesi.mulai) + timedelta(minutes=10)
                ),
            },
            "siswa": siswa_rows,
        }

    def audit(self, sesi_id: str, user: CurrentUser) -> dict[str, object]:
        """Pilih dan kembalikan dua siswa audit; pilihan stabil per sesi."""

        self._owned(sesi_id, user)
        self._derive(sesi_id)
        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None:
            raise ApiError("SESI_NOT_FOUND", "Sesi tidak ditemukan.", status_code=404)
        selected = self._ensure_audit(sesi_id)
        names = {
            student.id: student
            for student in self.session.scalars(
                select(Siswa).where(Siswa.id.in_([row.siswa_id for row in selected] or [""]))
            ).all()
        }
        return {
            "sesi_id": sesi.id,
            "audit": [
                {
                    "siswa_id": row.siswa_id,
                    "nama": names[row.siswa_id].nama if row.siswa_id in names else "",
                    "status_hadir": row.status_hadir.value,
                    "sumber_status": row.sumber_status.value if row.sumber_status else None,
                    "aal": row.aal.value if row.aal else None,
                    "audit_acak": row.audit_acak,
                    "audit_ada": row.audit_ada,
                }
                for row in selected
            ],
        }

    def _change(
        self,
        row: KehadiranSesi,
        *,
        status: StatusHadir,
        sumber: SumberStatus | None,
        aal: Aal | None,
        reason: str,
        actor: object,
        current: datetime,
    ) -> None:
        if row.status_hadir == status and row.sumber_status == sumber and row.aal == aal:
            return
        old = row.status_hadir
        row.status_hadir = status
        row.sumber_status = sumber
        row.aal = aal
        row.diperbarui_pada = current
        self.session.add(
            KoreksiKehadiran(
                sesi_id=row.sesi_id,
                siswa_id=row.siswa_id,
                dari=old.value,
                ke=status.value,
                alasan=reason,
                oleh=actor,
                pada=current,
            )
        )
        record_audit(
            self.session,
            aktor=actor,
            aksi="KOREKSI_KEHADIRAN",
            objek="kehadiran_sesi",
            detail={
                "sesi_id": row.sesi_id,
                "siswa_id": row.siswa_id,
                "dari": old.value,
                "ke": status.value,
                "sumber": sumber.value if sumber else None,
                "alasan": reason,
            },
        )

    def verify(
        self,
        sesi_id: str,
        user: CurrentUser,
        payload: VerificationInput,
    ) -> dict[str, object]:
        """Simpan verifikasi; semua perubahan dibatalkan bila syarat belum lengkap."""

        sesi, _, _, _ = self._owned(sesi_id, user)
        current = self._current()
        return self._save_verification(
            sesi,
            actor=user.id,
            payload=payload,
            current=current,
            allow_final=False,
        )

    def _save_verification(
        self,
        sesi: Sesi,
        *,
        actor: object,
        payload: VerificationInput,
        current: datetime,
        allow_final: bool,
        external_event_id: str | None = None,
        later_events: frozenset[str] = frozenset(),
    ) -> dict[str, object]:
        if sesi.status_sesi == StatusSesi.DIBATALKAN:
            raise ApiError("SESI_DIBATALKAN", "Sesi telah dibatalkan.", status_code=409)
        if sesi.status_sesi == StatusSesi.FINAL and not allow_final:
            raise ApiError("SESI_FINAL", "Sesi sudah final dan terkunci.", status_code=409)
        if sesi.status_sesi == StatusSesi.TERJADWAL:
            raise ApiError("SESI_BELUM_BERJALAN", "Sesi belum berjalan.", status_code=409)
        if current.date() > sesi.tanggal:
            raise ApiError(
                "VERIFIKASI_LEWAT_HARI",
                "Verifikasi tidak boleh melewati akhir hari sesi.",
                status_code=409,
            )

        self._derive(sesi.id)
        answers = {answer.siswa_id: answer.ada for answer in payload.audit}
        if external_event_id is None:
            self._ensure_audit(sesi.id)
        elif len(answers) <= AUDIT_COUNT:
            self._adopt_node_audit(sesi.id, set(answers))
        selected = {
            row.siswa_id
            for row in self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id == sesi.id,
                    KehadiranSesi.audit_acak.is_(True),
                )
            ).all()
        }
        if len(answers) != len(payload.audit):
            raise ApiError("AUDIT_DUPLIKAT", "Jawaban audit duplikat.", status_code=400)
        if set(answers) - selected:
            raise ApiError(
                "AUDIT_TIDAK_VALID",
                "Audit harus memakai siswa yang dipilih sistem.",
                status_code=400,
                detail={"selected": sorted(selected)},
            )

        with self.session.begin_nested():
            pairs = self._rows(sesi.id, sesi.kelas_id)
            by_id = {student.id: (student, row) for student, row in pairs}
            for audit in payload.audit:
                if audit.siswa_id not in by_id:
                    raise ApiError("SISWA_TIDAK_VALID", "Siswa tidak ada di sesi.", status_code=400)
                _, row = by_id[audit.siswa_id]
                if audit.ada:
                    self._change(
                        row,
                        status=row.status_hadir,
                        sumber=row.sumber_status,
                        aal=Aal.AAL3,
                        reason="Audit acak: siswa ada.",
                        actor=actor,
                        current=current,
                    )
                    row.audit_ada = True
                else:
                    self._change(
                        row,
                        status=StatusHadir.BELUM_DIKETAHUI,
                        sumber=None,
                        aal=None,
                        reason="Audit acak: siswa tidak ada.",
                        actor=actor,
                        current=current,
                    )
                    row.audit_ada = False
                row.audit_acak = True

            for confirmation in payload.konfirmasi:
                if confirmation.siswa_id not in by_id:
                    raise ApiError("SISWA_TIDAK_VALID", "Siswa tidak ada di sesi.", status_code=400)
                _, row = by_id[confirmation.siswa_id]
                self._change(
                    row,
                    status=(StatusHadir.HADIR if confirmation.hadir else StatusHadir.ALFA),
                    sumber=SumberStatus.MANUAL,
                    aal=Aal.AAL1,
                    reason="Konfirmasi manual verifikasi sesi.",
                    actor=actor,
                    current=current,
                )

            for siswa_id in payload.siswa_tidak_hadir:
                if siswa_id not in by_id:
                    raise ApiError("SISWA_TIDAK_VALID", "Siswa tidak ada di sesi.", status_code=400)
                _, row = by_id[siswa_id]
                self._change(
                    row,
                    status=StatusHadir.ALFA,
                    sumber=SumberStatus.MANUAL,
                    aal=Aal.AAL1,
                    reason="Hitung kepala: siswa ditandai tidak hadir.",
                    actor=actor,
                    current=current,
                )

            for correction in payload.koreksi:
                if correction.siswa_id not in by_id:
                    raise ApiError("SISWA_TIDAK_VALID", "Siswa tidak ada di sesi.", status_code=400)
                if not correction.alasan.strip():
                    raise ApiError("ALASAN_WAJIB", "Alasan koreksi wajib.", status_code=400)
                _, row = by_id[correction.siswa_id]
                self._change(
                    row,
                    status=correction.status_hadir,
                    sumber=SumberStatus.MANUAL,
                    aal=(
                        Aal.AAL1
                        if correction.status_hadir
                        in {StatusHadir.HADIR, StatusHadir.TERLAMBAT, StatusHadir.ALFA}
                        else None
                    ),
                    reason=correction.alasan,
                    actor=actor,
                    current=current,
                )

            # Deteksi yang tercatat setelah verifikasi lokal belum dilihat guru.
            hadir = sum(
                1
                for _, row in pairs
                if row.status_hadir == StatusHadir.HADIR and row.event_ref not in later_events
            )
            t1 = sum(1 for _, row in pairs if row.status_hadir == StatusHadir.T1_KONFIRMASI)
            opt_out_open = sum(
                1
                for student, row in pairs
                if not student.opt_in
                and row.status_hadir in {StatusHadir.BELUM_DIKETAHUI, StatusHadir.T1_KONFIRMASI}
            )
            blockers = headcount_blockers(
                hadir_sistem=hadir,
                hitung_kepala=payload.hitung_kepala,
                t1_tersisa=t1,
                opt_out_tersisa=opt_out_open,
            )
            if blockers:
                raise ApiError(
                    "VERIFICATION_BLOCKED",
                    "Syarat simpan verifikasi belum terpenuhi.",
                    status_code=409,
                    detail={"blockers": list(blockers)},
                )
            record_audit(
                self.session,
                aktor=actor,
                aksi="LOCAL_VERIFY" if external_event_id else "VERIFIKASI_SESI",
                objek="sesi",
                detail={
                    "sesi_id": sesi.id,
                    "event_id": external_event_id,
                    "hitung_kepala": payload.hitung_kepala,
                    "audit": [
                        {"siswa_id": item.siswa_id, "ada": item.ada} for item in payload.audit
                    ],
                    "konfirmasi": [
                        {"siswa_id": item.siswa_id, "hadir": item.hadir}
                        for item in payload.konfirmasi
                    ],
                    "siswa_tidak_hadir": list(payload.siswa_tidak_hadir),
                    "koreksi": [
                        {
                            "siswa_id": item.siswa_id,
                            "status_hadir": item.status_hadir.value,
                            "alasan": item.alasan,
                        }
                        for item in payload.koreksi
                    ],
                },
            )
        self.session.commit()
        already_final = sesi.status_sesi == StatusSesi.FINAL
        SessionScheduler().verify_session(self.session, sesi, now=current)
        self._derive(sesi.id)
        from classgate_hub.aig import AigEngine
        from classgate_hub.pnc import PncEngine

        if sesi.status_sesi == StatusSesi.FINAL and not already_final:
            # Verifikasi setelah jam sesi usai langsung FINAL; tick scheduler tidak
            # akan memprosesnya lagi, jadi AIG dan PNC dievaluasi di sini.
            AigEngine(self.session).evaluate_session(sesi.id)
            PncEngine(self.session).evaluate_session(sesi.id)
        PncEngine(self.session).recheck_verification(sesi.id)
        return self._attendance_view(sesi.id)

    def correct(
        self,
        sesi_id: str,
        user: CurrentUser,
        *,
        siswa_id: str,
        status_hadir: StatusHadir,
        alasan: str,
        allow_final: bool = False,
    ) -> dict[str, object]:
        """Koreksi manual siswa dengan alasan wajib."""

        sesi, _, _, _ = self._owned(sesi_id, user)
        if sesi.status_sesi == StatusSesi.DIBATALKAN:
            raise ApiError("SESI_DIBATALKAN", "Sesi telah dibatalkan.", status_code=409)
        if sesi.status_sesi == StatusSesi.FINAL and not allow_final:
            raise ApiError("SESI_FINAL", "Sesi sudah final dan terkunci.", status_code=409)
        if not alasan.strip():
            raise ApiError("ALASAN_WAJIB", "Alasan koreksi wajib.", status_code=400)
        current = self._current()
        if current.date() > sesi.tanggal:
            raise ApiError(
                "KOREKSI_LEWAT_HARI",
                "Koreksi tidak boleh melewati akhir hari sesi.",
                status_code=409,
            )
        self._derive(sesi.id)
        with self.session.begin_nested():
            pairs = self._rows(sesi.id, sesi.kelas_id)
            target = next((item for item in pairs if item[0].id == siswa_id), None)
            if target is None:
                raise ApiError("SISWA_TIDAK_VALID", "Siswa tidak ada di sesi.", status_code=404)
            _, row = target
            self._change(
                row,
                status=status_hadir,
                sumber=SumberStatus.MANUAL,
                aal=(
                    Aal.AAL1
                    if status_hadir in {StatusHadir.HADIR, StatusHadir.TERLAMBAT, StatusHadir.ALFA}
                    else None
                ),
                reason=alasan,
                actor=user.id,
                current=current,
            )
        self.session.commit()
        self._derive(sesi.id)
        from classgate_hub.pnc import PncEngine

        PncEngine(self.session).recheck_verification(sesi.id)
        return self.attendance(sesi.id, user)

    def process_local_verify(self, event: EventNode) -> dict[str, object]:
        """Proses event LOCAL_VERIFY dari node dengan aturan yang sama."""

        if event.type != "LOCAL_VERIFY":
            raise ApiError("EVENT_TIDAK_VALID", "Event bukan LOCAL_VERIFY.", status_code=400)
        payload = LocalVerifyPayload.model_validate(event.payload)
        previous = self.session.scalars(
            select(LogAudit).where(LogAudit.aksi == "LOCAL_VERIFY")
        ).all()
        for row in previous:
            if isinstance(row.detail, dict) and row.detail.get("event_id") == event.event_id:
                return self._attendance_view(payload.sesi_id)
        guru = self.session.get(Guru, payload.guru_id)
        if guru is None:
            raise ApiError("GURU_NOT_FOUND", "Guru pengirim tidak ditemukan.", status_code=404)
        if guru.pengguna_id is None:
            raise ApiError(
                "GURU_TANPA_AKUN",
                "Guru belum memiliki akun hub untuk mencatat koreksi.",
                status_code=409,
            )
        sesi = self.session.get(Sesi, payload.sesi_id)
        if sesi is None:
            raise ApiError("SESI_NOT_FOUND", "Sesi tidak ditemukan.", status_code=404)
        jadwal = self.session.get(Jadwal, sesi.jadwal_id)
        kelas = self.session.get(Kelas, sesi.kelas_id)
        if jadwal is None or kelas is None:
            raise ApiError("SESI_INVALID", "Data sesi tidak lengkap.", status_code=409)
        if jadwal.guru_id != guru.id and kelas.wali_kelas_id != guru.id:
            raise ApiError("FORBIDDEN", "Guru bukan pengampu sesi.", status_code=403)
        on_leave = self._on_leave(sesi.id)
        input_payload = VerificationInput(
            hitung_kepala=payload.hitung_kepala,
            audit=tuple(
                AuditAnswer(siswa_id=str(item["siswa_id"]), ada=bool(item["ada"]))
                for item in payload.audit
            ),
            konfirmasi=tuple(
                Confirmation(
                    siswa_id=str(item["siswa_id"]),
                    hadir=bool(item["hadir"]),
                )
                for item in payload.konfirmasi
                if item["hadir"] or item["siswa_id"] not in on_leave
            ),
            koreksi=tuple(
                Correction(
                    siswa_id=str(item["siswa_id"]),
                    status_hadir=StatusHadir(str(item["status_hadir"])),
                    alasan=str(item.get("alasan") or "Koreksi dari mode offline."),
                )
                for item in payload.koreksi
            ),
        )
        return self._save_verification(
            sesi,
            actor=guru.pengguna_id,
            payload=input_payload,
            current=_aware(event.ts),
            allow_final=True,
            external_event_id=event.event_id,
            later_events=frozenset(
                self.session.scalars(
                    select(EventNode.event_id).where(
                        EventNode.node_id == event.node_id,
                        EventNode.seq > event.seq,
                        EventNode.type == "DETECTED",
                    )
                ).all()
            ),
        )
