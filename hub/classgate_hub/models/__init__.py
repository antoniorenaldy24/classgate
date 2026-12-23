"""Model data hub ClassGate (27 tabel, SSOT §10.1)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any

import sqlalchemy as sa
from classgate_common.enums import (
    Aal,
    AlasanPnc,
    Cakupan,
    KategoriIzin,
    KeputusanPnc,
    KodeAturanAig,
    LevelEss,
    Peran,
    StatusConsent,
    StatusHadir,
    StatusIzin,
    StatusKamera,
    StatusKasus,
    StatusKirim,
    StatusSesi,
    SumberStatus,
    TingkatBukti,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base SQLAlchemy untuk semua model hub."""


_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _enum(enum_type: type, name: str) -> sa.Enum:
    return sa.Enum(
        enum_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        length=64,
    )


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(sa.Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Pengguna(Base):
    __tablename__ = "pengguna"

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(sa.String(64), unique=True, nullable=False)
    nama: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    hash_sandi: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    aktif: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    wajib_ganti_sandi: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    gagal_login: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    terkunci_sampai: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    dibuat_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class PeranPengguna(Base):
    __tablename__ = "peran_pengguna"

    pengguna_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"), primary_key=True
    )
    peran: Mapped[Peran] = mapped_column(_enum(Peran, "peran"), primary_key=True)


class Guru(Base):
    __tablename__ = "guru"

    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    pengguna_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"), unique=True
    )
    nip: Mapped[str | None] = mapped_column(sa.String(64), unique=True)
    nama: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    mapel: Mapped[str | None] = mapped_column(sa.String(80))


class Siswa(Base):
    __tablename__ = "siswa"

    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    nisn: Mapped[str] = mapped_column(sa.String(10), unique=True, nullable=False)
    nama: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    jenis_kelamin: Mapped[str | None] = mapped_column(sa.String(1))
    kelas_id: Mapped[str] = mapped_column(sa.ForeignKey("kelas.id"), nullable=False)
    pengguna_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"), unique=True
    )
    opt_in: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    aktif: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)


class WaliMurid(Base):
    __tablename__ = "wali_murid"

    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    pengguna_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"), unique=True
    )
    nama: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    no_whatsapp: Mapped[str | None] = mapped_column(sa.String(20))
    setuju_notif_wa: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    kode_aktivasi_hash: Mapped[str | None] = mapped_column(sa.String(255))
    dibuat_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class SiswaWali(Base):
    __tablename__ = "siswa_wali"

    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), primary_key=True)
    wali_id: Mapped[str] = mapped_column(sa.ForeignKey("wali_murid.id"), primary_key=True)
    hubungan: Mapped[str] = mapped_column(sa.String(16), nullable=False)


class ConsentBiometrik(Base):
    __tablename__ = "consent_biometrik"

    id: Mapped[uuid.UUID] = _uuid_pk()
    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), nullable=False)
    wali_id: Mapped[str] = mapped_column(sa.ForeignKey("wali_murid.id"), nullable=False)
    status_consent: Mapped[StatusConsent] = mapped_column(
        _enum(StatusConsent, "status_consent"), nullable=False
    )
    nomor_formulir: Mapped[str | None] = mapped_column(sa.String(80))
    berkas_ref: Mapped[str | None] = mapped_column(sa.String(255))
    kode_aktivasi_hash: Mapped[str | None] = mapped_column(sa.String(255))
    tgl_berlaku: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    dicabut_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class TemplateMeta(Base):
    __tablename__ = "template_meta"

    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), primary_key=True)
    node_id: Mapped[str] = mapped_column(sa.ForeignKey("node.id"), primary_key=True)
    model_version: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    jumlah: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    dibuat_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    dihapus_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class Kelas(Base):
    __tablename__ = "kelas"

    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    nama_rombel: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    tahun_ajaran: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    wali_kelas_id: Mapped[str | None] = mapped_column(sa.ForeignKey("guru.id"))
    node_id: Mapped[str | None] = mapped_column(sa.ForeignKey("node.id"))


