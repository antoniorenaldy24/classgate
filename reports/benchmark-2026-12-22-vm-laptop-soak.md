# Laporan Benchmark Pipeline (SC-01)

> **Label: internal.** Hasil pengukuran internal/laptop, **bukan laporan PC TU**. Jangan dipakai untuk keputusan G-1, G-2, atau G-3.

## Metadata

| Kunci | Nilai |
|---|---|
| Tanggal (WIB) | 2026-12-22 |
| Dibuat | 2026-12-22T08:21:46+00:00 |
| Label | `internal` |
| Mesin | vm-laptop |
| Mode | `rtsp-soak` |
| Sumber | `rtsp` — rtsp://172.20.10.3:554/stream1 |
| vCPU | 6 |
| Python | 3.12.3 |
| Platform | Linux-6.8.0-163-generic-aarch64-with-glibc2.39 |
| OpenCV / NumPy | 5.1.0 / 2.5.5 |
| Verifikasi manusia | belum |

## Parameter

| Parameter | Nilai |
|---|---:|
| `duration_s` | 120 |
| `expected_fps` | 15 |
| `reconnect_initial_s` | 0.5 |
| `reconnect_max_s` | 5 |

## 1. Decode 720p vs 1080p

| Kunci | Status | Sumber | Target | Frame | Median (ms) | p95 (ms) | CPU % vCPU | CPU % 1 core | RSS puncak (MB) | ΔRSS (MB) | Throughput (fps) |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| — | dilewati | — | — | — | — | — | — | — | — | — | — |

## 2. Detektor wajah (G-1)

| Kandidat | Status | model_version | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Wajah total |
|---|---|---|---:|---:|---:|---:|---:|---:|
| — | dilewati | — | — | — | — | — | — | — |

## 3. Pengenal wajah (G-2)

Latensi diukur per panggilan `embed` untuk batch crop (default 3 crop).

| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Dimensi embedding |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| — | dilewati | — | — | — | — | — | — | — | — |

## 4. PAD pasif (G-3)

| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Skor rata-rata |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| — | dilewati | — | — | — | — | — | — | — | — |

## 5. Mode `rtsp-soak`

Status ambang SSOT §4.3: **LULUS ambang**.

| Metrik | Nilai | Ambang lulus |
|---|---:|---:|
| Durasi | 120 s | 3600 s untuk uji sekolah |
| FPS yang diharapkan | 15 | — |
| Frame diterima | 1793 | — |
| Frame diharapkan | 1800 | — |
| Frame hilang | 7 (0.389%) | ≤ 2% |
| Jumlah putus | 0 | ≤ 1 |
| Waktu pulih maksimum | 0 s | ≤ 10 s |
| Rata-rata waktu pulih | — s | — |
| Putus belum pulih | 0 | 0 |
| Kegagalan koneksi/retry | 0 | — |

Putus dihitung saat stream yang sudah mengalir gagal dibaca. Waktu pulih diukur dari frame baik terakhir sebelum putus sampai frame pertama setelah tersambung kembali (konservatif).

## Peringatan

- Tidak ada peringatan.

## Catatan gerbang dan batasan

- **G-1 detektor**: recall wajah ≥ 80 px ≥ 98% pada rekaman uji dan CPU pipeline ≤ 50% vCPU VM. Benchmark ini mengukur latensi/CPU/RAM; recall berlabel dihitung dari data uji berlabel.
- **G-2 pengenal**: 3 crop + PAD ≤ 1,5 s/siswa dan FRR ≤ 5% pada FMR < 1%. Benchmark ini mengukur latensi batch 3 crop; FRR/FMR memerlukan data berlabel dan kalibrasi.
- **G-3 PAD**: APCER ≤ 5% dan BPCER ≤ 5% pada ≥ 40 serangan + data asli. Benchmark ini mengukur latensi/CPU/RAM; akurasi serangan tidak diukur di sini.
- Keputusan G-1..G-3 **hanya** memakai laporan PC TU (`label: pc-tu`) yang dijalankan di `vm-node-x1`; laporan `internal` bukan pengganti.
- Hasil uji internal L1/L2 tidak boleh diklaim sebagai akurasi atau latensi final sekolah (SSOT §15.1).
- Semua citra hanya di RAM; laporan ini tidak memuat citra wajah, kredensial RTSP, nama siswa/guru, atau data pribadi. Kredensial sumber telah disanitasi.

## Verifikasi manusia

Belum — isi setelah operator memeriksa mesin, perintah, dan laporan.
