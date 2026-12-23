"""Modul izin SSOT §9.8."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from classgate_common.enums import Peran, StatusIzin, StatusSesi
from classgate_common.timeutil import now_wib
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser
from classgate_hub.deriver import StatusDeriver
from classgate_hub.errors import ApiError
from classgate_hub.leave.models import LeaveFile, LeaveRequest
from classgate_hub.models import (
    EventNode,
    Guru,
    Jadwal,
    Kelas,
    PengajuanIzin,
    Sesi,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.services.audit import record_audit
from classgate_hub.services.leave_coverage import covered_sessions

WIB = ZoneInfo("Asia/Jakarta")
MAX_FILE_BYTES = 5 * 1024 * 1024
ALLOWED_SUFFIXES = frozenset({".pdf", ".jpg", ".jpeg", ".png"})


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=WIB)
    return value.astimezone(WIB)


def add_school_days(start: date, days: int) -> date:
    """Tambahkan hari sekolah Senin–Jumat."""

    current = start
    remaining = max(0, days)
    while remaining:
        current += timedelta(days=1)
        if current.isoweekday() <= 5:
            remaining -= 1
    return current


class LeaveService:
    """Pengajuan, daftar, dan keputusan izin."""

    def __init__(
        self,
        session: Session,
        *,
        upload_dir: str,
        now: Callable[[], datetime] | None = None,
        pnc_recheck: Callable[[Session, PengajuanIzin], None] | None = None,
    ) -> None:
        self.session = session
        self.upload_dir = Path(upload_dir)
        self._now = now or now_wib
        self._pnc_recheck = pnc_recheck

    def _current(self) -> datetime:
        return _aware(self._now())

    def _guru(self, user: CurrentUser) -> Guru | None:
        return self.session.scalar(select(Guru).where(Guru.pengguna_id == user.id))

    def _parent(self, user: CurrentUser) -> WaliMurid | None:
        return self.session.scalar(select(WaliMurid).where(WaliMurid.pengguna_id == user.id))

    def _children_ids(self, user: CurrentUser) -> set[str]:
        ids: set[str] = set()
        parent = self._parent(user)
        if parent is not None and Peran.WALI_MURID in user.roles:
            ids.update(
                self.session.scalars(
                    select(SiswaWali.siswa_id).where(SiswaWali.wali_id == parent.id)
                ).all()
            )
        guru = self._guru(user)
        if guru is not None and Peran.WALI_KELAS in user.roles:
            ids.update(
                self.session.scalars(
                    select(Siswa.id)
                    .join(Kelas, Siswa.kelas_id == Kelas.id)
                    .where(Kelas.wali_kelas_id == guru.id)
                ).all()
            )
        return ids

    def children(self, user: CurrentUser) -> list[dict[str, object]]:
        """Daftar siswa yang dapat dipilih pengguna."""

        ids = self._children_ids(user)
        if not ids:
            if Peran.WALI_MURID in user.roles:
                return []
            if Peran.WALI_KELAS in user.roles:
                return []
            raise ApiError("FORBIDDEN", "Peran tidak dapat mengakses izin.", status_code=403)
        return [
            {
                "siswa_id": siswa.id,
                "nama": siswa.nama,
                "nisn": siswa.nisn,
                "kelas_id": siswa.kelas_id,
            }
            for siswa in self.session.scalars(
                select(Siswa).where(Siswa.id.in_(ids)).order_by(Siswa.nama)
            ).all()
        ]

    def session_choices(self, user: CurrentUser) -> list[dict[str, str]]:
        """Sesi yang masih dapat dipilih wali murid untuk izin per sesi."""

        rows = self.session.execute(
            select(Siswa.id, Sesi, Jadwal.mapel)
            .join(Sesi, Sesi.kelas_id == Siswa.kelas_id)
            .join(Jadwal, Sesi.jadwal_id == Jadwal.id)
            .where(
                Siswa.id.in_(self._children_ids(user)),
                Sesi.tanggal >= self._current().date() - timedelta(days=7),
                Sesi.status_sesi != StatusSesi.DIBATALKAN,
            )
            .order_by(Sesi.mulai)
        )
        return [
            {
                "siswa_id": siswa_id,
                "sesi_id": sesi.id,
                "tanggal": sesi.tanggal.isoformat(),
                "label": f"{sesi.tanggal:%d-%m-%Y}, {_aware(sesi.mulai):%H.%M}–"
                f"{_aware(sesi.selesai):%H.%M} · {mapel}",
            }
            for siswa_id, sesi, mapel in rows
        ]

    def _store_file(self, file: LeaveFile) -> tuple[str, str]:
        suffix = Path(file.filename).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ApiError(
                "FORMAT_BERKAS",
                "Format berkas harus PDF, JPG, atau PNG.",
                status_code=400,
            )
        if not file.content or len(file.content) > MAX_FILE_BYTES:
            raise ApiError(
                "UKURAN_BERKAS",
                "Berkas harus 0,01–5 MB.",
                status_code=400,
            )
        webroot = Path(__file__).resolve().parents[2] / "static"
        target_dir = (self.upload_dir / "izin").resolve()
        if target_dir == webroot.resolve() or webroot.resolve() in target_dir.parents:
            raise ApiError(
                "UPLOAD_TIDAK_AMAN",
                "Berkas izin harus disimpan di luar webroot.",
                status_code=500,
            )
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{uuid.uuid4().hex}{suffix}"
        target.write_bytes(file.content)
        return str(target), hashlib.sha256(file.content).hexdigest()

    def _covered_sessions(
        self,
        siswa: Siswa,
        request: LeaveRequest,
    ) -> list[str]:
        if request.cakupan.upper() == "SESI":
            if not request.sesi_ids:
                raise ApiError(
                    "SESI_WAJIB",
                    "Pilih sesi yang dicakup izin.",
                    status_code=400,
                )
            sessions = list(
                self.session.scalars(select(Sesi).where(Sesi.id.in_(request.sesi_ids))).all()
            )
            if len(sessions) != len(set(request.sesi_ids)):
                raise ApiError("SESI_TIDAK_DITEMUKAN", "Sesi tidak ditemukan.", status_code=404)
            for sesi in sessions:
                if sesi.kelas_id != siswa.kelas_id or not (
                    request.mulai <= sesi.tanggal <= request.selesai
                ):
                    raise ApiError(
                        "SESI_TIDAK_VALID",
                        "Sesi tidak sesuai kelas atau tanggal izin.",
                        status_code=400,
                    )
            return [sesi.id for sesi in sessions]
        return []  # sehari penuh: rentang tanggalnya, termasuk sesi yang belum dibuat

    def create(self, user: CurrentUser, request: LeaveRequest) -> dict[str, object]:
        """Buat pengajuan izin; wali murid dibatasi H+2 hari sekolah."""

        current = self._current()
        if request.selesai < request.mulai:
            raise ApiError(
                "TANGGAL_TIDAK_VALID", "Tanggal selesai tidak boleh sebelum mulai.", status_code=400
            )
        siswa = self.session.get(Siswa, request.siswa_id)
        if siswa is None or not siswa.aktif:
            raise ApiError("SISWA_TIDAK_DITEMUKAN", "Siswa tidak ditemukan.", status_code=404)
        parent = self._parent(user)
        parent_of_child = (
            parent is not None
            and Peran.WALI_MURID in user.roles
            and self.session.get(SiswaWali, (siswa.id, parent.id)) is not None
        )
        guru = self._guru(user)
        is_homeroom = (
            guru is not None
            and Peran.WALI_KELAS in user.roles
            and self.session.get(Kelas, siswa.kelas_id) is not None
            and self.session.get(Kelas, siswa.kelas_id).wali_kelas_id == guru.id  # type: ignore[union-attr]
        )
        if not parent_of_child and not is_homeroom:
            raise ApiError("FORBIDDEN", "Anda bukan wali siswa/kelas ini.", status_code=403)
        if parent_of_child:
            deadline = add_school_days(request.mulai, 2)
            if current.date() > deadline:
                raise ApiError(
                    "BATAS_H2",
                    "Pengajuan mandiri melewati batas H+2 hari sekolah; hubungi Wali Kelas.",
                    status_code=403,
                )
            if request.file is None:
                raise ApiError(
                    "BERKAS_WAJIB", "Berkas bukti wajib untuk pengajuan mandiri.", status_code=400
                )
        stored_path: str | None = None
        stored_sha: str | None = None
        if request.file is not None:
            stored_path, stored_sha = self._store_file(request.file)
        sesi_ids = self._covered_sessions(siswa, request)
        leave = PengajuanIzin(
            siswa_id=siswa.id,
            wali_id=parent.id if parent_of_child and parent is not None else None,
            kategori_izin=request.kategori_izin,
            mulai=request.mulai,
            selesai=request.selesai,
            sesi_ids=sesi_ids,
            berkas_path=stored_path,
            berkas_sha256=stored_sha,
            status_izin=StatusIzin.MENUNGGU,
            catatan=request.catatan,
            diajukan_oleh=user.id,
        )
        self.session.add(leave)
        self.session.commit()
        record_audit(
            self.session,
            aktor=user.id,
            aksi="IZIN_DIAJUKAN",
            objek="pengajuan_izin",
            detail={
                "izin_id": str(leave.id),
                "siswa_id": leave.siswa_id,
                "kategori_izin": leave.kategori_izin.value,
                "sesi_ids": sesi_ids,
            },
        )
        self.session.commit()
        return self._view(leave)

    def _view(self, leave: PengajuanIzin) -> dict[str, object]:
        siswa = self.session.get(Siswa, leave.siswa_id)
        return {
            "id": str(leave.id),
            "siswa_id": leave.siswa_id,
            "siswa_nama": siswa.nama if siswa is not None else "",
            "kategori_izin": leave.kategori_izin.value,
            "mulai": leave.mulai.isoformat(),
            "selesai": leave.selesai.isoformat(),
            "sesi_ids": [sesi.id for sesi in covered_sessions(self.session, leave)],
            "status_izin": leave.status_izin.value,
            "alasan_keputusan": leave.alasan_keputusan,
            "catatan": leave.catatan,
            "berkas_ada": bool(leave.berkas_path),
            "diajukan_pada": leave.diajukan_pada.isoformat() if leave.diajukan_pada else None,
            "diputuskan_pada": leave.diputuskan_pada.isoformat() if leave.diputuskan_pada else None,
        }

    def list(self, user: CurrentUser) -> list[dict[str, object]]:
        """Daftar izin sesuai cakupan anak/kelas pengguna."""

        ids = self._children_ids(user)
        if not ids:
            if set(user.roles) & {Peran.WALI_MURID, Peran.WALI_KELAS}:
                return []
            raise ApiError("FORBIDDEN", "Peran tidak dapat mengakses izin.", status_code=403)
        return [
            self._view(leave)
            for leave in self.session.scalars(
                select(PengajuanIzin)
                .where(PengajuanIzin.siswa_id.in_(ids))
                .order_by(PengajuanIzin.diajukan_pada.desc())
            ).all()
        ]

    def _camera_conflict(self, leave: PengajuanIzin) -> bool:
        sessions = covered_sessions(self.session, leave)
        if not sessions:
            return False
        for event in self.session.scalars(
            select(EventNode).where(EventNode.type == "DETECTED")
        ).all():
            if (
                not isinstance(event.payload, dict)
                or event.payload.get("siswa_id") != leave.siswa_id
            ):
                continue
            when = _aware(event.ts)
            if any(_aware(sesi.mulai) <= when < _aware(sesi.selesai) for sesi in sessions):
                return True
        return False

    def decide(
        self,
        user: CurrentUser,
        izin_id: str,
        *,
        keputusan: StatusIzin,
        alasan: str | None,
    ) -> dict[str, object]:
        """Putuskan izin; wajib wali kelas dan alasan saat menolak."""

        if keputusan not in {StatusIzin.DISETUJUI, StatusIzin.DITOLAK}:
            raise ApiError(
                "KEPUTUSAN_TIDAK_VALID", "Keputusan harus DISETUJUI atau DITOLAK.", status_code=400
            )
        if keputusan == StatusIzin.DITOLAK and not (alasan or "").strip():
            raise ApiError("ALASAN_WAJIB", "Alasan penolakan wajib.", status_code=400)
        try:
            leave = self.session.get(PengajuanIzin, uuid.UUID(izin_id))
        except ValueError:
            leave = None
        if leave is None:
            raise ApiError(
                "IZIN_TIDAK_DITEMUKAN", "Pengajuan izin tidak ditemukan.", status_code=404
            )
        guru = self._guru(user)
        if guru is None or Peran.WALI_KELAS not in user.roles:
            raise ApiError(
                "FORBIDDEN", "Hanya wali kelas yang dapat memutuskan izin.", status_code=403
            )
        siswa = self.session.get(Siswa, leave.siswa_id)
        kelas = self.session.get(Kelas, siswa.kelas_id) if siswa is not None else None
        if kelas is None or kelas.wali_kelas_id != guru.id:
            raise ApiError("FORBIDDEN", "Izin bukan milik kelas Anda.", status_code=403)
        if leave.status_izin != StatusIzin.MENUNGGU:
            raise ApiError("IZIN_SUDAH_DIPUTUSKAN", "Izin sudah diputuskan.", status_code=409)
        conflict = self._camera_conflict(leave)
        current = self._current()
        leave.status_izin = keputusan
        leave.alasan_keputusan = (alasan or "").strip() or None
        leave.diputuskan_oleh = user.id
        leave.diputuskan_pada = current
        self.session.commit()
        record_audit(
            self.session,
            aktor=user.id,
            aksi="IZIN_DIPUTUSKAN",
            objek="pengajuan_izin",
            detail={
                "izin_id": str(leave.id),
                "keputusan": keputusan.value,
                "alasan": leave.alasan_keputusan,
                "konflik_bukti": conflict,
            },
        )
        self.session.commit()
        sessions = covered_sessions(self.session, leave)
        StatusDeriver(self.session).derive_for_sessions(sesi.id for sesi in sessions)
        if self._pnc_recheck is not None:
            self._pnc_recheck(self.session, leave)
        result = self._view(leave)
        result["konflik_bukti"] = conflict
        return result

    def file_path(self, user: CurrentUser, izin_id: str) -> Path:
        """Berkas bukti hanya untuk wali murid pemilik atau wali kelas."""

        try:
            leave = self.session.get(PengajuanIzin, uuid.UUID(izin_id))
        except ValueError:
            leave = None
        if leave is None or not leave.berkas_path:
            raise ApiError("BERKAS_TIDAK_DITEMUKAN", "Berkas tidak ditemukan.", status_code=404)
        if leave.siswa_id not in self._children_ids(user):
            raise ApiError("FORBIDDEN", "Anda tidak berhak membuka berkas ini.", status_code=403)
        path = Path(leave.berkas_path)
        if not path.is_file():
            raise ApiError("BERKAS_TIDAK_DITEMUKAN", "Berkas tidak ditemukan.", status_code=404)
        return path
