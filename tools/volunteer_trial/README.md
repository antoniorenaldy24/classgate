# Uji relawan (SC-02, SC-19)

Satu jendela untuk mengisi data relawan, mendaftarkan wajah, dan merekam tiap lintasan. Tiap
lintasan menjadi satu klip terenkripsi (`.cgv`) di luar repo, dengan label dari operator.

> Hanya untuk orang dewasa yang **sudah menandatangani**
> [formulir persetujuan](../../docs/templates/persetujuan-relawan.md). Jangan untuk siswa.

## Merekam

```powershell
uv run --env-file .env --all-packages python -m tools.volunteer_trial
```

1. **Relawan baru.** Isi centangnya, lalu "Tambah relawan". Tulis kode `R01`, `R02`, … di
   formulir kertasnya. Nama asli tidak pernah diisi di aplikasi.
2. **Daftarkan wajah**, hanya untuk yang dicentang "Wajahnya didaftarkan". Kira-kira 7 dari
   10 orang; sisanya sengaja tidak didaftarkan.
3. **Pilih relawan, "masuk", dan cara berjalannya sebelum orangnya berjalan.** Tekan Spasi,
   lalu ia berjalan. Rekaman berhenti sendiri 2 detik setelah wajahnya hilang.
4. Ulangi sampai tabel menunjukkan 10 masuk dan 3 keluar untuk tiap orang.
5. **Foto palsu:** pilih anggota tim yang menyetujui bagian B, ganti "Lintasan" ke
   "foto cetak" atau "layar HP", lalu rekam. Target seluruhnya 40 kali.

Salah pilih orang? "Hapus rekaman terakhir", lalu ulangi. Relawan mundur? Pilih kodenya, lalu
"Relawan mundur: hapus datanya"; semua klip yang memuat orang itu ikut terhapus.

## Laporan

```powershell
uv run --all-packages python -m tools.volunteer_trial laporan
```

Semua klip diputar ulang lewat pipeline node untuk SFace dan model pembanding yang terunduh.
Hasilnya `docs/c500/akurasi-internal.md` (hanya kode dan angka), sedangkan `labels.csv`,
`log-serangan.csv`, dan ringkasan JSON ada di folder rekaman. Laporan bisa diulang kapan saja
dengan model atau letak garis lain (`--garis 60 --arah turun`) tanpa memanggil relawan lagi.

Bagian "Garis pintu" di laporan menunjukkan letak garis yang lebih baik dari rekaman yang sama.
Untuk melihat seluruh angka dengan garis itu, tanpa menimpa laporan pertama:

```sh
uv run --all-packages python -m tools.volunteer_trial laporan --garis 40 --arah turun --out docs/c500/akurasi-internal-garis.md
```

## Gambar bukti

```powershell
uv run --all-packages python -m tools.volunteer_trial bukti
```

Satu gambar per relawan di folder `bukti/` di luar repo. Wajah diburamkan, kecuali orangnya
menyetujui bagian C. Gambar ini tidak terenkripsi: hapus setelah masuk ke laporan.

## Tempat data

| Isi | Lokasi bawaan |
|---|---|
| Klip, daftar relawan, label | `~/classgate-data/sc02/` |
| Kunci pembuka | `~/classgate-data/kunci/sc02.key` |

### Folder rekaman ditolak

Bila muncul "Windows menolak program ini menulis", periksa label foldernya:

```powershell
icacls . | Select-String "Mandatory Label"
```

Bila tertulis `Low Mandatory Level`, Python di folder repo hanya boleh menulis di dalam repo.
Buka satu folder rekaman saja untuknya; label repo tidak perlu diubah:

```powershell
New-Item -ItemType Directory -Force "$HOME\classgate-data" | Out-Null; icacls "$HOME\classgate-data" /setintegritylevel "(OI)(CI)L"
```

Akibatnya, program lain yang berlabel Low juga bisa menulis atau menghapus isi folder itu.

Tanpa kunci, rekaman tidak bisa dibuka lagi; simpan salinannya terpisah dari rekaman. Hapus
keduanya setelah C500 selesai (SSOT §17).
