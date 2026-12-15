# ClassGate — TASKS

Rujukan: `SSOT.md` v1.3.0. Satu tugas = satu kartu Trello = satu cabang = satu PR (boleh beberapa PR kecil untuk tugas L, beri akhiran `a`, `b`).

## Cara membaca

- **ID**: `J-` bersama, `SC-` Sistem Cerdas (Hersanda), `ST-` Sistem Terdistribusi (Rahman), `RPL-` Rekayasa Perangkat Lunak (Renaldy).
- **Validator**: lab yang wajib menyetujui PR (sesuai `CODEOWNERS`). "Semua" = 3 orang.
- **Ukuran**: S ≤ 0,5 hari, M ≈ 1–2 hari, L ≈ 3–4 hari (pecah menjadi beberapa PR).
- **Uji**: kasus uji C500 (SSOT §14.2) yang harus dapat dijalankan setelah tugas selesai.
- **Prioritas**: Must / Should / Could (mengikuti C200.01).
- Tugas boleh dimulai bila semua tugas di kolom "Bergantung" sudah `Done`, **atau** antarmuka palsu (fake) yang dibutuhkan sudah ada di `develop`.

## Milestone (usulan — sesuaikan dengan kalender pembimbing, IT-10)

| Milestone | Tanggal | Hasil yang bisa didemokan | Syarat masuk `main` |
|---|---|---|---|
| **M0 Fondasi & kontrak** | 15–17 Des 2026 | Repo terlindungi, CI jalan, kontrak v1 dibekukan, permintaan ke mitra terkirim, Tapo C100 dibeli | J-00 s.d. J-03 selesai |
| **M1 Walking skeleton** | 18–23 Des 2026 | Event palsu dari node simulasi masuk hub, status sesi tampil di layar guru; pintu tiruan + uji L1 webcam laptop | `make e2e-skeleton` lulus; J-06 selesai |
| **M2 Pipeline nyata + inti hub** | 24–31 Des 2026 (libur sekolah) | Rekaman pintu tiruan (L2) → event `DETECTED` → status HADIR/TERLAMBAT → verifikasi sesi → izin; laporan akurasi internal | TC-05, 06, 07, 19–22 lulus; SC-19 selesai |
| **M3 Analitik, notifikasi, uji teknis** | 1–6 Jan 2027 | AIG, PNC (SHADOW), ESS, portal, laporan; uji offline/beban/keamanan | TC-08–18, 23–29, 34–41 lulus dengan data simulasi |
| **M4 Lapangan** | 7–14 Jan 2027 | Kamera Wi-Fi lulus uji penerimaan, PQT lulus, model terkunci, enrolmen siswa ber-consent, pilot berjalan | Uji Wi-Fi + PQT lulus; TC-03, 04, 27, 33 |
| **M5 C500 & serah terima** | setelah pilot ≥ 1 minggu | UAT, SUS, laporan C500, runbook Admin TI | TC-30, 31, 42; T1–T6 terukur |

Pekerjaan di sekolah yang **bisa** dimajukan ke M0–M1 bila mitra memberi akses: pembuatan `vm-node-x1` (ST-01), benchmark di PC TU (SC-01), survei sinyal Wi-Fi di pintu kelas (ST-09), pembagian formulir consent (RPL-16).

## Ringkasan beban

| Lab | Must | Should | Could | Total |
|---|---|---|---|---|
| Bersama (J) | 7 | 0 | 0 | 7 |
| SC | 17 | 2 | 0 | 19 |
| ST | 18 | 1 | 0 | 19 |
| RPL | 17 | 2 | 0 | 19 |

RPL-12 memuat satu bagian Could (permintaan koreksi P-02); dikerjakan terakhir bila waktu tersisa.

## Graf dependensi utama

```
J-01 kontrak ─┬─► SC-03..SC-10 (pipeline visi, pakai fake Emitter/TemplateStore)
              ├─► ST-03 shared crypto ─► ST-04 EventStore ─► ST-05 Sync ─► ST-06 Ingest ─┐
              └─► RPL-01 hub ─► RPL-02 DB ─► RPL-05 Scheduler ─► RPL-06 Deriver ◄────────┘
                                                      └─► RPL-07 Verifikasi ─► RPL-10 AIG ─► RPL-11 PNC ─► ST-13 Dispatcher
J-06 pintu tiruan ─► SC-02 rekaman L2 ─► SC-19 akurasi internal ─┐
ST-01 VM node ─► SC-01 benchmark di PC TU ───────────────────────┴─► SC-17 kunci model ─► SC-11 enrolmen siswa (butuh consent IT-14)
ST-09 kamera + SC-13 PQT ─► SC-12 kalibrasi ─► M4 pilot
```

---

## Bersama (J)

### J-00 Siapkan repositori, perlindungan cabang, dan Trello
- **Pemilik**: pemilik repo (buat repo publik, undang kolaborator, ruleset, secret scanning) + RPL (Renaldy: isi awal repo, Trello) · **Validator**: Semua · **Ukuran**: S · **Milestone**: M0 · **Prioritas**: Must
- **Hasil**: repo publik `classgate` dengan `SSOT.md`, `TASKS.md`, `AGENTS.md`, `CLAUDE.md` (salinan `AGENTS.md`), `.github/CODEOWNERS`, `.github/pull_request_template.md`, `.gitignore` (§17 SSOT), `.env.example`; cabang `main` + `develop` terlindungi (SSOT §16.1); papan Trello dengan list, label, Power-Up GitHub; seluruh kartu dari dokumen ini.
- **Kriteria terima**:
  - [ ] Push langsung ke `main`/`develop` ditolak, diuji dengan akun anggota lain **dan** akun pemilik repo (bypass list kosong).
  - [ ] Secret scanning + push protection aktif: commit berisi token uji palsu ditolak.
  - [ ] PR yang menyentuh `contracts/` meminta review 3 orang secara otomatis.
  - [ ] Setiap ID tugas di dokumen ini punya kartu Trello.

