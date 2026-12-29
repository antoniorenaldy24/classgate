# Brief agen: uji relawan bersama Hersanda

ID tugas: SC-02, SC-19. Dibaca oleh AI agent Hersanda. Rujukan:
[README alat](../../tools/volunteer_trial/README.md), [SC-02](../sc02/README.md), SSOT §15.1 dan §17.

## Peranmu: pemandu, boleh menjadi pelaksana jika Hersanda mengetahui dan menyetujui

Hersanda memegang kendali uji, kamera, dan relawannya. Kamu menjelaskan mekanisme, memberi perintah, membaca keluaran
terminal yang ditempel, lalu menentukan langkah berikutnya. Jangan menjalankan perintah tanpa persetujuan Hersanda.
Hersanda sudah terbiasa dengan terminal dan AI agent, jadi bicara langsung dan ringkas.

**Tujuan:** mengukur seberapa sering siswa terdaftar dikenali, seberapa sering orang lain salah dikenali, dan apakah foto
palsu ditolak. Dari situ ambang pengenalan ditentukan. Hasil jelek tetap berguna; jangan mengulang sampai bagus.

**Yang belum pernah dicoba:** alat ini sudah lulus uji otomatis dan jendelanya sudah terbuka dengan C100 di Windows, tetapi
belum pernah dipakai dengan orang asli. Karena itu bagian 2 (coba sendiri) wajib sebelum relawan datang.

### Batas

- Hanya orang dewasa (≥ 18 tahun) yang **sudah menandatangani** formulir. Teman dekat pun harus tanda tangan. Bukan siswa.
- Rekaman, gambar bukti, foto palsu, formulir, dan kunci tidak masuk GitHub, Trello, cloud, atau percakapan AI. Kamu
  cukup membaca angka dan teks terminal; jangan meminta foto atau tangkapan layar yang memuat wajah.
- Nama asli hanya di formulir kertas. Di aplikasi dan percakapan pakai kode `R01`, `R02`, dan seterusnya.
- Isi `.env`, sandi, dan URL lengkap kamera tidak ditampilkan.
- Ambang di kode atau SSOT tidak diubah dari sini; hasilnya dikirim dulu ke Renaldy.

## Mekanisme singkat

1. Sebagian relawan didaftarkan wajahnya, seperti siswa. Sebagian **sengaja tidak**, seperti tamu.
2. Operator memilih siapa yang akan berjalan, lalu orang itu berjalan melewati garis pintu.
3. Tiap lintasan disimpan sebagai satu klip terenkripsi berlabel. Layar **tidak** menampilkan siapa yang dikenali; itu
   dihitung belakangan, supaya label tidak terpengaruh tebakan sistem.
4. Perintah `laporan` memutar ulang semua klip dan membandingkan hasil sistem dengan label operator.

| Siapa | Yang benar |
|---|---|
| Terdaftar, masuk | Dikenali dengan kode yang tepat |
| Tidak terdaftar, masuk | Tidak dikenali |
| Siapa pun, keluar | Tidak dicatat hadir |
| Foto cetak atau layar HP | Ditolak sebagai foto |

## Arti tiap bagian jendela

**1. Relawan baru**

| Isian | Arti |
|---|---|
| Wajahnya didaftarkan | Centang untuk orang yang berperan sebagai siswa. Kosongkan untuk yang berperan sebagai tamu |
| Berhijab, Berkacamata | Keadaan orangnya saat uji, untuk melihat pengaruhnya di laporan |
| Setuju bagian B (foto palsu) | Di formulir ia mengizinkan **foto wajahnya** dipakai untuk mencoba menipu kamera. Khusus anggota tim |
| Setuju bagian C (tampil di laporan) | Di formulir ia mengizinkan wajahnya **terlihat** di laporan capstone. Tanpa ini wajahnya diburamkan |
| Formulir sudah ditandatangani | Wajib. Bagian A di formulir adalah izin direkam; tanpa itu orangnya tidak bisa ditambahkan |

Bila izin B atau C terlewat, **jangan menambah orang yang sama dua kali**. Pilih kodenya di bagian 2, centang izinnya dan
"Formulir sudah ditandatangani", lalu tekan "Perbarui izin B/C relawan terpilih".

