# SC-02 — Rekaman pintu tiruan (L2) dan label kebenaran

Pemilik: Hersanda Muhammad Alfarizi (SC). Validator: ST.
Rujukan: TASKS.md SC-02, SSOT §17, [docs/lab/pintu-tiruan.md](../lab/pintu-tiruan.md),
[tools/sc02/README.md](../../tools/sc02/README.md).

> **Hanya manusia yang boleh menjalankan bagian fisik SC-02:** mencari
> relawan, meminta tanda tangan persetujuan, merekam orang di pintu tiruan,
> dan melakukan serangan foto. Agent/AI hanya menyiapkan kode dan panduan ini.
> Repo **tidak** boleh memuat video, foto, nama asli, atau data pribadi.

## Ringkasan hasil yang wajib dikumpulkan

| Komponen | Target minimum | Lokasi |
|---|---|---|
| Formulir persetujuan bertanda tangan | 1 per relawan dewasa (≥ 18 tahun), sebelum rekaman pertama | Luar Git, mis. `~/classgate-data/sc02/persetujuan/` |
| Relawan | ≥ 15 orang (tim + relawan dewasa) dengan pseudonim `R01`–`R15` | — |
| Lintasan masuk | ≥ 10 per relawan | Rekaman terenkripsi + `labels.csv` |
| Lintasan keluar | ≥ 3 per relawan | Rekaman terenkripsi + `labels.csv` |
| Relawan "tidak terdaftar" | ± 1/3 (5 dari 15) ditandai `tidak` | `labels.csv` |
| Serangan presentasi | ≥ 40 percobaan foto cetak/layar HP terhadap wajah anggota tim | Log serangan + rekaman/observasi di luar Git |
| Variasi kondisi | pagi/siang, jalan cepat, berdua, menunduk, kacamata/masker, membawa tas | Checklist sesi di luar Git |
| `labels.csv` | Pseudonim saja, format di bawah | `tools/sc02/labels.csv` di repo |
| Video rekaman | Terenkripsi AES-256-GCM (`.cgv`) | **Di luar Git**, mis. `~/classgate-data/sc02/encrypted/` |

Kode pembantu ada di `tools/sc02/` (validasi label/serangan, pembuatan kunci,
enkripsi/dekripsi, dan perekam RTSP terenkripsi). Lihat README alat untuk
perintahnya.

## Cara termudah: satu jendela

[tools/volunteer_trial](../../tools/volunteer_trial/README.md) mengerjakan langkah 3 dan 5–8 di
bawah sekaligus: mengisi data relawan, mendaftarkan wajah, merekam tiap lintasan terenkripsi,
memberi label, lalu membuat laporan SC-19. Persetujuan (langkah 1), nama asli di formulir
kertas (langkah 2), dan pintu tiruan (langkah 4) tetap dikerjakan manusia.

**Bila baru ada ±10 relawan**, daftarkan 7 dan biarkan 3 tidak terdaftar. Dengan 10 lintasan
masuk per orang ada 7×10×6 + 3×10×7 = 630 perbandingan orang lain, cukup untuk aturan tiga pada
FMR < 1%. Itu cukup untuk ambang **sementara**. Karena orangnya sedikit, target 15 relawan tetap
berlaku untuk angka akhir; tambahkan sisanya ke data yang sama kapan saja.

## Alur kerja (manusia)

1. **Persetujuan.** Cetak [docs/templates/persetujuan-relawan.md](../templates/persetujuan-relawan.md),
   jelaskan isi dan risiko, minta tanda tangan **sebelum** merekam. Centang
   bagian B hanya bila anggota tim setuju wajahnya dipakai untuk serangan foto.
   Simpan formulir bertanda tangan di luar Git dengan izin terbatas.
2. **Pemetaan pseudonim.** Catat `R01`–`R15` → nama asli di berkas terpisah
   **di luar Git**. Jangan tulis nama asli/NIM/kontak di `labels.csv`, repo,
   Trello, chat, atau prompt AI.
3. **Siapkan kunci enkripsi.** Buat kunci sekali di luar repo (izin `0600`),
   simpan terpisah dari rekaman, dan jangan pernah commit/chat kuncinya.
4. **Siapkan pintu tiruan.** Ikuti checklist di
   [docs/lab/pintu-tiruan.md](../lab/pintu-tiruan.md): tinggi/sudut kamera,
   gate line, pencahayaan pagi/siang, Wi-Fi 2,4 GHz. Pastikan audio kamera
   diabaikan; tidak ada microSD, Tapo Care/cloud, deteksi gerak, atau notifikasi.
5. **Rekam.** Jalankan relay lab L2 (`make lab-up` dengan C100) lalu rekam
   lewat `python -m tools.sc02 record --source env:CLASSGATE_RTSP_URL ...`.
   Alat menulis video tanpa audio langsung ke wadah `.cgv` terenkripsi di luar
   repo; tidak ada berkas video plaintext di disk.
6. **Buat label.** Untuk setiap lintasan yang melewati gate line, catat satu
   baris di `labels.csv` (waktu ISO 8601 WIB, pseudonim, arah, terdaftar).
   Cocokkan waktu label dengan jam rekaman; sebaiknya rekam per relawan atau
   per blok sesi agar penarikan diri mudah dihapus.