### J-01 Kontrak v1 (dibekukan di akhir M0)
- **Pemilik**: ST (event, sync, config) + SC (`interfaces.py` bagian visi) + RPL (enum, `hub.openapi.json` awal) · **Validator**: Semua · **Ukuran**: M · **Milestone**: M0 · **Prioritas**: Must
- **Hasil**: `contracts/enums.yaml`, `event.schema.json`, `config.schema.json`, `sync.openapi.yaml`, `led.md`, `node/classgate_node/interfaces.py`, `contracts/fixtures/hash_vectors.json`.
- **Kriteria terima**:
  - [ ] Isi sama persis dengan SSOT §8 (enum, medan, kode status HTTP).
  - [ ] Skema JSON lolos validator `check-jsonschema`; 3 contoh valid + 3 contoh tidak valid per jenis event di `contracts/fixtures/events/`.
  - [ ] Tag `contracts-v1` dibuat setelah merge.

### J-02 CI, Makefile, dan standar kode
- **Pemilik**: RPL · **Validator**: ST · **Ukuran**: M · **Milestone**: M0 · **Prioritas**: Must
- **Hasil**: `.github/workflows/ci.yml` (Python 3.12: `uv sync`, `ruff check`, `ruff format --check`, `mypy shared`, `pytest --cov`, validasi `contracts/`, `gitleaks`), `Makefile` (`setup`, `check`, `test`, `e2e-skeleton`, `demo-*`), `pyproject.toml` untuk `shared`, `node`, `hub`, `pre-commit`.
- **Kriteria terima**:
  - [ ] CI berjalan pada setiap PR ke `develop`/`main` dan menjadi status wajib.
  - [ ] `make check` lokal = CI.
  - [ ] Commit berisi string mirip kunci rahasia gagal di CI.

### J-03 Data fiktif dan skenario emas
- **Pemilik**: RPL + SC · **Validator**: ST · **Ukuran**: M · **Milestone**: M0 · **Prioritas**: Must
- **Hasil**: `contracts/fixtures/`: roster 32 siswa fiktif kelas X-1 (nama, NISN buatan, wali, nomor WA `+62800000xxxx`), guru, jadwal 1 minggu (5 sesi/hari, dengan `reset_sebelum`), CSV impor, dan **rangkaian event emas** untuk skenario TC-19, 20, 21, 22, 23, SESSION_GAP, SPOT_MISMATCH, izin menunggu, ESS 4 minggu (0,105 → 0,2085).
- **Kriteria terima**:
  - [ ] Setiap skenario punya berkas `expected.json` (status akhir per siswa per sesi, keputusan PNC, level ESS).
  - [ ] Tidak ada data orang nyata.

### J-04 Walking skeleton end-to-end
- **Pemilik**: ST (node sim → ingest) + RPL (deriver minimal → layar) · **Validator**: SC · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must
- **Bergantung**: ST-05, ST-06, RPL-05, RPL-07 (versi minimal)
- **Hasil**: `make e2e-skeleton`: hub (Docker Compose) + 1 node yang menjalankan `FakeFrameSource` + `FakeRecognizer` memutar skenario emas, event tersinkron, layar G-02 menampilkan angka benar.
- **Kriteria terima**:
  - [ ] Berjalan di laptop mana pun dengan satu perintah.
  - [ ] Uji e2e di `tests/e2e/test_skeleton.py` hijau di CI.

### J-05 Rilis milestone ke `main`
- **Pemilik**: RPL · **Validator**: Semua · **Ukuran**: S per milestone · **Milestone**: M0–M5 · **Prioritas**: Must
- **Hasil**: PR `develop → main` per milestone dengan daftar tugas, hasil uji, GIF/video demo, tag `v0.<M>.0`.

### J-06 Lab uji internal: kamera asli lebih awal + pintu tiruan (SSOT §15.1)
- **Pemilik**: ST (kamera, jaringan, MediaMTX) + SC (geometri, gate line) · **Validator**: SC / ST silang · **Ukuran**: M · **Milestone**: M0 (beli) – M1 (siap) · **Prioritas**: Must
- **Hasil**:
  - Tapo C100 yang **sama** dengan yang akan dipasang di sekolah (sudah dibeli 15-12-2026), disetel sesuai pengerasan SSOT §4.3, tersambung Wi-Fi kampus/rumah.
  - Pintu tiruan: kamera ±2,2 m, menunduk 15–20°, jalur jalan 1,5–3 m, gate line ditandai lakban; foto tata letak (tanpa wajah) di `docs/lab/pintu-tiruan.md`.
  - `make lab-up`: MediaMTX me-relay webcam laptop (L1) atau kamera C100 (L2) menjadi satu URL RTSP, agar node tidak membedakan sumber.
  - VM "tiruan PC TU" di laptop: Ubuntu 24.04, 6 vCPU, 8 GB, memakai skrip ST-01 yang sama.
- **Kriteria terima**:
  - [ ] Node di VM laptop membaca kamera C100 lewat Wi-Fi 60 menit; jumlah putus dan frame hilang tercatat.
  - [ ] Mematikan AP 2 menit → HealthMonitor DOWN, node pulih sendiri setelah AP hidup.
  - [ ] Ganti sumber webcam ↔ C100 hanya dengan mengubah `.env`.

---

## Sistem Cerdas (SC) — Hersanda