class Jadwal(Base):
    __tablename__ = "jadwal"

    id: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    kelas_id: Mapped[str] = mapped_column(sa.ForeignKey("kelas.id"), nullable=False)
    hari: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    jam_ke: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    mulai: Mapped[time] = mapped_column(sa.Time, nullable=False)
    selesai: Mapped[time] = mapped_column(sa.Time, nullable=False)
    mapel: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    guru_id: Mapped[str] = mapped_column(sa.ForeignKey("guru.id"), nullable=False)
    reset_sebelum: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    berlaku_dari: Mapped[date] = mapped_column(sa.Date, nullable=False)
    berlaku_sampai: Mapped[date] = mapped_column(sa.Date, nullable=False)


class Sesi(Base):
    __tablename__ = "sesi"

    id: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    jadwal_id: Mapped[str] = mapped_column(sa.ForeignKey("jadwal.id"), nullable=False)
    kelas_id: Mapped[str] = mapped_column(sa.ForeignKey("kelas.id"), nullable=False)
    tanggal: Mapped[date] = mapped_column(sa.Date, nullable=False)
    mulai: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    selesai: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    reset_sebelum: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    status_sesi: Mapped[StatusSesi] = mapped_column(
        _enum(StatusSesi, "status_sesi"), nullable=False, default=StatusSesi.TERJADWAL
    )
    cakupan: Mapped[Cakupan | None] = mapped_column(_enum(Cakupan, "cakupan"))
    terverifikasi_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    final_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    alasan_pembatalan: Mapped[str | None] = mapped_column(sa.String(255))

    __table_args__ = (
        sa.UniqueConstraint("kelas_id", "mulai", name="uq_sesi_kelas_mulai"),
        sa.Index("ix_sesi_kelas_tanggal", "kelas_id", "tanggal"),
    )


class Node(Base):
    __tablename__ = "node"

    id: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    kelas_id: Mapped[str | None] = mapped_column(sa.String(64))
    pubkey_ed25519: Mapped[bytes | None] = mapped_column(sa.LargeBinary)
    versi_software: Mapped[str | None] = mapped_column(sa.String(64))
    terakhir_terlihat: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    config_version: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1)
    last_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    last_hash: Mapped[str | None] = mapped_column(sa.String(64))
    config_hash: Mapped[str | None] = mapped_column(sa.String(64))
    perintah: Mapped[list[dict[str, Any]]] = mapped_column(
        sa.JSON, nullable=False, default=list, server_default="[]"
    )
    alamat: Mapped[str | None] = mapped_column(sa.String(64))
    kode_pasang_hash: Mapped[str | None] = mapped_column(sa.String(64))
    kode_pasang_sampai: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class PlacementProfile(Base):
    __tablename__ = "placement_profile"

    id: Mapped[uuid.UUID] = _uuid_pk()
    node_id: Mapped[str] = mapped_column(sa.ForeignKey("node.id"), nullable=False)
    versi: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    isi_json: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False)
    hasil_pqt: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON)
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="DRAF")
    dikunci_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    dibuat_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )

    __table_args__ = (sa.UniqueConstraint("node_id", "versi", name="uq_profile_node_versi"),)


class ParameterSistem(Base):
    __tablename__ = "parameter_sistem"

    kunci: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    nilai: Mapped[Any] = mapped_column(sa.JSON, nullable=False)
    diubah_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    diubah_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class EventNode(Base):
    __tablename__ = "event_node"

    event_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    node_id: Mapped[str] = mapped_column(sa.ForeignKey("node.id"), nullable=False)
    seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    type: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    ts: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False)
    clock_suspect: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    prev_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    sig: Mapped[bytes] = mapped_column(sa.LargeBinary, nullable=False)
    diterima_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )

    __table_args__ = (
        sa.UniqueConstraint("node_id", "seq", name="uq_event_node_seq"),
        sa.Index("ix_event_node_type_ts", "type", "ts"),
    )


class KarantinaEvent(Base):
    __tablename__ = "karantina_event"

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    batch: Mapped[Any] = mapped_column(sa.JSON, nullable=False)
    alasan: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    diterima_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    ditangani_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    ditangani_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class KehadiranSesi(Base):
    __tablename__ = "kehadiran_sesi"

    sesi_id: Mapped[str] = mapped_column(sa.ForeignKey("sesi.id"), primary_key=True)
    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), primary_key=True)
    status_hadir: Mapped[StatusHadir] = mapped_column(
        _enum(StatusHadir, "status_hadir"), nullable=False
    )
    sumber_status: Mapped[SumberStatus | None] = mapped_column(_enum(SumberStatus, "sumber_status"))
    aal: Mapped[Aal | None] = mapped_column(_enum(Aal, "aal"))
    skor_match: Mapped[float | None] = mapped_column(sa.Numeric(4, 3))
    skor_pad: Mapped[float | None] = mapped_column(sa.Numeric(4, 3))
    waktu_lintas: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    event_ref: Mapped[str | None] = mapped_column(sa.ForeignKey("event_node.event_id"))
    audit_acak: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    audit_ada: Mapped[bool | None] = mapped_column(sa.Boolean)
    diperbarui_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )

    __table_args__ = (sa.Index("ix_kehadiran_siswa", "siswa_id"),)


