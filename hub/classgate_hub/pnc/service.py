"""PNC Policy Engine (SSOT §9.6)."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Final
from zoneinfo import ZoneInfo

from classgate_common.enums import (
    AlasanPnc,
    Cakupan,
    KeputusanPnc,
    StatusHadir,
    StatusIzin,
    StatusKasus,
    StatusKirim,
    StatusSesi,
    SumberStatus,
)
from classgate_common.timeutil import now_wib
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.deriver import StatusDeriver
from classgate_hub.models import (
    Jadwal,
    KasusAig,
    KehadiranSesi,
    NotifikasiOutbox,
    PengajuanIzin,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.services.leave_coverage import covered_sessions, covers

WIB = ZoneInfo("Asia/Jakarta")
WINDOW_START: Final = time(6, 30)
WINDOW_END: Final = time(17, 0)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def delivery_started(outbox: NotifikasiOutbox) -> bool:
    """Pesan sedang/sudah dikirim; keputusannya tidak boleh berubah lagi (INV-07)."""

    return outbox.kirim_mulai_pada is not None or outbox.status_kirim in {
        StatusKirim.TERKIRIM,
        StatusKirim.DITERIMA,
        StatusKirim.DIBACA,
        StatusKirim.GAGAL,
    }


class PncEngine:
    """Urutan tujuh pemeriksaan dan satu baris outbox per siswa-wali-hari."""

    def __init__(self, session: Session, *, now: datetime | None = None) -> None:
        self.session = session
        self._now = _aware(now) if now is not None else now_wib()

    def _key(self, siswa_id: str, wali_id: str, tanggal: date) -> str:
        return f"{siswa_id}|{wali_id}|{tanggal.isoformat()}"

    def _decision(
        self,
        sesi: Sesi,
        row: KehadiranSesi,
        wali: WaliMurid,
        tanggal: date,
    ) -> tuple[KeputusanPnc, AlasanPnc]:
        key = self._key(row.siswa_id, wali.id, tanggal)
        if not wali.setuju_notif_wa:
            return KeputusanPnc.SKIP, AlasanPnc.NO_CONSENT
        previous = self.session.scalar(
            select(NotifikasiOutbox).where(NotifikasiOutbox.kunci_idempoten == key)
        )
        if previous is not None and delivery_started(previous):
            return KeputusanPnc.SKIP, AlasanPnc.DAILY_LIMIT
        if sesi.cakupan != Cakupan.OK:
            alfa = self.session.scalars(
                select(KehadiranSesi).where(
                    KehadiranSesi.sesi_id == sesi.id,
                    KehadiranSesi.status_hadir == StatusHadir.ALFA,
                )
            ).all()
            if any(item.sumber_status != SumberStatus.MANUAL for item in alfa):
                return KeputusanPnc.HOLD, AlasanPnc.DEVICE_TAINTED
        if (
            self.session.scalar(
                select(PengajuanIzin.id).where(
                    PengajuanIzin.siswa_id == row.siswa_id,
                    PengajuanIzin.status_izin == StatusIzin.MENUNGGU,
                )
            )
            is not None
        ):
            for leave in self.session.scalars(
                select(PengajuanIzin).where(
                    PengajuanIzin.siswa_id == row.siswa_id,
                    PengajuanIzin.status_izin == StatusIzin.MENUNGGU,
                )
            ).all():
                if covers(leave, sesi):
                    return KeputusanPnc.HOLD, AlasanPnc.PENDING_LEAVE
        if (
            self.session.scalar(
                select(KasusAig.id).where(
                    KasusAig.siswa_id == row.siswa_id,
                    KasusAig.sesi_id == sesi.id,
                    KasusAig.status_kasus == StatusKasus.TERBUKA,
                )
            )
            is not None
        ):
            return KeputusanPnc.HOLD, AlasanPnc.OPEN_AIG_CASE
        if not self.within_hours():
            return KeputusanPnc.HOLD, AlasanPnc.OUTSIDE_HOURS
        return KeputusanPnc.RELEASE, AlasanPnc.NONE

    def _message(self, sesi: Sesi, siswa: Siswa) -> str:
        jadwal = self.session.get(Jadwal, sesi.jadwal_id)
        mapel = jadwal.mapel if jadwal is not None else ""
        return (
            f"{siswa.nama} belum tercatat hadir dan telah diverifikasi guru pada "
            f"{sesi.tanggal.isoformat()} {_aware(sesi.mulai).strftime('%H:%M')} "
            f"({mapel}). Buka portal ClassGate."
        )

    def _store(
        self,
        sesi: Sesi,
        row: KehadiranSesi,
        wali: WaliMurid,
        decision: tuple[KeputusanPnc, AlasanPnc],
    ) -> NotifikasiOutbox:
        key = self._key(row.siswa_id, wali.id, sesi.tanggal)
        outbox = self.session.scalar(
            select(NotifikasiOutbox).where(NotifikasiOutbox.kunci_idempoten == key)
        )
        keputusan, alasan = decision
        if outbox is None:
            outbox = NotifikasiOutbox(
                siswa_id=row.siswa_id,
                wali_id=wali.id,
                tanggal=sesi.tanggal,
                sesi_id=sesi.id,
                keputusan_pnc=keputusan,
                alasan_pnc=alasan,
                kunci_idempoten=key,
                status_kirim=(
                    StatusKirim.MENUNGGU
                    if keputusan == KeputusanPnc.RELEASE
                    else StatusKirim.SHADOW
                ),
                dibuat_pada=self._now,
            )
            self.session.add(outbox)
        elif delivery_started(outbox):
            return outbox
        else:
            outbox.sesi_id = sesi.id
            outbox.jumlah_retry = 0
            outbox.coba_lagi_pada = None
            outbox.keputusan_pnc = keputusan
            outbox.alasan_pnc = alasan
            outbox.status_kirim = (
                StatusKirim.MENUNGGU if keputusan == KeputusanPnc.RELEASE else StatusKirim.SHADOW
            )
        if keputusan == KeputusanPnc.RELEASE:
            siswa = self.session.get(Siswa, row.siswa_id)
            if siswa is not None:
                outbox.isi_pesan = self._message(sesi, siswa)
        else:
            outbox.isi_pesan = None
        outbox.diputuskan_pada = self._now
        self.session.flush()
        return outbox

    def _students(self, sesi: Sesi) -> list[tuple[KehadiranSesi, list[WaliMurid]]]:
        rows = self.session.scalars(
            select(KehadiranSesi).where(
                KehadiranSesi.sesi_id == sesi.id,
                KehadiranSesi.status_hadir == StatusHadir.ALFA,
            )
        ).all()
        result: list[tuple[KehadiranSesi, list[WaliMurid]]] = []
        for row in rows:
            wali_ids = self.session.scalars(
                select(SiswaWali.wali_id).where(SiswaWali.siswa_id == row.siswa_id)
            ).all()
            wali = list(
                self.session.scalars(select(WaliMurid).where(WaliMurid.id.in_(wali_ids))).all()
            )
            result.append((row, wali))
        return result

    def evaluate_session(self, sesi_id: str) -> list[NotifikasiOutbox]:
        """Evaluasi setiap siswa ALFA setelah sesi FINAL."""

        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None or sesi.status_sesi != StatusSesi.FINAL:
            return []
        StatusDeriver(self.session).derive_for_session(sesi.id)
        sesi = self.session.get(Sesi, sesi_id)
        assert sesi is not None
        result: list[NotifikasiOutbox] = []
        for row, families in self._students(sesi):
            for wali in families:
                key = self._key(row.siswa_id, wali.id, sesi.tanggal)
                existing = self.session.scalar(
                    select(NotifikasiOutbox).where(NotifikasiOutbox.kunci_idempoten == key)
                )
                if existing is not None and existing.keputusan_pnc == KeputusanPnc.RELEASE:
                    result.append(existing)
                    continue
                decision = self._decision(sesi, row, wali, sesi.tanggal)
                result.append(self._store(sesi, row, wali, decision))
        self.session.commit()
        return result

    def _recheck_row(
        self, sesi: Sesi, row: KehadiranSesi, wali: WaliMurid
    ) -> NotifikasiOutbox | None:
        existing = self.session.scalar(
            select(NotifikasiOutbox).where(
                NotifikasiOutbox.kunci_idempoten == self._key(row.siswa_id, wali.id, sesi.tanggal)
            )
        )
        if existing is None:
            return None
        decision = self._decision(sesi, row, wali, sesi.tanggal)
        if row.status_hadir != StatusHadir.ALFA:
            decision = (KeputusanPnc.CANCELLED, AlasanPnc.UNVERIFIED)
        if existing.keputusan_pnc == KeputusanPnc.RELEASE and decision[0] == KeputusanPnc.RELEASE:
            return existing
        return self._store(sesi, row, wali, decision)

    def recheck_case(self, kasus: KasusAig) -> NotifikasiOutbox | None:
        """Kasus selesai selain DITUTUP_ALFA membatalkan pesan."""

        if kasus.siswa_id is None or kasus.sesi_id is None:
            return None
        sesi = self.session.get(Sesi, kasus.sesi_id)
        row = self.session.get(KehadiranSesi, (kasus.sesi_id, kasus.siswa_id))
        if sesi is None or row is None:
            return None
        results: list[NotifikasiOutbox] = []
        for wali in self._families(row.siswa_id):
            existing = self.session.scalar(
                select(NotifikasiOutbox).where(
                    NotifikasiOutbox.kunci_idempoten
                    == self._key(row.siswa_id, wali.id, sesi.tanggal)
                )
            )
            if existing is None:
                continue
            if (
                kasus.status_kasus == StatusKasus.TERBUKA
                or kasus.status_kasus == StatusKasus.DITUTUP_ALFA
            ):
                results.append(self._recheck_row(sesi, row, wali))
            else:
                results.append(
                    self._store(
                        sesi,
                        row,
                        wali,
                        (KeputusanPnc.CANCELLED, AlasanPnc.UNVERIFIED),
                    )
                )
        self.session.commit()
        return results[0] if results else None

    def _families(self, siswa_id: str) -> list[WaliMurid]:
        ids = self.session.scalars(
            select(SiswaWali.wali_id).where(SiswaWali.siswa_id == siswa_id)
        ).all()
        return list(self.session.scalars(select(WaliMurid).where(WaliMurid.id.in_(ids))).all())

    def recheck_leave(self, leave: PengajuanIzin) -> list[NotifikasiOutbox]:
        """Izin disetujui membatalkan pesan; izin ditolak dievaluasi ulang."""

        results: list[NotifikasiOutbox] = []
        for sesi in covered_sessions(self.session, leave):
            row = self.session.get(KehadiranSesi, (sesi.id, leave.siswa_id))
            if row is None:
                continue
            for wali in self._families(row.siswa_id):
                existing = self.session.scalar(
                    select(NotifikasiOutbox).where(
                        NotifikasiOutbox.kunci_idempoten
                        == self._key(row.siswa_id, wali.id, sesi.tanggal)
                    )
                )
                if existing is None:
                    continue
                if leave.status_izin == StatusIzin.DISETUJUI:
                    results.append(
                        self._store(
                            sesi,
                            row,
                            wali,
                            (KeputusanPnc.CANCELLED, AlasanPnc.UNVERIFIED),
                        )
                    )
                elif leave.status_izin == StatusIzin.DITOLAK:
                    results.append(self._recheck_row(sesi, row, wali))
        self.session.commit()
        return results

    def recheck_verification(self, sesi_id: str) -> list[NotifikasiOutbox]:
        """Verifikasi yang mengubah ALFA membatalkan evaluasi sebelumnya."""

        sesi = self.session.get(Sesi, sesi_id)
        if sesi is None:
            return []
        results: list[NotifikasiOutbox] = []
        for outbox in self.session.scalars(
            select(NotifikasiOutbox).where(NotifikasiOutbox.sesi_id == sesi.id)
        ).all():
            row = self.session.get(KehadiranSesi, (sesi.id, outbox.siswa_id))
            wali = self.session.get(WaliMurid, outbox.wali_id)
            if row is None or wali is None:
                continue
            results.append(self._recheck_row(sesi, row, wali))
        self.session.commit()
        return results

    def within_hours(self) -> bool:
        """Jam kirim 06.30-17.00 WIB."""

        return WINDOW_START <= self._now.timetz().replace(tzinfo=None) < WINDOW_END

    def hold_outside_hours(self, outbox: NotifikasiOutbox) -> None:
        """RELEASE yang belum sempat terkirim ditahan sampai evaluasi 06.30."""

        outbox.keputusan_pnc = KeputusanPnc.HOLD
        outbox.alasan_pnc = AlasanPnc.OUTSIDE_HOURS
        outbox.status_kirim = StatusKirim.SHADOW
        outbox.isi_pesan = None
        outbox.diputuskan_pada = self._now

    def evaluate_outside_hours(self) -> list[NotifikasiOutbox]:
        """Evaluasi ulang HOLD OUTSIDE_HOURS pada pukul 06.30."""

        results: list[NotifikasiOutbox] = []
        for outbox in self.session.scalars(
            select(NotifikasiOutbox).where(
                NotifikasiOutbox.keputusan_pnc == KeputusanPnc.HOLD,
                NotifikasiOutbox.alasan_pnc == AlasanPnc.OUTSIDE_HOURS,
            )
        ).all():
            sesi = self.session.get(Sesi, outbox.sesi_id)
            row = self.session.get(KehadiranSesi, (outbox.sesi_id, outbox.siswa_id))
            wali = self.session.get(WaliMurid, outbox.wali_id)
            if sesi is None or row is None or wali is None:
                continue
            results.append(self._recheck_row(sesi, row, wali))
        self.session.commit()
        return results