### SC-01 Harness benchmark di `vm-node-x1`
- **Validator**: ST · **Ukuran**: M · **Milestone**: M1 (VM laptop) / M1–M4 (PC TU, saat akses ada) · **Prioritas**: Must · **Bergantung**: J-06, SC-02; ST-01 untuk run PC TU
- **Hasil**: `tools/benchmark/` yang mengukur decode RTSP 720p vs 1080p, YuNet vs SCRFD-500M, 3 kandidat pengenal, PAD (ms median/p95, % CPU per vCPU, RAM), plus mode `rtsp-soak` (putus, waktu pulih, % frame hilang) untuk uji penerimaan Wi-Fi; keluaran `reports/benchmark-<tanggal>-<mesin>.json` + ringkasan Markdown.
- **Kriteria terima**:
  - [ ] Dapat dijalankan dari berkas video dan dari URL RTSP.
  - [ ] Laporan VM laptop (label "internal") dan laporan PC TU asli di-commit terpisah (tanpa citra). Keputusan G-1..G-3 hanya memakai laporan PC TU.
- **Uji**: masukan G-1, G-2, G-3.

### SC-02 Rekaman pintu tiruan (L2) dan label kebenaran
- **Validator**: ST · **Ukuran**: L · **Milestone**: M1–M2 · **Prioritas**: Must · **Bergantung**: J-06
- **Hasil**:
  - Formulir `docs/templates/persetujuan-relawan.md` (SSOT §17).
  - Rekaman dari kamera C100 di pintu tiruan: ≥ 15 orang dewasa (tim + relawan), masing-masing ≥ 10 lintasan masuk + 3 keluar; variasi pagi/siang, jalan cepat, berdua, menunduk, kacamata/masker, membawa tas.
  - ≥ 40 serangan foto cetak/layar HP terhadap wajah anggota tim.
  - `labels.csv` (waktu, identitas pseudonim `R01..R15`, arah, terdaftar ya/tidak). **Video disimpan terenkripsi di luar Git**; repo hanya memuat `labels.csv` dan skrip.
- **Kriteria terima**:
  - [ ] Setiap relawan punya formulir persetujuan bertanda tangan (disimpan di luar Git).
  - [ ] ±1/3 relawan ditandai "tidak terdaftar" untuk uji kumpulan terbuka.
  - [ ] Format label didokumentasikan; dipakai SC-01, SC-12, SC-19.

### SC-03 FrameSource
- **Validator**: ST · **Ukuran**: S · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: J-01
- **Hasil**: `vision/source.py` untuk RTSP (FFmpeg, TCP), berkas video, webcam; resize ke `proc_width×proc_height`; batasi ke `proc_fps`; sambung ulang dengan backoff; `dropped_before` terisi.
- **Kriteria terima**:
  - [ ] Stream diputus 10 s lalu hidup lagi → sumber pulih tanpa restart proses.
  - [ ] `healthy()` false bila tidak ada frame 5 s.

### SC-04 MotionGate dan masker ROI
- **Validator**: ST · **Ukuran**: S · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-03
- **Hasil**: `vision/motion.py`; frame tanpa gerakan di ROI dilewati; masker privasi diterapkan sebelum deteksi.
- **Kriteria terima**:
  - [ ] Pada rekaman koridor kosong, ≥ 80% frame dilewati.
  - [ ] Wajah di area masker tidak pernah dideteksi.

### SC-05 FaceDetector
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: J-01
- **Hasil**: `vision/detector.py` dengan implementasi YuNet dan SCRFD-500M di balik `FaceDetector`; pemilihan lewat parameter.
- **Kriteria terima**:
  - [ ] Uji unit dengan gambar sintetis/publik berlisensi bebas (bukan foto siswa).
  - [ ] Recall wajah ≥ 80 px ≥ 98% pada data SC-02.

### SC-06 Tracker dan GateLine
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-05
- **Hasil**: `vision/tracker.py` (ByteTrack di-vendor dengan lisensi), GateLine dengan histeresis `gate_hysteresis_px` dan arah dari profil penempatan.
- **Kriteria terima**:
  - [ ] Data SC-02: 0 lintasan keluar dihitung masuk (TC-04); ID tidak tertukar pada skenario berdua.
- **Uji**: TC-04.

### SC-07 QualityGate dan pemilihan k terbaik
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-06
- **Hasil**: `vision/quality.py`: lebar wajah, yaw/pitch dari 5 landmark, varians Laplacian, skor = lebar × ketajaman × frontalitas; simpan ≤ `max_crops_per_track` crop di RAM.
- **Kriteria terima**:
  - [ ] Skenario menunduk menghasilkan crop layak < `n_min` → T1.
  - [ ] Uji memastikan crop tidak pernah ditulis ke disk (patch `cv2.imwrite`/`open` dalam uji, INV-01).

### SC-08 Embedder dan Matcher
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-07, ST-04 (TemplateStore, atau fake)
- **Hasil**: `vision/recognize.py`: alignment 5 titik ke 112×112, embedding per crop, rata-rata + normalisasi L2, 1:N terhadap roster sesi aktif (maks skor dari k template per siswa), aturan `tau_match` + `delta_margin`; tiga implementasi `Recognizer` sesuai kandidat G-2.
- **Kriteria terima**:
  - [ ] Hasil identik antar-proses untuk masukan sama (deterministik).
  - [ ] Waktu 3 crop ≤ 1,5 s termasuk PAD di `vm-node-x1` (dibuktikan laporan SC-01).

### SC-09 PAD pasif
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-07
- **Hasil**: `vision/pad.py` (MiniFASNet ONNX atau setara) di balik `PresentationAttackDetector`; catatan lisensi di `docs/adr/`.
- **Kriteria terima**:
  - [ ] APCER dan BPCER dihitung pada data SC-02 dan masuk laporan G-3.

