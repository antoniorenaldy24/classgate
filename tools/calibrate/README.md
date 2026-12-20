# Kalibrasi ambang dan laporan akurasi (SC-12)

Tujuan: menghitung usulan `tau_match`, `delta_margin`, dan `tau_pad` dari skor
uji, serta menyiapkan laporan `docs/c500/akurasi.md`.

Pemilik: SC — Hersanda Muhammad Alfarizi.
Rujukan: SSOT §13, §14.1, §14.2 (TC-33), §15.1; TASKS.md SC-12.

> **Data lapangan wajib disiapkan manusia.** Alat ini tidak mengambil rekaman,
> tidak menjalankan model, dan tidak membaca citra. Ia hanya mengolah skor yang
> sudah dihitung dari data yang diizinkan (SSOT §17). Tanpa data SC-02/SC-13,
> angka yang dihasilkan hanya contoh/sintetis dan **bukan klaim akurasi**.

## Status dependensi

- SC-10 (TrackDecider/pipeline) sudah tersedia.
- SC-13 (PQT dan profil penempatan) sudah tersedia di `tools/pqt/`; alat ini
  tetap tidak bergantung pada kode PQT dan dapat menerima skor dari pipeline
  mana pun.
- Data L2/L3 dan `model_version` final menunggu SC-02, SC-01, dan SC-17.

## Format data

### 1. `match_scores.csv`

Satu baris = satu percobaan kemiripan.

| Kolom | Wajib | Arti |
|---|---|---|
| `score` | ya | Skor kemiripan 0..1 (cosine similarity) |
| `label` | ya | `genuine`/`asli` atau `impostor`/`palsu` |
| `margin` | tidak | `top1_score - top2_score`, 0..1; diperlukan untuk `delta_margin` |
| `source` | tidak | Catatan asal (mis. `L2-R01`, nama model) |

Contoh (skor fiktif, bukan hasil pengukuran):

```csv
score,label,margin,source
0.91,genuine,0.31,L2-contoh
0.88,genuine,0.27,L2-contoh
0.42,impostor,0.03,L2-contoh
0.35,impostor,0.01,L2-contoh
```

- `genuine` = pasangan orang yang sama; `impostor` = pasangan orang berbeda.
- Untuk `delta_margin`, isi `margin` untuk **semua** baris. Baris tanpa margin
  membuat `delta_margin` dilewati atau dihitung dari subset (lihat peringatan).
- Jangan menulis nama asli, NISN, atau nomor telepon di `source`; gunakan
  pseudonim `R01..R15`/`siswa_id` fiktif.

### 2. `pad_scores.csv`

Satu baris = satu crop/sampel PAD.

| Kolom | Wajib | Arti |
|---|---|---|
| `score` | ya | Skor keaslian 0..1 (makin tinggi makin asli) |
| `label` | ya | `bona_fide`/`asli` atau `attack`/`serangan` |
| `source` | tidak | Catatan asal (mis. `L2-R01`, `foto-cetak`) |

Contoh (skor fiktif):

```csv
score,label,source
0.93,bona_fide,L2-contoh
0.22,attack,foto-cetak
0.31,attack,layar-hp
```

## Menjalankan

Dari akar repo:

```bash
export PATH="$HOME/.local/bin:$PATH"

uv run python -m tools.calibrate \
  --match-csv data/match_scores.csv \
  --pad-csv data/pad_scores.csv \
  --dataset "L2 pintu tiruan 2027-01" \
  --model-version sface-w600k-v1 \
  --operator "SC" \
  --out-json tools/calibrate/out/calibration.json \
  --out-md docs/c500/akurasi.md
```

- `--out-json` default `tools/calibrate/out/calibration.json` (diabaikan Git).
- `--out-md` opsional; tanpa itu laporan hanya JSON.
- `--parameters` opsional: JSON ConfigSync untuk membaca nilai awal. Tanpa itu
  nilai awal memakai SSOT §13 (`tau_match=0,65`, `delta_margin=0,05`,
  `tau_pad=0,70`).
