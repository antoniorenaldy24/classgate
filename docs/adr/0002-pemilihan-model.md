# ADR-0002: Pemilihan model, registri model, dan kunci `model_version`

- Status: proposed
- Tanggal: 2026-12-22
- Pemilik: Hersanda Muhammad Alfarizi (SC)
- Rujukan: SSOT §3 (INV-02, INV-13), §6, §8, §13, §15, §15.1, §16.6, §17;
  TASKS.md SC-17; ADR-0001; IT-05

> **Catatan status.** Registri `models/manifest.yaml`, pengunduh `make models`,
> dan penguncian identitas `model_version` sudah diterapkan dan diuji. Namun
> **angka hasil G-1..G-3 belum ada** karena rekaman berlabel SC-02, laporan
> SC-19, laporan benchmark model SC-01, dan akses PC TU/ST-01 belum tersedia.
> Karena itu ADR ini berstatus `proposed`: jangan menganggap tabel gerbang di
> bawah sebagai klaim lulus, dan jangan memakai model untuk enrolmen siswa
> sampai G-2 dikunci berdasarkan pengukuran nyata.

## Konteks

SSOT §6 mengunci OpenCV (≥ 4.10) dan ONNX Runtime CPU (≥ 1.19) untuk visi
node. SSOT §15 menetapkan tiga gerbang benchmark model yang harus lulus pada
perangkat dan data yang benar sebelum enrolmen siswa:

| Gerbang | Kandidat | Kriteria lulus (angka SSOT §15) | Cadangan |
|---|---|---|---|
| G-1 Detektor | YuNet; SCRFD-500M | recall wajah ≥ 80 px **≥ 98%** pada rekaman uji; CPU pipeline **≤ 50%** vCPU VM | turunkan ke 720p/10 fps |
| G-2 Pengenal | SFace; MobileFaceNet w600k; IResNet-50 w600k | 3 crop + PAD **≤ 1,5 s/siswa**; FRR **≤ 5%** pada FMR **< 1%** | model paling akurat yang lolos; bila seri, utamakan Apache/MIT |
| G-3 PAD | MiniFASNet atau setara | APCER **≤ 5%** dan BPCER **≤ 5%** pada **≥ 40** serangan + data asli | PAD hanya penanda (`PAD_ALERT`), keputusan ke audit guru |

Konsekuensi SSOT §15: template terikat pada `model_version`; **enrolmen siswa
hanya setelah G-2 dikunci**; mengganti model berarti enrolmen ulang. Oleh sebab
itu identitas berkas model dan string `model_version` harus stabil, dapat
diaudit, dan tidak boleh berubah diam-diam.

Repo bersifat publik. SSOT §17 dan INV-13 melarang meng-commit data pribadi,
citra wajah, kredensial, atau `.env`; bobot model juga tidak boleh di-commit
bila lisensinya tidak mengizinkan redistribusi. Lisensi model pengenal setelah
serah terima masih dicatat sebagai isu terbuka IT-05 (utamakan Apache/MIT).

## Keputusan

1. **Registri tunggal.** `models/manifest.yaml` menjadi sumber kebenaran untuk
   nama kandidat, versi, peran, `model_version`, nama berkas lokal, `sha256`,
   lisensi, dan URL HTTPS resmi. Format dan validasinya didokumentasikan di
   `tools/models/README.md`. Bobot tidak pernah masuk Git (`models/*` diabaikan
   kecuali `models/manifest.yaml`); `make models` mengunduh ke `models/` dan
   memverifikasi `sha256` sebelum menulis berkas akhir secara atomik.
