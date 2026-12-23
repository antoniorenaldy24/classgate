"""AIG Rule Engine dan resolusi kasus (SSOT §9.5)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from classgate_common.enums import (
    Aal,
    Cakupan,
    KodeAturanAig,
    Peran,
    StatusHadir,
    StatusIzin,
    StatusKasus,
    StatusSesi,
    SumberStatus,
    TingkatBukti,
)
from classgate_common.timeutil import now_wib
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.deriver import StatusDeriver
from classgate_hub.errors import ApiError
from classgate_hub.models import (
    BuktiKasus,
    EventNode,
    Guru,
    KasusAig,
    KehadiranSesi,
    Kelas,
    KoreksiKehadiran,
    PengajuanIzin,
    Sesi,
    Siswa,
)
from classgate_hub.services.audit import record_audit
from classgate_hub.services.leave_coverage import covers

WIB = ZoneInfo("Asia/Jakarta")
DOUBLE_WINDOW = timedelta(minutes=5)
RESOLUTIONS = {
    StatusKasus.DIKONFIRMASI_IZIN: (KodeAturanAig.SPOT_MISMATCH, KodeAturanAig.SESSION_GAP),
    StatusKasus.KOREKSI_ALAT: (KodeAturanAig.SPOT_MISMATCH, KodeAturanAig.SESSION_GAP),
    StatusKasus.KOREKSI_HADIR: (KodeAturanAig.SPOT_MISMATCH, KodeAturanAig.SESSION_GAP),
    StatusKasus.DITUTUP_ALFA: (
        KodeAturanAig.SPOT_MISMATCH,
        KodeAturanAig.SESSION_GAP,
        KodeAturanAig.PAD_ALERT,
        KodeAturanAig.DOUBLE_PRESENCE,
    ),
}


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def _effective_time(event: EventNode) -> datetime:
    """Waktu efektif event; clock_suspect memakai waktu terima hub (SSOT §9.9)."""

    if event.clock_suspect and event.diterima_pada is not None:
        return _aware(event.diterima_pada)
    return _aware(event.ts)


def _new_id() -> str:
    return f"aig-{uuid.uuid4().hex[:20]}"


class AigEngine:
    """Empat kueri AIG, deduplikasi kasus, dan resolusi."""

    def __init__(self, session: Session, *, now: datetime | None = None) -> None:
        self.session = session
        self._now = _aware(now) if now is not None else now_wib()

    def _has_case(self, *, sesi_id: str | None, siswa_id: str, kode: KodeAturanAig) -> bool:
        return (
            self.session.scalar(
                select(KasusAig.id).where(
                    KasusAig.sesi_id == sesi_id,
                    KasusAig.siswa_id == siswa_id,
                    KasusAig.kode_aturan_aig == kode,
                )
            )
            is not None
        )

    def _case(
        self,
        *,
        sesi_id: str | None,
        siswa_id: str,
        kode: KodeAturanAig,
        tingkat: TingkatBukti,
        catatan: str,
        bukti: list[tuple[str, str, str]],
    ) -> KasusAig | None:
        if self._has_case(sesi_id=sesi_id, siswa_id=siswa_id, kode=kode):
            return None
        kasus = KasusAig(
            id=_new_id(),
            sesi_id=sesi_id,
            siswa_id=siswa_id,
            kode_aturan_aig=kode,
            tingkat_bukti=tingkat,
            status_kasus=StatusKasus.TERBUKA,
            catatan=catatan,
            dibuka_pada=self._now,
        )
        self.session.add(kasus)
        self.session.flush()  # bukti_kasus merujuk baris ini
        for jenis, ref_id, ringkasan in bukti:
            self.session.add(
                BuktiKasus(
                    kasus_id=kasus.id,
                    jenis=jenis,
                    ref_id=ref_id,
                    ringkasan=ringkasan,
                )
            )
        self.session.flush()
        return kasus

    def evaluate_session(self, sesi_id: str) -> list[KasusAig]:
        """Evaluasi aturan saat sesi FINAL; tainted melewati aturan ketiadaan."""

        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None or sesi.status_sesi != StatusSesi.FINAL:
            return []
        StatusDeriver(self.session).derive_for_session(sesi.id)
        sesi = self.session.get(Sesi, sesi_id)
        assert sesi is not None
        rows = list(
            self.session.scalars(
                select(KehadiranSesi).where(KehadiranSesi.sesi_id == sesi.id)
            ).all()
        )
        detected = self._detected_for_session(sesi)
        detected_by_student: dict[str, list[EventNode]] = {}
        for event in detected:
            if isinstance(event.payload, dict) and event.payload.get("siswa_id"):
                detected_by_student.setdefault(str(event.payload["siswa_id"]), []).append(event)
        created: list[KasusAig] = []
        for row in rows:
            events = detected_by_student.get(row.siswa_id, [])
            if row.audit_acak and row.audit_ada is False and events:
                case = self._case(
                    sesi_id=sesi.id,
                    siswa_id=row.siswa_id,
                    kode=KodeAturanAig.SPOT_MISMATCH,
                    tingkat=TingkatBukti.HARD,
                    catatan="Audit guru menyatakan tidak ada, tetapi kamera mencatat siswa.",
                    bukti=[
                        (
                            "AUDIT",
                            f"{sesi.id}:{row.siswa_id}",
                            "Audit acak guru: tidak ada",
                        ),
                        *[
                            ("EVENT", event.event_id, "Tercatat kamera di sesi ini")
                            for event in events[:3]
                        ],
                    ],
                )
                if case is not None:
                    created.append(case)
            if (
                sesi.cakupan == Cakupan.OK
                and row.status_hadir == StatusHadir.ALFA
                and self._session_gap(row, sesi)
            ):
                previous = self._previous(sesi)
                case = self._case(
                    sesi_id=sesi.id,
                    siswa_id=row.siswa_id,
                    kode=KodeAturanAig.SESSION_GAP,
                    tingkat=TingkatBukti.STRONG,
                    catatan="Hadir di sesi sebelumnya, Alfa di sesi ini tanpa izin.",
                    bukti=[
                        (
                            "SESI_SEBELUMNYA",
                            previous.id if previous is not None else "-",
                            "Hadir atau terlambat di sesi sebelumnya",
                        )
                    ],
                )
                if case is not None:
                    created.append(case)
            if len(events) >= 2:
                nodes = {event.node_id for event in events}
                if len(nodes) > 1 and self._double_presence(events):
                    case = self._case(
                        sesi_id=sesi.id,
                        siswa_id=row.siswa_id,
                        kode=KodeAturanAig.DOUBLE_PRESENCE,
                        tingkat=TingkatBukti.HARD,
                        catatan="Tercatat kamera di dua kelas dalam 5 menit.",
                        bukti=[
                            ("EVENT", event.event_id, "Tercatat kamera di kelas lain")
                            for event in events[:4]
                        ],
                    )
                    if case is not None:
                        created.append(case)
        created.extend(self._pad_alert(sesi))
        self.session.commit()
        return created

    def _detected_for_session(self, sesi: Sesi) -> list[EventNode]:
        """DETECTED yang waktunya masuk sesi menurut aturan waktu efektif."""

        normal = and_(
            EventNode.clock_suspect.is_(False),
            EventNode.ts >= sesi.mulai,
            EventNode.ts < sesi.selesai,
        )
        suspect = and_(
            EventNode.clock_suspect.is_(True),
            EventNode.diterima_pada >= sesi.mulai,
            EventNode.diterima_pada < sesi.selesai,
        )
        return list(
            self.session.scalars(
                select(EventNode).where(
                    EventNode.type == "DETECTED",
                    or_(normal, suspect),
                )
            ).all()
        )

    def _previous(self, sesi: Sesi) -> Sesi | None:
        return self.session.scalar(
            select(Sesi)
            .where(
                Sesi.kelas_id == sesi.kelas_id,
                Sesi.tanggal == sesi.tanggal,
                Sesi.mulai < sesi.mulai,
            )
            .order_by(Sesi.mulai.desc())
            .limit(1)
        )

    def _session_gap(self, row: KehadiranSesi, sesi: Sesi) -> bool:
        previous = self._previous(sesi)
        if previous is None:
            return False
        previous_row = self.session.get(KehadiranSesi, (previous.id, row.siswa_id))
        if previous_row is None or previous_row.status_hadir not in {
            StatusHadir.HADIR,
            StatusHadir.TERLAMBAT,
        }:
            return False
        for leave in self.session.scalars(
            select(PengajuanIzin).where(
                PengajuanIzin.siswa_id == row.siswa_id,
                PengajuanIzin.status_izin == StatusIzin.DISETUJUI,
            )
        ).all():
            if covers(leave, sesi):
                return False
        return True

    def _double_presence(self, events: list[EventNode]) -> bool:
        for index, left in enumerate(events):
            for right in events[index + 1 :]:
                if (
                    left.node_id != right.node_id
                    and abs((_effective_time(left) - _effective_time(right)).total_seconds())
                    <= DOUBLE_WINDOW.total_seconds()
                ):
                    return True
        return False

    def _pad_alert(self, sesi: Sesi) -> list[KasusAig]:
        events = [
            event
            for event in self.session.scalars(
                select(EventNode).where(EventNode.type == "PAD_REJECT")
            ).all()
            if _effective_time(event).date() == sesi.tanggal
            and isinstance(event.payload, dict)
            and event.payload.get("kandidat_siswa_id")
        ]
        grouped: dict[str, list[EventNode]] = {}
        for event in events:
            grouped.setdefault(str(event.payload["kandidat_siswa_id"]), []).append(event)
        created: list[KasusAig] = []
        for siswa_id, items in grouped.items():
            if len(items) < 2:
                continue
            case = self._case(
                sesi_id=None,
                siswa_id=siswa_id,
                kode=KodeAturanAig.PAD_ALERT,
                tingkat=TingkatBukti.WEAK,
                catatan="Kamera menolak gambar wajah mirip siswa ini dua kali atau lebih.",
                bukti=[("EVENT", event.event_id, "Gambar wajah ditolak kamera") for event in items],
            )
            if case is not None:
                created.append(case)
        return created

    def _actor_guru(self, user: CurrentUser) -> Guru | None:
        return self.session.scalar(select(Guru).where(Guru.pengguna_id == user.id))

    def _visible(self, user: CurrentUser, cases: list[KasusAig]) -> list[KasusAig]:
        if not (set(user.roles) & {Peran.GURU_BK, Peran.KESISWAAN, Peran.KEPSEK}):
            guru = self._actor_guru(user)
            if guru is None:
                return []
            classes = set(
                self.session.scalars(select(Kelas.id).where(Kelas.wali_kelas_id == guru.id)).all()
            )
            students = set(
                self.session.scalars(select(Siswa.id).where(Siswa.kelas_id.in_(classes))).all()
            )
            return [case for case in cases if case.siswa_id in students]
        return cases

    def list_cases(self, user: CurrentUser) -> list[KasusAig]:
        """Daftar kasus sesuai cakupan kelas."""

        cases = list(
            self.session.scalars(select(KasusAig).order_by(KasusAig.dibuka_pada.desc())).all()
        )
        return self._visible(user, cases)

    def resolve(
        self,
        user: CurrentUser,
        kasus_id: str,
        *,
        resolusi: StatusKasus,
        catatan: str,
        status_hadir: StatusHadir | None = None,
    ) -> KasusAig:
        """Tutup kasus; catatan wajib dan efek status mengikuti SSOT §9.5."""

        if not catatan.strip():
            raise ApiError("CATATAN_WAJIB", "Catatan resolusi wajib.", status_code=400)
        if resolusi not in RESOLUTIONS:
            raise ApiError("RESOLUSI_TIDAK_VALID", "Resolusi tidak valid.", status_code=400)
        kasus = self.session.get(KasusAig, kasus_id)
        if kasus is None:
            raise ApiError("KASUS_TIDAK_DITEMUKAN", "Kasus tidak ditemukan.", status_code=404)
        if kasus.status_kasus != StatusKasus.TERBUKA:
            raise ApiError("KASUS_SUDAH_DITUTUP", "Kasus sudah ditutup.", status_code=409)
        if kasus.siswa_id is None or kasus.sesi_id is None:
            raise ApiError(
                "KASUS_TIDAK_DAPAT_DISELESAIKAN", "Kasus tanpa sesi/siswa.", status_code=400
            )
        if not self._visible(user, [kasus]):
            raise ApiError("FORBIDDEN", "Kasus bukan milik kelas Anda.", status_code=403)
        row = self.session.get(KehadiranSesi, (kasus.sesi_id, kasus.siswa_id))
        if row is None:
            StatusDeriver(self.session).derive_for_session(kasus.sesi_id)
            row = self.session.get(KehadiranSesi, (kasus.sesi_id, kasus.siswa_id))
        if row is None:
            raise ApiError(
                "KEHADIRAN_TIDAK_DITEMUKAN", "Kehadiran tidak ditemukan.", status_code=404
            )
        current = self._now
        old = row.status_hadir
        if resolusi == StatusKasus.DIKONFIRMASI_IZIN:
            chosen = status_hadir or StatusHadir.IZIN
            if chosen not in {StatusHadir.SAKIT, StatusHadir.IZIN, StatusHadir.DISPENSASI}:
                raise ApiError("STATUS_TIDAK_VALID", "Status izin tidak valid.", status_code=400)
            row.status_hadir = chosen
            row.sumber_status = SumberStatus.IZIN
            row.aal = None
        elif resolusi == StatusKasus.KOREKSI_ALAT:
            row.status_hadir = StatusHadir.HADIR
            row.sumber_status = SumberStatus.KOREKSI_AIG
            row.aal = Aal.AAL1
        elif resolusi == StatusKasus.KOREKSI_HADIR:
            chosen = status_hadir or StatusHadir.HADIR
            if chosen not in {StatusHadir.HADIR, StatusHadir.TERLAMBAT}:
                raise ApiError("STATUS_TIDAK_VALID", "Status hadir tidak valid.", status_code=400)
            row.status_hadir = chosen
            row.sumber_status = SumberStatus.MANUAL
            row.aal = Aal.AAL1
        else:
            row.status_hadir = StatusHadir.ALFA
        row.diperbarui_pada = current
        kasus.status_kasus = resolusi
        kasus.catatan_resolusi = catatan.strip()
        kasus.diselesaikan_oleh = user.id
        kasus.diputuskan_pada = current
        if old != row.status_hadir or resolusi != StatusKasus.DITUTUP_ALFA:
            self.session.add(
                KoreksiKehadiran(
                    sesi_id=kasus.sesi_id,
                    siswa_id=row.siswa_id,
                    dari=old.value,
                    ke=row.status_hadir.value,
                    alasan=f"Resolusi AIG: {catatan.strip()[:200]}",
                    oleh=user.id,
                    pada=current,
                )
            )
        self.session.commit()
        record_audit(
            self.session,
            aktor=user.id,
            aksi="KASUS_AIG_DISELESAIKAN",
            objek="kasus_aig",
            detail={
                "kasus_id": kasus.id,
                "resolusi": resolusi.value,
                "catatan": kasus.catatan_resolusi,
            },
        )
        self.session.commit()
        StatusDeriver(self.session).derive_for_session(kasus.sesi_id)
        from classgate_hub.pnc.service import PncEngine

        PncEngine(self.session, now=self._now).recheck_case(kasus)
        return kasus
