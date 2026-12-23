# ADR-0001: PAD pasif MiniFASNet di balik PresentationAttackDetector

- Status: proposed
- Tanggal: 2026-12-16
- Pemilik: Hersanda Muhammad Alfarizi (SC)
- Rujukan: SSOT §5.2, §6, §8.5, §9.1, §13, §15 (G-3), §16.6; TASKS SC-09, SC-17

## Konteks

Node membutuhkan PAD pasif sebelum pencocokan wajah. Menurut SSOT §9.1, setelah
quality gate, lintasan dengan skor PAD rata-rata < `tau_pad` menghasilkan
`PAD_REJECT` (lampu merah); selain itu baru dilakukan pencocokan 1:N ke roster
sesi aktif. Antarmuka yang tersedia adalah
`PresentationAttackDetector.score(crops) -> float`, dengan skor keaslian 0..1
(makin tinggi makin asli).

SSOT §6 mengunci inferensi ke ONNX Runtime CPU ≥ 1.19 untuk pengenal dan PAD
berformat ONNX. Kandidat PAD adalah MiniFASNet "atau setara"; pilihan final
baru dikunci pada G-3/SC-17 setelah evaluasi APCER ≤ 5% dan BPCER ≤ 5% pada
≥ 40 serangan ditambah data asli dari SC-02. Repo bersifat publik, sehingga
bobot model tidak boleh di-commit sebelum lisensi dan sumbernya jelas; kandidat
yang terverifikasi dan batasan lisensinya dicatat di `models/manifest.yaml`
dan `docs/adr/0002-pemilihan-model.md` (status ADR-0002 masih `proposed`).

## Keputusan

1. `node/classgate_node/vision/pad.py` menyediakan `MiniFASNetPad` di balik
   protokol `PresentationAttackDetector`. Inferensi dilakukan backend
   `PadBackend.infer(blob)` yang dapat diinjeksi; backend default
   `OnnxRuntimePadBackend` memakai ONNX Runtime CPU dengan pengaturan
   deterministik (1 thread intra/inter-op, eksekusi sekuensial). Berkas model
   dimuat dari path yang diberikan pemanggil dan tidak di-commit. `FakePad`
   tersedia untuk pengujian pipeline tanpa model.
2. Preprocessing default mengikuti kode rujukan MiniFASNet
   (`minivision-ai/Silent-Face-Anti-Spoofing`): crop BGR di-resize ke 80×80,
   dikonversi ke float32 CHW pada rentang 0..255 (di upstream `ToTensor`
   mengembalikan `img.float()` tanpa membagi 255), tanpa swap kanal dan tanpa
   mean/std; crop grayscale dikonversi ke BGR. Asumsi ini dapat dikonfigurasi
   lewat `input_size`, `pixel_scale`, `mean`, `std`, dan `swap_rb`, dan wajib
   diverifikasi ulang terhadap berkas ONNX yang dipilih pada SC-17.
3. Keluaran model dianggap logits tiga kelas dengan softmax di luar model;
   `outputs_probabilities=True` disediakan untuk ekspor yang sudah memuat
   softmax. Indeks kelas wajah asli default 1 (sesuai pemeriksaan `label == 1`
   pada `test.py` upstream) dan dapat diubah lewat `real_class_index`. Skor
   lintasan adalah rata-rata aritmetika probabilitas kelas asli dari seluruh
   crop; `assess()` menyatakan lulus bila skor ≥ `tau_pad` (ditolak hanya bila
   < `tau_pad`, sesuai SSOT §9.1).
4. `tau_pad` default 0,70 diambil dari SSOT §13 (bukan ambang tebakan);
   `MiniFASNetPad.from_parameters()` membacanya dari parameter ConfigSync.
   Kalibrasi tetap dilakukan pada SC-12.
5. Semua operasi hanya di RAM; modul tidak menulis citra ke disk (INV-01).

### Catatan lisensi

- Repositori upstream `https://github.com/minivision-ai/Silent-Face-Anti-Spoofing`
  (Minivision) mencantumkan berkas `LICENSE` berlisensi Apache-2.0 pada
  pemeriksaan 2026-12-16.
- Lisensi Apache-2.0 atas kode repositori tersebut **belum tentu** mencakup
  berkas bobot terlatih (`.pth`) atau berkas ONNX hasil ekspor/konversi pihak
  ketiga. Pemeriksaan 2026-12-22 menemukan konversi ONNX
  `QingHeYang/Silent-Face-Anti-Spoofing-onnx` (commit
  `584d4421d7ac42c59e640796f46e886b0095367a`) yang mencantumkan Apache-2.0,
  tetapi pertanyaan lisensi bobot upstream di issue #150 tetap terbuka tanpa
  jawaban pemelihara. Status lisensi bobot **belum final**.
- Karena repo ClassGate publik, bobot dan berkas ONNX tidak di-commit. SC-17
  mencatat nama, versi, sha256, lisensi, dan sumber unduh kandidat di
  `models/manifest.yaml` (lihat `docs/adr/0002-pemilihan-model.md`).
  `make models` mengunduhnya ke `models/` yang diabaikan Git setelah
  verifikasi sha256. Bila lisensi tidak mengizinkan atau hasil G-3 gagal, model
  "setara" yang kompatibel dapat dipakai tanpa mengubah protokol.

## Alternatif yang dipertimbangkan

- **OpenCV DNN sebagai backend default**: dapat memuat ONNX, tetapi SSOT §6
  mengunci ONNX Runtime CPU ≥ 1.19 untuk pengenal dan PAD; OpenCV DNN tetap
  mungkin dipakai sebagai backend injeksi bila diperlukan.
- **PAD aktif (tantangan gerak/blink)**: di luar lingkup PAD pasif dan mengubah
  alur interaksi pengguna; tidak dipilih.
- **Meng-commit bobot model**: ditolak karena repo publik dan lisensi bobot
  belum terverifikasi.
- **Model setara lain (mis. DeepPixBiS)**: masih terbuka untuk G-3 apabila
  MiniFASNet gagal memenuhi APCER/BPCER atau kendala lisensi; protokol dan
  pipeline tidak terpengaruh.

## Dampak

- Dependensi `onnxruntime>=1.19` pada paket `classgate-node` sudah ditambahkan
  pada SC-08 sesuai SSOT §6; tidak ada dependensi baru khusus SC-09.
- TrackDecider/pipeline hanya bergantung pada protokol
  `PresentationAttackDetector`; `FakePad` memungkinkan uji tanpa model.
- APCER/BPCER belum dapat dihitung karena data SC-02 belum tersedia; angka G-3
  tidak boleh diklaim sebelum evaluasi pada data tersebut (SC-12/SC-13/SC-19).
- Perubahan preprocessing atau urutan kelas pada model final dapat mengubah
  skor; nilai tersebut harus tercermin pada `model_version` dan ADR SC-17.

## Tindak lanjut

- SC-17: pilih dan kunci model PAD setelah G-3/SC-01; verifikasi bentuk input,
  preprocessing, dan urutan kelas berkas ONNX; isi `models/manifest.yaml`
  (sha256, lisensi, sumber) dan naikkan status ADR ini menjadi accepted setelah
  bukti lisensi ada.
- SC-12/SC-13/SC-19: hitung APCER/BPCER pada data SC-02, kalibrasi `tau_pad`,
  dan masukkan hasilnya ke laporan G-3.
- SC-10/SC-11: integrasikan `MiniFASNetPad`/`FakePad` lewat protokol dan hapus
  crop dari memori setelah keputusan lintasan.
