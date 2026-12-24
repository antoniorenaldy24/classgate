# Alat SC-02

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-02.
Rujukan: SSOT §17, TASKS.md SC-02, [docs/sc02/README.md](../../docs/sc02/README.md).

Alat ini menyiapkan bagian teknis SC-02 tanpa melakukan perekaman wajah atau
memuat data asli. Bagian fisik (relawan, persetujuan, rekaman, serangan foto)
tetap dikerjakan manusia; lihat [panduan SC-02](../../docs/sc02/README.md).

## Isi

- `validate-labels` — validasi format dan kecukupan `labels.csv` (≥ 15
  pseudonim `R01`–`R99`, ≥ 10 masuk + ≥ 3 keluar per identitas, ± 1/3 tidak
  terdaftar, waktu ISO 8601 berzona, `ya`/`tidak`, tanpa nama asli).
- `validate-attacks` — validasi log serangan foto cetak/layar HP (≥ 40
  percobaan, kedua media, pseudonim saja).
- `keygen` — buat kunci AES-256 32 byte (izin `0600`) **di luar repo**.
- `encrypt-file` / `decrypt-file` — enkripsi/dekripsi wadah `.cgv`
  (AES-256-GCM per blok via `classgate_common.crypto`, AAD urutan blok).
- `record` — tarik RTSP (TCP, video saja `-map 0:v:0 -an -c:v copy`, MPEG-TS)
  dari relay lab L2 lalu tulis **langsung terenkripsi** ke `.cgv`; manifest
  `.cgv.json` menyimpan metadata tanpa URL/kredensial.

Semua jalur berkas kunci, rekaman, dan plaintext wajib berada di luar repo Git;
alat menolak path di dalam repo. `.cgv`, `*.key`, dan rekaman sudah diabaikan
Git sebagai lapisan tambahan.

## Contoh pemakaian

Jalankan dari akar repo dengan `uv run --all-packages`.

```sh
# Kunci di luar repo (jangan commit/chat)
uv run --all-packages python -m tools.sc02 keygen \
  --key-file ~/classgate-data/sc02/keys/sc02.key

# Rekam lewat relay MediaMTX L2 (URL tanpa kredensial dari env)
export CLASSGATE_RTSP_URL='rtsp://<LAB_RTSP_HOST>:8554/live'
uv run --all-packages python -m tools.sc02 record \
  --source env:CLASSGATE_RTSP_URL \
  --key-file ~/classgate-data/sc02/keys/sc02.key \
  --out ~/classgate-data/sc02/encrypted/sesi-01.cgv \
  --catatan 'pagi; R01-R05'

# Validasi label dan log serangan (pseudonim saja)
uv run --all-packages python -m tools.sc02 validate-labels \
  --file tools/sc02/labels.csv
uv run --all-packages python -m tools.sc02 validate-attacks \
  --file tools/sc02/log-serangan.csv

# Dekripsi sementara untuk analisis; hapus plaintext setelah selesai
uv run --all-packages python -m tools.sc02 decrypt-file \
  --in ~/classgate-data/sc02/encrypted/sesi-01.cgv \
  --key-file ~/classgate-data/sc02/keys/sc02.key \
  --out ~/classgate-data/sc02/sementara/sesi-01.ts
```

Hentikan `record` dengan `Ctrl+C`: wadah `.cgv` ditutup dengan penanda akhir
terenkripsi. Bila ffmpeg gagal total, tidak ada berkas yang ditinggalkan; bila
ffmpeg berhenti dengan data sebagian, perintah mengembalikan kode 2 dan
manifest/berkas parsial perlu diperiksa sebelum dipakai.

`--source` menerima URL `rtsp://`/`rtsps://` atau `env:NAMA_VARIABEL` agar URL
kamera (bila langsung ke kamera) tidak muncul di argv/riwayat shell. Untuk
SC-02 gunakan URL relay lab tanpa kredensial. Pesan galat dan diagnostik
ffmpeg disanitasi (`rtsp://<disamarkan>`, `tcp://<disamarkan>`); manifest tidak
pernah memuat URL asli. Jangan menempelkan log yang memuat host/kredensial ke
Trello/chat/repo.

## Format dan kompatibilitas

`labels.csv` berkolom `waktu,identitas,arah,terdaftar`; lihat
[docs/sc02/README.md](../../docs/sc02/README.md) untuk aturan lengkap dan
contoh sintetis. Validator memakai `parse_labels_csv` dari
`classgate_node.vision.pipeline`, sehingga format yang sama dipakai SC-01,
SC-10, SC-12, SC-13, dan SC-19.

## Uji

```sh
uv run --all-packages pytest tests/test_sc02.py -q
```

Uji memakai data sintetis dan proses ffmpeg palsu; tidak membuka kamera dan
tidak menulis wajah/rekaman asli.
