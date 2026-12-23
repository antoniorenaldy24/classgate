# CSV impor J-03

Urutan impor yang disarankan: `guru.csv`, `kelas.csv`, `siswa.csv`,
`wali_murid.csv`, `jadwal.csv`.

| Berkas | Kolom |
|---|---|
| `guru.csv` | `guru_id, nip, nama, peran, username` |
| `kelas.csv` | `kelas_id, nama_rombel, tahun_ajaran, wali_kelas_id` |
| `siswa.csv` | `siswa_id, nisn, nama, kelas_id, opt_in, status_consent` |
| `wali_murid.csv` | `wali_id, nama, no_whatsapp, setuju_notif_wa, siswa_id, hubungan` |
| `jadwal.csv` | `sesi_id, kelas_id, tanggal, hari, mulai, selesai, mapel, guru_id, reset_sebelum` |

Semua nilai adalah data sintetis. CSV ini adalah sumber yang sama dengan
`roster.json`, `guru.json`, dan `jadwal.json`; jangan mengedit salah satu tanpa
menyelaraskan yang lain.

Untuk data sekolah pakai contoh di `hub/static/contoh-impor/` (tombol **Unduh contoh berkas** di layar Impor). Contoh itu
memakai jadwal mingguan serta menambah `pengguna.csv` (akun selain guru) dan `libur.csv`.