### SC-10 TrackDecider dan runner pipeline visi
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-04..SC-09, ST-04 (Emitter), ST-10 (Indicator, atau fake)
- **Hasil**: `vision/decide.py` + `vision/pipeline.py`: keputusan per lintasan sesuai SSOT §9.1, panggil `Emitter.emit()` dan `Indicator.show()`, `UNMATCHED_COUNT` diringkas per 5 menit, crop dihapus setelah keputusan, batas `decision_timeout_s`.
- **Kriteria terima**:
  - [ ] Memutar data SC-02 menghasilkan event yang cocok dengan `labels.csv` (laporan ketepatan per lintasan).
  - [ ] Tamu/guru tak terdaftar → hanya `UNMATCHED_COUNT`, tanpa lampu (TC-24).
- **Uji**: TC-03 (data rekaman), TC-24, TC-27.

### SC-11 Mode enrolmen 3 pose
- **Validator**: ST · **Ukuran**: M · **Milestone**: M3 (alat) / M4 (siswa) · **Prioritas**: Must · **Bergantung**: SC-08, SC-09, ST-04, ST-05 (perintah `ENROLL_START`)
- **Hasil**: `enroll/`: saat perintah `ENROLL_START`, node menangkap frontal + yaw ±15° dari kamera pintu, tiap pose lolos QualityGate + PAD, simpan lewat `TemplateStore.put()`, kirim `ENROLLED`. Tolak bila consent tidak AKTIF (hub tidak mengirim perintah; node tetap memeriksa `opt_in` roster).
- **Kriteria terima**:
  - [ ] Siswa opt-out ditolak (TC-02).
  - [ ] Setelah enrolmen, disk node tidak memuat berkas gambar (TC-36).
- **Uji**: TC-02, TC-36.

### SC-12 Kalibrasi ambang dan laporan akurasi
- **Validator**: ST · **Ukuran**: M · **Milestone**: M4 · **Prioritas**: Must · **Bergantung**: SC-10, SC-13
- **Hasil**: `tools/calibrate/`: skor asli vs impostor, `tau_match` dengan FMR < 1%, `delta_margin`, `tau_pad` (APCER ≤ 5%, BPCER minimum), aturan tiga untuk batas atas FMR; laporan `docs/c500/akurasi.md`.
- **Kriteria terima**:
  - [ ] Nilai baru diusulkan lewat PR yang mengubah `parameter_sistem` awal + catatan audit.
- **Uji**: TC-33.

### SC-13 Logika PQT dan profil penempatan
- **Validator**: ST (deteksi pergeseran) + RPL (UI) · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: SC-10
- **Hasil**: `tools/pqt/` + perintah `PQT_START/STOP` di node: penghitung skenario S1–S7, metrik (capture rate, lebar wajah p10, salah identitas, APCER/BPCER), pembuatan profil YAML (ROI, gate line, arah, masker, `ref_hash` gambar tepi untuk deteksi MOVED). Profil dikirim ke hub untuk dikunci (layar A-02, RPL-14).
- **Kriteria terima**:
  - [ ] Tombol "Kunci Profil" hanya aktif bila S1, S2, S7 lulus dan 0 salah identitas (diuji dengan data SC-02).

### SC-14 ESS job mingguan
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Should · **Bergantung**: RPL-02, RPL-06, J-03
- **Hasil**: `hub/classgate_hub/ess/`: hitung `N_efektif`, `Y_t`, EWMA, level, buka/tahan/tutup Kartu Dukungan, hapus akhir semester (SSOT §9.7).
- **Kriteria terima**:
  - [ ] Skenario emas 4 minggu sama sampai 3 desimal (TC-14); minggu `N_efektif = 6` tidak berubah (TC-15).
- **Uji**: TC-14, TC-15.

### SC-15 Review makna event pada StatusDeriver dan AIG
- **Validator**: – (SC adalah validator wajib untuk RPL-06, RPL-07, RPL-10) · **Ukuran**: S berulang · **Milestone**: M2–M3 · **Prioritas**: Must
- **Hasil**: review PR dan tambahan kasus uji tepi dari sisi visi (lintasan ganda, `PAD_REJECT` lalu `DETECTED`, `clock_suspect`).

### SC-16 Laporan akurasi lapangan C500
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M5 · **Prioritas**: Must · **Bergantung**: M4
- **Hasil**: capture rate harian, proporsi T1, FRR estimasi dari koreksi guru, insiden PAD; bab akurasi C500.
- **Uji**: TC-03, TC-33 (lapangan).

### SC-17 Kunci model (G-2) dan registri model
- **Validator**: Semua · **Ukuran**: S · **Milestone**: M2 (sementara, dari L2) / M4 (final, dari PC TU) · **Prioritas**: Must · **Bergantung**: SC-01, SC-08, SC-09, SC-19
- **Hasil**: ADR "Pemilihan model" (G-1, G-2, G-3 dengan angka), `models/manifest.yaml` (nama, versi, sha256, lisensi, sumber unduh); model tidak di-commit bila lisensi melarang redistribusi (diunduh oleh `make models`).
- **Kriteria terima**:
  - [ ] Setelah merge, `model_version` tidak berubah sampai C500 kecuali lewat ADR baru (karena perlu enrolmen ulang).

### SC-18 Alat pantau akurasi harian (Should)
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M4 · **Prioritas**: Should
- **Hasil**: ringkasan harian di konsol Admin (capture rate, T1, UNMATCHED, PAD_REJECT) dari event, tanpa citra.

### SC-19 Laporan akurasi internal (L1–L2)
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-02, SC-10
- **Hasil**: `docs/c500/akurasi-internal.md` berlabel "internal, bukan lapangan": capture rate, T1, FRR pada FMR < 1% (dengan jumlah perbandingan impostor dan batas aturan tiga), salah identitas pada orang tak terdaftar, APCER/BPCER PAD, latensi per siswa di VM laptop, dampak Wi-Fi putus; perbandingan 3 kandidat G-2; ambang awal untuk dibawa ke sekolah.
- **Kriteria terima**:
  - [ ] Angka dapat direproduksi dengan satu perintah dari `labels.csv` + rekaman.
  - [ ] Bila latensi VM laptop > 0,75 s/siswa atau FRR > 5%, laporan memuat usulan perbaikan sebelum M4 (resolusi, k crop, model lain).

