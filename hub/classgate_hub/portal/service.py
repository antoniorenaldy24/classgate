"""Layanan portal wali murid dan siswa (RPL-12)."""

from __future__ import annotations

import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from classgate_common.codes import normalize_code
from classgate_common.enums import (
    Peran,
    StatusConsent,
    StatusHadir,
    StatusKirim,
    StatusSesi,
)
from classgate_common.timeutil import now_wib
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.auth.service import create_user
from classgate_hub.errors import ApiError
from classgate_hub.models import (
    ConsentBiometrik,
    Jadwal,
    KehadiranSesi,
    NotifikasiOutbox,
    Sesi,
    Siswa,
    SiswaWali,
    TiketKoreksi,
    WaliMurid,
)
from classgate_hub.services.audit import record_audit

WIB = ZoneInfo("Asia/Jakarta")
STATUS_LABEL = {
    StatusHadir.ALFA: "Belum tercatat hadir",
    StatusHadir.BELUM_DIKETAHUI: "Belum tercatat hadir",
    StatusHadir.HADIR: "Hadir",
    StatusHadir.TERLAMBAT: "Terlambat",
    StatusHadir.SAKIT: "Sakit",
    StatusHadir.IZIN: "Izin",
    StatusHadir.DISPENSASI: "Dispensasi",
}


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode("utf-8")).hexdigest()