class KoreksiKehadiran(Base):
    __tablename__ = "koreksi_kehadiran"

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    sesi_id: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    siswa_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    dari: Mapped[str | None] = mapped_column(sa.String(32))
    ke: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    alasan: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    oleh: Mapped[uuid.UUID] = mapped_column(sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"))
    pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class KesehatanPerangkat(Base):
    __tablename__ = "kesehatan_perangkat"

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(sa.ForeignKey("node.id"), nullable=False)
    ts: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    status_kamera: Mapped[StatusKamera] = mapped_column(
        _enum(StatusKamera, "status_kamera"), nullable=False
    )
    cpu: Mapped[float | None] = mapped_column(sa.Float)
    ram_mb: Mapped[int | None] = mapped_column(sa.Integer)
    disk_free_mb: Mapped[int | None] = mapped_column(sa.Integer)
    fps: Mapped[float | None] = mapped_column(sa.Float)
    skew_ms: Mapped[float | None] = mapped_column(sa.Float)

    __table_args__ = (sa.Index("ix_kesehatan_node_ts", "node_id", "ts"),)


class PengajuanIzin(Base):
    __tablename__ = "pengajuan_izin"

    id: Mapped[uuid.UUID] = _uuid_pk()
    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), nullable=False)
    wali_id: Mapped[str | None] = mapped_column(sa.ForeignKey("wali_murid.id"))
    kategori_izin: Mapped[KategoriIzin] = mapped_column(
        _enum(KategoriIzin, "kategori_izin"), nullable=False
    )
    mulai: Mapped[date] = mapped_column(sa.Date, nullable=False)
    selesai: Mapped[date] = mapped_column(sa.Date, nullable=False)
    sesi_ids: Mapped[list[str] | None] = mapped_column(sa.JSON)
    berkas_path: Mapped[str | None] = mapped_column(sa.String(255))
    berkas_sha256: Mapped[str | None] = mapped_column(sa.String(64))
    catatan: Mapped[str | None] = mapped_column(sa.String(500))
    status_izin: Mapped[StatusIzin] = mapped_column(
        _enum(StatusIzin, "status_izin"), nullable=False, default=StatusIzin.MENUNGGU
    )
    alasan_keputusan: Mapped[str | None] = mapped_column(sa.String(255))
    diputuskan_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    diajukan_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    diajukan_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    diputuskan_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class KasusAig(Base):
    __tablename__ = "kasus_aig"

    id: Mapped[str] = mapped_column(sa.String(80), primary_key=True)
    sesi_id: Mapped[str | None] = mapped_column(sa.ForeignKey("sesi.id"))
    siswa_id: Mapped[str | None] = mapped_column(sa.ForeignKey("siswa.id"))
    kode_aturan_aig: Mapped[KodeAturanAig] = mapped_column(
        _enum(KodeAturanAig, "kode_aturan_aig"), nullable=False
    )
    tingkat_bukti: Mapped[TingkatBukti] = mapped_column(
        _enum(TingkatBukti, "tingkat_bukti"), nullable=False
    )
    status_kasus: Mapped[StatusKasus] = mapped_column(
        _enum(StatusKasus, "status_kasus"), nullable=False, default=StatusKasus.TERBUKA
    )
    catatan: Mapped[str | None] = mapped_column(sa.String(255))
    catatan_resolusi: Mapped[str | None] = mapped_column(sa.String(255))
    diselesaikan_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    dibuka_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    diputuskan_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class BuktiKasus(Base):
    __tablename__ = "bukti_kasus"

    kasus_id: Mapped[str] = mapped_column(sa.ForeignKey("kasus_aig.id"), primary_key=True)
    jenis: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    ref_id: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    ringkasan: Mapped[str | None] = mapped_column(sa.String(255))