---

## Sistem Terdistribusi (ST) — Rahman

### ST-01 VM node di PC TU
- **Validator**: SC · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: IT-02, IT-02c
- **Hasil**: `infra/vm/README.md` + skrip `infra/vm/provision-node.sh`: VM Ubuntu Server 24.04 (6 vCPU, 8 GB, 100 GB di SSD SATA), vNIC1 bridged ke `Ethernet` lewat Virtual Network Editor (vNIC2 ke `Lan Local` hanya bila cadangan B2 dipakai), DHCP reservasi untuk VM, `open-vm-tools`, chrony (sinkron waktu host dimatikan), `ufw`, pengguna layanan `classgate`, VMware Autostart Service + Auto Start VM.
- **Kriteria terima**:
  - [ ] PC TU di-restart → VM dan layanan node hidup tanpa login siapa pun.
  - [ ] `chronyc tracking` selisih < 100 ms.

### ST-02 Hub dengan Docker Compose
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: IT-02b
- **Hasil**: `infra/docker-compose.yml` (postgres:16, hub, caddy, cloudflared), `restart: unless-stopped`, healthcheck `/healthz` tiap 30 s, volume data, `.env.example`; runbook pemasangan di server TI atau `vm-hub`.
- **Kriteria terima**:
  - [ ] `docker compose up` dari nol menghasilkan hub sehat dalam ≤ 5 menit.

### ST-03 Paket `shared`: hashing, tanda tangan, kripto, waktu
- **Validator**: SC + RPL · **Ukuran**: M · **Milestone**: M0–M1 · **Prioritas**: Must · **Bergantung**: J-01
- **Hasil**: `shared/classgate_common/` (`hashing.py` JCS + rumus SSOT §8.3, `signing.py` Ed25519, `crypto.py` AES-256-GCM + penyimpanan kunci berkas `0600`, `events.py` model Pydantic amplop + validasi skema, `timeutil.py` WIB).
- **Kriteria terima**:
  - [ ] Lulus `hash_vectors.json`; mypy strict; cakupan ≥ 90%.

### ST-04 EventStore, Outbox, TemplateStore, Emitter
- **Validator**: SC · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: ST-03
- **Hasil**: `store/`: SQLite WAL 7 tabel (SSOT §10.2), `seq` tanpa celah dalam transaksi, `prev_hash`, tanda tangan, `checkpoint`, retensi 30 hari; `TemplateStore` terenkripsi; `Emitter` sesuai `interfaces.py`; fake untuk dipakai SC.
- **Kriteria terima**:
  - [ ] Proses dibunuh di tengah penulisan 1.000 event → setelah hidup lagi rantai tetap valid dan tanpa celah.

### ST-05 SyncClient dan ConfigSync
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: ST-04, J-01
- **Hasil**: `sync/`: dorong batch ≤ 200 tiap 10 s, tangani 200/409/422, backoff s.d. 300 s; tarik config tiap 60 s (304), terapkan atomik, kirim `CONFIG_APPLIED`, jalankan perintah dan `ack`; sematkan sidik jari sertifikat hub.
- **Kriteria terima**:
  - [ ] Hub dimatikan 1 jam saat node menulis event → setelah hidup, semua terkirim tanpa duplikat (TC-07 versi lokal).
- **Uji**: TC-07, TC-34.

### ST-06 Ingest dan ChainVerifier di hub
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: ST-03, RPL-02
- **Hasil**: `hub/classgate_hub/ingest/`: endpoint `/sync/events` dan `/nodes/{id}/config` sesuai kontrak, verifikasi tanda tangan, urutan, `prev_hash`, karantina + tiket `INTEGRITAS`, `ON CONFLICT DO NOTHING`, pemicu StatusDeriver setelah insert.
- **Kriteria terima**:
  - [ ] Satu baris event diubah sebelum kirim → batch dikarantina dan tiket terbit (TC-08).
- **Uji**: TC-07, TC-08.

### ST-07 Registrasi node dan identitas kunci
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: ST-03
- **Hasil**: `classgate-node init` membuat pasangan kunci Ed25519 + kunci AES; menampilkan kunci publik untuk didaftarkan Admin TI (`POST /admin/nodes`); penandatanganan permintaan `GET config`.

### ST-08 HealthMonitor dan cakupan sesi
- **Validator**: SC · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: SC-03, SC-13 (`ref_hash`), ST-04
- **Hasil**: `health/`: DOWN (5 s tanpa frame), OCCLUDED (30 s gelap/varians rendah), MOVED (kemiripan tepi vs referensi tiap 60 s), DEGRADED (fps < 8 selama 60 s), `HEARTBEAT` per 60 s dengan `skew_ms`; di hub: perhitungan `cakupan` per sesi (SSOT §13) dan tiket `PERANGKAT`.
- **Kriteria terima**:
  - [ ] Lensa ditutup → OCCLUDED ≤ 60 s; kamera digeser 15° → MOVED ≤ 120 s (TC-16).
- **Uji**: TC-16.

### ST-09 Kamera Wi-Fi di sekolah: survei, uji penerimaan, pengerasan
- **Validator**: SC · **Ukuran**: M · **Milestone**: M1 (survei sinyal) / M4 (pasang + uji penerimaan) · **Prioritas**: Must · **Bergantung**: J-06, IT-12
- **Hasil**:
  - ADR "Kamera Tapo C100 Wi-Fi" (keputusan 14-12-2026, risiko yang diterima mitra, jalur cadangan A/B1/B2/C).
  - Survei: kekuatan sinyal 2,4 GHz di posisi kamera (HP dengan aplikasi analisis Wi-Fi), cek *client isolation* dengan laptop di pintu → `ping` ke VM.
  - Pemasangan: IP reservasi, pengerasan sesuai SSOT §4.3 (tanpa microSD, cloud/notifikasi mati, sandi kuat, update otomatis mati).
  - `docs/runbooks/kamera.md` termasuk cara ganti ke jalur cadangan.
