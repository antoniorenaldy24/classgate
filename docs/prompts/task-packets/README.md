# Task packet SC, ST, dan J-06

Folder ini berisi **brief dan prompt siap tempel** untuk seluruh task SC-01–SC-19,
ST-01–ST-19, dan J-06. Task RPL, J-04, dan J-05 tidak dicakup di sini.

Prompt dibuat dari [TASKS.md](../../../TASKS.md) dan status kartu Trello per 16 Desember 2026.
SC-03 dan ST-03 sudah **Done**; prompt keduanya adalah prompt review, bukan implementasi ulang.

## Cara memakai

1. Pilih 2–3 task yang dependensinya sudah selesai.
2. Buka file task, salin **hanya blok Prompt siap tempel** ke AI agent lokal anggota
   (Codex, Claude Code, Cursor, atau yang setara).
3. Minta anggota membuka repo di `develop` terbaru sebelum menempelkan prompt.
4. Setelah agent selesai, anggota memeriksa bukti, menjalankan ulang tes yang relevan,
   lalu memastikan kartu Trello memiliki bukti.
5. Untuk logbook, tunggu sampai tahap konversi; **sekarang jangan buat file logbook**.

Prompt untuk task Done hanya dipakai untuk review. Jangan mengirimnya sebagai tugas baru.

## Protokol agent

- Kerjakan hanya satu task per prompt. Jangan lanjut ke task lain.
- Jangan mengubah `contracts/`, `SSOT.md`, `TASKS.md`, atau `.github/` kecuali brief memang
  memintanya; laporkan bila menurutmu perlu perubahan.
- Jangan commit data siswa/guru asli, citra wajah, rekaman, nomor telepon asli, rahasia, atau `.env`.
- Jangan menulis ulang hash, signature, enkripsi, enum, atau waktu; gunakan `shared/classgate_common`.
- Tambahkan/perbarui tes. Jangan menghapus atau melemahkan tes yang ada.
- Jalankan tes relevan lalu `make check` bila memungkinkan.
- Jika dependensi belum ada, gunakan fake/interface yang tersedia; jika belum cukup, berhenti dan laporkan.
- Untuk task yang butuh kamera, relawan, data lapangan, akun Meta, atau akses PC TU: agent hanya
  menyiapkan kode/skrip/panduan. Jangan mengklaim bagian fisik sudah diuji.
- Jangan force-push. Jangan menimpa pekerjaan orang lain.

### Git

1. `git fetch origin`
2. `git switch develop && git pull --ff-only`
3. Buat branch pendek sesuai branch usulan di file task.
4. Commit dengan judul yang memuat `[{ID}]`.
5. Push branch.
6. Jika tes lulus, tidak ada konflik, dan tidak ada instruksi lain, merge ke `develop`
   tanpa PR. Jika ragu, berhenti di branch dan laporkan.

Branch pendek bukan gate review; ini hanya supaya dua agent tidak bertabrakan di file
bersama seperti `uv.lock`.

### Trello

- Pindahkan kartu ke **In Progress** saat mulai.
- Setelah implementasi, tes, merge, dan bukti siap, pindahkan ke **Done**. `Review` hanya
  opsional bila menunggu teman. Jangan pindah ke **Done** sebelum bukti terpasang.
- Tambahkan komentar dengan format di bawah. Jika MCP Trello tidak tersedia atau tidak bisa
  melampirkan file, kembalikan teks komentar dan path bukti kepada pemilik task.
- Pemilik manusia menambahkan komentar **Verifikasi manusia** sebelum kartu dipakai untuk
  konversi logbook. Ini mencatat bagian yang benar-benar dipahami/diperiksa manusia.

Format komentar agent:

```text
[ID] selesai
Commit: <hash>
Tes: <perintah> — <ringkasan hasil>
Bukti: <nama file lampiran atau path file>
Alat AI: <Codex / Claude Code / ...>
Pelaksana: <nama>
Verifikasi manusia: belum
Catatan: <keputusan/asumsi penting>
```

