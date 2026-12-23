"""Istilah tampilan untuk staf (SSOT §9.10).

Kode sistem tidak boleh tampil mentah. Portal wali murid punya istilahnya sendiri untuk
status kehadiran di ``classgate_hub.portal.service``.
"""

from __future__ import annotations

from typing import Final

ISTILAH: Final[dict[str, str]] = {
    # Status kehadiran
    "HADIR": "Hadir",
    "TERLAMBAT": "Terlambat",
    "SAKIT": "Sakit",
    "IZIN": "Izin",
    "DISPENSASI": "Dispensasi",
    "ALFA": "Alfa",
    "T1_KONFIRMASI": "Perlu konfirmasi",
    "BELUM_DIKETAHUI": "Belum tercatat",
    # Sumber status
    "KAMERA": "Kamera",
    "LANJUTAN": "Lanjutan",
    "MANUAL": "Dicatat guru",
    "KOREKSI_AIG": "Kasus integritas",
    # Sesi
    "TERJADWAL": "Terjadwal",
    "BERJALAN": "Berjalan",
    "MENUNGGU_VERIFIKASI": "Menunggu verifikasi",
    "FINAL": "Final",
    "DIBATALKAN": "Dibatalkan",
    # Perangkat
    "OK": "Baik",
    "DEGRADED": "Terganggu",
    "DOWN": "Mati",
    "OCCLUDED": "Tertutup",
    "MOVED": "Bergeser",
    "TIDAK_DIKETAHUI": "Belum diketahui",
    "ONLINE": "Terhubung",
    "OFFLINE": "Terputus",
    # Izin
    "MENUNGGU": "Menunggu",
    "DISETUJUI": "Disetujui",
    "DITOLAK": "Ditolak",
    # Kasus integritas
    "DOUBLE_PRESENCE": "Tercatat di dua kelas",
    "SPOT_MISMATCH": "Kamera dan audit guru berbeda",
    "SESSION_GAP": "Hadir di sesi sebelumnya, tidak di sesi ini",
    "PAD_ALERT": "Kamera menolak gambar wajah",
    "HARD": "Bukti sangat kuat",
    "STRONG": "Bukti kuat",
    "WEAK": "Bukti lemah",
    "TERBUKA": "Terbuka",
    "KOREKSI_ALAT": "Koreksi alat",
    "KOREKSI_HADIR": "Koreksi hadir",
    "DIKONFIRMASI_IZIN": "Dikonfirmasi izin",
    "DITUTUP_ALFA": "Ditutup sebagai Alfa",
    "EVENT": "Catatan kamera",
    "AUDIT": "Audit acak",
    "SESI_SEBELUMNYA": "Sesi sebelumnya",
    # Pengiriman pesan
    "SHADOW": "Bayangan",
    "LIVE": "Kirim",
}


def istilah(code: object) -> str:
    """Label sebuah kode; kode yang belum dikenal ditampilkan apa adanya."""

    text = str(getattr(code, "value", code))
    return ISTILAH.get(text, text)