7. **Serangan foto.** Lakukan ≥ 40 (disarankan ≥ 60) percobaan: foto cetak dan
   tampilan layar HP, terhadap wajah anggota tim yang sudah menyetujui bagian B.
   Catat tiap percobaan di log serangan (pseudonim saja, bukan foto aslinya di repo).
8. **Validasi.** Jalankan `validate-labels` dan `validate-attacks`. Perbaiki
   galat sebelum commit `labels.csv` dan log serangan (keduanya pseudonim saja).
9. **Retensi.** Simpan formulir, pemetaan, kunci, dan rekaman sampai C500
   selesai, lalu hapus. Bila relawan menarik diri, hapus rekaman yang memuat
   orang tersebut dan perbarui label dalam **7 hari**, lalu catat buktinya di
   luar Git.

## Format `labels.csv` (dipakai SC-01, SC-12, SC-19)

Lokasi final yang disepakati: `tools/sc02/labels.csv` (hanya pseudonim; boleh
ditambahkan setelah data fisik terkumpul). Format ini sama dengan yang dibaca
`classgate_node.vision.pipeline.parse_labels_csv` / `load_labels_csv`, sehingga
dipakai ulang oleh SC-01 (benchmark), SC-12 (kalibrasi), SC-13/SC-19 (PQT), dan
SC-10.

- Encoding UTF-8, pemisah koma, baris pertama header persis:
  `waktu,identitas,arah,terdaftar`
- `waktu`: ISO 8601 dengan zona waktu, mis. `2027-01-11T07:00:05+07:00`
  (WIB, `+07:00`). Jangan memakai waktu tanpa zona.
- `identitas`: pseudonim `R01`–`R15` (pola umum `R01`–`R99`). Bukan nama asli.
- `arah`: `masuk` atau `keluar` (satu baris = satu lintasan melewati gate line).
- `terdaftar`: `ya` atau `tidak`, konsisten untuk seluruh baris satu pseudonim.
  Minimal ± 1/3 (5 dari 15) relawan ditandai `tidak`.
- Tidak ada kolom tambahan, kolom ganda, atau baris ganda
  (`waktu,identitas,arah` sama). Urutkan menaik berdasarkan waktu.
- Minimal 15 identitas berbeda; tiap identitas ≥ 10 `masuk` dan ≥ 3 `keluar`.

Contoh sintetis (potongan; validator akan menolak bila belum 15 relawan):

```csv
waktu,identitas,arah,terdaftar
2027-01-11T07:00:05.000+07:00,R01,masuk,ya
2027-01-11T07:00:09.000+07:00,R02,masuk,tidak
2027-01-11T07:00:12.000+07:00,R01,keluar,ya
```

Relawan dengan `terdaftar=tidak` tetap direkam dan dilabeli seperti biasa;
bedanya, ia sengaja tidak didaftarkan ke templat node untuk menguji kumpulan
terbuka (sistem harus menolak/menandai `UNKNOWN`, bukan mencocokkan ke siswa
lain). Jangan mengubah nilai `terdaftar` di tengah data.

## Format log serangan foto

Templat: [docs/templates/log-serangan-sc02.csv](../templates/log-serangan-sc02.csv).
Lokasi final: `tools/sc02/log-serangan.csv` (pseudonim saja).

Header: `waktu,identitas,media,catatan`
- `waktu`: ISO 8601 dengan zona (`+07:00`).
- `identitas`: pseudonim anggota tim, `R01`–`R99`.
- `media`: `foto_cetak` atau `layar_ponsel` (boleh ditulis `foto cetak` /
  `layar HP`).
- `catatan` opsional (mis. `jarak-30cm`, `cahaya-redup`; tanpa nama asli).

Validator mensyaratkan ≥ 40 baris, kedua media teruji, dan tidak ada baris
ganda. Disarankan ≥ 60 percobaan (≥ 30 per media) agar estimasi APCER lebih
stabil; syarat minimum tetap 40.

## Variasi dan pencatatan sesi

Catat variasi di berkas sesi **di luar Git** (bukan di `labels.csv`), misalnya
`~/classgate-data/sc02/sesi.md`:

- [ ] Pagi dan siang hari (catat kondisi jendela/lampu; hindari backlight ekstrem).
- [ ] Jalan cepat, tidak hanya jalan normal.
- [ ] Berdua/beriringan melewati gate line.
- [ ] Menunduk (mis. melihat ponsel) dan posisi kepala lain.
- [ ] Kacamata dan/atau masker.
- [ ] Membawa tas.
- [ ] Setiap relawan `R01`–`R15` mencapai ≥ 10 masuk + ≥ 3 keluar.
- [ ] 5 relawan (atau ± 1/3) ditandai `tidak` dan tidak didaftarkan di node.

## Retensi dan penarikan diri

- Rekaman plaintext hasil dekripsi untuk analisis hanya boleh berada di folder
  sementara di luar Git dan **dihapus setelah analisis selesai**.
- Jangan unggah rekaman, foto, formulir, atau log berisi wajah/identitas ke
  GitHub, Trello, chat, layanan cloud, atau prompt AI.
- Saat C500 selesai, hapus rekaman, formulir, pemetaan pseudonim, dan kunci
  sesuai SSOT §17.2; simpan hanya laporan agregat tanpa citra.
- Penarikan persetujuan: hubungi tim, hapus data relevan dalam ≤ 7 hari,
  perbarui `labels.csv`/log serangan bila perlu, simpan bukti tindakan di luar Git.
