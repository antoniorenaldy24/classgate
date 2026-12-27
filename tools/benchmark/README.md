# Benchmark pipeline visi (SC-01)

Tujuan: mengukur latensi, throughput, pemakaian CPU/RAM, dan kestabilan stream
untuk kandidat pipeline node ClassGate, sebagai masukan gerbang G-1..G-3 dan
uji penerimaan Wi-Fi.

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-01.
Rujukan: SSOT §4.3, §5.2, §6, §8.5, §13, §15, §15.1, §17; TASKS.md SC-01.

Harness hanya memproses citra di RAM. Laporan tidak pernah memuat citra wajah,
video, kredensial RTSP, nama siswa/guru, atau isi `.env`.

## Cakupan pengukuran

Mode `full` (default), dari berkas video atau URL RTSP:

1. **Decode 720p vs 1080p** — latensi baca+decode+resize per frame untuk target
   1280×720 dan 1920×1080.
2. **Detektor wajah (G-1)** — YuNet (`--yunet-model`) dan SCRFD-500M
   (`--scrfd-model`).
3. **Pengenal wajah (G-2)** — SFace w600k (`--sface-model`), MobileFaceNet w600k
   (`--mobilefacenet-model`), dan IResNet-50 w600k (`--iresnet-model`).
   Latensi diukur per panggilan `embed` untuk batch 3 crop teralinyemen 112×112.
4. **PAD pasif (G-3)** — MiniFASNet (`--pad-model`) untuk batch 3 crop.

Mode `rtsp-soak` mengukur jumlah putus, waktu pulih, dan persen frame hilang
pada stream RTSP.

Setiap workload mencatat latensi median, p95 (nearest-rank), rata-rata,
minimum/maksimum, jumlah sampel, CPU % per vCPU, CPU % satu inti, RSS sebelum/
sesudah, RSS puncak, dan ΔRSS. Model ONNX tidak di-commit; tanpa path model,
workload model ditandai `skipped` dan decode tetap diukur. Jalankan
`make models` lebih dulu untuk mengunduh kandidat ke `models/` (lihat
`tools/models/README.md`).

## Perintah

Decode dari berkas video (laporan internal):

```sh
python -m tools.benchmark \
    --source data/video-sintetis.mp4 \
    --machine laptop-internal \
    --label internal
```

Decode + model dari URL RTSP. Simpan URL/kredensial di variabel lingkungan agar
tidak masuk riwayat shell, repo, atau log:

```sh
export CLASSGATE_RTSP_URL='rtsp://<user>:<pass>@<host>:554/stream1'

python -m tools.benchmark \
    --source env:CLASSGATE_RTSP_URL \
    --machine vm-node-x1 \
    --label internal \
    --yunet-model /path/ke/yunet.onnx \
    --scrfd-model /path/ke/scrfd-500m.onnx \
    --sface-model /path/ke/sface.onnx \
    --mobilefacenet-model /path/ke/mobilefacenet.onnx \
    --iresnet-model /path/ke/iresnet50.onnx \
    --pad-model /path/ke/minifasnet.onnx
```

Uji penerimaan Wi-Fi `rtsp-soak` (default 60 menit):

```sh
python -m tools.benchmark \
    --mode rtsp-soak \
    --source env:CLASSGATE_RTSP_URL \
    --machine vm-node-x1 \
    --label internal \
    --duration-s 3600 \
    --expected-fps 15
```

Keluaran default:

- `reports/benchmark-<tanggal>-<mesin>.json`
- `reports/benchmark-<tanggal>-<mesin>.md`

Mode `rtsp-soak` juga menulis `.log` di sebelah JSON selama berjalan. Bila uji dihentikan, laporan
sebagian tetap ditulis dengan `completed: false` dan tidak pernah lulus.

Laporan yang sudah ada tidak ditimpa: run berikutnya mendapat akhiran `-2`, `-3`, dan seterusnya.

Path dapat diubah dengan `--out-dir`, `--out-json`, `--out-md`, dan
`--tanggal YYYY-MM-DD`. `--out-json` tanpa `--out-md` menulis Markdown di
sebelah JSON.

