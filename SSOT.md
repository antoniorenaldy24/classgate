# ClassGate — Single Source of Truth (SSOT)

| Butir | Nilai |
|---|---|
| Versi SSOT | 1.19.0 |
| Tanggal | 23 Desember 2026 |
| Dokumen acuan | C100 (proposal), C200.01 (spesifikasi, rev 01), C300 (perancangan) |
| Pemilik dokumen | Ketiga anggota tim (perubahan dicatat, lihat §16.6) |
| Lingkup | Implementasi C400 dan pengujian C500 untuk **1 kelas percontohan** di SMA Muhammadiyah 7 Surabaya |

> **Aturan utama.** Jika kode, kartu Trello, pesan chat, atau keluaran AI agent bertentangan dengan dokumen ini, **dokumen ini yang benar**. Jika dokumen ini salah, perbaiki langsung di `develop` (§16.6) — jangan diam-diam menyimpang di kode.
>
> Hierarki rujukan: **SSOT.md → C300 → C200.01 → C100**. SSOT boleh lebih baru dari C300; perbedaannya dicatat di §1.3.

---

## Daftar isi

1. Ringkasan produk dan perubahan dari C300
2. Tim, lab, dan kepemilikan kode
3. Invarian (aturan yang tidak boleh dilanggar)
4. Lingkungan nyata di sekolah
5. Arsitektur
6. Teknologi yang dikunci
7. Struktur repositori
8. Kontrak antar-modul (bagian terpenting untuk kerja paralel)
9. Aturan bisnis
10. Model data
11. Keamanan dan privasi
12. Jaringan
13. Parameter sistem
14. Target kualitas dan katalog uji
15. Gerbang benchmark model
16. Alur kerja tim (Git, review, Trello, AI agent)
17. Kebijakan data uji
18. Isu terbuka
19. Glosarium
20. Riwayat perubahan SSOT

---

## 1. Ringkasan produk dan perubahan dari C300

### 1.1 Apa yang dibangun

ClassGate mencatat kehadiran siswa **per sesi pelajaran** secara pasif: kamera di pintu kelas menangkap wajah siswa yang berjalan masuk, **node** (VM di PC ruang TU) mengenali wajah secara lokal, lalu mengirim **event kehadiran bertanda tangan** ke **hub**. Hub adalah sumber kebenaran: hub menurunkan status kehadiran, menerima verifikasi guru, memproses izin, membuka kasus integritas (**AIG**), memutuskan notifikasi WhatsApp ke wali murid (**PNC**), dan menghitung sinyal dukungan dini (**ESS**).

### 1.2 Lingkup MVP (C400)

