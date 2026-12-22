# Laporan Benchmark Pipeline (SC-01)

> **Label: internal.** Hasil pengukuran internal/laptop, **bukan laporan PC TU**. Jangan dipakai untuk keputusan G-1, G-2, atau G-3.

## Metadata

| Kunci | Nilai |
|---|---|
| Tanggal (WIB) | 2026-12-22 |
| Dibuat | 2026-12-22T08:32:39+00:00 |
| Label | `internal` |
| Mesin | vm-laptop |
| Mode | `full` |
| Sumber | `rtsp` — rtsp://172.20.10.3:554/stream1 |
| vCPU | 6 |
| Python | 3.12.3 |
| Platform | Linux-6.8.0-163-generic-aarch64-with-glibc2.39 |
| OpenCV / NumPy | 5.1.0 / 2.5.5 |
| Verifikasi manusia | belum |

## Parameter

| Parameter | Nilai |
|---|---:|
| `proc_width` | 1280 |
| `proc_height` | 720 |
| `proc_fps` | 12 |
| `decode_frames` | 120 |
| `model_frames` | 30 |
| `model_iterations` | 30 |
| `warmup` | 3 |
| `batch_crops` | 3 |
| `max_crops` | 30 |

## 1. Decode 720p vs 1080p

| Kunci | Status | Sumber | Target | Frame | Median (ms) | p95 (ms) | CPU % vCPU | CPU % 1 core | RSS puncak (MB) | ΔRSS (MB) | Throughput (fps) |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 720p | ok | rtsp://172.20.10.3:554/stream1 | 1280×720 | 120 | 64.528 | 109.722 | 12.728 | 76.367 | 114.836 | 10.902 | 18.452 |
| 1080p | ok | rtsp://172.20.10.3:554/stream1 | 1920×1080 | 120 | 60.194 | 103.986 | 3.318 | 19.91 | 131.727 | 1.691 | 18.601 |

## 2. Detektor wajah (G-1)

| Kandidat | Status | model_version | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Wajah total |
|---|---|---|---:|---:|---:|---:|---:|---:|
| yunet | skipped: model_path tidak diberikan | — | — | — | — | — | — | — |
| scrfd-500m | skipped: model_path tidak diberikan | — | — | — | — | — | — | — |

## 3. Pengenal wajah (G-2)

Latensi diukur per panggilan `embed` untuk batch crop (default 3 crop).

| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Dimensi embedding |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| sface-w600k | skipped: model_path tidak diberikan | — | — | — | — | — | — | — | — |
| mobilefacenet-w600k | skipped: model_path tidak diberikan | — | — | — | — | — | — | — | — |
| iresnet50-w600k | skipped: model_path tidak diberikan | — | — | — | — | — | — | — | — |

## 4. PAD pasif (G-3)

| Kandidat | Status | model_version | Batch crop | Panggilan | Median (ms) | p95 (ms) | CPU % vCPU | RSS puncak (MB) | Skor rata-rata |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| minifasnet | skipped: model_path tidak diberikan | — | — | — | — | — | — | — | — |

## 5. Mode `rtsp-soak`

Mode ini tidak dijalankan pada laporan ini.

## Peringatan

- Decode 720p dan 1080p memakai sumber yang sama; selisih mencakup resize/pemrosesan, bukan perbandingan stream kamera.
- Tidak ada path model yang diberikan; workload detektor, pengenal, dan PAD dilewati.

## Catatan gerbang dan batasan

- **G-1 detektor**: recall wajah ≥ 80 px ≥ 98% pada rekaman uji dan CPU pipeline ≤ 50% vCPU VM. Benchmark ini mengukur latensi/CPU/RAM; recall berlabel dihitung dari data uji berlabel.
- **G-2 pengenal**: 3 crop + PAD ≤ 1,5 s/siswa dan FRR ≤ 5% pada FMR < 1%. Benchmark ini mengukur latensi batch 3 crop; FRR/FMR memerlukan data berlabel dan kalibrasi.
- **G-3 PAD**: APCER ≤ 5% dan BPCER ≤ 5% pada ≥ 40 serangan + data asli. Benchmark ini mengukur latensi/CPU/RAM; akurasi serangan tidak diukur di sini.
- Keputusan G-1..G-3 **hanya** memakai laporan PC TU (`label: pc-tu`) yang dijalankan di `vm-node-x1`; laporan `internal` bukan pengganti.
- Hasil uji internal L1/L2 tidak boleh diklaim sebagai akurasi atau latensi final sekolah (SSOT §15.1).
- Semua citra hanya di RAM; laporan ini tidak memuat citra wajah, kredensial RTSP, nama siswa/guru, atau data pribadi. Kredensial sumber telah disanitasi.

## Verifikasi manusia

Belum — isi setelah operator memeriksa mesin, perintah, dan laporan.
