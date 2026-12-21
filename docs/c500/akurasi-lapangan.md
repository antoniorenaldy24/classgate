# Bab Akurasi Lapangan C500 (SC-16)

> **Status data:** belum ada data lapangan yang dimasukkan.
> Laporan ini hanya memuat ringkasan agregat tanpa citra, nama asli, NISN,
> nomor telepon, atau berkas biometrik.

- Dataset: belum ada data lapangan
- `model_version`: —
- Operator: —
- Sumber: —
- Dibuat: 2026-12-20T11:33:33+00:00
- Verifikasi manusia: belum

## 1. Definisi metrik

- **Capture rate harian** = (`DETECTED` + `PAD_REJECT` + Σ `UNMATCHED_COUNT.jumlah`) / (`DETECTED` + `PAD_REJECT` + Σ `UNMATCHED_COUNT.jumlah` + `T1_QUALITY`). `T1_QUALITY` dihitung sebagai lintasan tidak tercapai.
- **Proporsi T1** = `T1_QUALITY` / total lintasan.
- **FRR estimasi** = siswa-sesi final `HADIR`/`TERLAMBAT` pada sesi bercakupan `OK` yang memiliki setidaknya satu koreksi guru dari status non-hadir ke `HADIR`/`TERLAMBAT`, dibagi seluruh siswa-sesi final `HADIR`/`TERLAMBAT` pada sesi `OK`. Sesi `DEGRADED`/`DOWN` dikecualikan. Ini estimasi dari koreksi guru, bukan FMR/FRR laboratorium.
- **Insiden PAD** = jumlah `PAD_REJECT` per hari dan `PAD_ALERT est.` = jumlah kandidat dengan ≥ 2 `PAD_REJECT` pada hari yang sama. `PAD_REJECT` tanpa `kandidat_siswa_id` tetap dihitung sebagai insiden, tetapi tidak membentuk `PAD_ALERT est.`.
- Event `clock_suspect` dikelompokkan pada tanggal waktu terima hub (`diterima_pada`), sesuai SSOT §9.9. Event lain memakai `payload.waktu_lintas` bila valid, lalu `ts`; tanggal mengikuti WIB.

## 2. Hasil harian

Belum ada data harian yang dapat ditampilkan.

## 3. Ringkasan total

| Metrik | Nilai |
|---|---:|
| Total lintasan | 0 |
| Lintasan tercapai | 0 |
| Capture rate | — |
| `T1_QUALITY` | 0 |
| Proporsi T1 | — |
| `DETECTED` | 0 |
| `UNMATCHED_COUNT` (total) | 0 |
| `PAD_REJECT` | 0 |
| Insiden PAD (`PAD_REJECT`/track) | — |
| `PAD_ALERT` estimasi | 0 |
| Siswa-sesi hadir final (sesi OK) | 0 |
| Koreksi guru ke hadir (kasus FRR) | 0 |
| FRR estimasi | — |
| Sesi OK / tainted | 0/0 |

## 4. Peringatan data

- Belum ada data event maupun kehadiran; laporan ini belum memuat hasil lapangan.
- Belum ada event DETECTED/T1_QUALITY/PAD_REJECT/UNMATCHED_COUNT; capture rate, proporsi T1, dan insiden PAD belum tersedia.
- Belum ada data kehadiran; FRR estimasi belum tersedia.

## 5. Batasan dan syarat C500

- Pengujian lapangan C500 (TC-03, TC-33) wajib dilakukan manusia dengan persetujuan dan data yang sesuai SSOT §17.
- FRR estimasi hanya berasal dari koreksi guru yang tercatat; siswa hadir yang tidak dikoreksi atau sesi tainted dapat membuat angka bias.
- Capture rate dan proporsi T1 dihitung dari event node; jangan menafsirkan angka sebagai akurasi biometrik atau FMR.
- Jangan menempel data siswa asli, citra wajah, rekaman, atau rahasia ke laporan ini.

## 6. Verifikasi manusia

Belum — isi bagian ini setelah pengujian lapangan C500 dan pemeriksaan laporan dilakukan oleh manusia.