2. **Kunci `model_version` per kandidat.** Nilai berikut dikunci bersama
   konstanta runtime di `node/classgate_node/vision/` dan diuji di
   `tests/test_model_registry.py`. Perubahan nama berkas, digest, preprocessing, urutan
   kelas, atau string `model_version` **wajib lewat ADR baru** sebelum C500 dan
   memicu enrolmen ulang.

   | Peran | `nama` manifest | `model_version` terkunci | Kelas/konstanta runtime |
   |---|---|---|---|
   | detector | `yunet` | `yunet` | `YuNetFaceDetector.model_version` |
   | detector | `scrfd-500m` | `scrfd-500m` | `ScrfdFaceDetector.model_version` |
   | recognizer | `sface-w600k` | `sface-w600k-v1` | `SFaceRecognizer.model_version` |
   | recognizer | `mobilefacenet-w600k` | `mobilefacenet-w600k-v1` | `MobileFaceNetRecognizer.model_version` |
   | recognizer | `iresnet50-w600k` | `iresnet50-w600k-v1` | `IResNet50Recognizer.model_version` |
   | pad | `minifasnet-v2` | `minifasnet-v2` | `MiniFASNetPad.model_version` |

3. **Fase pengujian/L2.** Karena SFace berlisensi Apache-2.0 dan YuNet MIT,
   keduanya menjadi jalur pengembangan sementara yang diutamakan untuk uji L1/L2
   (`yunet`, `sface-w600k-v1`) sampai benchmark G-1/G-2 tersedia. Kandidat lain
   tetap terdaftar untuk perbandingan dan hanya boleh dipakai sesuai lisensinya.
   Pilihan pemenang G-1..G-3 **belum ditetapkan** oleh ADR ini.
4. **Lisensi tercatat apa adanya.** Ringkasan:

   | Kandidat | Lisensi/bukti | Status untuk produksi |
   |---|---|---|
   | YuNet | MIT (LICENSE direktori OpenCV Zoo `face_detection_yunet`) | boleh dipakai; atribusi MIT dipertahankan |
   | SFace | Apache-2.0 (LICENSE direktori OpenCV Zoo `face_recognition_sface`) | boleh dipakai; utamakan Apache/MIT sesuai IT-05 |
   | SCRFD-500M, MobileFaceNet w600k, IResNet-50 w600k | Kode InsightFace MIT, tetapi README Model Zoo menyatakan **semua model hanya untuk riset non-komersial** | hanya untuk benchmark/riset; jangan dianggap lisensi terbuka sampai IT-05 diputuskan |
   | MiniFASNet | Kode `minivision-ai/Silent-Face-Anti-Spoofing` Apache-2.0; bobot `.pth` tidak dinyatakan eksplisit; konversi ONNX pihak ketiga (`QingHeYang/Silent-Face-Anti-Spoofing-onnx`) Apache-2.0; pertanyaan upstream masih terbuka | **belum boleh diklaim aman untuk produksi**; perlu konfirmasi lisensi bobot dan hasil G-3 |

   Model dari InsightFace hanya diunduh dari release resmi `model-zoo`
   (`buffalo_sc.zip` untuk SCRFD-500M dan MobileFaceNet, `buffalo_l.zip` untuk
   IResNet-50) setelah arsip dan anggota diverifikasi `sha256`. MiniFASNet
   diunduh dari commit konversi ONNX yang dipin. Tidak ada bobot yang
   di-commit ke repo.

## Angka hasil pengukuran

Belum ada angka G-1..G-3 yang dapat diklaim. Tabel ini wajib diisi dengan
laporan PC TU (`--label pc-tu`) dan data yang diizinkan sebelum status ADR
dinaikkan menjadi `accepted`.

| Gerbang | Metrik (ambang SSOT) | Hasil terukur | Status |
|---|---|---|---|
| G-1 | recall wajah ≥ 80 px (target ≥ 98%) | belum ada | menunggu SC-01/PC TU dan rekaman SC-02 |
| G-1 | CPU pipeline (target ≤ 50% vCPU VM) | belum ada | menunggu ST-01/PC TU |
| G-2 | 3 crop + PAD (target ≤ 1,5 s/siswa) | belum ada | menunggu benchmark SC-01 dengan model terunduh |
| G-2 | FRR (target ≤ 5%) pada FMR < 1% | belum ada | menunggu SC-02/SC-19; klaim FMR butuh ≥ 300 perbandingan impostor tanpa salah terima |
| G-3 | APCER ≤ 5% | belum ada | menunggu SC-02/SC-19; butuh ≥ 40 serangan, ≥ 60 untuk klaim aturan tiga |
| G-3 | BPCER ≤ 5% | belum ada | menunggu SC-02/SC-19 dan konfirmasi lisensi bobot |

