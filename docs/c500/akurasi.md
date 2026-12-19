# Laporan Kalibrasi Ambang dan Akurasi (SC-12)

> **Status: belum dikalibrasi.** Dokumen ini adalah kerangka laporan dan
> panduan. Belum ada data lapangan SC-02/SC-13 yang cukup untuk mengisi angka.
> Jangan menganggap tabel kosong sebagai hasil pengukuran.

- Pemilik: Hersanda Muhammad Alfarizi (SC)
- Validator: ST
- Rujukan: SSOT §13, §14.1, §14.2 (TC-33), §15.1; TASKS.md SC-12
- Alat: `tools/calibrate/` (`python -m tools.calibrate`)
- Verifikasi manusia: belum

## 1. Tujuan

Menetapkan usulan ambang produksi:

- `tau_match` dengan FMR < 1% dan dukungan aturan tiga;
- `delta_margin` untuk memisahkan top-1 dari top-2;
- `tau_pad` dengan APCER ≤ 5% dan BPCER minimum.

Hasil akhir harus dicatat di `log_audit` dan diterapkan lewat ConfigSync
(SSOT §13). Laporan ini tidak boleh memuat citra wajah, nama asli, NISN, nomor
telepon, atau rekaman.

## 2. Data yang dibutuhkan

| Data | Sumber | Status |
|---|---|---|
| Skor genuine/impostor | Pipeline SC-08/SC-10 pada rekaman SC-02 | Belum tersedia |
| Margin top-1 − top-2 | Pipeline SC-08/SC-10 pada rekaman SC-02 | Belum tersedia |
| Skor PAD bona fide/attack | SC-09 pada rekaman SC-02 dan ≥ 40 serangan | Belum tersedia |
| `model_version` final | SC-17 setelah G-2/G-3 | Belum dikunci |
| Profil/PQT | SC-13, S1–S7 | Belum tersedia |

Jumlah minimum:

- FMR < 1%: **≥ 300** perbandingan impostor tanpa salah terima (aturan tiga).
- APCER ≤ 5%: **≥ 60** serangan tanpa serangan lolos; SSOT §15 juga
  mensyaratkan **≥ 40** serangan.
- FRR/BPCER: semakin banyak genuine/bona fide semakin sempit batas atas 95%.
  Alat memakai ambang awal 60 sampel untuk peringatan.

## 3. Parameter awal (SSOT §13)

| Parameter | Nilai awal | Status |
|---|---:|---|
| `tau_match` | 0,65 | Menunggu kalibrasi |
| `delta_margin` | 0,05 | Menunggu kalibrasi |
| `tau_pad` | 0,70 | Menunggu kalibrasi |

## 4. Cara menghasilkan laporan

Siapkan `match_scores.csv` dan `pad_scores.csv` sesuai format di
`tools/calibrate/README.md`, lalu jalankan dari akar repo:

```bash
export PATH="$HOME/.local/bin:$PATH"

uv run python -m tools.calibrate \
  --match-csv data/match_scores.csv \
  --pad-csv data/pad_scores.csv \
  --dataset "L2 pintu tiruan <tanggal>" \
  --model-version <model-version> \
  --operator "<nama>" \
  --out-json tools/calibrate/out/calibration.json \
  --out-md docs/c500/akurasi.md
```

Periksa peringatan pada output. Bila `Data memadai (aturan tiga)` masih
`belum`, jangan mengubah parameter produksi dan jangan menulis klaim FMR/APCER
final.

## 5. Hasil kalibrasi

> Belum ada hasil. Tabel ini diisi oleh alat setelah data tersedia.

| Parameter | Nilai awal | Usulan | Selisih | Catatan |
|---|---:|---:|---:|---|
| `tau_match` | 0,65 | — | — | — |
| `delta_margin` | 0,05 | — | — | — |
| `tau_pad` | 0,70 | — | — | — |

### 5.1 Pencocokan wajah