Format komentar manusia:

```text
Verifikasi manusia [ID] — <nama>
Saya membaca diff, menjalankan ulang <tes>, dan memahami <bagian>.
Catatan: <temuan>
```

### Bukti

- Opsi bukti: tangkapan layar terminal atau file log terminal (`.txt`/`.log`).
- Simpan di luar repo, misalnya `~/classgate-evidence/` atau `%USERPROFILE%\classgate-evidence\`.
  Jangan commit bukti ke repo.
- Bukti harus cukup untuk membuktikan commit dan tes; redaksi rahasia/data pribadi.
- Jangan menempel data asli, tangkapan layar berisi siswa, atau token.

## Status dan batch awal

Status kartu saat folder ini dibuat: SC-03 dan ST-03 **Done**; sisanya **Task**.
Task RPL dan J-04/J-05 tidak termasuk.

Batch kode awal yang bisa dikirim sekarang:

- **SC — Hersanda**: SC-04 + SC-05.
- **ST — Rahman**: ST-04 (critical path). Bila agent mampu, tambah ST-12 atau ST-07.
- **J-06**: mulai pekerjaan fisik kamera/pintu/VM; ini joint ST+SC dan tetap butuh bukti manusia.

SC-01 dan SC-02 menunggu J-06. Setelah SC-05 selesai: SC-06, lalu SC-07. Setelah ST-04
selesai: ST-05. Jangan mengirim task yang `Bergantung` belum tersedia.

## Daftar task

| ID | Judul | Pemilik | Trello | Bergantung |
|---|---|---|---|---|
| [SC-01](SC-01.md) | Harness benchmark di `vm-node-x1` | Hersanda Muhammad Alfarizi | Task | J-06, SC-02; ST-01 untuk run PC TU |
| [SC-02](SC-02.md) | Rekaman pintu tiruan (L2) dan label kebenaran | Hersanda Muhammad Alfarizi | Task | J-06 |
| [SC-03](SC-03.md) | FrameSource | Hersanda Muhammad Alfarizi | Done | J-01 |
| [SC-04](SC-04.md) | MotionGate dan masker ROI | Hersanda Muhammad Alfarizi | Task | SC-03 |
| [SC-05](SC-05.md) | FaceDetector | Hersanda Muhammad Alfarizi | Task | J-01 |
| [SC-06](SC-06.md) | Tracker dan GateLine | Hersanda Muhammad Alfarizi | Task | SC-05 |
| [SC-07](SC-07.md) | QualityGate dan pemilihan k terbaik | Hersanda Muhammad Alfarizi | Task | SC-06 |
| [SC-08](SC-08.md) | Embedder dan Matcher | Hersanda Muhammad Alfarizi | Task | SC-07, ST-04 (TemplateStore, atau fake) |
| [SC-09](SC-09.md) | PAD pasif | Hersanda Muhammad Alfarizi | Task | SC-07 |
| [SC-10](SC-10.md) | TrackDecider dan runner pipeline visi | Hersanda Muhammad Alfarizi | Task | SC-04..SC-09, ST-04 (Emitter), ST-10 (Indicator, atau fake) |
| [SC-11](SC-11.md) | Mode enrolmen 3 pose | Hersanda Muhammad Alfarizi | Task | SC-08, SC-09, ST-04, ST-05 (perintah `ENROLL_START`) |
| [SC-12](SC-12.md) | Kalibrasi ambang dan laporan akurasi | Hersanda Muhammad Alfarizi | Task | SC-10, SC-13 |
| [SC-13](SC-13.md) | Logika PQT dan profil penempatan | Hersanda Muhammad Alfarizi | Task | SC-10 |
| [SC-14](SC-14.md) | ESS job mingguan | Hersanda Muhammad Alfarizi | Task | RPL-02, RPL-06, J-03 |
| [SC-15](SC-15.md) | Review makna event pada StatusDeriver dan AIG | Hersanda Muhammad Alfarizi | Task | - |
| [SC-16](SC-16.md) | Laporan akurasi lapangan C500 | Hersanda Muhammad Alfarizi | Task | M4 |
| [SC-17](SC-17.md) | Kunci model (G-2) dan registri model | Hersanda Muhammad Alfarizi | Task | SC-01, SC-08, SC-09, SC-19 |
| [SC-18](SC-18.md) | Alat pantau akurasi harian (Should) | Hersanda Muhammad Alfarizi | Task | - |
| [SC-19](SC-19.md) | Laporan akurasi internal (L1–L2) | Hersanda Muhammad Alfarizi | Task | SC-02, SC-10 |
| [ST-01](ST-01.md) | VM node di PC TU | Mohammad Rahman Hakim | Task | IT-02, IT-02c |
| [ST-02](ST-02.md) | Hub dengan Docker Compose | Mohammad Rahman Hakim | Task | IT-02b |
| [ST-03](ST-03.md) | Paket `shared`: hashing, tanda tangan, kripto, waktu | Mohammad Rahman Hakim | Done | J-01 |
| [ST-04](ST-04.md) | EventStore, Outbox, TemplateStore, Emitter | Mohammad Rahman Hakim | Task | ST-03 |
| [ST-05](ST-05.md) | SyncClient dan ConfigSync | Mohammad Rahman Hakim | Task | ST-04, J-01 |
| [ST-06](ST-06.md) | Ingest dan ChainVerifier di hub | Mohammad Rahman Hakim | Task | ST-03, RPL-02 |
| [ST-07](ST-07.md) | Registrasi node dan identitas kunci | Mohammad Rahman Hakim | Task | ST-03 |
| [ST-08](ST-08.md) | HealthMonitor dan cakupan sesi | Mohammad Rahman Hakim | Task | SC-03, SC-13 (`ref_hash`), ST-04 |
| [ST-09](ST-09.md) | Kamera Wi-Fi di sekolah: survei, uji penerimaan, pengerasan | Mohammad Rahman Hakim | Task | J-06, IT-12 |
| [ST-10](ST-10.md) | IndicatorDriver dan firmware ESP32 | Mohammad Rahman Hakim | Task | J-01, IT-15 |
| [ST-11](ST-11.md) | FallbackAPI (verifikasi lokal) | Mohammad Rahman Hakim | Task | ST-04, RPL-07 (logika verifikasi dipakai ulang lewat `shared`) |
| [ST-12](ST-12.md) | Simulator node dan RTSP | Mohammad Rahman Hakim | Task | ST-03 |
| [ST-13](ST-13.md) | Dispatcher WhatsApp dan webhook | Mohammad Rahman Hakim | Task | RPL-11, IT-06 |
| [ST-14](ST-14.md) | Cloudflare Tunnel dan daftar rute Caddy | Mohammad Rahman Hakim | Task | ST-02, IT-03, IT-16 |
| [ST-15](ST-15.md) | Cadangan dan pemulihan | Mohammad Rahman Hakim | Task | ST-02 |
| [ST-16](ST-16.md) | Pengerasan keamanan | Mohammad Rahman Hakim | Task | ST-02, RPL-02 |
| [ST-17](ST-17.md) | Uji keandalan dan beban | Mohammad Rahman Hakim | Task | ST-05, ST-06, ST-12, ST-18 |
| [ST-18](ST-18.md) | Paket dan layanan node | Mohammad Rahman Hakim | Task | ST-01, SC-10 |
| [ST-19](ST-19.md) | Inspeksi privasi disk (bersama SC) | Mohammad Rahman Hakim | Task | - |
| [J-06](J-06.md) | Lab uji internal: kamera asli lebih awal + pintu tiruan (SSOT §15.1) | Hersanda Muhammad Alfarizi + Mohammad Rahman Hakim | Task | - |