Kode keluar: `0` bila pengukuran dan penulisan laporan berhasil; `2` bila
masukan tidak valid, model/sumber gagal dibuka, atau `--require-pass` dipakai
dan soak tidak lulus ambang. Laporan tetap ditulis saat `--require-pass` gagal.

## Metrik dan ambang

- **CPU % vCPU** = `waktu CPU / (wall × jumlah vCPU) × 100`. Nilai ini juga
  dicatat per satu inti (`cpu_pct_one_core`) agar tidak ambigu di mesin banyak
  inti.
- **p95** memakai nearest-rank pada sampel latensi setelah warmup.
- **RAM**: RSS saat ini dari `/proc/self/status` di Linux; di macOS nilai
  `ru_maxrss` dipakai sebagai RSS saat ini dan puncak.
- **`rtsp-soak`**:
  - putus dihitung saat stream yang sudah mengalir gagal dibaca/terputus;
    kegagalan menyambung ulang tidak menambah jumlah putus;
  - waktu pulih diukur dari frame baik terakhir sebelum putus sampai frame
    pertama setelah tersambung kembali (konservatif);
  - pembacaan yang mencapai batas 5 s dihitung putus. OpenCV masih mengembalikan
    sisa frame lama sesudahnya, sehingga laporan sebelum 27-12-2026 dapat
    mencatat putus terlalu sedikit dan waktu pulih terlalu pendek;
  - tabel `outages` memuat jam WIB tiap putus untuk dicocokkan dengan catatan
    `make lab-up`; `loss_while_connected_pct` adalah frame hilang di luar putus
    (tinggi = sinyal lemah, rendah = kamera menghilang utuh);
  - frame hilang = `duration_s × expected_fps − frames_received`;
  - ambang lulus SSOT §4.3: putus ≤ 1 kali, waktu pulih ≤ 10 s, frame hilang
    ≤ 2%, dan tidak ada putus yang belum pulih.
- **G-1/G-2/G-3**: harness mengukur latensi/CPU/RAM. Recall, FRR/FMR, dan
  APCER/BPCER membutuhkan data berlabel dan kalibrasi terpisah; laporan ini
  tidak mengklaim akurasi tersebut.

## Label dan aturan laporan

- `--label internal` (default) untuk laporan VM laptop / L2. Laporan ini
  **bukan** laporan PC TU dan tidak boleh dipakai untuk keputusan G-1..G-3.
- `--label pc-tu` hanya untuk laporan asli yang dijalankan di PC TU
  (`vm-node-x1`). Keputusan G-1..G-3 hanya memakai laporan `pc-tu` ini.
- Kolom `verification` selalu `belum` sampai pemilik task mengisi verifikasi
  manusia; harness tidak pernah menulis klaim "terverifikasi".
- Laporan VM laptop (internal) dan laporan PC TU asli di-commit terpisah, tanpa
  citra/video.

## Sanitasi dan batasan

- URL RTSP/remote disanitasi menjadi `scheme://host[:port]/path`; userinfo,
  query, dan fragmen dibuang. Berkas lokal disanitasi menjadi `file:<basename>`.
- `--source env:NAMA` membaca nilai dari lingkungan tanpa mencetak nilainya,
  termasuk saat error.
- Nama mesin berasal dari `--machine`; jangan isi nama pribadi atau nama siswa.
- Model ONNX hanya dimuat dari path lokal yang diberikan; tidak ada unduhan
  otomatis dan tidak ada berkas model yang di-commit.
- Laporan ini belum menggantikan run fisik di VM `vm-node-x1` maupun PC TU;
  dependensi J-06, SC-02, dan ST-01 tetap diperlukan untuk angka final.

## Uji

```sh
uv run --all-packages pytest tests/test_benchmark.py -q
```

Uji memakai video sintetis, frame di RAM, dan backend palsu
(`FakeFaceDetector`, `FakeRecognizer`, `FakePad`, capture soak palsu) tanpa
citra/data asli, model ONNX, atau kredensial.