| Metrik | Nilai | Keterangan |
|---|---:|---|
| Jumlah genuine | — | — |
| Jumlah impostor | — | — |
| Jumlah margin | — | — |
| FMR pada `tau_match` | — | target < 1% |
| FRR pada `tau_match` | — | target ≤ 5% |
| Batas atas FMR 95% | — | aturan tiga/Wilson |
| Salah terima | — | — |

### 5.2 PAD

| Metrik | Nilai | Keterangan |
|---|---:|---|
| Jumlah bona fide | — | — |
| Jumlah serangan | — | target ≥ 40/60 |
| APCER pada `tau_pad` | — | target ≤ 5% |
| BPCER pada `tau_pad` | — | minimum |
| Batas atas APCER 95% | — | aturan tiga/Wilson |
| Serangan lolos | — | — |

### 5.3 Bentuk usulan perubahan `parameter_sistem`

JSON keluaran alat sudah berbentuk usulan perubahan, bukan sekadar angka:

| Kunci | Isi |
|---|---|
| `parameter_lama` | nilai `parameter_sistem` sebelum kalibrasi (dari `--parameters` atau SSOT §13) |
| `parameter_baru` | usulan `tau_match`, `delta_margin`, `tau_pad` dari data uji |
| `perubahan` | nilai lama, nilai baru, dan selisih tiap parameter |
| `audit_note` | teks siap tempel ke `log_audit`, termasuk dataset dan status kecukupan data |
| `data_sufficient` | apakah jumlah sampel memenuhi aturan tiga |
| `zero_error_claim_supported` | apakah ambang konservatif nol salah terima/serangan lolos (`tau_match` dan `tau_pad_zero_apcer`) didukung aturan tiga |

Contoh alur penerapan (nilai diisi setelah kalibrasi nyata):

```text
parameter_lama: tau_match=0,65  delta_margin=0,05  tau_pad=0,70
parameter_baru: tau_match=<usulan>  delta_margin=<usulan>  tau_pad=<usulan>
audit_note: "Usulan kalibrasi dari <dataset> (model <versi>): ..."
```

Perubahan hanya boleh diterapkan bila `data_sufficient` dan
`zero_error_claim_supported` bernilai `true`, setelah manusia memverifikasi
laporan. Penerapan dilakukan lewat ConfigSync dan dicatat di `log_audit`.

## 6. Aturan tiga

- Klaim **FMR < 1%** membutuhkan ≥ 300 perbandingan impostor tanpa salah
  terima; batas atas kasar = `3/N`.
- Klaim **APCER ≤ 5%** membutuhkan ≥ 60 serangan tanpa serangan lolos; batas
  atas kasar = `3/N`.
- Bila ada satu saja salah terima/serangan lolos, alat memakai batas Wilson
  dan menandai klaim aturan tiga belum didukung.
- Angka dari data sintetis hanya menguji kode, bukan mengukur akurasi.

## 7. Catatan audit

Isi setelah kalibrasi nyata:

```text
Tanggal:
Dataset:
Model/versi:
Operator:
Nilai lama: tau_match=..., delta_margin=..., tau_pad=...
Nilai baru: tau_match=..., delta_margin=..., tau_pad=...
Jumlah sampel: genuine=..., impostor=..., bona fide=..., attack=...
Hasil: FMR=..., FRR=..., APCER=..., BPCER=...
Keputusan: diterapkan / ditunda
Alasan:
Verifikasi manusia: belum
```

## 8. Keterbatasan

- Belum ada rekaman SC-02 dan profil SC-13, sehingga kalibrasi final belum
  dapat dilakukan.
- `model_version` belum dikunci (SC-17); mengganti model berarti enrolmen
  ulang dan kalibrasi ulang.
- Hasil L2 masuk `docs/c500/akurasi-internal.md` (SC-19), bukan laporan ini.
- Hasil L2 hanya boleh dipakai sebagai ambang awal, bukan ambang final
  sekolah (SSOT §15.1).
- Laporan ini tidak memuat citra atau data pribadi; bukti mentah tetap di
  luar Git.