- **Kriteria terima**:
  - [ ] Semua baris tabel uji penerimaan Wi-Fi SSOT §4.3 lulus, diukur pada jam pelajaran (memakai mode `rtsp-soak` SC-01).
  - [ ] Bila gagal: jalur cadangan dipilih lewat ADR dan uji diulang sampai lulus sebelum PQT.

### ST-10 IndicatorDriver dan firmware ESP32
- **Validator**: SC · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Should · **Bergantung**: J-01, IT-15
- **Hasil**: `indicator/` (POST `/led`, batas 300 ms, tidak pernah melempar galat, fake untuk uji) + `firmware/esp32-indicator/` (PlatformIO, token, `/health`, Wi-Fi reconnect).
- **Kriteria terima**:
  - [ ] ESP32 dicabut → pipeline tetap jalan, metrik galat LED naik, tidak ada penurunan fps.

### ST-11 FallbackAPI (verifikasi lokal)
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-04, RPL-07 (logika verifikasi dipakai ulang lewat `shared`)
- **Hasil**: `fallback/` di port 8443 (TLS, login guru memakai hash sandi yang disinkronkan untuk peran guru saja), layar G-03 sederhana, event `LOCAL_VERIFY`, sinkron segera.
- **Kriteria terima**:
  - [ ] Hub dimatikan, guru verifikasi lewat node, hub hidup → sesi berstatus terverifikasi dan PNC tetap HOLD sampai data masuk.

### ST-12 Simulator node dan RTSP
- **Validator**: SC · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: ST-03
- **Hasil**: `tools/sim/node_sim.py` (N node bertanda tangan sah memutar skenario emas atau acak), `tools/sim/rtsp_sim/` (MediaMTX + ffmpeg memutar video menjadi RTSP).
- **Kriteria terima**:
  - [ ] 30 node simulasi terdaftar dan sinkron ke hub lokal.
- **Uji**: TC-29, TC-40.

### ST-13 Dispatcher WhatsApp dan webhook
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: RPL-11, IT-06
- **Hasil**: `hub/classgate_hub/dispatcher/`: baca `notifikasi_outbox` RELEASE, mode `SHADOW` bawaan (status SHADOW, 0 panggilan API), mode kirim ke Graph API templat `classgate_alfa_v1`, ulang 1/5/15 menit, webhook `GET` (tantangan) dan `POST` (verifikasi `X-Hub-Signature-256`) memperbarui `status_kirim`.
- **Kriteria terima**:
  - [ ] Mode SHADOW: 0 permintaan keluar (diuji dengan mock HTTP) (TC-26).
  - [ ] Webhook dengan tanda tangan salah ditolak 401.
- **Uji**: TC-26, bagian TC-12/13.

### ST-14 Cloudflare Tunnel dan daftar rute Caddy
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-02, IT-03, IT-16
- **Hasil**: named tunnel, `infra/cloudflared/config.yml` (rute SSOT §12.3, terakhir 404), `Caddyfile` dengan daftar sama + pembatasan laju login portal.
- **Kriteria terima**:
  - [ ] Dari internet: `/portal/*` dapat dibuka; `/`, `/api/v1/sesi/aktif`, `/admin` ditolak (TC-25).
- **Uji**: TC-25.

### ST-15 Cadangan dan pemulihan
- **Validator**: RPL · **Ukuran**: S · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-02
- **Hasil**: `infra/backup/` pg_dump harian 16.00 + berkas lampiran, rotasi 14 harian/8 mingguan, skrip pemulihan, runbook.
- **Kriteria terima**:
  - [ ] Latihan pulih ke kontainer bersih ≤ 2 jam (TC-35).
- **Uji**: TC-35.

### ST-16 Pengerasan keamanan
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-02, RPL-02
- **Hasil**: CA internal Caddy + distribusi sidik jari ke node, `ufw` node/hub sesuai SSOT §12.1, trigger append-only + rantai hash `log_audit` bersama RPL, peran DB `retensi` terpisah, `gitleaks` di CI, cek TLS ≥ 1.2.
- **Kriteria terima**:
  - [ ] UPDATE langsung ke `event_node`/`log_audit` ditolak; pemeriksa integritas mendeteksi 100% (TC-38).
- **Uji**: TC-38.

### ST-17 Uji keandalan dan beban
- **Validator**: RPL · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-05, ST-06, ST-12, ST-18
- **Hasil**: `tests/load/locustfile.py` (60 pengguna + 30 node), skenario offline 8 jam dipercepat, kill layanan; laporan `docs/c500/keandalan.md`.
- **Uji**: TC-29, TC-34, TC-40, TC-41.

### ST-18 Paket dan layanan node
- **Validator**: SC · **Ukuran**: S · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: ST-01, SC-10
- **Hasil**: `node/classgate_node/main.py` (merangkai modul, watchdog: restart pipeline bila 30 s tanpa frame), `infra/systemd/classgate-node.service` (`Restart=always`, `RestartSec=5`), skrip instal/upgrade.
- **Kriteria terima**:
  - [ ] `kill -9` → layanan kembali ≤ 15 s (TC-41).
- **Uji**: TC-41.

### ST-19 Inspeksi privasi disk (bersama SC)
- **Validator**: SC · **Ukuran**: S · **Milestone**: M4 · **Prioritas**: Must
- **Hasil**: skrip `tools/audit_disk.sh` mencari berkas gambar/video dan memastikan kolom template hanya ciphertext.
- **Uji**: TC-36.

