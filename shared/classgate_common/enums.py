"""Enum kontrak bersama untuk node dan hub.

Pemilik: ST — ST-03.
Rujukan: SSOT §8.1, contracts/enums.yaml.
"""

from __future__ import annotations

from enum import StrEnum


class StatusHadir(StrEnum):
    HADIR = "HADIR"
    TERLAMBAT = "TERLAMBAT"
    SAKIT = "SAKIT"
    IZIN = "IZIN"
    DISPENSASI = "DISPENSASI"
    ALFA = "ALFA"
    T1_KONFIRMASI = "T1_KONFIRMASI"
    BELUM_DIKETAHUI = "BELUM_DIKETAHUI"


class SumberStatus(StrEnum):
    KAMERA = "KAMERA"
    LANJUTAN = "LANJUTAN"
    MANUAL = "MANUAL"
    IZIN = "IZIN"
    KOREKSI_AIG = "KOREKSI_AIG"


class Aal(StrEnum):
    AAL1 = "AAL1"
    AAL2 = "AAL2"
    AAL3 = "AAL3"


class StatusSesi(StrEnum):
    TERJADWAL = "TERJADWAL"
    BERJALAN = "BERJALAN"
    MENUNGGU_VERIFIKASI = "MENUNGGU_VERIFIKASI"
    FINAL = "FINAL"
    DIBATALKAN = "DIBATALKAN"


class Cakupan(StrEnum):
    OK = "OK"
    DEGRADED = "DEGRADED"
    DOWN = "DOWN"


class StatusKamera(StrEnum):
    OK = "OK"
    DOWN = "DOWN"
    OCCLUDED = "OCCLUDED"
    MOVED = "MOVED"
    DEGRADED = "DEGRADED"


class KodeAturanAig(StrEnum):
    DOUBLE_PRESENCE = "DOUBLE_PRESENCE"
    SPOT_MISMATCH = "SPOT_MISMATCH"
    SESSION_GAP = "SESSION_GAP"
    PAD_ALERT = "PAD_ALERT"


class TingkatBukti(StrEnum):
    HARD = "HARD"
    STRONG = "STRONG"
    WEAK = "WEAK"


class StatusKasus(StrEnum):
    TERBUKA = "TERBUKA"
    DIKONFIRMASI_IZIN = "DIKONFIRMASI_IZIN"
    KOREKSI_ALAT = "KOREKSI_ALAT"
    KOREKSI_HADIR = "KOREKSI_HADIR"
    DITUTUP_ALFA = "DITUTUP_ALFA"


class KeputusanPnc(StrEnum):
    HOLD = "HOLD"
    RELEASE = "RELEASE"
    CANCELLED = "CANCELLED"
    SKIP = "SKIP"


class AlasanPnc(StrEnum):
    NONE = "NONE"
    UNVERIFIED = "UNVERIFIED"
    DEVICE_TAINTED = "DEVICE_TAINTED"
    PENDING_LEAVE = "PENDING_LEAVE"
    OPEN_AIG_CASE = "OPEN_AIG_CASE"
    NO_CONSENT = "NO_CONSENT"
    DAILY_LIMIT = "DAILY_LIMIT"
    OUTSIDE_HOURS = "OUTSIDE_HOURS"


class StatusKirim(StrEnum):
    MENUNGGU = "MENUNGGU"
    SHADOW = "SHADOW"
    TERKIRIM = "TERKIRIM"
    DITERIMA = "DITERIMA"
    DIBACA = "DIBACA"
    GAGAL = "GAGAL"


class LevelEss(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class StatusIzin(StrEnum):
    MENUNGGU = "MENUNGGU"
    DISETUJUI = "DISETUJUI"
    DITOLAK = "DITOLAK"


class KategoriIzin(StrEnum):
    SAKIT = "SAKIT"
    IZIN = "IZIN"
    DISPENSASI = "DISPENSASI"


class StatusConsent(StrEnum):
    AKTIF = "AKTIF"
    DICABUT = "DICABUT"
    MENOLAK = "MENOLAK"


class Peran(StrEnum):
    SISWA = "SISWA"
    WALI_MURID = "WALI_MURID"
    GURU = "GURU"
    WALI_KELAS = "WALI_KELAS"
    GURU_BK = "GURU_BK"
    KESISWAAN = "KESISWAAN"
    KEPSEK = "KEPSEK"
    ADMIN_TI = "ADMIN_TI"


class Led(StrEnum):
    G = "G"
    Y = "Y"
    R = "R"


ENUM_GROUPS: dict[str, type[StrEnum]] = {
    "status_hadir": StatusHadir,
    "sumber_status": SumberStatus,
    "aal": Aal,
    "status_sesi": StatusSesi,
    "cakupan": Cakupan,
    "status_kamera": StatusKamera,
    "kode_aturan_aig": KodeAturanAig,
    "tingkat_bukti": TingkatBukti,
    "status_kasus": StatusKasus,
    "keputusan_pnc": KeputusanPnc,
    "alasan_pnc": AlasanPnc,
    "status_kirim": StatusKirim,
    "level_ess": LevelEss,
    "status_izin": StatusIzin,
    "kategori_izin": KategoriIzin,
    "status_consent": StatusConsent,
    "peran": Peran,
    "led": Led,
}