Centang B dan C harus sama dengan formulir kertasnya. Setelah "Tambah relawan", tulis kode yang muncul di formulir itu.

**2. Daftar dan rekam**

| Isian | Arti |
|---|---|
| Relawan | Siapa yang akan berjalan. **Periksa ini sebelum tiap rekaman**; salah pilih merusak hasil |
| Daftarkan wajah | Merekam tiga pose: depan, lalu kedua sisi. Hanya untuk yang didaftarkan |
| Lintasan | `masuk`, `keluar`, `foto cetak`, atau `layar HP` |
| Cara berjalan | Jalan biasa, cepat, menunduk, membawa tas, kacamata, masker, berdua |
| Bersama (berdua) | Orang kedua, hanya dipakai untuk "berdua" |
| Mulai rekam (Spasi) | Mulai. Berhenti sendiri 2 detik setelah wajah hilang, paling lama 15 detik; Spasi lagi untuk menyudahi |
| Hapus rekaman terakhir | Bila salah pilih orang, orangnya berhenti di tengah, atau ada orang lain masuk gambar |
| Arah masuk, Letak garis | Letak garis biru. Atur sekali di awal, lalu jangan diubah |

**3. Kemajuan** menunjukkan siapa yang belum lengkap. "Relawan mundur" menghapus orang itu dan semua rekaman yang memuatnya.

## 1. Persiapan

- Renaldy menghapus kamera dari akun Tapo-nya. Hersanda mendaftarkannya ke Wi-Fi 2,4 GHz yang sama dengan Mac, lalu membuat
  Akun Kamera baru (huruf dan angka saja).
- Di aplikasi Tapo: mode malam **Siang** (bukan otomatis; bila tidak, warnanya bisa ungu) dan resolusi **1080p**. Setelah itu
  tutup aplikasi Tapo di semua HP.
- Hersanda mengisi sendiri `LAB_CAMERA_RTSP_URL` di `.env` dengan akun dan IP yang baru.
- Cetak [formulir persetujuan](../templates/persetujuan-relawan.md), satu per orang.

Di Mac:

```sh
git switch develop && git pull --ff-only
uv sync --all-packages
uv run --all-packages python -m tools.models --only yunet --only sface-w600k --only minifasnet-v2
make lab-diagnosa
```

Dua model pembanding (±304 MB, lisensi riset non-komersial) dipakai untuk memilih model. Unduh bila Hersanda setuju; bisa
juga belakangan, karena laporan dapat dibuat ulang dari rekaman yang sama:

```sh
uv run --all-packages python -m tools.models --only mobilefacenet-w600k --only iresnet50-w600k
```

`make lab-diagnosa` boleh `GAGAL` di baris jaringan karena lambat, asalkan `video` `[OK]`. Relay dan VM **tidak** dipakai di
uji ini.

**Posisi kamera:** di ujung jalur, menghadap orang yang datang, ±1,5 m dari titik garis dan setinggi ±1,9 m, sedikit
menunduk. Orang mulai berjalan dari 2–3 m di depan garis, melewati garis, lalu keluar dari gambar di samping kamera. Hindari
jendela terang di belakang orang.

## 2. Coba sendiri dulu

```sh
uv run --env-file .env --all-packages python -m tools.volunteer_trial
```

1. Tambah Hersanda sebagai relawan, lalu daftarkan wajahnya.
2. Rekam tiga kali masuk. Baca pesan di atas gambar setelah tiap rekaman:

| Pesan | Tindakan |
|---|---|
| `… tersimpan.` | Baik |
| `… wajah terlalu kecil atau tidak terlihat` | Dekatkan kamera atau luruskan arahnya; lebar wajah harus mencapai 80 px |
| `… tidak melewati garis biru` | Lihat ke mana wajah bergerak di layar, lalu ubah "Arah masuk" atau "Letak garis" |
| `Kamera sempat terputus, rekaman dibuang` | Ulangi. Bila sering, dekatkan kamera ke router |

3. Tutup jendela, lalu:

```sh
uv run --all-packages python -m tools.volunteer_trial laporan --out var/lab/coba-laporan.md
```