---

## Rekayasa Perangkat Lunak (RPL) — Renaldy

### RPL-01 Kerangka hub FastAPI
- **Validator**: ST · **Ukuran**: S · **Milestone**: M0–M1 · **Prioritas**: Must · **Bergantung**: J-01, J-02
- **Hasil**: `hub/classgate_hub/` (settings dari `.env`, logging JSON, format galat SSOT §8.8, `/healthz`, OpenAPI `/api/v1/openapi.json` diekspor ke `contracts/hub.openapi.json` oleh CI), struktur servis/repositori, Jinja2 + Bootstrap 5 dasar.

### RPL-02 Model data dan migrasi
- **Validator**: ST (tabel event/karantina/log_audit) + SC (template_meta, sinyal_ess) · **Ukuran**: L · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: RPL-01
- **Hasil**: SQLAlchemy 2 + Alembic untuk 27 tabel SSOT §10.1, enum dari `contracts/enums.yaml` (dibangkitkan, bukan diketik ulang), indeks untuk kueri sesi/siswa/tanggal, seed dari J-03.
- **Kriteria terima**:
  - [ ] `alembic upgrade head` dari DB kosong dan `downgrade -1` berhasil di CI.

### RPL-03 Auth dan RBAC
- **Validator**: ST · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: RPL-02
- **Hasil**: login staf + portal, Argon2id, kunci 15 menit/5 gagal, sesi 30 menit diam, cookie aman, CSRF, `auth/rbac.yaml` = SSOT §11.3, dependensi FastAPI per endpoint.
- **Kriteria terima**:
  - [ ] Uji parametris: setiap peran × setiap endpoint menghasilkan 200/403 sesuai matriks (TC-01).
- **Uji**: TC-01, TC-37.

### RPL-04 Impor CSV data induk dan jadwal
- **Validator**: SC · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: RPL-02, J-03
- **Hasil**: layar A-04 + `POST /admin/impor`: siswa, wali, guru, kelas, jadwal (`reset_sebelum`), validasi (NISN ganda, kolom wajib), laporan baris gagal, idempoten.
- **Uji**: TC-02 (bagian impor).

### RPL-05 SessionScheduler dan mesin status sesi
- **Validator**: ST · **Ukuran**: M · **Milestone**: M1 · **Prioritas**: Must · **Bergantung**: RPL-02
- **Hasil**: `scheduler/`: buat sesi pukul 05.00, transisi SSOT §9.3 berbasis waktu (APScheduler + jam yang dapat dipalsukan untuk uji), pembatalan dengan alasan, pengingat +20 menit, eskalasi 15.00, pemicu AIG/PNC saat FINAL.
- **Kriteria terima**:
  - [ ] Uji dengan jam palsu mencakup semua baris tabel transisi.

### RPL-06 StatusDeriver (segmen K-1..K-6)
- **Validator**: **SC** · **Ukuran**: L · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: RPL-05, ST-06, J-03
- **Hasil**: `deriver/` murni fungsional (input: event, jadwal, izin, koreksi; output: status per siswa per sesi) + penyimpanan; dipanggil setelah ingest, koreksi, izin, resolusi kasus.
- **Kriteria terima**:
  - [ ] Semua skenario emas J-03 menghasilkan `expected.json` persis.
  - [ ] Event diterima dua kali atau tidak berurutan menghasilkan status sama (idempoten).
- **Uji**: TC-19, TC-20, TC-22.

### RPL-07 Verifikasi Sesi (API + layar G-01, G-02)
- **Validator**: **SC** · **Ukuran**: L · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: RPL-06, RPL-03
- **Hasil**: `verification/` + layar G-01/G-02 sesuai SSOT §9.4: audit acak 2 siswa (benih `sesi_id`), hitung kepala −/+/"Sesuai", konfirmasi T1/opt-out, tombol 48 dp dengan alasan bila nonaktif, lencana jaringan/kamera, koreksi + alasan, `log_audit`.
- **Kriteria terima**:
  - [ ] Simpan ditolak bila T1 tersisa lalu diterima setelah lengkap (TC-05); audit acak tidak bisa diubah guru (TC-06); hitung kepala 31 vs sistem 32 menahan simpan (TC-21).
  - [ ] Alur selesai dalam 2 layar di lebar 360 px.
- **Uji**: TC-05, TC-06, TC-21, TC-28, TC-30.

### RPL-08 Logika verifikasi bersama untuk FallbackAPI
- **Validator**: ST · **Ukuran**: S · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: RPL-07
- **Hasil**: aturan validasi verifikasi dipindah ke `shared/classgate_common/verification_rules.py` agar node (ST-11) dan hub memakai aturan yang sama; hub memproses `LOCAL_VERIFY`.

### RPL-09 Modul izin (P-03, W-01)
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2 · **Prioritas**: Must · **Bergantung**: RPL-03, RPL-06
- **Hasil**: `leave/`: pengajuan wali murid (berkas ≤ 5 MB, hash, di luar webroot), batas H+2 hari sekolah, cakupan sehari/sesi, keputusan wali kelas + alasan, peringatan konflik bukti, efek K-6 dan pemicu PNC re-evaluasi.
- **Uji**: TC-09.

### RPL-10 AIG Rule Engine dan Case Card (W-02)
- **Validator**: **SC** · **Ukuran**: L · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: RPL-06, RPL-07, ST-08 (cakupan)
- **Hasil**: `aig/`: 4 aturan SSOT §9.5 sebagai kueri SQL teruji, cek tainted lebih dulu, `bukti_kasus`, resolusi + catatan wajib, layar W-02 (status perangkat paling atas, tanpa kata "bolos").
- **Uji**: TC-10, TC-11.