class NotifikasiOutbox(Base):
    __tablename__ = "notifikasi_outbox"

    id: Mapped[uuid.UUID] = _uuid_pk()
    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), nullable=False)
    wali_id: Mapped[str] = mapped_column(sa.ForeignKey("wali_murid.id"), nullable=False)
    tanggal: Mapped[date] = mapped_column(sa.Date, nullable=False)
    sesi_id: Mapped[str] = mapped_column(sa.ForeignKey("sesi.id"), nullable=False)
    keputusan_pnc: Mapped[KeputusanPnc] = mapped_column(
        _enum(KeputusanPnc, "keputusan_pnc"), nullable=False
    )
    alasan_pnc: Mapped[AlasanPnc] = mapped_column(
        _enum(AlasanPnc, "alasan_pnc"), nullable=False, default=AlasanPnc.NONE
    )
    kunci_idempoten: Mapped[str] = mapped_column(sa.String(255), unique=True, nullable=False)
    isi_pesan: Mapped[str | None] = mapped_column(sa.Text)
    status_kirim: Mapped[StatusKirim] = mapped_column(
        _enum(StatusKirim, "status_kirim"), nullable=False, default=StatusKirim.MENUNGGU
    )
    wa_message_id: Mapped[str | None] = mapped_column(sa.String(128))
    jumlah_retry: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    dibuat_pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    diputuskan_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    dikirim_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    kirim_mulai_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    coba_lagi_pada: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class SinyalEss(Base):
    __tablename__ = "sinyal_ess"

    id: Mapped[uuid.UUID] = _uuid_pk()
    siswa_id: Mapped[str] = mapped_column(sa.ForeignKey("siswa.id"), nullable=False)
    minggu_iso: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    semester: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    n_efektif: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    sesi_bermasalah: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    y: Mapped[float | None] = mapped_column(sa.Numeric(5, 4))
    skor_ewma: Mapped[float] = mapped_column(sa.Numeric(5, 4), nullable=False)
    level_ess: Mapped[LevelEss] = mapped_column(_enum(LevelEss, "level_ess"), nullable=False)
    status_kartu: Mapped[str] = mapped_column(sa.String(32), nullable=False)

    __table_args__ = (sa.UniqueConstraint("siswa_id", "minggu_iso", name="uq_ess_siswa_minggu"),)


class TindakLanjutEss(Base):
    __tablename__ = "tindak_lanjut_ess"

    id: Mapped[uuid.UUID] = _uuid_pk()
    sinyal_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("sinyal_ess.id", ondelete="CASCADE"), nullable=False
    )
    jenis: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    catatan: Mapped[str | None] = mapped_column(sa.String(255))
    oleh: Mapped[uuid.UUID] = mapped_column(sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id"))
    pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class TiketKoreksi(Base):
    __tablename__ = "tiket_koreksi"

    id: Mapped[uuid.UUID] = _uuid_pk()
    siswa_id: Mapped[str | None] = mapped_column(sa.ForeignKey("siswa.id"))
    sesi_id: Mapped[str | None] = mapped_column(sa.ForeignKey("sesi.id"))
    node_id: Mapped[str | None] = mapped_column(sa.ForeignKey("node.id"))
    isi: Mapped[str] = mapped_column(sa.Text, nullable=False)
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="TERBUKA")
    jenis: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="KOREKSI")
    oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    ditangani_oleh: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class LogAudit(Base):
    __tablename__ = "log_audit"

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    pada: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    aktor: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True), sa.ForeignKey("pengguna.id")
    )
    aksi: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    objek: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    detail: Mapped[Any] = mapped_column(sa.JSON)
    prev_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)


__all__ = [
    "Base",
    "BuktiKasus",
    "ConsentBiometrik",
    "EventNode",
    "Guru",
    "Jadwal",
    "KarantinaEvent",
    "KasusAig",
    "KehadiranSesi",
    "Kelas",
    "KesehatanPerangkat",
    "KoreksiKehadiran",
    "LogAudit",
    "Node",
    "NotifikasiOutbox",
    "ParameterSistem",
    "PengajuanIzin",
    "Pengguna",
    "PeranPengguna",
    "PlacementProfile",
    "Sesi",
    "SinyalEss",
    "Siswa",
    "SiswaWali",
    "TemplateMeta",
    "TiketKoreksi",
    "TindakLanjutEss",
    "WaliMurid",
]