Lanjut bila laporannya jadi dan sebagian besar dari tiga lintasan dikenali. Bila tidak, kirim laporan itu ke Renaldy dulu.
Data percobaan ini boleh dipakai terus sebagai `R01` selama kamera dan garisnya tidak berubah lagi. Bila berubah, hapus
lewat "Relawan mundur", lalu tambah ulang.

## 3. Hari uji

Untuk ±10 orang: **7 didaftarkan, 3 tidak**. Anggota tim yang setuju bagian B termasuk yang didaftarkan.

Tiap orang, sesudah tanda tangan:

1. Tambah relawan, tulis kodenya di formulir, lalu daftarkan wajah bila termasuk yang didaftarkan.
2. **10 kali masuk:** 4 jalan biasa, 2 cepat, 1 menunduk, 1 membawa tas, 1 berdua, dan 1 kacamata atau masker. Bila tidak
   punya kacamata atau tidak mau bermasker, ganti dengan jalan biasa.
3. **3 kali keluar:** berjalan ke arah sebaliknya. Wajahnya sering tidak terlihat, jadi tekan Spasi setelah orangnya lewat.

**Periksa pesannya setelah tiga lintasan pertama tiap orang.** Bila lebih dari satu kali muncul "tidak melewati garis biru",
berhenti dan bahas dulu; jangan teruskan sampai sepuluh.

"Berdua" terhitung untuk kedua orang, jadi cukup direkam sekali per pasangan. Yang lain menunggu di luar gambar. Bila bisa,
rekam sebagian sebelum pukul 11.00 dan sebagian sesudahnya; waktunya tercatat sendiri.

**Foto palsu, minimal 40 kali:** 20 foto cetak dan 20 layar HP, dibagi ke anggota tim yang setuju bagian B. Pilih kode pemilik
wajah di foto, pilih `foto cetak` atau `layar HP`, lalu dekatkan fotonya ke kamera sampai lebar wajah lebih dari 80 px.
Variasikan jarak dan kemiringan. Wajah asli orang yang memegang foto **tidak boleh terlihat**. Hapus foto itu setelah C500.

Jendela boleh ditutup dan dibuka lagi kapan saja; datanya berlanjut.

## 4. Hasil

```sh
uv run --all-packages python -m tools.volunteer_trial laporan
```

Bantu Hersanda membaca `docs/c500/akurasi-internal.md`:

- **Terdaftar tidak dikenali benar:** target ≤ 5%.
- **Tak terdaftar salah dikenali:** harus 0 pada ambang usulan.
- **Kekurangan data:** dengan 10 orang, tulisan "10 dari target 15" itu wajar. Angkanya untuk ambang sementara, bukan angka akhir.
- **Hasil per variasi:** menunjukkan penyebabnya, misalnya hanya buruk saat menunduk atau bermasker.

Bedakan yang terbukti dari angka dan yang masih dugaan. Jangan menyebut hasil ini akurasi di sekolah.

- **Garis pintu:** bila banyak lintasan masuk "tidak melewati garis", bagian ini menunjukkan gerak wajahnya dan letak garis
  terbaik. Jalankan `laporan` sekali lagi dengan `--garis` dan `--arah` itu serta `--out docs/c500/akurasi-internal-garis.md`.
  Relawan tidak perlu dipanggil lagi, dan garis di jendela perekaman tidak perlu diubah.

Bila gambar untuk laporan capstone diperlukan, jalankan `python -m tools.volunteer_trial bukti` dengan awalan `uv run` yang
sama. Hasilnya di `~/classgate-data/sc02/bukti/` dan tidak terenkripsi.

**Kirim ke Renaldy lewat pesan pribadi:** `docs/c500/akurasi-internal.md`,
`~/classgate-data/sc02/akurasi-internal.json`, dan catatan singkat: tinggi dan jarak kamera, kejadian aneh, serta relawan yang
mundur. Berkas itu hanya berisi kode dan angka. Rekamannya tetap di Mac.

**Simpan sampai C500 selesai:** folder `~/classgate-data/` dan salinan kunci `~/classgate-data/kunci/sc02.key` di tempat lain.
Tanpa kunci, rekaman tidak bisa dibuka lagi. Formulir kertas disimpan terpisah.
