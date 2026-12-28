# Alat bantu

Tujuan: menampung alat pengembangan, benchmark, kalibrasi, PQT, dan simulator.

Pemilik: SC dan ST sesuai subfolder. ID tugas terkait: SC-01, SC-12, SC-13, SC-16, ST-12.
Rujukan: SSOT §7, §15.1.

Subfolder:

- `benchmark/` — benchmark pipeline (SC-01).
- `pqt/` — logika PQT (SC-13); lihat `tools/pqt/README.md`.
- `calibrate/` — kalibrasi ambang (SC-12); lihat `tools/calibrate/README.md`.
- `face_trial/` — uji wajah satu orang tanpa menyimpan gambar; lihat
  `tools/face_trial/README.md`.
- `volunteer_trial/` — uji relawan: rekaman terenkripsi, label, dan laporan akurasi; lihat
  `tools/volunteer_trial/README.md`.
- `field_accuracy/` — laporan akurasi lapangan C500 (SC-16); lihat
  `tools/field_accuracy/README.md`.
- `lab/` — relay MediaMTX lab L1/L2 (J-06); lihat `tools/lab/README.md`.
- `sc02/` — validasi label/serangan dan perekaman terenkripsi SC-02; lihat
  `tools/sc02/README.md` dan `docs/sc02/README.md`.
- `models/` — registri dan pengunduh model ONNX (SC-17); lihat
  `tools/models/README.md`.
- `sim/` — simulator node dan RTSP (ST-12).

`tools/calibrate/` (SC-12), `tools/pqt/` (SC-13), `tools/field_accuracy/`
(SC-16), `tools/benchmark/` (SC-01), `tools/lab/` (J-06), `tools/sc02/`
(SC-02), dan `tools/models/` (SC-17) sudah berisi implementasi. `tools/sim/`
masih kerangka. Rekaman wajah dan video mentah tidak boleh di-commit.