class PortalService:
    """Akses data anak sendiri, tiket koreksi, dan kotak masuk."""

    def __init__(self, session: Session, *, now: datetime | None = None) -> None:
        self.session = session
        self._now = (
            now.astimezone(WIB)
            if now and now.tzinfo
            else (now.replace(tzinfo=WIB) if now else now_wib())
        )

    def activate(self, *, code: str, username: str, password: str) -> WaliMurid:
        """Aktivasi sekali pakai dengan kode consent wali."""

        digest = hash_code(code)
        wali = self.session.scalar(select(WaliMurid).where(WaliMurid.kode_aktivasi_hash == digest))
        if wali is None:
            consent = self.session.scalar(
                select(ConsentBiometrik).where(
                    ConsentBiometrik.kode_aktivasi_hash == digest,
                    ConsentBiometrik.dicabut_pada.is_(None),
                )
            )
            if consent is not None:
                if consent.status_consent != StatusConsent.AKTIF:
                    raise ApiError("CONSENT_TIDAK_AKTIF", "Consent tidak aktif.", status_code=403)
                wali = self.session.get(WaliMurid, consent.wali_id)
        if wali is None:
            raise ApiError("KODE_TIDAK_VALID", "Kode aktivasi tidak valid.", status_code=400)
        if wali.pengguna_id is not None:
            raise ApiError("KODE_SUDAH_DIPAKAI", "Kode aktivasi sudah dipakai.", status_code=409)
        user = create_user(
            self.session,
            username=username,
            password=password,
            nama=wali.nama,
            roles=[Peran.WALI_MURID],
        )
        wali.pengguna_id = user.id
        wali.kode_aktivasi_hash = None
        for consent in self.session.scalars(
            select(ConsentBiometrik).where(ConsentBiometrik.kode_aktivasi_hash == digest)
        ).all():
            consent.kode_aktivasi_hash = None
        self.session.commit()
        return wali

    def _parents(self, user: CurrentUser) -> list[WaliMurid]:
        if Peran.WALI_MURID not in user.roles:
            return []
        return list(
            self.session.scalars(select(WaliMurid).where(WaliMurid.pengguna_id == user.id)).all()
        )

    def _student_ids(self, user: CurrentUser) -> set[str]:
        ids: set[str] = set()
        for wali in self._parents(user):
            ids.update(
                self.session.scalars(
                    select(SiswaWali.siswa_id).where(SiswaWali.wali_id == wali.id)
                ).all()
            )
        if Peran.SISWA in user.roles:
            ids.update(
                self.session.scalars(select(Siswa.id).where(Siswa.pengguna_id == user.id)).all()
            )
        return ids

    def children(self, user: CurrentUser) -> list[Siswa]:
        ids = self._student_ids(user)
        if not ids:
            return []
        return list(
            self.session.scalars(select(Siswa).where(Siswa.id.in_(ids)).order_by(Siswa.nama)).all()
        )

    def _session_view(
        self, siswa_id: str, sesi: Sesi, *, show_t1: bool = False
    ) -> dict[str, object] | None:
        row = self.session.get(KehadiranSesi, (sesi.id, siswa_id))
        status = row.status_hadir if row is not None else None
        if status == StatusHadir.T1_KONFIRMASI and not show_t1:
            return None
        jadwal = self.session.get(Jadwal, sesi.jadwal_id)
        return {
            "sesi_id": sesi.id,
            "tanggal": sesi.tanggal.isoformat(),
            "mulai": _local(sesi.mulai).strftime("%H:%M"),
            "selesai": _local(sesi.selesai).strftime("%H:%M"),
            "mapel": jadwal.mapel if jadwal is not None else "",
            "status": status.value if status is not None else None,
            "status_label": STATUS_LABEL.get(status, "Belum tercatat hadir")
            if status is not None
            else "Belum tercatat hadir",
        }

    def home(self, user: CurrentUser) -> dict[str, object]:
        """Linimasa hari ini dan riwayat setiap anak."""

        today = self._now.date()
        result: list[dict[str, object]] = []
        for siswa in self.children(user):
            classes = {siswa.kelas_id}
            today_sessions = self.session.scalars(
                select(Sesi)
                .where(Sesi.kelas_id.in_(classes), Sesi.tanggal == today)
                .order_by(Sesi.mulai)
            ).all()
            history = self.session.scalars(
                select(Sesi)
                .where(
                    Sesi.kelas_id.in_(classes),
                    Sesi.tanggal < today,
                    Sesi.status_sesi == StatusSesi.FINAL,
                )
                .order_by(Sesi.mulai.desc())
                .limit(60)
            ).all()
            result.append(
                {
                    "siswa_id": siswa.id,
                    "nama": siswa.nama,
                    "kelas_id": siswa.kelas_id,
                    "hari_ini": [
                        view
                        for sesi in today_sessions
                        if (view := self._session_view(siswa.id, sesi)) is not None
                    ],
                    "riwayat": [
                        view
                        for sesi in history
                        if (view := self._session_view(siswa.id, sesi)) is not None
                    ],
                }
            )
        return {"tanggal": today.isoformat(), "anak": result}

    def inbox(self, user: CurrentUser) -> list[dict[str, object]]:
        """Kotak masuk portal dari outbox PNC."""

        query = select(NotifikasiOutbox).where(NotifikasiOutbox.isi_pesan.is_not(None))
        wali_ids = [wali.id for wali in self._parents(user)]
        student_ids = self._student_ids(user)
        if wali_ids or student_ids:
            from sqlalchemy import or_

            query = query.where(
                or_(
                    NotifikasiOutbox.wali_id.in_(wali_ids) if wali_ids else False,
                    NotifikasiOutbox.siswa_id.in_(student_ids) if student_ids else False,
                )
            )
        else:
            return []
        items = self.session.scalars(
            query.order_by(NotifikasiOutbox.tanggal.desc()).limit(100)
        ).all()
        result: list[dict[str, object]] = []
        for item in items:
            siswa = self.session.get(Siswa, item.siswa_id)
            result.append(
                {
                    "id": str(item.id),
                    "siswa_id": item.siswa_id,
                    "siswa_nama": siswa.nama if siswa is not None else "",
                    "tanggal": item.tanggal.isoformat(),
                    "isi_pesan": item.isi_pesan,
                    "status_kirim": item.status_kirim.value,
                    "status_label": _send_label(item.status_kirim),
                }
            )
        return result

    def create_ticket(
        self,
        user: CurrentUser,
        *,
        siswa_id: str,
        sesi_id: str,
        isi: str,
    ) -> dict[str, object]:
        """Buat tiket koreksi portal untuk anak sendiri."""

        if not isi.strip():
            raise ApiError("ISI_WAJIB", "Isi tiket wajib.", status_code=400)
        if siswa_id not in self._student_ids(user):
            raise ApiError("FORBIDDEN", "Anda tidak berhak atas siswa ini.", status_code=403)
        sesi = self.session.get(Sesi, sesi_id)
        siswa = self.session.get(Siswa, siswa_id)
        if sesi is None or siswa is None or sesi.kelas_id != siswa.kelas_id:
            raise ApiError("SESI_TIDAK_VALID", "Sesi tidak sesuai siswa.", status_code=400)
        ticket = TiketKoreksi(
            siswa_id=siswa_id,
            sesi_id=sesi_id,
            isi=isi.strip(),
            status="TERBUKA",
            jenis="KOREKSI",
            oleh=user.id,
        )
        self.session.add(ticket)
        self.session.commit()
        record_audit(
            self.session,
            aktor=user.id,
            aksi="TIKET_KOREKSI_DIAJUKAN",
            objek="tiket_koreksi",
            detail={"tiket_id": str(ticket.id), "siswa_id": siswa_id, "sesi_id": sesi_id},
        )
        self.session.commit()
        return {
            "id": str(ticket.id),
            "siswa_id": siswa_id,
            "sesi_id": sesi_id,
            "isi": ticket.isi,
            "status": ticket.status,
            "jenis": ticket.jenis,
        }


def _local(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def _send_label(status: StatusKirim) -> str:
    if status == StatusKirim.GAGAL:
        return "Tersedia di portal"
    if status in {StatusKirim.TERKIRIM, StatusKirim.DITERIMA, StatusKirim.DIBACA}:
        return "Terkirim"
    return "Menunggu pengiriman"