Laporan benchmark internal VM laptop yang ada saat ini (`reports/benchmark-
2026-12-22-vm-laptop*.json`) berlabel internal dan workload model berstatus
`skipped`; angka tersebut tidak memenuhi syarat G-1..G-3 dan tidak boleh
dipakai untuk mengisi tabel di atas.

## Alternatif yang dipertimbangkan

- **Mengunci satu pemenang G-2 sekarang tanpa benchmark.** Ditolak: tidak ada
  data FRR/FMR/latensi pada rekaman SC-02 atau PC TU; memilih berdasarkan nama
  atau lisensi saja akan melanggar SSOT §15.
- **Meng-commit bobot ke repo.** Ditolak: repo publik, lisensi InsightFace
  non-komersial, lisensi bobot MiniFASNet belum jelas, dan ukuran berkas besar.
- **Hanya mendaftarkan model berlisensi Apache/MIT.** Ditolak untuk saat ini:
  kandidat pembanding InsightFace tetap dibutuhkan untuk benchmark G-1/G-2;
  manifest mencatat batasannya dan `make models` tidak mendistribusikan ulang
  bobot. Bila IT-05 melarang, kandidat tersebut dapat dihapus lewat ADR baru
  tanpa mengubah protokol.
- **Memakai sumber cermin/huggingface tidak resmi.** Ditolak: sumber harus
  resmi dan dipin; semua URL saat ini berasal dari OpenCV Zoo, InsightFace
  release, atau commit konversi yang tercatat.

## Dampak

- Node tidak menambah dependensi baru untuk registri; `tools/models` memakai
  `urllib`, `zipfile`, `hashlib`, dan PyYAML yang sudah ada di workspace.
- `make models` kini berfungsi dan dapat dipanggil berulang; berkas valid
  dilewati. Mengunduh semua kandidat mencakup arsip besar `buffalo_l.zip`
  (~289 MB) dan hasil ekstrak IResNet-50 (~174 MB); gunakan `--only` untuk
  pengujian cepat.
- Penambahan/perubahan model tidak mengubah kontrak event; `model_version`
  tetap dikirim di `DETECTED`/`ENROLLED` dan mengikat template siswa.
- Bila lisensi InsightFace tidak dapat diterima untuk serah terima, pengganti
  berlisensi Apache/MIT harus dipilih lewat ADR baru dan enrolmen ulang
  dilakukan sebelum C500.
- ADR-0001 (MiniFASNet) tetap `proposed`; catatan lisensi bobotnya belum
  berubah.

## Tindak lanjut

- SC-01/ST-01: jalankan benchmark penuh dengan model hasil `make models` di PC
  TU (`--label pc-tu`) untuk G-1/G-2; isi angka recall, CPU, latensi.
- SC-02/SC-19: siapkan data berlabel sesuai persetujuan (di luar Git), hitung
  FRR/FMR, APCER/BPCER, dan lengkapi tabel angka di atas.
- SC-12: kalibrasi `tau_match`, `delta_margin`, `tau_pad` setelah data dan model
  terpilih tersedia.
- Pembimbing/IT-05: putuskan kelayakan lisensi model InsightFace dan konfirmasi
  lisensi bobot MiniFASNet; perbarui ADR-0001/ADR-0002 bila ada perubahan.
- Setelah semua angka dan lisensi jelas, naikkan status ADR ini menjadi
  `accepted`; perubahan `model_version` sesudah C500 wajib lewat ADR baru.