### RPL-11 PNC Policy Engine
- **Validator**: ST · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: RPL-09, RPL-10
- **Hasil**: `pnc/`: urutan 7 pemeriksaan SSOT §9.6, kunci idempoten, evaluasi ulang saat izin/kasus/verifikasi berubah, evaluasi 06.30 untuk `OUTSIDE_HOURS`, setiap evaluasi tercatat di outbox.
- **Kriteria terima**:
  - [ ] 7/7 skenario tabel tepat (TC-12); alfa 3 sesi sehari → 1 RELEASE (TC-13); tainted + alfa eksplisit → RELEASE AAL1 (TC-23).
  - [ ] Uji properti: tidak ada urutan kejadian yang menghasilkan > 1 RELEASE per siswa per hari.
- **Uji**: TC-12, TC-13, TC-23.

### RPL-12 Portal wali murid dan siswa (P-01, P-02, P-04)
- **Validator**: ST · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Must (P-01, P-03) / Could (P-02 koreksi) · **Bergantung**: RPL-03, RPL-06
- **Hasil**: aktivasi dengan kode consent, linimasa sesi hari ini, riwayat, tiket koreksi, kotak masuk notifikasi; 360 px; istilah SSOT §9.10; hanya data anak sendiri.
- **Uji**: TC-18.

### RPL-13 Laporan PDF/XLSX (W-04)
- **Validator**: SC · **Ukuran**: M · **Milestone**: M3 · **Prioritas**: Should · **Bergantung**: RPL-06, IT-08
- **Hasil**: `reports/`: kolom sesuai jurnal mitra (atau kolom C200 bila IT-08 belum ada), total cocok dengan data, berkas terbuka di Excel/LibreOffice/pembaca PDF.
- **Uji**: TC-17, TC-39.

### RPL-14 Konsol Admin TI (A-01 s.d. A-07)
- **Validator**: ST (node, karantina, gateway) + SC (PQT, enrolmen, parameter) · **Ukuran**: L · **Milestone**: M3 · **Prioritas**: Must · **Bergantung**: ST-06, ST-08, SC-13
- **Hasil**: kesehatan node/kamera, wizard PQT (pratinjau kamera hanya di layar ini, lewat node, tanpa menyimpan gambar), enrolmen/hapus template (tanpa melihat vektor), parameter (diaudit), karantina dan tiket, status mode notifikasi.

### RPL-15 Layar Kartu Dukungan ESS (W-03)
- **Validator**: SC · **Ukuran**: S · **Milestone**: M3 · **Prioritas**: Should · **Bergantung**: SC-14
- **Hasil**: level, grafik skor 8 minggu, sesi bermasalah tanpa sesi tainted, pilihan tindak lanjut, catatan privat; visibilitas per peran.

### RPL-16 Consent dan kode aktivasi
- **Validator**: ST · **Ukuran**: M · **Milestone**: M0 (formulir) / M2 (sistem) · **Prioritas**: Must · **Bergantung**: IT-14
- **Hasil**: draf formulir consent biometrik + notifikasi WhatsApp + keterangan Cloudflare (untuk mitra, M0); di sistem: pencatatan consent, cetak kode aktivasi sekali pakai, pencabutan → perintah `TEMPLATE_DELETE`.
- **Kriteria terima**:
  - [ ] Consent dicabut → template terhapus di node ≤ 1 hari dan `TEMPLATE_DELETED` tercatat.

### RPL-17 UAT, SUS, pelatihan, serah terima
- **Validator**: Semua · **Ukuran**: M · **Milestone**: M5 · **Prioritas**: Must
- **Hasil**: skenario UAT, kuesioner SUS, materi pelatihan 10 menit untuk guru, runbook Admin TI, dokumen serah terima.
- **Uji**: TC-30, TC-31.

### RPL-18 Aksesibilitas dan istilah
- **Validator**: SC · **Ukuran**: S · **Milestone**: M3 · **Prioritas**: Must
- **Hasil**: kontras ≥ 4,5:1, target ≥ 48 dp, Lighthouse, uji 360/768/1920 px, pemindaian otomatis kata terlarang (INV-15) di templat dan pesan.
- **Uji**: TC-32, TC-42.

### RPL-19 Uji e2e berbasis skenario emas
- **Validator**: ST · **Ukuran**: M · **Milestone**: M2–M3 · **Prioritas**: Must · **Bergantung**: J-04
- **Hasil**: `tests/e2e/` menjalankan node simulasi + hub + skenario J-03 dan memeriksa status, kasus, keputusan PNC, ESS; menjadi syarat rilis milestone.

---

## Daftar periksa permintaan ke mitra (dibawa saat kunjungan)

| ID | Permintaan | Untuk tugas |
|---|---|---|
| IT-02, 02b, 02c | Jam nyala & restart PC TU, server TI ada/tidak, versi VMware + admin VM + akses tim, IP untuk VM | ST-01, ST-02 |
| IT-12 | Posisi kamera + stopkontak di pintu; SSID/sandi Wi-Fi untuk kamera; IP reservasi; ada *client isolation* atau SSID khusus perangkat? Izin tim mengecek sinyal di pintu saat jam pelajaran | ST-09 |
| IT-14 | Persetujuan kepala sekolah + pembagian formulir consent | RPL-16, SC-11 |
| IT-15, 16 | Wi-Fi 2,4 GHz untuk ESP32; firewall keluar TCP/UDP 7844 dan HTTPS ke Meta | ST-10, ST-13, ST-14 |
| IT-01 | Titik reset segmen (istirahat, pindah ruang) | RPL-06 |
| IT-08 | Contoh format jurnal kehadiran | RPL-13 |
| IT-06, 11 | Nomor WA Business sekolah, akun Meta, persetujuan templat, jam kirim | ST-13, RPL-11 |
| – | CSV siswa kelas percontohan, jadwal pelajaran, kalender akademik, daftar pengguna + peran | RPL-04 |