- `--target-fmr` default `0.01`; `--target-apcer` default `0.05`.
- `--require-sufficient` mengembalikan kode keluar 2 bila jumlah sampel belum
  memenuhi aturan tiga.

Contoh membaca parameter awal dari berkas config:

```bash
uv run python -m tools.calibrate \
  --match-csv data/match_scores.csv \
  --pad-csv data/pad_scores.csv \
  --parameters config-node.json \
  --out-md docs/c500/akurasi.md
```

## Cara memilih ambang

### `tau_match`

- `tau_match` (usulan utama) = ambang tepat di atas skor impostor tertinggi,
  sehingga **0 salah terima** pada data uji.
- `tau_match_target` = ambang minimum yang memenuhi FMR < target secara
  empiris; nilainya lebih rendah dan FRR-nya lebih kecil, tetapi belum tentu
  didukung aturan tiga.
- Keduanya dilaporkan. Nilai konservatif dipakai sebagai default usulan karena
  SSOT §15.1 mensyaratkan ≥ 300 perbandingan impostor tanpa salah terima untuk
  klaim FMR < 1%.

### `delta_margin`

- Dihitung dari `margin = top1_score - top2_score`.
- `delta_margin` = di atas margin impostor tertinggi (0 salah terima).
- `delta_margin_target` = ambang minimum yang memenuhi target FMR pada margin
  impostor.
- Bila `margin` tidak tersedia, `delta_margin` tidak diusulkan.

### `tau_pad`

- `tau_pad` = ambang terendah yang memenuhi APCER ≤ target. Karena ambang
  serendah mungkin, BPCER ikut minimum.
- `tau_pad_zero_apcer` = di atas skor serangan tertinggi (0 serangan lolos),
  sebagai pembanding konservatif.
- SSOT §15 mensyaratkan ≥ 40 serangan; aturan tiga untuk APCER ≤ 5%
  membutuhkan ≥ 60 serangan tanpa serangan lolos.

### Aturan tiga

- FMR < 1%: minimal 300 perbandingan impostor tanpa salah terima
  (`3/300 = 1%`).
- APCER ≤ 5%: minimal 60 serangan tanpa serangan lolos (`3/60 = 5%`).
- Bila jumlah sampel kurang, laporan menandai data belum memadai. Jangan
  mengubah `parameter_sistem` produksi atau menulis klaim final.

## Keluaran

JSON memuat:

- `match` dan `pad` beserta ambang, metrik, dan peringatan;
- `parameter_lama`, `parameter_baru`, dan `perubahan`;
- `audit_note` siap dipakai di `log_audit`;
- `data_sufficient` (jumlah sampel) dan `zero_error_claim_supported` (ambang
  konservatif `tau_match`/`tau_pad_zero_apcer` didukung aturan tiga).

Markdown memuat tabel ambang, FMR/FRR, APCER/BPCER, batas atas 95%, aturan tiga,
dan keterbatasan. Laporan yang di-commit ke `docs/c500/akurasi.md` harus diberi
label data dan `model_version`; jangan menyalin angka sintetis sebagai hasil
lapangan.

## Menerapkan hasil

1. Periksa laporan dan pastikan dataset/model sesuai.
2. Minta verifikasi manusia (pemilik task) membaca diff dan hasil.
3. Ubah `parameter_sistem` lewat ConfigSync, bukan dengan mengedit kode node.
4. Catat perubahan di `log_audit`: nilai lama, nilai baru, dataset, model,
   tanggal, operator, dan alasan.
5. Jalankan ulang TC-33/pipeline untuk memastikan tidak ada regresi.

## Uji

Tes unit memakai skor sintetis dan tidak menyentuh citra:

```bash
uv run pytest tests/test_calibrate.py -q
```

TC-33 pada data nyata baru bisa diklaim setelah data SC-02/SC-13 tersedia dan
manusia memverifikasi hasilnya.