| Masuk lingkup | Di luar lingkup (Won't, CLG-F-13) |
|---|---|
| 1 kelas percontohan, ±32 siswa, 1 kamera, 1 node | Pemantauan CCTV di luar pintu kelas |
| Presensi pasif + verifikasi guru per sesi | Pengenalan ekspresi/emosi |
| Izin S/I/D, AIG, PNC (WhatsApp hanya alfa final), ESS | Skor sanksi otomatis |
| Portal wali murid via tunnel, laporan PDF/XLSX | Pembayaran SPP, integrasi Dapodik otomatis |
| Uji skala memakai node simulasi (30 node) | Pelatihan ulang (retraining) model wajah |

### 1.3 Perubahan SSOT terhadap C300 (wajib diketahui semua orang)

| Kode | Perubahan | Alasan |
|---|---|---|
| SSOT-CHG-01 | Node **berjalan di dalam VM VMware Workstation** di PC TU (guest Ubuntu Server 24.04 LTS, layanan systemd). Opsi "Windows Service" di ADR-17 C300 dihapus. | Permintaan mitra: tidak dipasang langsung di OS PC TU. |
| SSOT-CHG-02 | Spesifikasi PC TU **sudah diketahui** (§4.1): Xeon 16 inti/32 thread, RAM 64 GB. Asumsi AS-03 (entry-level) gugur. | Data dari mitra, 11-12-2026. |
| SSOT-CHG-03 | Kamera **dikunci: Tapo C100 (Wi-Fi 2,4 GHz) tersambung ke Wi-Fi sekolah**. Node tetap hanya bergantung pada **URL RTSP**, jadi kamera lain bisa dipasang tanpa mengubah kode. Tapo C202 (kabel) menjadi jalur cadangan bila uji penerimaan Wi-Fi (§4.3) gagal. PoE injector dan adaptor USB-Ethernet tidak dipakai. | Keputusan tim + mitra 14-12-2026; mitra menerima risiko Wi-Fi; Wi-Fi sekolah dilaporkan stabil 200–300 Mbps. |
| SSOT-CHG-04 | Istilah "Finalisasi" diganti "Verifikasi": event `LOCAL_FINALIZE` → `LOCAL_VERIFY`; status sesi `MENUNGGU_FINALISASI` → `MENUNGGU_VERIFIKASI`. | Selaras C200.01 (CR-18). |
| SSOT-CHG-05 | Jaringan kamera tertutup di C300 (/29 lewat NIC kedua) **tidak dipakai di jalur utama**. Kamera berada di LAN sekolah lewat Wi-Fi dengan IP reservasi; node membacanya lewat vNIC1. Subnet `192.168.250.0/24` di `Lan Local` hanya untuk jalur cadangan B2 (§4.3). | Konsekuensi SSOT-CHG-03; mitigasi keamanan di §4.3 dan §12.1. |
| SSOT-CHG-06 | Lokasi hub: server ruang TI **atau** VM kedua di PC TU (menunggu IT-02b). Kode hub tidak boleh bergantung pada lokasi ini. | Keberadaan server TI belum dikonfirmasi. |
| SSOT-CHG-07 | Alfa final di luar jam kirim 06.30–17.00 tidak dibuang, tetapi `HOLD/OUTSIDE_HOURS` lalu dievaluasi ulang dengan **seluruh** aturan PNC pukul 06.30 berikutnya. Ditambah keputusan `SKIP` agar setiap evaluasi tercatat. | Selaras C200.01 (AD-02 dan Fitur 3); C300 menulis "portal saja". |
| SSOT-CHG-08 | Ditambah **uji internal bertingkat L0–L3** (§15.1): tim boleh menguji dengan webcam laptop dan "pintu tiruan" sebelum ke sekolah. Gerbang G-1..G-3 tetap **final hanya di PC TU**. | Pembangunan tidak menunggu akses sekolah; akurasi webcam laptop tidak mewakili kamera pintu. |

---

## 2. Tim, lab, dan kepemilikan kode

| Kode lab | Nama | Lab | Peran | Kepemilikan utama |
|---|---|---|---|---|
| **SC** | Hersanda Muhammad Alfarizi | Sistem Cerdas / Sains Data | Visi komputer, PAD, PQT, kalibrasi, ESS | `node/classgate_node/vision/`, `node/classgate_node/enroll/`, `hub/classgate_hub/ess/`, `tools/benchmark/`, `tools/pqt/` |
| **ST** | Mohammad Rahman Hakim | Sistem Terdistribusi / Jaringan & Keamanan | Edge–hub, sinkronisasi, keamanan, infrastruktur | `shared/`, `node/classgate_node/{store,sync,health,indicator,fallback}/`, `hub/classgate_hub/{ingest,dispatcher}/`, `infra/`, `firmware/`, `tools/sim/` |
| **RPL** | Renaldy Antonio | Rekayasa Perangkat Lunak | Project lead, backend hub, UI, kualitas | `hub/classgate_hub/` (selain ingest, dispatcher, ess), `hub/templates/`, `.github/`, `tests/e2e/` |

Folder `contracts/` dan file `SSOT.md` dimiliki **bersama**; perubahan dicatat di §16.6.

---

## 3. Invarian (aturan yang tidak boleh dilanggar)

Setiap perubahan yang melanggar salah satu invarian ini harus diperbaiki, walaupun CI hijau.

| Kode | Invarian |
|---|---|
| INV-01 | Citra/video wajah **tidak pernah ditulis ke disk** di mana pun (node, hub, log, folder sementara). Crop hanya di RAM dan dihapus setelah keputusan lintasan. Pengecualian satu-satunya: rekaman uji tim di `tools/` sesuai §17, **tidak pernah** di-commit. |
| INV-02 | Vektor wajah (template) **hanya** ada di SQLite node, terenkripsi AES-256-GCM. Hub hanya menyimpan metadata template (jumlah, `model_version`, waktu). Tidak ada endpoint yang mengembalikan vektor. |
| INV-03 | Hub **tidak** menjalankan model wajah dan tidak menerima citra. |
| INV-04 | Pencatatan kehadiran di node **tidak boleh berhenti** karena LAN/hub/internet putus. Node menulis ke EventStore lokal dulu, sinkron belakangan. |
| INV-05 | Setiap event node berantai hash dan bertanda tangan Ed25519 (§8.3). Hub menolak/karantina event yang rantainya rusak. |
| INV-06 | Status kehadiran final **hanya** dihitung di hub. Node tidak pernah menulis status HADIR/ALFA; node hanya mengirim fakta (event). |
| INV-07 | WhatsApp **hanya** untuk alfa final, **maksimal 1 pesan per siswa per hari**, jam kirim 06.30–17.00. Status lain hanya di portal. |
| INV-08 | HOLD **tidak pernah** dilepas karena waktu habis. |
| INV-09 | Dispatcher WhatsApp berjalan dalam **mode bayangan (SHADOW)** secara bawaan. Mode kirim hanya diaktifkan dengan persetujuan tertulis sekolah. |
| INV-10 | Tidak ada port masuk dari internet. Akses luar hanya lewat Cloudflare Tunnel untuk rute portal wali murid, aset statis, dan webhook (§12.3). |
| INV-11 | RBAC ditegakkan **di setiap endpoint** (§11.3). UI yang menyembunyikan tombol tidak dihitung sebagai kontrol akses. |
| INV-12 | `log_audit` dan `event_node` bersifat append-only (trigger menolak UPDATE/DELETE, kecuali peran pemeliharaan retensi). |
| INV-13 | Rahasia (kunci, token, sandi, `.env`) dan data siswa asli **tidak pernah** masuk Git, CI, Trello, atau prompt AI agent. |
| INV-14 | Siswa tanpa consent AKTIF tidak boleh didaftarkan wajahnya dan tidak pernah mendapat status dari kamera (jalur manual guru). |
| INV-15 | Teks antarmuka dan pesan tidak memuat label menghakimi ("bolos", "membolos", "pelanggar"). Pakai istilah §9.10. |

---

## 4. Lingkungan nyata di sekolah

### 4.1 PC ruang TU (host untuk node) — data mitra 11-12-2026

| Komponen | Nilai | Implikasi |
|---|---|---|
| CPU | Intel Xeon E5-2683 v4 @ 2,1 GHz, 16 inti / 32 thread, AVX2 | Inferensi CPU sangat lega. Tidak ada AVX-512. |
| RAM | 64 GB (2 × 32 GB DDR4-2133) | VM node 8 GB cukup; ada ruang untuk VM hub. |
| GPU | AMD Radeon R7 200, 2 GB | **Tidak dipakai** (tidak bisa diteruskan ke VM). Semua inferensi CPU. |
| Disk | NVMe 512 GB (OS) + 2 × SATA SSD 2 TB | File VM ditaruh di SATA SSD 2 TB. |
| NIC | `Ethernet` (Realtek, aktif 1 Gbps) + `Lan Local` (Realtek #2, **belum tersambung**) | Jalur utama hanya `Ethernet` (kamera lewat Wi-Fi sekolah). `Lan Local` dicadangkan untuk jalur cadangan B2 (§4.3). |
| OS | Windows 11 Pro 22H2 (build 22621), hypervisor aktif | VMware Workstation berjalan di atas Windows Hypervisor Platform; ukur overhead di benchmark. |
| Lain | VMware (VMnet1/VMnet8) dan VirtualBox terpasang; driver proyektor Epson | PC dipakai staf; jam nyala dan restart perlu disepakati (IT-02). |

**Catatan mitra:** perangkat lunak **tidak boleh dipasang langsung di OS Windows**, harus di dalam VM VMware sekolah.

### 4.2 VM yang dibutuhkan

| VM | OS | vCPU | RAM | Disk | NIC | Catatan |
|---|---|---|---|---|---|---|
| `vm-node-x1` | Ubuntu Server 24.04 LTS | 6 | 8 GB | 100 GB (SATA SSD) | vNIC1 bridged → `Ethernet` (LAN sekolah, termasuk kamera Wi-Fi). vNIC2 → `Lan Local` dibuat hanya bila jalur cadangan B2 dipakai | Wajib. Auto Start lewat VMware Autostart Service. |
| `vm-hub` | Ubuntu Server 24.04 LTS + Docker Engine | 4 | 8 GB | 200 GB | vNIC1 bridged → `Ethernet` | Hanya bila tidak ada server di ruang TI (IT-02b). |

Bridging ke NIC tertentu memakai **Virtual Network Editor** (mis. VMnet0 → "Realtek PCIe GbE Family Controller"). Jangan pakai NAT untuk vNIC1: NAT membuat kamera dan perangkat guru tidak bisa menjangkau VM secara langsung.

### 4.3 Kamera (dikunci 14-12-2026: Tapo C100 Wi-Fi)

Node hanya membaca **URL RTSP H.264**: `rtsp://<user>:<pass>@<ip>:554/stream1` (1080p) atau `/stream2` (360p). Akun RTSP ("Camera Account") dibuat di aplikasi Tapo dan berbeda dari akun TP-Link. Node memakai `stream1` lalu mengecilkan ke resolusi proses (§13); audio diabaikan.

| Opsi | Sambungan | Status |
|---|---|---|
| **Tapo C100** | Wi-Fi sekolah 2,4 GHz, IP reservasi DHCP | **Jalur utama** |
| Cadangan A | Tapo C100 di SSID/VLAN khusus perangkat (bila AP sekolah mendukung) | Dipakai bila Admin TI meminta pemisahan atau ada *client isolation* |
| Cadangan B1 | Repeater Wi-Fi 2,4 GHz (perkiraan Rp150–200 rb) di dekat kelas untuk memperkuat sinyal Wi-Fi sekolah | Dipakai bila sinyal di pintu gagal uji penerimaan; tanpa kabel |
| Cadangan B2 | Router khusus kamera di ruang TU, kabel ke `Lan Local` PC TU (`192.168.250.0/24`), kamera tersambung ke router ini | Hanya bila jangkauan Wi-Fi router dari ruang TU sampai ke pintu kelas; memberi jaringan kamera tertutup |
| Cadangan C | Tapo C202 + kabel Cat6 ke PC TU | Bila A, B1, dan B2 gagal |
| Webcam laptop / HP bekas | USB atau aplikasi kamera IP | **Hanya uji internal L1** (§15.1), bukan lapangan |

**Kenapa angka 200–300 Mbps belum cukup sebagai bukti.** Angka itu biasanya hasil speedtest internet di dekat AP, sering di pita 5 GHz. C100 hanya 2,4 GHz, dan yang menentukan adalah sinyal **di titik pemasangan**, kestabilan (bukan kecepatan; satu stream 1080p hanya ±1–4 Mbps), dan apakah AP mengizinkan perangkat Wi-Fi berbicara dengan PC TU. Karena itu kamera harus lulus **uji penerimaan Wi-Fi** (ST-09) sebelum PQT:

| Ukuran | Cara ukur | Lulus |
|---|---|---|
| Kekuatan sinyal 2,4 GHz di posisi kamera | Aplikasi analisis Wi-Fi di HP, ditempel di posisi kamera | ≥ −67 dBm |
| Kamera terjangkau dari VM | `ping` dan `ffprobe rtsp://…` dari `vm-node-x1` | Berhasil (tidak ada *client isolation*) |
| Kestabilan stream | `tools/benchmark` mode `rtsp-soak` 60 menit pada jam pelajaran (bukan saat sekolah kosong) | Putus ≤ 1 kali, pulih ≤ 10 s, frame hilang ≤ 2% |
| Latensi jaringan | `ping` 10 menit VM → kamera; bila kamera mengabaikan ICMP, sambungan TCP ke port 554 (`make lab-diagnosa`) | p95 < 50 ms, loss < 1% |

**Pengerasan kamera Wi-Fi** (kamera bisa dijangkau seluruh LAN sekolah, jadi ini wajib):
- Sandi akun TP-Link dan akun RTSP kuat dan berbeda, disimpan di `.env` node saja (INV-13).
- **Tidak memasang kartu microSD**, mematikan perekaman/deteksi gerak cloud dan notifikasi aplikasi; kamera tidak menyimpan rekaman apa pun.
- Mikrofon/audio dimatikan di aplikasi bila tersedia.
- IP reservasi di DHCP; firmware diperbarui sekali saat pemasangan, lalu pembaruan otomatis dimatikan agar kamera tidak restart di jam pelajaran.
- Risiko yang diterima mitra (dicatat di ADR kamera): perangkat lain di LAN sekolah secara teknis dapat mencoba mengakses port 554 kamera; mitigasinya sandi kuat dan opsi cadangan A atau B2.

Gangguan Wi-Fi **tidak membutuhkan logika baru**: frame hilang terdeteksi HealthMonitor (DOWN/DEGRADED), sesi menjadi *tainted*, AIG tidak menuduh siswa, dan PNC menahan notifikasi (§9.5–9.6).

### 4.4 Perangkat lain

- Indikator pintu: ESP32 + LED 3 warna, tersambung **Wi-Fi sekolah 2,4 GHz WPA2-PSK** (jalur non-kritis).
- Lampu tambahan dan enclosure: **ditunda**; diputuskan dari hasil PQT S6 (cahaya).

### 4.5 Pemasangan tanpa bor dan anggaran (mitra Rp0)

Mitra tidak mengeluarkan biaya apa pun (keputusan 15-12-2026). Semua pembelian ditanggung tim; tembok dianggap **tidak boleh dibor** sampai Admin TI menyatakan lain.

**Posisi.** Kamera menghadap **arah datang siswa** agar wajah terlihat dari depan (biasanya di dalam kelas, beberapa meter di depan pintu, menghadap pintu), tinggi ±2,2 m, menunduk 15–20°. Posisi akhir ditentukan PQT; jangan dipasang di atas kusen sisi dalam yang hanya melihat punggung siswa.

**Pilihan dudukan tanpa bor** (urutan saran):
1. Diletakkan di atas lemari/rak/papan tulis yang tingginya ±2 m, dudukan bawaan C100 diganjal agar sudut tepat. Gratis.
2. Klem jepit/gooseneck yang dijepit ke kusen jendela, tiang, atau rel gorden. Cocokkan dudukan klem dengan dasar C100 sebelum membeli.
3. Pelat dudukan + double tape heavy-duty, hanya dengan izin tertulis Admin TI (bisa mengelupaskan cat).

Apa pun pilihannya: kamera diikat tali pengaman/zip tie agar tidak jatuh ke siswa, kabel daya dirapikan dengan klip berperekat, dan kamera tidak berada dalam jangkauan tangan siswa.

**Daftar belanja tim** (harga perkiraan, cek ulang saat membeli):

| Barang | Status | Perkiraan |
|---|---|---|
| Tapo C100 | **Sudah dibeli** | – |
| Kabel ekstensi/terminal 3–5 m | Bila stopkontak jauh dari posisi kamera | Rp30–60 rb |
| Dudukan tanpa bor (opsi 2 atau 3) | Bila tidak ada lemari/rak setinggi ±2 m | Rp15–60 rb |
| Klip kabel berperekat + zip tie + tali pengaman | Wajib | Rp10–25 rb |
| Domain murah untuk portal (IT-03) | Wajib untuk tunnel Cloudflare | puluhan ribu rupiah/tahun |
| ESP32 + modul LED 3 warna + adaptor HP bekas | Opsional (ST-10, Should) | Rp60–100 rb |
| Repeater Wi-Fi 2,4 GHz | **Hanya** bila uji penerimaan Wi-Fi gagal (cadangan B1) | Rp150–200 rb |
| Cetak foto wajah anggota tim untuk uji PAD | Wajib untuk G-3 | < Rp10 rb |

**Tidak dibeli:** kartu microSD (sengaja tidak dipakai, §4.3), kabel LAN/PoE, router baru, UPS, lampu tambahan (menunggu PQT S6). Notifikasi WhatsApp tetap **SHADOW** (tanpa biaya) kecuali tim memutuskan menanggung biaya pesan untuk uji ke nomor anggota tim.

---

## 5. Arsitektur

### 5.1 Gambaran fisik

```
 [Pintu kelas]                         [Ruang TU: PC Windows 11 + VMware]                 [Hub: server TI atau vm-hub]
 Kamera Wi-Fi ──RTSP─(Wi-Fi sekolah)──► vNIC1 ┐                                            Caddy :443 ─► FastAPI ─► PostgreSQL 16
                                              │  vm-node-x1 (Ubuntu)                           │              │
 ESP32 LED ◄──HTTP (Wi-Fi sekolah)── vNIC1 ◄──┤  pipeline visi → EventStore(SQLite)            │              ├─ jobs: scheduler, deriver,
                                              │  SyncClient ──HTTPS batch event──────────────► /api/v1/sync    │   AIG, PNC, ESS, backup
                                              └  ConfigSync ◄──HTTPS tarik konfigurasi──────── /api/v1/nodes   │
                                                                                               cloudflared ──keluar──► Cloudflare ◄── HP wali murid
                                                                                               Dispatcher ──keluar──► WhatsApp Cloud API (Meta)
 [Guru/staf: HP/laptop di LAN sekolah] ──HTTPS──► Caddy (hub)        Mode cadangan: ──HTTPS──► node :8443 (FallbackAPI)
```

Empat prinsip arsitektur (dari C300):
1. **Edge-first:** biometrik diproses dan disimpan hanya di node.
2. **Offline-first:** penangkapan tidak bergantung pada LAN sekolah.
3. **Hub sumber kebenaran:** status final, AIG, PNC, ESS hanya di hub.
4. **Jalur kritis minimal:** LED, notifikasi, dan portal luar boleh gagal tanpa menghentikan pencatatan.

### 5.2 Komponen node (`vm-node-x1`)

| Komponen | Modul | Tanggung jawab | Pemilik | Validator |
|---|---|---|---|---|
| FrameSource | `vision/source.py` | Baca RTSP/berkas/webcam, sambung ulang, tandai frame hilang | SC | ST |
| MotionGate | `vision/motion.py` | Lewati frame tanpa gerakan di ROI | SC | ST |
| FaceDetector | `vision/detector.py` | YuNet (utama), SCRFD-500M (pembanding) | SC | RPL |
| Tracker + GateLine | `vision/tracker.py` | ByteTrack pada kotak wajah; arah masuk lewat garis pintu | SC | RPL |
| QualityGate | `vision/quality.py` | Lebar wajah, yaw/pitch, ketajaman, pilih k terbaik | SC | RPL |
| PAD | `vision/pad.py` | Skor keaslian pasif | SC | ST |
| Embedder + Matcher | `vision/recognize.py` | Embedding rata-rata, 1:N ke roster sesi, ambang + margin | SC | ST |
| TrackDecider | `vision/decide.py` | Ubah hasil lintasan menjadi panggilan `Emitter.emit()` | SC | ST |
| EventStore & Outbox | `store/` | SQLite WAL, seq, hash-chain, tanda tangan, retensi 30 hari | ST | SC |
| TemplateStore | `store/templates.py` | Simpan/baca/hapus template terenkripsi | ST | SC |
| SyncClient & ConfigSync | `sync/` | Dorong event, tarik konfigurasi/perintah | ST | RPL |
| HealthMonitor | `health/` | Heartbeat, DOWN/OCCLUDED/MOVED/DEGRADED, selisih jam | ST | SC |
| IndicatorDriver | `indicator/` | Perintah LED ke ESP32 | ST | SC |
| FallbackAPI | `fallback/` | Verifikasi lokal saat hub tak terjangkau (port 8443) | ST | RPL |
| Enrollment | `enroll/` | Mode enrolmen 3 pose | SC | ST |
| Runner | `main.py` | Merangkai modul, siklus hidup layanan, watchdog | ST | SC |

### 5.3 Komponen hub

| Komponen | Modul | Tanggung jawab | Pemilik | Validator |
|---|---|---|---|---|
| Reverse proxy | `infra/caddy/` | TLS internal, daftar rute | ST | RPL |
| API | `hub/classgate_hub/api/` | REST `/api/v1`, OpenAPI, format galat | RPL | ST |
| Auth & RBAC | `auth/` | Login, sesi, penguncian, matriks hak akses | RPL | ST |
| Ingest & ChainVerifier | `ingest/` | Terima batch, verifikasi seq/hash/tanda tangan, karantina | ST | RPL |
| SessionScheduler | `scheduler/` | Buat instans sesi harian, ubah status sesi menurut waktu | RPL | ST |
| StatusDeriver | `deriver/` | Status per sesi dari event, segmen, izin, koreksi | RPL | SC |
| Verifikasi Sesi | `verification/` | Hitung kepala, audit acak, konfirmasi T1 | RPL | SC |
| Izin | `leave/` | Pengajuan dan keputusan izin | RPL | ST |
| AIG Rule Engine | `aig/` | Aturan kasus + bukti | RPL | SC |
| PNC Policy Engine | `pnc/` | HOLD/RELEASE/CANCELLED, idempoten harian | RPL | ST |
| Dispatcher & Webhook | `dispatcher/` | Outbox → WhatsApp atau SHADOW; webhook status | ST | RPL |
| ESS Job | `ess/` | EWMA mingguan, Kartu Dukungan | SC | RPL |
| ReportService | `reports/` | PDF/XLSX format jurnal | RPL | SC |
| Admin | `admin/` | Node, PQT, enrolmen, parameter, impor, karantina | RPL (UI) + ST/SC (logika) | silang |
| Web UI | `hub/templates/`, `hub/static/` | Jinja2 + Bootstrap 5 | RPL | SC |
| BackupJob | `infra/backup/` | pg_dump harian + uji pulih | ST | RPL |
| cloudflared | `infra/cloudflared/` | Tunnel keluar | ST | RPL |

---

## 6. Teknologi yang dikunci

Mengganti apa pun di tabel ini sebaiknya lewat ADR (§16.6).

| Lapisan | Pilihan | Versi | Catatan |
|---|---|---|---|
| Bahasa | Python | 3.12 (bawaan Ubuntu 24.04) | Node dan hub satu versi |
| Manajer paket | `uv` + `pyproject.toml` per paket | terbaru | Lock file di-commit |
| Visi | OpenCV (`opencv-python-headless`) | ≥ 4.10 | `FaceDetectorYN` (YuNet), RTSP lewat FFmpeg |
| Inferensi | ONNX Runtime CPU | ≥ 1.19 | Pengenal dan PAD format ONNX |
| Tracker | ByteTrack (implementasi berlisensi MIT, di-vendor ke `vision/third_party/`) | – | Pada kotak wajah |
| Pengenal | **[GERBANG G-2]** SFace / MobileFaceNet w600k / IResNet-50 w600k | – | Utamakan lisensi Apache/MIT (IT-05) |
| PAD | **[GERBANG G-3]** MiniFASNet atau setara | – | Lisensi dicek sebelum dipakai |
| DB node | SQLite 3, WAL | bawaan | 1 berkas |
| Kriptografi | `cryptography` | ≥ 43 | AES-256-GCM, Ed25519, SHA-256 |
| Kanonikalisasi JSON | `rfc8785` (JCS) | – | Hash identik di node dan hub |
| ID | ULID (`python-ulid`) | – | `event_id`, id entitas yang terlihat publik |
| Layanan node | systemd | – | `Restart=always`, `RestartSec=5` |
| Backend hub | FastAPI + Uvicorn, SQLAlchemy 2, Alembic, Pydantic v2 | – | OpenAPI otomatis |
| DB hub | PostgreSQL | 16 | Kontainer |
| Job terjadwal hub | APScheduler di dalam proses hub (satu instans) | 3.x | Tanpa Celery/Redis |
| UI | Jinja2 + Bootstrap 5 (render-server), sedikit JS vanila/htmx | – | Responsif 360 px |
| Laporan | openpyxl (XLSX), WeasyPrint (PDF) | – | |
| Sandi | `argon2-cffi` (Argon2id) | – | |
| Proxy | Caddy | 2.x | CA internal untuk LAN |
| Tunnel | cloudflared (named tunnel, paket Free) | – | Butuh domain di Cloudflare |
| Notifikasi | WhatsApp Cloud API (Meta Graph API) | – | SHADOW bawaan |
| Firmware | ESP32, Arduino framework (PlatformIO) | – | Endpoint HTTP `/led` |
| Kontainer | Docker Engine + Compose v2 (hub saja) | – | Node tidak memakai Docker |
| Kualitas kode | ruff (lint+format), mypy (paket `shared`, `contracts`), pytest, pytest-cov | – | |
| Uji beban | Locust | – | TC-29 |
| Simulator RTSP | MediaMTX + ffmpeg (memutar berkas video sebagai RTSP) | – | Pengembangan tanpa kamera |

---

## 7. Struktur repositori (monorepo)

```
classgate/
├── SSOT.md                 # dokumen ini
├── TASKS.md                # daftar tugas berkode
├── AGENTS.md               # aturan untuk AI agent (CLAUDE.md = salinan/symlink)
├── Makefile                # make setup | check | test | demo-* (J-02)
├── contracts/              # MILIK BERSAMA — kontrak antar-modul
│   ├── enums.yaml
│   ├── event.schema.json         # amplop + payload per jenis event
│   ├── config.schema.json        # respons GET /nodes/{id}/config
│   ├── sync.openapi.yaml         # endpoint node↔hub
│   ├── led.md                    # API ESP32
│   └── fixtures/                 # roster fiktif, jadwal, rangkaian event emas (golden)
├── shared/classgate_common/      # dipakai node & hub (ST)
│   ├── enums.py  events.py  hashing.py  signing.py  crypto.py  timeutil.py
├── node/classgate_node/
│   ├── vision/  enroll/          # SC
│   ├── store/  sync/  health/  indicator/  fallback/  main.py   # ST
│   └── tests/
├── hub/classgate_hub/
│   ├── api/ auth/ models/ scheduler/ deriver/ verification/ leave/ aig/ pnc/ reports/ admin/ portal/  # RPL
│   ├── ingest/ dispatcher/       # ST
│   ├── ess/                      # SC
│   ├── migrations/               # Alembic (RPL; tabel event/karantina disetujui ST)
│   └── tests/
├── hub/templates/  hub/static/   # RPL
├── firmware/esp32-indicator/     # ST
├── infra/
│   ├── docker-compose.yml  caddy/Caddyfile  cloudflared/config.yml
│   ├── systemd/classgate-node.service
│   ├── vm/README.md              # langkah membuat VM VMware
│   └── backup/
├── tools/
│   ├── benchmark/  pqt/  calibrate/   # SC
│   └── sim/ (node_sim.py, rtsp_sim/)  # ST
├── tests/e2e/  tests/load/       # RPL (e2e), ST (load)
├── docs/adr/  docs/runbooks/  docs/c500/
└── .github/ (workflows/ci.yml, CODEOWNERS, pull_request_template.md)
```

---

## 8. Kontrak antar-modul

Kontrak adalah alasan tiga orang bisa bekerja paralel. Setiap modul hanya boleh bergantung pada kontrak, bukan pada isi modul lain. **Kontrak v1 dibekukan di akhir M0**; perubahan sesudahnya boleh langsung di `develop`; naikkan versi dan beri tahu tim bila bentuk data berubah.

### 8.1 Enum (`contracts/enums.yaml`)

| Enum | Nilai |
|---|---|
| `status_hadir` | `HADIR`, `TERLAMBAT`, `SAKIT`, `IZIN`, `DISPENSASI`, `ALFA`, `T1_KONFIRMASI`, `BELUM_DIKETAHUI` |
| `sumber_status` | `KAMERA`, `LANJUTAN`, `MANUAL`, `IZIN`, `KOREKSI_AIG` |
| `aal` | `AAL1` (manual), `AAL2` (wajah + PAD), `AAL3` (wajah + PAD + audit guru) |
| `status_sesi` | `TERJADWAL`, `BERJALAN`, `MENUNGGU_VERIFIKASI`, `FINAL`, `DIBATALKAN` |
| `cakupan` | `OK`, `DEGRADED`, `DOWN` (DEGRADED/DOWN = sesi *tainted*) |
| `status_kamera` | `OK`, `DOWN`, `OCCLUDED`, `MOVED`, `DEGRADED` |
| `kode_aturan_aig` | `DOUBLE_PRESENCE`, `SPOT_MISMATCH`, `SESSION_GAP`, `PAD_ALERT` |
| `tingkat_bukti` | `HARD`, `STRONG`, `WEAK` |
| `status_kasus` | `TERBUKA`, `DIKONFIRMASI_IZIN`, `KOREKSI_ALAT`, `KOREKSI_HADIR`, `DITUTUP_ALFA` |
| `keputusan_pnc` | `HOLD`, `RELEASE`, `CANCELLED`, `SKIP` |
| `alasan_pnc` | `NONE`, `UNVERIFIED`, `DEVICE_TAINTED`, `PENDING_LEAVE`, `OPEN_AIG_CASE`, `NO_CONSENT`, `DAILY_LIMIT`, `OUTSIDE_HOURS` |
| `status_kirim` | `MENUNGGU`, `SHADOW`, `TERKIRIM`, `DITERIMA`, `DIBACA`, `GAGAL` |
| `level_ess` | `L0` (< 0,10), `L1` (0,10–0,199), `L2` (0,20–0,349), `L3` (≥ 0,35) |
| `status_izin` | `MENUNGGU`, `DISETUJUI`, `DITOLAK` |
| `kategori_izin` | `SAKIT`, `IZIN`, `DISPENSASI` |
| `status_consent` | `AKTIF`, `DICABUT`, `MENOLAK` |
| `peran` | `SISWA`, `WALI_MURID`, `GURU`, `WALI_KELAS`, `GURU_BK`, `KESISWAAN`, `KEPSEK`, `ADMIN_TI` |
| `led` | `G` (cocok), `Y` (kualitas kurang/T1), `R` (PAD gagal). Wajah tak dikenal = tanpa lampu. |

`keputusan_pnc = SKIP` dan alasan `NO_CONSENT/DAILY_LIMIT/OUTSIDE_HOURS` dipakai untuk kasus "tidak ada pesan, cukup portal" (aturan 1, 2, 6 di §9.6) agar setiap evaluasi tercatat. Ini penyempurnaan C300 yang tidak mengubah perilaku.

### 8.2 Amplop event node

```json
{
  "event_id": "01JF3Q4Z8X6V2K7M9N0P1R2S3T",
  "node_id": "node-x1",
  "seq": 1042,
  "type": "DETECTED",
  "ts": "2026-12-28T07:03:12.481+07:00",
  "payload": { "...": "sesuai jenis" },
  "clock_suspect": false,
  "prev_hash": "9f86d081884c7d65...",
  "hash": "b5bb9d8014a0f9b1...",
  "sig": "base64-ed25519"
}
```

| Medan | Aturan |
|---|---|
| `event_id` | ULID, unik global, kunci idempotensi |
| `node_id` | `^node-[a-z0-9-]{1,32}$` |
| `seq` | Bilangan bulat naik tanpa celah per node, mulai 1 |
| `ts` | ISO 8601 zona `+07:00`, presisi milidetik, dari jam node (NTP) |
| `clock_suspect` | `true` bila selisih jam node–hub > 30 s (§9.9) |
| `prev_hash` | `hash` event sebelumnya; untuk `seq = 1` = `SHA256("GENESIS:" + node_id)` (hex huruf kecil) |

### 8.3 Rumus hash dan tanda tangan (implementasi tunggal di `shared/classgate_common/hashing.py`, `signing.py`)

```
body  = {event_id, node_id, seq, type, ts, payload, clock_suspect}      # tanpa prev_hash, hash, sig
hash  = hex( SHA256( utf8(prev_hash) || 0x0A || JCS(body) ) )            # JCS = RFC 8785
sig   = base64( Ed25519_sign(node_private_key, bytes.fromhex(hash)) )
```

Node dan hub **wajib** memakai fungsi yang sama dari paket `shared`. Uji vektor tetap (fixture) di `contracts/fixtures/hash_vectors.json`.

### 8.4 Jenis event dan payload

| `type` | Payload | Pembuat |
|---|---|---|
| `DETECTED` | `siswa_id`, `skor_match`, `margin`, `skor_pad`, `waktu_lintas`, `track_id`, `model_version` | SC (TrackDecider) |
| `T1_QUALITY` | `waktu_lintas`, `crop_layak`, `track_id` | SC |
| `PAD_REJECT` | `kandidat_siswa_id` (rujukan saja), `skor_pad`, `waktu_lintas`, `track_id` | SC |
| `UNMATCHED_COUNT` | `jumlah`, `jendela_mulai`, `jendela_akhir` (ringkasan per 5 menit) | SC |
| `CAMERA_STATUS` | `status` (`status_kamera`), `sejak`, `detail` | ST (HealthMonitor) |
| `HEARTBEAT` | `cpu_pct`, `ram_mb`, `disk_free_mb`, `fps`, `skew_ms` (ringkasan per 60 s) | ST |
| `LOCAL_VERIFY` | `sesi_id`, `guru_id`, `hitung_kepala`, `audit[]`, `konfirmasi[]`, `koreksi[]` | ST (FallbackAPI) |
| `ENROLLED` | `siswa_id`, `model_version`, `jumlah_template` | SC (enroll) |
| `TEMPLATE_DELETED` | `siswa_id`, `alasan` | ST (TemplateStore) |
| `CONFIG_APPLIED` | `config_version`, `profil_version` | ST |
| `NODE_START` | `versi_software`, `alasan` | ST |

Skema lengkap: `contracts/event.schema.json` (JSON Schema 2020-12). Node memvalidasi sebelum menulis; hub memvalidasi saat ingest.

### 8.5 Antarmuka Python di node (`node/classgate_node/interfaces.py`)

Modul SC dan ST bertemu di antarmuka ini. Implementasi palsu (fake) untuk setiap antarmuka **wajib** tersedia di M1 agar orang lain bisa menguji tanpa menunggu.

```python
from dataclasses import dataclass
from typing import Protocol, Iterator, Sequence
import numpy as np

@dataclass(frozen=True)
class Frame:            # hanya di RAM
    image: np.ndarray   # BGR uint8
    ts: str             # ISO 8601 +07:00
    index: int
    dropped_before: int

@dataclass(frozen=True)
class FaceBox:
    x: float; y: float; w: float; h: float
    score: float
    landmarks: tuple[tuple[float, float], ...]   # 5 titik

class FrameSource(Protocol):
    def frames(self) -> Iterator[Frame]: ...
    def healthy(self) -> bool: ...

class FaceDetector(Protocol):
    def detect(self, frame: Frame) -> list[FaceBox]: ...

class Recognizer(Protocol):
    model_version: str
    def embed(self, aligned_crops: Sequence[np.ndarray]) -> np.ndarray: ...   # (n, d) ter-normalisasi L2

class PresentationAttackDetector(Protocol):
    def score(self, crops: Sequence[np.ndarray]) -> float: ...               # 0..1, makin tinggi makin asli

class TemplateStore(Protocol):            # implementasi ST
    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]: ... # siswa_id -> (k, d)
    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None: ...
    def delete(self, siswa_id: str, alasan: str) -> None: ...

class Emitter(Protocol):                  # implementasi ST, dipanggil SC
    def emit(self, type: str, payload: dict) -> str: ...                    # mengembalikan event_id

class Indicator(Protocol):                # implementasi ST, dipanggil SC
    def show(self, color: str, ms: int = 1500) -> None: ...                 # tidak boleh melempar galat

class RuntimeContext(Protocol):           # implementasi ST (dari ConfigSync)
    def active_session(self, ts: str) -> dict | None: ...                   # sesi + kelas yang berjalan
    def param(self, key: str) -> float | int | str: ...                     # §13
    def placement_profile(self) -> dict: ...                                # ROI, gate line, arah masuk, masker
```

### 8.6 API node ↔ hub (`contracts/sync.openapi.yaml`)

| Endpoint | Aturan |
|---|---|
| `POST /api/v1/sync/events` | Body `{"node_id", "events": [≤200, urut seq]}`. Header `X-Node-Id`. Balasan 200 `{"ack_seq": n}`; 409 `{"expected_seq": n}` bila ada celah; 422 `{"quarantine_id": "..."}` bila hash/tanda tangan rusak. Idempoten (`ON CONFLICT (event_id) DO NOTHING`). |
| `GET /api/v1/nodes/{id}/config?since=<config_version>` | 200 berisi roster, jadwal 7 hari, parameter, profil penempatan, perintah tertunda; 304 bila tidak berubah. Ditarik tiap 60 s dan saat node mulai. |
| `POST /api/v1/nodes/{id}/commands/{cmd_id}/ack` | Node melaporkan perintah selesai/gagal. |

Autentikasi node: TLS ke Caddy dengan **sidik jari sertifikat hub disematkan** di node, dan setiap event bertanda tangan kunci node yang kunci publiknya didaftarkan Admin TI saat registrasi node. Permintaan `GET config` ditandatangani (`X-Node-Sig` atas `node_id|ts|path` tanpa query, `X-Node-Ts`, toleransi 120 s); `ack` perintah memakai tanda tangan yang sama.

`config_version` naik hanya bila isi konfigurasi berubah. `opt_in` di roster bernilai `true` hanya bila siswa opt-in **dan** consent-nya `AKTIF`. `placement_profile` berisi profil `LULUS` terbaru; bila belum ada, `DRAF` terbaru untuk PQT; `versi = 0` berarti belum ada profil dan node tidak boleh mencatat kehadiran. Perintah hub disimpan di kolom `node.perintah`.

Perintah (`commands[]`): `ENROLL_START {siswa_id}`, `TEMPLATE_DELETE {siswa_id, alasan}`, `PQT_START {skenario}`, `PQT_STOP`, `RELOAD_PROFILE`.

### 8.7 Isi konfigurasi (`contracts/config.schema.json`)

```json
{
  "config_version": 17,
  "node_id": "node-x1",
  "kelas": {"kelas_id": "kls-x1", "nama": "X-1"},
  "roster": [{"siswa_id": "sis-0104", "nama": "...", "opt_in": true}],
  "guru": [{"guru_id": "guru-01", "nama": "...", "username": "...", "password_hash": "$argon2id$..."}],
  "jadwal": [{"sesi_id": "ses-20261228-1", "mulai": "...+07:00", "selesai": "...+07:00", "mapel": "Matematika", "reset_sebelum": true, "guru_ids": ["guru-01"]}],
  "parameter": {"tau_match": 0.65, "...": "lihat §13"},
  "placement_profile": {"versi": 3, "roi": [[...]], "gate_line": [[x1,y1],[x2,y2]], "arah_masuk": "atas_ke_bawah", "masker": [[...]], "ref_hash": "..."},
  "camera": {"rtsp_url_ref": "env:CAMERA_RTSP_URL"},
  "commands": [{"cmd_id": "cmd-01", "type": "ENROLL_START", "args": {"siswa_id": "sis-0104"}}]
}
```

URL dan kredensial kamera **tidak pernah** dikirim dari hub; node membacanya dari berkas `.env` lokal (INV-13).

`nama` dan `guru` hanya dipakai layar verifikasi lokal (G-03). `guru` memuat pengampu dan wali kelas ini yang akunnya aktif dan **hanya** berperan guru/wali kelas; akun yang juga memegang peran lain tidak dikirim ke node.

### 8.8 API hub untuk UI dan portal

Semua endpoint di bawah `/api/v1`, JSON, galat berbentuk `{"error": {"code": "SNAKE_CASE", "message": "teks Indonesia", "detail": {...}}}`. Halaman HTML (Jinja2) memakai endpoint yang sama lewat lapisan servis, bukan lewat HTTP.

| Metode & jalur | Peran | Fungsi |
|---|---|---|
| `POST /auth/login`, `POST /auth/logout`, `POST /auth/sandi` | Semua staf | Masuk/keluar; kunci 15 menit setelah 5 gagal; ganti sandi sendiri |
| `POST /portal/auth/login`, `POST /portal/auth/aktivasi` | Wali murid, Siswa | Masuk portal; aktivasi dengan kode dari formulir consent |
| `GET /sesi/aktif` | Guru, Wali Kelas | Sesi berjalan milik pengguna |
| `GET /sesi/{id}/kehadiran` | Guru, Wali Kelas | Daftar status + ringkasan angka |
| `GET /sesi/{id}/audit` | Guru, Wali Kelas | 2 siswa audit (dipilih sistem, tetap untuk sesi itu) |
| `POST /sesi/{id}/verifikasi` | Guru, Wali Kelas | Hitung kepala, jawaban audit, konfirmasi T1/opt-out |
| `POST /sesi/{id}/koreksi` | Guru, Wali Kelas | Koreksi status + alasan wajib |
| `GET, POST /izin` | Wali murid, Wali Kelas | Daftar dan pengajuan izin (multipart, berkas ≤ 5 MB) |
| `POST /izin/{id}/keputusan` | Wali Kelas | Setujui/tolak + alasan |
| `GET /aig/kasus`, `POST /aig/kasus/{id}/resolusi` | Wali Kelas, BK, Kesiswaan | Kasus integritas |
| `GET /ess/kartu`, `POST /ess/kartu/{id}/tindak-lanjut` | Wali Kelas, BK | Kartu Dukungan |
| `GET /laporan?kelas=&dari=&sampai=&format=pdf\|xlsx` | Guru, Wali Kelas, Kesiswaan, Kepsek | Ekspor |
| `GET /portal/kehadiran`, `POST /portal/koreksi`, `GET /portal/kotak-masuk` | Wali murid, Siswa | Data anak sendiri saja |
| `GET /admin/nodes`, `POST /admin/nodes`, `POST /admin/nodes/{id}/perintah` | Admin TI | Registrasi node, perintah |
| `POST /admin/nodes/kode`, `POST /nodes/pasang` | Admin TI; node dengan kode | Kode pasang sekali pakai dan pemasangan node (lihat bawah) |
| `POST /admin/consent`, `POST /admin/consent/{siswa_id}/cabut`, `POST /admin/kode-aktivasi` | Admin TI | Catat/cabut persetujuan; kode portal per wali |
| `PUT /admin/akun/{id}`, `POST /admin/akun/{id}/sandi` | Admin TI | Peran, status aktif, sandi awal baru |
| `PUT /admin/parameter/{kunci}` | Admin TI | Ubah ambang (diaudit) |
| `POST /admin/impor` | Admin TI | CSV data induk/jadwal |
| `GET /admin/karantina`, `GET /admin/tiket`, `POST …/{id}/selesai` | Admin TI | Karantina event, tiket perangkat |
| `POST /admin/pqt/{node_id}/kunci` | Admin TI | Kunci profil penempatan |
| `GET, POST /webhooks/whatsapp` | Meta | Tantangan verifikasi dan status kirim |
| `GET /healthz` | – | Kesehatan proses + DB |

**Pemasangan node.** Admin TI membuat kode pasang untuk satu kelas; hub hanya menyimpan hash-nya dan kode berlaku satu kali dalam waktu terbatas. Node dan hub saling membuktikan bahwa keduanya mengetahui kode itu, beserta sidik jari sertifikat hub dan kunci publik node (`shared/classgate_common/pairing.py`), sehingga perantara di jaringan tidak dapat menyisipkan sertifikat atau kunci lain. Node yang sama dapat disambung ulang tanpa kehilangan rantai event; node baru menggantikan yang lama, dan node lama ditolak dengan `NODE_DIGANTI`.

**Akun staf.** Dibuat dari `guru.csv` dan `pengguna.csv` dengan sandi awal acak yang tampil sekali dan wajib diganti saat masuk pertama. Akun dinonaktifkan, sandi diatur ulang, atau peran diubah berlaku pada permintaan berikutnya.

**Laporan.** Hanya sesi `FINAL` yang dihitung. Persentase hadir = (Hadir + Terlambat) ÷ catatan yang statusnya diketahui. Rentang paling panjang satu semester. Kolom memakai C200 sampai contoh jurnal mitra (IT-08) ada.

OpenAPI dihasilkan otomatis di `/api/v1/openapi.json`; salinannya di-commit ke `contracts/hub.openapi.json` oleh CI.

### 8.9 API ESP32 (`contracts/led.md`)

`POST http://<esp32>/led` dengan `{"c": "G|Y|R", "ms": 1500, "t": "<token>"}` → `204`. Batas waktu 300 ms; galat diabaikan dan dicatat sebagai metrik, tidak pernah menghentikan pipeline. `GET /health` → `{"ok": true, "rssi": -60}`.

---

## 9. Aturan bisnis

### 9.1 Keputusan per lintasan (node)

| Kondisi (dicek berurutan) | Event | Lampu |
|---|---|---|
| Lintasan tidak melintasi gate line ke arah masuk | – (diabaikan) | – |
| Crop layak < `n_min` saat lintasan berakhir | `T1_QUALITY` | Kuning |
| Skor PAD rata-rata < `tau_pad` | `PAD_REJECT` | Merah |
| top-1 ≥ `tau_match` **dan** (top-1 − top-2) ≥ `delta_margin` | `DETECTED` | Hijau 1,5 s |
| Selain itu | dihitung ke `UNMATCHED_COUNT` | Tanpa lampu |

PAD menerima potongan **2,7 kali kotak wajah** (tepi kertas/layar ikut terlihat), dan wajah diselaraskan dari potongan itu, bukan dari crop rapat. Deteksi berjalan pada gambar `proc_width` × `proc_height`, tetapi wajah dipotong dari gambar asli kamera (1080p) dan masker privasi menutup keduanya. Node hanya memuat model berstatus `terkunci` di `models/manifest.yaml`; status `uji` khusus alat lab.

Crop terbaik dipilih dengan skor lebar × ketajaman × frontalitas; frontalitas turun lurus dari 1 (wajah lurus) ke 0 di `max_yaw_deg`/`max_pitch_deg`. Pendaftaran memakai tiga pose. Tiap pose direkam sepuluh gambar berjarak 0,15 s; dua yang paling kabur dibuang, lalu template adalah rata-rata lima gambar yang paling mirip satu sama lain. Pose direkam ulang (paling banyak dua kali) bila kelima gambarnya tidak saling cocok pada `tau_match`, atau bila wajah depan kurang mirip ke kiri/kanan dibanding kiri ke kanan (selisih yang lebih kecil dari beda antargambar pada pose yang sama diabaikan). Bila tetap lemah, template disimpan dan hub diberi tahu pose mana yang sebaiknya diulang.

Pencocokan hanya terhadap **roster sesi aktif** (siswa opt-in kelas itu). Bila tidak ada sesi berjalan, roster = sesi berikutnya dalam 15 menit; bila tidak ada, lintasan diabaikan. Bila crop layak sudah ≥ `n_min` dan hasilnya `DETECTED`, lampu hijau menyala saat siswa melintas tanpa menunggu lintasan berakhir; node mencoba lagi tiap 0,5 s, dan satu penolakan PAD mematikan jalur cepat ini. Hasil lain diputuskan saat lintasan berakhir, paling lama 3 s setelah melintas; crop dihapus dari memori setelah keputusan (INV-01).

### 9.2 Derivasi status per sesi (hub, StatusDeriver)

| Kode | Aturan |
|---|---|
| K-1 | `DETECTED` dalam [mulai − 15 menit, mulai + 10 menit] → `HADIR` (AAL2, KAMERA). Setelah mulai + 10 menit sampai selesai → `TERLAMBAT` (AAL2). Lintasan selalu masuk ke sesi yang sedang berjalan; jendela −15 menit hanya berlaku bila tidak ada sesi berjalan. |
| K-2 | Pada sesi bukan pertama dalam segmen, siswa `HADIR/TERLAMBAT` di sesi sebelumnya → `HADIR`, sumber `LANJUTAN`, mewarisi AAL sesi sebelumnya, kecuali dikoreksi guru. |
| K-3 | Siswa tidak hadir di sesi sebelumnya lalu melintas di sesi ini → menurut K-1. |
| K-4 | Pada titik reset (`reset_sebelum = true`: sesi pertama hari itu, setelah istirahat, setelah sesi di ruang lain) tidak ada pewarisan. |
| K-5 | Siswa opt-out tidak pernah mendapat status kamera; konfirmasi manual guru diwariskan dalam segmen seperti K-2. |
| K-6 | Prioritas: koreksi manual guru = izin disetujui = resolusi AIG **>** kamera **>** pewarisan. Bila beberapa sumber manusia bertentangan, yang terbaru menang dan tercatat di log audit. |

Status awal semua siswa saat sesi dibuat: `BELUM_DIKETAHUI`. Saat sesi `FINAL`, `BELUM_DIKETAHUI` → `ALFA`. `T1_KONFIRMASI` dan `BELUM_DIKETAHUI` tidak boleh tersisa di sesi `FINAL`.

### 9.3 Mesin status sesi

| Dari | Ke | Pemicu |
|---|---|---|
| – | `TERJADWAL` | SessionScheduler membuat sesi hari itu pukul 05.00 |
| `TERJADWAL` | `BERJALAN` | Waktu mencapai `mulai` |
| `BERJALAN` | `BERJALAN` (terverifikasi) | Guru menyimpan verifikasi |
| `BERJALAN` (terverifikasi) | `FINAL` | Waktu mencapai `selesai`; sistem mengunci |
| `BERJALAN` (belum terverifikasi) | `MENUNGGU_VERIFIKASI` | Waktu mencapai `selesai` |
| `MENUNGGU_VERIFIKASI` | `FINAL` | Guru/wali kelas menyelesaikan verifikasi (paling lambat akhir hari) |
| `TERJADWAL`/`BERJALAN` | `DIBATALKAN` | Kesiswaan/Admin TI, alasan wajib |

Pengingat ke guru pada mulai + 20 menit bila belum verifikasi; eskalasi ke wali kelas pukul 15.00. Sesi yang tidak diverifikasi sampai akhir hari tidak pernah menghasilkan WhatsApp.

### 9.4 Verifikasi Sesi (layar G-02, target ≤ 45 detik)

1. Sistem menampilkan angka: Hadir (KAMERA + LANJUTAN), Terlambat, Izin, Perlu Konfirmasi (T1), Opt-out, Belum Tercatat.
2. Sistem memilih **2 siswa acak** berstatus KAMERA/LANJUTAN (benih acak = `sesi_id`, tetap untuk sesi itu, tidak bisa diganti guru). "Ada" → AAL3. "Tidak ada" → `BELUM_DIKETAHUI` + kasus `SPOT_MISMATCH`.
3. Guru memasukkan hitung kepala atau menekan "Sesuai". Hitung kepala < jumlah hadir sistem → guru wajib menandai siswa yang tidak ada (daftar LANJUTAN tampil lebih dulu). Hitung kepala > jumlah hadir → guru wajib mengonfirmasi siswa dari daftar T1/belum tercatat.
4. Guru mengonfirmasi siswa T1 dan opt-out yang hadir (MANUAL, AAL1).
5. Tombol "Simpan Verifikasi Sesi" aktif hanya bila selisih hitung kepala = 0 dan T1 = 0. Bila tidak aktif, tampil teks yang menyebut syarat yang belum terpenuhi.
6. Verifikasi sebelum mulai + 10 menit memunculkan konfirmasi ulang.
7. Setelah verifikasi, `DETECTED` untuk siswa `BELUM_DIKETAHUI` menjadi `TERLAMBAT` otomatis.
8. Setiap perubahan oleh guru ditulis ke `koreksi_kehadiran` dan `log_audit`.

**Verifikasi lokal (`LOCAL_VERIFY`).** Node memakai aturan status dan syarat simpan yang sama dari `shared`. Saat memprosesnya, hub memakai siswa audit pilihan node, tidak menghitung `DETECTED` dengan `seq` sesudah event itu, dan mempertahankan izin yang sudah disetujui walau guru menjawab "tidak hadir".

### 9.5 AIG (dievaluasi saat sesi FINAL)

Bila cakupan sesi `DEGRADED/DOWN` (tainted), aturan yang bergantung pada "tidak terdeteksi" **tidak dijalankan**; sistem membuka tiket perangkat untuk Admin TI.

| Kode | Tingkat | Kondisi | Efek |
|---|---|---|---|
| `SPOT_MISMATCH` | HARD | Audit acak "Tidak ada" padahal ada `DETECTED` siswa itu di sesi yang sama | Kasus; status mengikuti guru (K-6); PNC HOLD |
| `SESSION_GAP` | STRONG | HADIR/TERLAMBAT di sesi sebelumnya hari itu, ALFA final di sesi ini, cakupan OK, tanpa izin | Kasus "Menunggu tinjauan"; PNC HOLD |
| `PAD_ALERT` | WEAK | ≥ 2 `PAD_REJECT` dengan kandidat yang sama dalam satu hari | Kasus informatif; status tidak berubah |
| `DOUBLE_PRESENCE` | HARD | `DETECTED` siswa yang sama di dua node berbeda dalam 5 menit | Aktif bila node > 1 (uji dengan node simulasi) |

| Resolusi | Efek status | Efek PNC |
|---|---|---|
| `DIKONFIRMASI_IZIN` | S/I/D (sumber IZIN) | CANCELLED |
| `KOREKSI_ALAT` | HADIR, AAL1, KOREKSI_AIG | CANCELLED |
| `KOREKSI_HADIR` | HADIR/TERLAMBAT, AAL1 | CANCELLED |
| `DITUTUP_ALFA` | ALFA dikonfirmasi | Dievaluasi ulang |

Penutupan kasus wajib catatan. Bukti disimpan sebagai rujukan di `bukti_kasus` (id event, log kesehatan, izin, audit, hitung kepala).

### 9.6 PNC (dievaluasi untuk setiap siswa ALFA saat sesi FINAL, dan ulang saat izin/kasus terkait berubah)

Urutan pemeriksaan, yang pertama terpenuhi menentukan:

| No | Kondisi | Keputusan / alasan |
|---|---|---|
| 1 | Wali murid tidak menyetujui notifikasi WhatsApp | `SKIP` / `NO_CONSENT` (portal saja) |
| 2 | Sudah ada `RELEASE` hari ini untuk pasangan siswa–wali | `SKIP` / `DAILY_LIMIT` |
| 3 | Sesi tainted dan tidak semua ALFA ditandai eksplisit guru | `HOLD` / `DEVICE_TAINTED` |
| 4 | Ada izin `MENUNGGU` yang mencakup sesi | `HOLD` / `PENDING_LEAVE` |
| 5 | Ada kasus AIG `TERBUKA` untuk siswa dan sesi | `HOLD` / `OPEN_AIG_CASE` |
| 6 | Di luar 06.30–17.00 | `HOLD` / `OUTSIDE_HOURS` → dievaluasi ulang pukul 06.30 hari sekolah berikutnya |
| 7 | Tidak ada kondisi di atas | `RELEASE` → Dispatcher ≤ 60 s setelah FINAL |

- HOLD tidak pernah dilepas karena waktu (INV-08). `OUTSIDE_HOURS` bukan pelepasan karena waktu: pesan dievaluasi ulang dengan **seluruh** aturan 1–7 pada pukul 06.30.
- Izin disetujui atau kasus selesai selain `DITUTUP_ALFA` → `CANCELLED`.
- Sesi tainted yang setiap ALFA-nya ditandai eksplisit guru boleh `RELEASE` dengan AAL1.
- Kunci idempoten `siswa_id|wali_id|tanggal` menjamin ≤ 1 pesan per hari (INV-07).
- Gagal kirim → ulang 1, 5, 15 menit; setelah 3 kali `GAGAL`, pesan tetap ada di kotak masuk portal.
- Hasil kirim yang tidak diketahui (waktu baca habis, 502/504, hub mati saat mengirim) langsung `GAGAL` dan **tidak** diulang, agar tidak ada pesan ganda (INV-07).
- Setelah pengiriman dimulai, keputusan PNC baris itu tidak berubah lagi. `RELEASE` yang belum terkirim saat jam kirim habis menjadi `HOLD`/`OUTSIDE_HOURS`.
- Templat Meta: `classgate_alfa_v1` (kategori utility, bahasa Indonesia), isi: nama siswa, tanggal, jam/mapel, "belum tercatat hadir dan telah diverifikasi guru", tautan portal. Tanpa kata menghakimi.

### 9.7 ESS (job mingguan, setelah hari sekolah terakhir minggu ISO)

- `N_efektif` = sesi FINAL siswa minggu itu − sesi tainted − sesi S/I/D disetujui.
- Sesi bermasalah = ALFA + TERLAMBAT (tanpa izin sah).
- Bila `N_efektif < 10`: skor tidak diperbarui.
- Selain itu `Y_t = bermasalah / N_efektif`; `S_t = 0,3·Y_t + 0,7·S_(t−1)`; `S_0 = 0`.
- Level: L0 < 0,10 ≤ L1 < 0,20 ≤ L2 < 0,35 ≤ L3.
- Kartu dibuka bila ≥ L1; status DITAHAN bila ada kasus AIG TERBUKA minggu itu; ditutup otomatis saat kembali L0.
- Visibilitas: Wali Kelas L1–L2 kelasnya; Guru BK L2–L3; Kesiswaan agregat anonim.
- Tindak lanjut (W-03): `SAPAAN`, `KOMUNIKASI_WALI`, `KONSELING_BK`, `TIDAK_PERLU`, dengan catatan privat opsional (≤ 255 karakter) yang hanya terbaca Wali Kelas dan Guru BK. `log_audit` hanya mencatat jenisnya, tanpa siswa, level, atau isi catatan.
- Kartu DITAHAN tidak ditayangkan; layar hanya menampilkan jumlahnya. Pada L2, Wali Kelas mendapat draf pesan santun untuk disampaikan sendiri; sistem tidak mengirimnya.
- Uji emas: 0,105 → 0,2085 (N_efektif = 20, Y = 0,45).
- Dihapus di akhir semester.

### 9.8 Izin

| Aturan | Nilai |
|---|---|
| Kategori | Sakit, Izin, Dispensasi |
| Berkas | PDF/JPG/PNG ≤ 5 MB, disimpan dengan hash SHA-256 di luar webroot |
| Batas pengajuan mandiri | H+2 hari sekolah; lewat batas → lewat wali kelas |
| Cakupan | Sehari penuh atau sesi tertentu |
| Pengaju | Wali murid (portal); Wali Kelas/Kesiswaan atas nama siswa |
| Konflik bukti | Ada `DETECTED` pada sesi yang dicakup → peringatan saat persetujuan |
| Penolakan | Alasan wajib; status sesi dievaluasi ulang |
| Persetujuan | S/I/D mengalahkan kamera (K-6); PNC CANCELLED; sesi keluar dari N_efektif ESS |

### 9.9 Waktu dan jam

Semua waktu disimpan sebagai `timestamptz`, ditampilkan dalam `Asia/Jakarta` (WIB). Node dan hub memakai NTP (chrony). Selisih jam node–hub > 2 s → peringatan; > 30 s → `clock_suspect = true` pada event berikutnya sampai pulih. Event `clock_suspect` tetap disimpan tetapi StatusDeriver memakai waktu terima hub dan menandai status untuk ditinjau guru.

### 9.10 Istilah tampilan

| Istilah sistem | Ke guru | Ke wali murid |
|---|---|---|
| ALFA | Alfa | Belum tercatat hadir |
| T1_KONFIRMASI | Perlu konfirmasi | (tidak ditampilkan) |
| BELUM_DIKETAHUI | Belum tercatat | Belum tercatat hadir |
| LANJUTAN | Hadir (lanjutan) | Hadir |
| Kasus AIG | Kasus integritas | (tidak ditampilkan) |
| Kartu Dukungan | Kartu Dukungan | (tidak ditampilkan) |
| Opt-out | Tanpa kamera | (tidak ditampilkan) |

Kode sistem tidak tampil mentah di layar mana pun; label untuk staf ada di `hub/classgate_hub/labels.py`. Kontras teks minimal 4,5:1 dan sasaran sentuh minimal 48 px (NF-06). Kelas gayanya ada di `hub/static/app.css`: `tautan` untuk tautan yang berdiri sendiri dan `centang` untuk kotak centang. `classgate_common.screen_check` memeriksa nama kontrol, istilah, dan kata terlarang setiap layar di CI.

---

## 10. Model data

### 10.1 Hub (PostgreSQL 16, 27 tabel)

| Kelompok | Tabel (kolom kunci) |
|---|---|
| Pengguna & peran | `pengguna` (id, username, hash_sandi, aktif, gagal_login, terkunci_sampai), `peran_pengguna` (pengguna_id, peran, kelas_id?), `guru` (id, pengguna_id, nip, nama), `siswa` (id, nisn UNIQUE, nama, kelas_id, aktif), `wali_murid` (id, pengguna_id?, nama, no_whatsapp, setuju_notif_wa), `siswa_wali` (siswa_id, wali_id, hubungan) |
| Consent & template | `consent_biometrik` (id, siswa_id, wali_id, status_consent, tgl_berlaku, kode_aktivasi_hash, berkas_ref), `template_meta` (siswa_id, node_id, model_version, jumlah, dibuat_pada, dihapus_pada) |
| Kelas & jadwal | `kelas` (id, nama_rombel, tahun_ajaran, wali_kelas_id), `jadwal` (id, kelas_id, hari, mulai, selesai, mapel, guru_id, reset_sebelum), `sesi` (id, jadwal_id, tanggal, mulai, selesai, status_sesi, cakupan, terverifikasi_pada, final_pada), `node` (id, kelas_id, pubkey_ed25519, versi_software, terakhir_terlihat), `placement_profile` (id, node_id, versi, isi_json, status, dikunci_oleh), `parameter_sistem` (kunci, nilai, diubah_oleh, diubah_pada) |
| Kehadiran | `event_node` (event_id PK, node_id, seq, type, ts, payload jsonb, prev_hash, hash, sig, diterima_pada; UNIQUE(node_id, seq)), `karantina_event` (id, node_id, batch jsonb, alasan, diterima_pada), `kehadiran_sesi` (sesi_id, siswa_id, status_hadir, sumber_status, aal, waktu_lintas, event_ref, diperbarui_pada; PK(sesi_id, siswa_id)), `koreksi_kehadiran` (id, sesi_id, siswa_id, dari, ke, alasan, oleh, pada) |
| Perangkat | `kesehatan_perangkat` (id, node_id, ts, status_kamera, cpu, fps, skew_ms) |
| Izin | `pengajuan_izin` (id, siswa_id, wali_id?, kategori_izin, mulai, selesai, sesi_ids[] (kosong = semua sesi dalam rentang tanggal, termasuk yang dibuat kemudian), berkas_path, berkas_sha256, status_izin, alasan_keputusan, diputuskan_oleh) |
| AIG | `kasus_aig` (id, sesi_id, siswa_id, kode_aturan_aig, tingkat_bukti, status_kasus, catatan, diselesaikan_oleh), `bukti_kasus` (kasus_id, jenis, ref_id, ringkasan) |
| PNC & ESS & lain | `notifikasi_outbox` (id, siswa_id, wali_id, tanggal, sesi_id, keputusan_pnc, alasan_pnc, kunci_idempoten UNIQUE, isi_pesan, status_kirim, wa_message_id, jumlah_retry, kirim_mulai_pada, coba_lagi_pada), `sinyal_ess` (id, siswa_id, minggu_iso, n_efektif, y, skor_ewma, level_ess, status_kartu), `tindak_lanjut_ess` (id, sinyal_id, jenis, catatan, oleh), `tiket_koreksi` (id, siswa_id, sesi_id, isi, status, oleh), `log_audit` (id, pada, aktor, aksi, objek, detail jsonb, prev_hash, hash) |

Ditambah `tiket_perangkat` di dalam `tiket_koreksi` dengan kolom `jenis` (`KOREKSI`, `PERANGKAT`, `INTEGRITAS`) agar jumlah tabel tetap 27. Tiket `PERANGKAT` dan `INTEGRITAS` memakai `node_id`; `siswa_id`, `sesi_id`, dan `oleh` boleh kosong untuk keduanya.

### 10.2 Node (SQLite, 7 tabel)

`node_meta` (node_id, pubkey, versi), `roster` (siswa_id, kelas_id, opt_in), `template` (siswa_id, model_version, idx, nonce, ciphertext), `jadwal_cache` (sesi_id, mulai, selesai, reset_sebelum, isi_json), `parameter` (kunci, nilai, config_version), `event_outbox` (seq PK, event_id UNIQUE, envelope_json, synced 0/1, dibuat_pada, disinkron_pada), `checkpoint` (seq, hash, pada).

### 10.3 Retensi

| Data | Retensi | Mekanisme |
|---|---|---|
| Citra wajah | 0 | Tidak pernah ditulis |
| Template node | Sampai lulus/pindah/consent dicabut | Perintah `TEMPLATE_DELETE` |
| Event di node | 30 hari setelah tersinkron | Job harian node |
| event_node, kehadiran_sesi, koreksi, kasus, log_audit | 3 tahun | Job tahunan hub (belum dibuat; paling cepat perlu akhir 2029) |
| Isi pesan notifikasi | 90 hari (metadata 3 tahun) | Job harian |
| Kesehatan perangkat | 90 hari | Job harian |
| Lampiran izin | 1 tahun ajaran (IT-07) | Job harian: berkas tahun ajaran lalu dihapus, hash tetap |
| sinyal_ess, tindak_lanjut_ess | Akhir semester | Job harian: semester yang sudah lewat dihapus |
| Cadangan pg_dump | 14 harian + 8 mingguan | Rotasi |

---

## 11. Keamanan dan privasi

### 11.1 Kendali

| Ancaman | Kendali | Pemilik |
|---|---|---|
| Kebocoran biometrik | INV-01/02; kunci AES dibuat saat instalasi, berkas `0600` milik akun layanan `classgate` | ST + SC |
| Manipulasi catatan | Hash-chain + Ed25519; `log_audit` berantai hash; trigger append-only | ST + RPL |
| Penyadapan LAN | TLS ≥ 1.2 lewat Caddy; sertifikat dari CA hub sendiri (`infra/caddy/make-cert.sh`, 820 hari), bukan `tls internal` yang berganti tiap 12 jam; node menyematkan sidik jari sertifikat | ST |
| Pembobolan akun | Argon2id; kunci 15 menit setelah 5 gagal; sesi habis 30 menit diam; cookie `HttpOnly; Secure; SameSite=Lax`; token CSRF | RPL |
| Akses lintas peran | RBAC per endpoint (§11.3); uji otomatis matriks | RPL |
| Paparan internet | Tunnel hanya `/portal/*`, `/api/v1/portal/*`, `/static/*`, `/api/v1/webhooks/whatsapp`; daftar yang sama di Caddy; pembatasan laju login | ST |
| Webhook palsu | Verifikasi `X-Hub-Signature-256` dengan app secret | ST |
| Kamera disusupi | Ganti sandi bawaan; jaringan kamera tanpa gateway internet; matikan cloud/P2P/UPnP setelah RTSP aktif | ST |
| Perintah lampu palsu | Token bersama ESP32 | ST |
| Rahasia bocor | `.env` di luar Git; `.env.example` di repo; pemindai rahasia di CI | ST + RPL |
| Akun wali murid | Kode aktivasi sekali pakai pada formulir consent kertas | RPL |

### 11.2 Lalu lintas portal via Cloudflare

Lalu lintas portal didekripsi di jaringan Cloudflare sebelum diteruskan ke hub. Hal ini dicantumkan di formulir consent. Data biometrik tidak pernah melewati jalur ini.

### 11.3 Matriks RBAC (C = buat, R = baca, U = ubah, D = hapus)

| Objek | Siswa | Wali Murid | Guru Mapel | Wali Kelas | Guru BK | Kesiswaan/Kepsek | Admin TI |
|---|---|---|---|---|---|---|---|
| Kehadiran sesi | R (diri) | R (anak) | C R U (sesinya) | C R U (kelasnya) | R | R | – |
| Verifikasi sesi | – | – | C | C | – | – | – |
| Izin | – | C R (anak) | R | R U (kelasnya) | R | R | – |
| Kasus AIG | – | – | – | R U (kelasnya) | R U | R U | – |
| Kartu ESS | – | – | – | R U (L1–L2 kelasnya) | R U (L2–L3) | R (agregat) | – |
| Laporan | – | – | R (sesinya) | R (kelasnya) | R | R | – |
| Consent & template | – | R (anak) | – | – | – | – | C D (tanpa R vektor) |
| Node, parameter, impor | – | – | – | – | – | – | C R U D |
| Log audit | – | – | – | – | – | R | R |

Matriks ini disimpan sebagai data (`hub/classgate_hub/auth/rbac.yaml`) dan diuji otomatis (TC-01).

---

## 12. Jaringan

### 12.1 Zona dan alamat

| Zona | Anggota | Alamat | Port masuk yang dibuka |
|---|---|---|---|
| LAN sekolah (kabel + Wi-Fi) | vNIC1 node, hub, **kamera C100**, ESP32, perangkat guru | DHCP reservasi untuk VM, hub, kamera, ESP32 (IT-02, IT-12) | Hub 443; node 8443 (FallbackAPI); kamera 554 (RTSP, berpassword); ESP32 80 |
| Jaringan kamera tertutup (hanya cadangan B2) | vNIC2 `vm-node-x1`, AP/router khusus, kamera | `192.168.250.0/24`: VM `.1`, router `.254`, kamera `.10` | Kamera 554 hanya dari `.1` |
| Internet (keluar saja) | Hub → Cloudflare (TCP/UDP 7844), hub → `graph.facebook.com` (443) | – | Tidak ada |

Firewall host (`ufw`) di setiap VM: tolak semua masuk kecuali kolom di atas.

### 12.2 Sinkronisasi

Dorong tiap 10 s, segera setelah `LOCAL_VERIFY`, dan saat koneksi pulih. Gagal → backoff 2, 4, 8 … maks 300 s. Batch ≤ 200 event. Tarik konfigurasi tiap 60 s.

### 12.3 Ingress tunnel (`infra/cloudflared/config.yml`)

Hanya hostname portal dengan path `/portal/*`, `/api/v1/portal/*`, `/static/*`, `/api/v1/webhooks/whatsapp`; aturan terakhir `http_status:404`. Caddy menerapkan daftar yang sama sebagai lapis kedua.

---

## 13. Parameter sistem (`parameter_sistem`, dikirim ke node lewat ConfigSync)

| Kunci | Nilai awal | Dikalibrasi di |
|---|---|---|
| `proc_fps` | 12 | Benchmark G-1 |
| Keterlambatan gambar (`MAX_LAG_S`) | > 1,5 s selama 5 s → node menyambung ulang dan melapor `DEGRADED` 60 s | NF-01; stress test C100 28-12-2026 |
| `proc_width` × `proc_height` | 1280 × 720 | G-1 |
| `min_face_px` (piksel gambar asli kamera) | 80 | PQT |
| `max_yaw_deg` / `max_pitch_deg` | 25 / 20 | PQT |
| `min_sharpness` | dari persentil-10 data S1 | PQT |
| `n_min` | 5 | PQT |
| `k_best` | 3 | tetap |
| `max_crops_per_track` | 10 | tetap |
| `tau_pad` | 0,70 | Kalibrasi |
| `tau_match` | 0,65 (hanya berlaku untuk model yang sudah dikalibrasi) | Kalibrasi |
| `delta_margin` | 0,05 | Kalibrasi |
| `track_max_age_s` | 1,0 | PQT |
| `decision_timeout_s` | 3,0 | PQT |
| `gate_hysteresis_px` | 10 | PQT |
| `led_ms` | 1500 | tetap |
| `late_tolerance_min` | 10 | tetap (CR-17) |
| `pre_session_window_min` | 15 | tetap |
| `wa_send_start` / `wa_send_end` | 06:30 / 17:00 | IT-11 |
| `wa_mode` | `SHADOW` | Persetujuan sekolah |
| `ess_alpha` / `ess_n_min` | 0,30 / 10 | tetap |
| `ess_l1` / `ess_l2` / `ess_l3` | 0,10 / 0,20 / 0,35 | tetap |
| `coverage_ok_pct` / `coverage_degraded_pct` | 90 / 50 | C500 |
| `occluded_max_mean` / `occluded_max_std` | kosong: pemeriksaan OCCLUDED mati sampai diukur | PQT (lensa ditutup) |
| `moved_min_similarity` | kosong: pemeriksaan MOVED mati sampai diukur | PQT (kamera digeser) |

**Cakupan sesi** (C300 §5.5). Jendela masuk = [mulai − 15 menit, mulai + 10 menit]. `OK`: kamera OK ≥ `coverage_ok_pct` jendela dan tidak ada gangguan > 5 menit berturut-turut selama sesi. `DOWN`: kamera OK < `coverage_degraded_pct` jendela, atau `MOVED`. Selain itu `DEGRADED`. Rentang tanpa `HEARTBEAT` > 150 s dihitung tidak OK. Kelas tanpa node tidak memiliki nilai cakupan. Cakupan dihitung ulang saat data node yang terlambat tiba.

Perubahan parameter oleh Admin TI wajib tercatat di `log_audit`.

---

## 14. Target kualitas dan katalog uji

### 14.1 Target utama

| Kode | Target |
|---|---|
| NF-01 | Keputusan per siswa ≤ 1,5 s sejak lintasan selesai (rata-rata dan p95) |
| NF-02 | Halaman Verifikasi Sesi ≤ 2,0 s (p95) di LAN; RELEASE masuk antrean ≤ 60 s setelah FINAL |
| NF-03 | 30 node (1 fisik + 29 simulasi) + 60 pengguna, error rate ≤ 1%; CPU layanan node ≤ 50% **dari vCPU VM** |
| NF-04 | ≥ 8 dari 10 guru menyelesaikan verifikasi ≤ 45 s setelah pengarahan 10 menit |
| NF-05 | SUS ≥ 75 (≥ 10 responden) |
| NF-07 | FRR ≤ 5%, FMR < 1%, APCER ≤ 5%, BPCER ≤ 5% pada kelas lulus PQT |
| NF-08 | LAN putus 8 jam: 100% event tersimpan; sinkron ≤ 3 menit setelah pulih; 0 duplikat |
| NF-09 | Ketersediaan jam operasional ≥ 99%; RPO ≤ 24 jam; RTO ≤ 2 jam |
| NF-10 | 0 berkas citra di disk; vektor hanya ciphertext |
| NF-11 | Kunci 15 menit setelah 5 gagal; keluar otomatis 30 menit |
| NF-12 | Perubahan langsung `event_node`/`log_audit` ditolak dan terdeteksi 100%; TLS ≥ 1.2 |
| NF-14 | Node simulasi kelas kedua aktif ≤ 30 menit tanpa ubah kode hub |
| NF-15 | Layanan node hidup kembali ≤ 15 s setelah dimatikan paksa |

### 14.2 Katalog uji

Kasus uji TC-01 sampai TC-42 mengikuti C300 Bab 9 dan menjadi kerangka C500. Setiap TC dipetakan ke tugas di `TASKS.md` (kolom "Uji"). Ringkas:

| TC | Fokus | Pemilik |
|---|---|---|
| TC-01, 37 | RBAC, penguncian akun | RPL |
| TC-02 | Impor CSV + enrolmen opt-in/opt-out | RPL + SC |
| TC-03, 04, 24, 33 | Capture rate, lintasan keluar, tamu, akurasi biometrik | SC |
| TC-05, 06, 21, 22, 30 | Verifikasi sesi, audit acak, hitung kepala, terlambat | RPL |
| TC-07, 08, 34, 41 | Offline, tamper, offline 8 jam, restart layanan | ST |
| TC-09 | Izin | RPL |
| TC-10, 11 | AIG | RPL |
| TC-12, 13, 23, 26 | PNC, batas harian, tainted, SHADOW | RPL + ST |
| TC-14, 15 | ESS | SC |
| TC-16 | Health monitor kamera | ST |
| TC-17, 39 | Laporan | RPL |
| TC-18 | Portal wali murid | RPL |
| TC-19, 20 | Segmen K-2, K-4 | RPL |
| TC-25 | Rute tunnel | ST |
| TC-27 | Latensi keputusan | SC |
| TC-28 | Kinerja dasbor + jeda FINAL→RELEASE | RPL |
| TC-29, 40 | Beban 30 node, node kedua | ST |
| TC-31, 32, 42 | SUS, aksesibilitas, istilah | RPL |
| TC-35 | Pemulihan cadangan | ST |
| TC-36 | Inspeksi 0 citra | SC + ST |
| TC-38 | Integritas DB, TLS | ST + RPL |

---

## 15. Gerbang benchmark model

Dijalankan di `vm-node-x1` pada PC TU (bukan laptop tim) karena hasilnya bergantung pada CPU dan overhead VMware.

| Gerbang | Kandidat | Kriteria lulus | Jalur cadangan |
|---|---|---|---|
| G-1 Detektor | YuNet; SCRFD-500M | Recall wajah ≥ 80 px ≥ 98% pada rekaman uji; CPU pipeline ≤ 50% vCPU VM | Turunkan ke 720p/10 fps |
| G-2 Pengenal | SFace; MobileFaceNet w600k; IResNet-50 w600k | 3 crop + PAD ≤ 1,5 s/siswa; FRR ≤ 5% pada FMR < 1% | Model paling akurat yang lolos; bila seri, utamakan Apache/MIT |
| G-3 PAD | MiniFASNet atau setara | APCER ≤ 5% dan BPCER ≤ 5% pada ≥ 40 serangan + data asli | PAD hanya penanda (`PAD_ALERT`), keputusan ke audit guru |

Template terikat `model_version`. **Enrolmen siswa hanya setelah G-2 dikunci.** Mengganti model = enrolmen ulang.

### 15.1 Uji internal bertingkat (sebelum dan sesudah ke sekolah)

Tim tidak perlu menunggu akses sekolah untuk menguji. Namun setiap tingkat hanya boleh dipakai untuk kesimpulan yang sesuai:

| Tingkat | Perangkat dan tempat | Boleh disimpulkan | **Tidak** boleh disimpulkan |
|---|---|---|---|
| L0 Unit/CI | Berkas video, fixture, skenario emas | Kode benar, kontrak dipatuhi, aturan bisnis tepat | Apa pun tentang akurasi |
| L1 Meja | Webcam laptop (sebagai berkas/RTSP lewat MediaMTX), HP sebagai kamera IP | Pipeline jalan ujung ke ujung, alur enrolmen, LED, PAD dengan foto/layar, perilaku sambung ulang | Akurasi dan latensi final (wajah dekat, frontal, terang; CPU laptop lebih cepat per inti daripada Xeon 2,1 GHz) |
| L2 Pintu tiruan | **Tapo C100 asli** (dibeli di M0) di Wi-Fi kampus/rumah, dipasang setinggi dan sesudut rencana (±2,2 m, menunduk 15–20°, jarak wajah 1,5–3 m), orang **berjalan** melewati gate line; node di VM laptop dengan 6 vCPU | Perbandingan sementara kandidat G-2, ambang awal, PAD, efek Wi-Fi putus, latensi sebagai batas optimistis | Ambang final, latensi final, kelayakan posisi di sekolah |
| L3 Sekolah | PC TU + kamera terpasang + PQT S1–S7 | G-1..G-3 final, kalibrasi (SC-12), pilot | – |

Aturan L2:
- **Jumlah orang menentukan arti angka.** Dengan 3 anggota tim, 1:N terlalu mudah. Target ≥ 15 orang dewasa dengan persetujuan tertulis (§17), masing-masing ≥ 10 lintasan berjalan.
- **Uji kumpulan terbuka.** Hanya ±2/3 relawan didaftarkan; sisanya berperan sebagai orang tak terdaftar (guru/tamu) untuk mengukur salah identitas.
- **Aturan tiga.** Klaim "FMR < 1%" butuh ≥ 300 perbandingan impostor tanpa salah terima. Contoh: 10 terdaftar × 10 lintasan × 9 impostor = 900 perbandingan.
- **Margin latensi.** Di laptop, targetkan ≤ 0,75 s per siswa (separuh batas G-2) agar tetap aman di Xeon. Angka final hanya dari PC TU.
- **Data bertahap.** Pengukuran boleh dimulai dengan ±10 relawan untuk ambang sementara; laporan wajib menulis kekurangannya terhadap target 15.
- **Label dari operator.** Identitas dan arah dipilih operator sebelum orangnya berjalan (`tools/volunteer_trial`), bukan diambil dari hasil pengenalan.
- Hasil L2 masuk `docs/c500/akurasi-internal.md` dan diberi label "internal, bukan lapangan".

---

## 16. Alur kerja tim

### 16.1 Cabang dan alur cepat

| Cabang | Fungsi | Aturan |
|---|---|---|
| `main` | Rilis stabil per milestone (tag `v0.M.x`) | Menerima merge dari `develop` saat rilis; tidak ada PR wajib |
| `develop` | Integrasi harian bersama | Bebas di-push oleh kolaborator dan AI agent |
| `<lab>/<TASK-ID>-<slug>` | Cabang kerja opsional | Bebas; tidak wajib |

Alur utama: commit langsung ke `develop`, lalu merge `develop` ke `main` saat milestone siap. Tidak ada kewajiban PR, review, validator, label `contract-change`, atau ruleset. CI tetap berjalan sebagai sinyal. Jangan force-push `main` atau `develop`.

**Repo publik.** Jangan pernah memasukkan ke Git: isi `.env`; sandi/akun RTSP kamera; SSID dan sandi Wi-Fi sekolah; token WhatsApp/Meta; kredensial tunnel Cloudflare (`*.json` hasil `cloudflared tunnel create`, `cert.pem`); kunci Ed25519/AES node; IP asli perangkat sekolah dan domain/hostname internal; data, foto, atau rekaman siswa, guru, dan relawan; nomor telepon asli. Bila terlanjur ter-commit: **ganti rahasianya dulu** (rotasi), baru bersihkan riwayat. Menghapus commit saja tidak cukup karena repo publik bisa sudah disalin orang.

### 16.2 Reviewer

Tidak ada validator wajib. Kolom **Validator** di `TASKS.md` dan `.github/CODEOWNERS` hanya rujukan siapa yang paling relevan untuk dimintai pendapat. Review tidak menahan push atau merge.

### 16.3 Pemeriksaan

1. Jalankan tes yang relevan; `make check` bila memungkinkan.
2. Jangan menghapus atau melemahkan tes yang masih relevan.
3. Jangan menulis rahasia, nomor telepon asli, atau data siswa/guru asli.
4. CI merah sebaiknya diperbaiki sebelum rilis; untuk eksperimen di `develop` tidak perlu menunggu CI hijau.

### 16.4 Trello

List: `Task` → `In Progress` → `Review` (opsional) → `Done`. Satu kartu = satu ID tugas. Pindahkan kartu ke `Done` setelah perubahan ada di `develop` (langsung atau lewat PR); tidak perlu menunggu PR. Tidak ada Power-Up wajib.

Label utama: `SC`, `ST`, `RPL`, `JOINT`, `Must/Should/Could`, `blocker`, `butuh-mitra`. Label `contract-change` tidak wajib.

### 16.5 AI agent

Setiap anggota boleh memakai AI agent. Aturan rincinya ada di `AGENTS.md` dan berlaku sama untuk semua agent. Agent boleh commit, push ke `develop`, dan merge ke `main` bila diminta manusia. Tidak ada PR wajib. Agent tetap dilarang force-push, menghapus pekerjaan orang lain, atau memasukkan rahasia/data siswa ke prompt atau repo.

### 16.6 Mengubah SSOT, kontrak, atau teknologi

1. Ubah langsung di `develop`; tidak perlu persetujuan tiga orang atau label `contract-change`.
2. Untuk perubahan besar, tulis ADR singkat di `docs/adr/`.
3. Beri tahu rekan lewat commit, chat, atau Trello. Naikkan versi SSOT/kontrak untuk perubahan bentuk data atau perilaku.
4. Perubahan yang menyentuh spesifikasi C200 sebaiknya tetap dicatat sebagai CR untuk dosen dan mitra.

### 16.7 Definition of Done (per tugas)

- [ ] Perubahan ada di `develop` dan tes yang relevan lulus.
- [ ] Kriteria utama tugas di `TASKS.md` terpenuhi.
- [ ] Kartu Trello dipindah ke `Done`.

### 16.8 Milestone dan rilis ke `main`

Rilis dengan merge `develop → main` saat milestone siap, lalu buat tag `v0.M.x`. Tidak perlu PR; cantumkan ringkasan perubahan dan hasil uji di commit/rilis.

### 16.9 Pengambilalihan tugas

Semua kolaborator boleh mengambil alih tugas siapa pun. Catat di kartu Trello, lalu lanjutkan pekerjaannya. Tidak perlu persetujuan validator atau proses penggantian Code Owner.

---

## 17. Kebijakan data uji

1. **Repo dan CI hanya memakai data fiktif** (`contracts/fixtures/`): nama, NISN, nomor WA buatan.
2. Rekaman wajah untuk pengembangan hanya dari **anggota tim dan relawan dewasa** (mahasiswa) yang menandatangani persetujuan tertulis (`docs/templates/persetujuan-relawan.md`), disimpan terenkripsi di folder bersama tim di luar Git, dan dihapus setelah C500. Relawan boleh menarik diri kapan saja; rekamannya dihapus dalam 7 hari. Wajah relawan di laporan diburamkan kecuali ia menyetujui bagian C formulir; gambarnya tetap tidak masuk Git. Dataset wajah publik hanya dipakai bila lisensinya mengizinkan, dan dicatat di `docs/datasets.md`. Path `tools/**/recordings/`, `*.mp4`, `*.avi`, `*.jpg`, `*.png` (kecuali `docs/` dan `hub/static/`) ada di `.gitignore`.
3. Data siswa asli hanya ada di hub dan node di sekolah. Tidak pernah diekspor ke laptop pribadi, Trello, chat, atau prompt AI.
4. Rekaman PQT relawan (bila diizinkan) diperlakukan seperti butir 2 dan memerlukan persetujuan tertulis relawan.
5. Uji WhatsApp nyata hanya ke nomor anggota tim, dan hanya setelah persetujuan sekolah; selain itu SHADOW.

---

## 18. Isu terbuka

Sistem dibangun dengan nilai bawaan; isu ditutup dengan memperbarui SSOT langsung di `develop`.

| Kode | Isu | Pemutus | Nilai bawaan | Menghambat tugas |
|---|---|---|---|---|
| IT-01 | Titik reset segmen (istirahat, pindah ruang) | Waka Kurikulum | Sesi pertama, setelah istirahat, setelah sesi di ruang lain | RPL-06 |
| IT-02 | Jam nyala PC TU, kebijakan restart/update, IP untuk VM | Admin TI | PC nyala 06.00–16.00 hari sekolah | ST-01 |
| IT-02b | Ada server di ruang TI untuk hub? | Admin TI | Bila tidak: `vm-hub` di PC TU | ST-02 |
| IT-02c | Versi VMware sekolah, siapa admin VM, akses tim ke VM | Admin TI | Workstation Pro 17, akses di lokasi | ST-01 |
| IT-03 | Domain ClassGate | Tim | Domain murah dibeli tim (§4.5) | ST-14 |
| IT-04 | ~~Batas opex~~ **Ditutup 15-12-2026**: mitra Rp0; seluruh biaya ditanggung tim (§4.5) | – | – | – |
| IT-05 | Lisensi model pengenal setelah serah terima | Pembimbing | Utamakan Apache/MIT | SC-08 |
| IT-06 | Nomor WA Business, akun Meta, persetujuan templat oleh Guru BK; mitra tidak membayar biaya pesan | Mitra, Guru BK | SHADOW sampai C500 | ST-13 |
| IT-07 | Retensi lampiran izin | Mitra | 1 tahun ajaran | RPL-09 |
| IT-08 | Contoh format jurnal untuk ekspor | TU | Kolom C200 | RPL-13 |
| IT-10 | Kalender C400/C500 dan serah terima | Pembimbing | Lihat milestone di `TASKS.md` | Semua |
| IT-11 | Jam kirim 06.30–17.00 | Mitra | Ya | RPL-11 |
| IT-12 | Posisi kamera dan stopkontak di pintu kelas; SSID + sandi Wi-Fi untuk kamera; IP reservasi; ada *client isolation*/SSID khusus perangkat? | Mitra, Admin TI | Diajukan M0 | ST-09 |
| IT-13 | ~~Model kamera~~ **Ditutup 14-12-2026**: Tapo C100 Wi-Fi; cadangan A/B1/B2/C di §4.3 | Tim + mitra | – | – |
| IT-14 | Consent wali murid kelas percontohan + kode aktivasi | Mitra | Formulir dibagikan M0 | SC-11, RPL-16 |
| IT-15 | Wi-Fi 2,4 GHz WPA2-PSK untuk ESP32 | Admin TI | Tersedia | ST-10 |
| IT-16 | Firewall sekolah mengizinkan keluar TCP/UDP 7844 dan HTTPS ke Meta | Admin TI | Diizinkan | ST-14, ST-13 |

---

## 19. Glosarium

**AAL**: tingkat kepastian bukti. **AIG**: Attendance Integrity Graph (aturan kasus integritas). **Cakupan**: kelayakan kamera selama jendela masuk sesi. **ESS**: Early Support Signal. **Gate line**: garis virtual di pintu untuk menentukan arah masuk. **Hub**: server pusat (FastAPI + PostgreSQL). **LANJUTAN**: status hadir yang diwariskan dari sesi sebelumnya dalam satu segmen. **Node**: VM pemroses wajah di PC TU. **PAD**: Presentation Attack Detection (anti-pemalsuan). **PNC**: Parent Notification with Context. **PQT**: Placement Qualification Test (uji kelayakan penempatan kamera, skenario S1–S7). **Segmen**: rangkaian sesi berurutan di ruang yang sama tanpa titik reset. **SHADOW**: mode notifikasi tanpa memanggil API Meta. **Tainted**: sesi dengan cakupan DEGRADED/DOWN. **T1**: lintasan yang tidak cukup kualitas untuk dikenali.

---

## 20. Riwayat perubahan SSOT

| Versi | Tanggal | Oleh | Perubahan |
|---|---|---|---|
| 1.0.0 | 14-12-2026 | Kelompok 11 | Versi awal dari C200.01 dan C300; SSOT-CHG-01 s.d. 07 |
| 1.1.0 | 14-12-2026 | Kelompok 11 | Kamera dikunci Tapo C100 Wi-Fi (CHG-03, CHG-05 direvisi; §4.3 uji penerimaan Wi-Fi + pengerasan; §12.1); uji internal L0–L3 (CHG-08, §15.1); kebijakan relawan (§17); IT-12 direvisi, IT-13 ditutup |
| 1.1.1 | 14-12-2026 | Kelompok 11 | Pemilik repo GitHub = Hersanda (akun Pro); langkah ruleset di §16.1 |
| 1.1.2 | 14-12-2026 | Kelompok 11 | §16.9 prosedur pengambilalihan tugas dan validator pengganti |
| 1.2.0 | 14-12-2026 | Kelompok 11 | Repo dijadikan **publik** (persetujuan mitra + dosen): §16.1 diganti (pemilik bebas, secret scanning, Actions fork, LICENSE, daftar yang tidak boleh di-commit) |
| 1.3.0 | 15-12-2026 | Kelompok 11 | Tapo C100 sudah dibeli; §4.5 pemasangan tanpa bor + daftar belanja tim; IT-04 ditutup (mitra Rp0); IT-03, IT-06 direvisi |
| 1.4.0 | 16-12-2026 | Kelompok 11 | Alur kerja dilonggarkan: langsung di `develop`, tanpa PR/review/ruleset/`contract-change` wajib; review opsional; rilis `develop → main` tanpa PR |
| 1.4.1 | 23-12-2026 | RPL | §9.7: pilihan tindak lanjut W-03, batas baca catatan privat, dan penayangan kartu DITAHAN (dari C300 §8.2 dan C200 UC-08) |
| 1.12.0 | 23-12-2026 | RPL | §9.10: istilah tambahan, ukuran sasaran, dan kontras layar; §10.1: arti `sesi_ids` kosong pada izin |
| 1.15.0 | 28-12-2026 | ST + SC (diambil alih) | §9.1, §13: wajah dipotong dari gambar asli kamera; `min_face_px` memakai piksel gambar asli |
| 1.16.0 | 28-12-2026 | ST + SC (diambil alih) | §9.1: keputusan `DETECTED` saat melintas; template rata-rata lima gambar per pose |
| 1.17.0 | 28-12-2026 | ST + SC (diambil alih) | §9.1: frontalitas linier agar wajah lurus menggantikan wajah menyamping |
| 1.18.0 | 28-12-2026 | ST + SC (diambil alih) | §9.1: pendaftaran memilih 5 dari 10 gambar per pose dan mengulang pose yang lemah |
| 1.19.0 | 28-12-2026 | SC (diambil alih) | §15.1: uji relawan bertahap dan label dari operator; §17: gambar relawan di laporan hanya dengan izin terpisah |
| 1.14.0 | 28-12-2026 | ST + SC (diambil alih) | §9.1: potongan masukan PAD dan penyelarasan; manifest model memakai `status`, node hanya memuat model `terkunci` |
| 1.13.0 | 28-12-2026 | ST (diambil alih) | §13: gambar kamera yang terlambat > 1,5 s dilaporkan `DEGRADED` dan sambungan diulang |
| 1.12.1 | 27-12-2026 | RPL | §4.3: latensi kamera boleh diukur lewat TCP 554 karena C100 dapat mengabaikan ICMP |
| 1.11.0 | 23-12-2026 | RPL + ST (diambil alih) | §8.8: pemasangan node dengan kode, akun dari CSV, konsol Admin TI, persetujuan, dan aturan laporan; §10.3: penghapusan ESS dan lampiran |
| 1.10.0 | 23-12-2026 | ST (diambil alih) | §11.1, §12.3: path webhook lengkap dan sertifikat hub; `/api/v1/portal/izin` untuk wali murid lewat tunnel; hash `log_audit` memuat waktu |
| 1.9.0 | 23-12-2026 | ST (diambil alih) | §7: node melapor DEGRADED selama model atau profil penempatan belum ada; field `peran` dan `berkas` di manifest model |
| 1.8.0 | 23-12-2026 | ST (diambil alih) | §8.7: `nama`, `guru`, `guru_ids` untuk verifikasi lokal; §9.4: cara hub memproses `LOCAL_VERIFY` |
| 1.7.0 | 23-12-2026 | ST (diambil alih) | §9.6: hasil kirim tidak diketahui tidak diulang, keputusan terkunci setelah kirim dimulai; §10: kolom klaim outbox |
| 1.6.0 | 23-12-2026 | ST (diambil alih) | §13: rumus cakupan sesi dan tiga ambang kesehatan kamera yang wajib diukur |
| 1.5.0 | 23-12-2026 | ST (diambil alih) | §8.6: tanda tangan `ack`, arti `config_version`, `opt_in`, dan `placement_profile.versi = 0`; §10.1: tiket perangkat tanpa siswa, `node.perintah`; §10.2: `event_outbox.disinkron_pada` |
