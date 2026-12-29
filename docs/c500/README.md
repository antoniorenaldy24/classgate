# Laporan C500

Tujuan: menampung laporan pengujian dan hasil C500.

Pemilik: SC, ST, dan RPL sesuai laporan. ID tugas terkait: SC-16, SC-19, ST-17, RPL-17.
Rujukan: SSOT §14, §15.

Laporan resmi akan ditambahkan setelah pengujian. Data siswa asli dan rekaman wajah tidak boleh dimasukkan ke folder ini.

Berkas yang sudah ada:

- `akurasi.md` — kerangka laporan kalibrasi ambang SC-12; belum berisi hasil
  lapangan sampai data SC-02/SC-13 tersedia. Dihasilkan/diperbarui oleh
  `python -m tools.calibrate`.
- `akurasi-lapangan.md` — kerangka bab akurasi lapangan C500 (SC-16) berlabel
  "belum ada data lapangan"; dihasilkan/diperbarui oleh
  `python -m tools.field_accuracy`. Pengujian lapangan TC-03/TC-33 dan
  verifikasi manusia belum dilakukan.
- `akurasi-internal.md` — laporan akurasi internal L2 (SC-19) dari uji relawan
  pintu tiruan, berlabel "internal, bukan lapangan"; dihasilkan/diperbarui oleh
  `python -m tools.volunteer_trial laporan`.
- `sc02/labels.csv` — label kebenaran SC-02 (waktu, kode `R01..`, arah,
  terdaftar); hanya pseudonim, tanpa nama asli.
- `sc02/akurasi-internal.json` — angka ringkas laporan di atas. Rekaman,
  kunci, dan formulir tetap di luar Git (`~/classgate-data/`).
