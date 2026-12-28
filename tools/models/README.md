# Registri dan pengunduh model ONNX (SC-17)

Tujuan: mencatat identitas berkas model kandidat (nama, versi, `sha256`,
lisensi, sumber unduh) dan menyediakan `make models` untuk mengunduhnya ke
folder yang diabaikan Git.

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-17.
Rujukan: SSOT §3 (INV-02, INV-13), §6, §13, §15, §15.1, §16.6, §17;
TASKS.md SC-17; `docs/adr/0002-pemilihan-model.md`.

> **Status**: registri dan pengunduh sudah berfungsi, tetapi angka final
> G-1..G-3 belum tersedia (SC-01/ST-01/SC-02/SC-19 belum lengkap) dan lisensi
> bobot MiniFASNet belum terkonfirmasi. ADR-0002 masih `proposed`; jangan
> menganggap isi manifest sebagai klaim pemenang gerbang.

## Perintah

Dari akar repo:

```sh
make models
```

Perintah itu menjalankan `uv run --all-packages python -m tools.models`, yang
membaca `models/manifest.yaml`, mengunduh berkas yang belum ada ke `models/`,
memverifikasi `sha256`, lalu melewati berkas yang sudah cocok. Berkas model
tidak pernah di-commit (`.gitignore`: `models/*`, kecuali `models/manifest.yaml`).

Opsi CLI:

```sh
# hanya model tertentu (nama harus sama dengan field "nama" di manifest)
uv run --all-packages python -m tools.models --only yunet --only sface-w600k

# direktori tujuan lain dan paksa unduh ulang
uv run --all-packages python -m tools.models --dest /path/luar/repo --force
```

Kode keluar `0` bila semua model siap; `2` bila manifest tidak valid, model
tidak dikenal, sumber gagal diunduh, atau `sha256` tidak cocok. Kegagalan tidak
meninggalkan berkas parsial: unduhan ditulis ke berkas sementara di direktori
tujuan dan dipindahkan atomik hanya setelah hash cocok.

## Format `models/manifest.yaml`

Setiap entri wajib memuat:

| Field | Arti |
|---|---|
| `nama` | ID kandidat; dipakai untuk `--only` dan nama berkas benchmark |
| `versi` | Versi berkas model/sumber |
| `peran` | `detector`, `recognizer`, atau `pad` |
| `model_version` | Nilai `model_version` runtime; perubahan = ADR baru |
| `berkas` | Nama berkas `.onnx` lokal tanpa direktori |
| `sha256` | SHA-256 64 karakter hex huruf kecil atas berkas `.onnx` |
| `lisensi` | Lisensi kode/bobot beserta batasannya |
| `sumber_unduh` | URL HTTPS resmi tanpa kredensial |

Field opsional: `status` (`kandidat` bawaan, `uji` hanya untuk alat lab,
`terkunci` dipakai node; paling banyak satu per peran), `arsip_anggota` (path relatif di dalam zip), `sha256_arsip`
(wajib bila `arsip_anggota` diisi), dan `catatan` (bukti/rujukan singkat).
Manifest ditolak bila ada field tidak dikenal, nama/berkas/`model_version`
duplikat, URL selain HTTPS, URL berkredensial, `berkas` memuat direktori atau
path traversal, atau `arsip_anggota` keluar dari arsip.

Saat ini `models/manifest.yaml` memuat enam kandidat:

| `nama` | Peran | `model_version` | Lisensi |
|---|---|---|---|
| `yunet` | detector | `yunet` | MIT (OpenCV Zoo) |
| `scrfd-500m` | detector | `scrfd-500m` | riset non-komersial (InsightFace Model Zoo) |
| `sface-w600k` | recognizer | `sface-w600k-v1` | Apache-2.0 (OpenCV Zoo) |
| `mobilefacenet-w600k` | recognizer | `mobilefacenet-w600k-v1` | riset non-komersial (InsightFace Model Zoo) |
| `iresnet50-w600k` | recognizer | `iresnet50-w600k-v1` | riset non-komersial (InsightFace Model Zoo) |
| `minifasnet-v2` | pad | `minifasnet-v2` | Apache-2.0 untuk kode; lisensi bobot belum terkonfirmasi |

Catatan lisensi lengkap dan implikasinya ada di
[`docs/adr/0002-pemilihan-model.md`](../../docs/adr/0002-pemilihan-model.md)
serta `docs/adr/0001-pad-minifasnet.md`. Bobot InsightFace dibatasi untuk riset
non-komersial oleh README Model Zoo; pembahasan IT-05 (lisensi setelah serah
terima) tetap terbuka. Bobot MiniFASNet `.pth` berasal dari repositori yang
kodenya Apache-2.0, tetapi status lisensi bobotnya belum dikonfirmasi upstream.

## Keamanan dan privasi

- Tidak ada citra, rekaman, data siswa/guru, kredensial, atau isi `.env` yang
  dibaca atau ditulis oleh alat ini.
- Hanya URL HTTPS resmi di manifest yang diunduh; tidak ada crawling atau
  unduhan di luar manifest.
- Model disimpan di luar Git. Jangan menyalin bobot ke commit, PR, atau bukti
  Trello.
- `sha256` berkas akhir diverifikasi sebelum dipindahkan ke nama akhir; untuk
  sumber zip, `sha256_arsip` diverifikasi lebih dulu dan anggota dibaca langsung
  dari arsip tanpa ekstraksi path arbitrer.

## Uji

```sh
uv run --all-packages pytest tests/test_model_registry.py -q
```

Uji memakai manifest/berkas sintetis dan opener palsu di memori; tidak ada
unduhan jaringan, model asli, citra, atau kredensial.
