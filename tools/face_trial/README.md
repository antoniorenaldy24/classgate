# Uji wajah satu orang

Tujuan: memastikan deteksi, pemeriksa foto palsu, dan pengenalan berjalan dengan C100 asli
sebelum relawan SC-02 datang. Bukan angka akurasi: satu orang tidak dapat menunjukkan salah
kenal antarorang, dan ambang tidak boleh disetel dari hasil ini.

- Hanya orang dewasa yang setuju, bukan siswa (SSOT §17). Persetujuan ditekan di jendela.
- Gambar dan vektor wajah hanya ada di RAM (INV-01). `var/lab/wajah-*.log` hanya berisi angka.
- Memakai model berstatus `uji` di `models/manifest.yaml` dan ambang SSOT §13 apa adanya.

```sh
uv run --all-packages python -m tools.models --only yunet --only sface-w600k --only minifasnet-v2
uv run --env-file .env --all-packages python -m tools.face_trial
```

1. Tekan **Saya setuju, mulai**, lalu ikuti tiga pose. Tiap pose yang tertangkap berbunyi.
   Tiap pose direkam sepuluh gambar (±1,5 detik), lalu lima yang terbaik dipakai. Bila hasilnya
   kurang bagus, layar meminta pose itu diulang.
2. **Uji pengenalan** (langsung aktif setelah pendaftaran): lewat di depan kamera tanpa
   berhenti. Satu percobaan paling lama 5 detik sejak wajah jelas, lalu diulang sendiri
   setelah jeda 3 detik. Jangan menutup kamera: gambarnya berbintik saat dibuka lagi dan
   lebih sering dikira foto. Garis pintu tidak dipakai.
3. **Uji garis pintu** memakai aturan node yang sebenarnya. Sesuaikan garis pintu dan arah gerak wajah di gambar, lalu berjalan melewatinya.
   Satu bunyi tinggi: dikenali. Dua bunyi rendah: tidak dikenali, ditolak, atau kurang jelas.
   Beberapa orang boleh tampil bersamaan; tiap wajah dilacak dan dinilai sendiri seperti di
   node, dan hasilnya ditulis di atas kotaknya. **Tambah orang** mendaftarkan orang berikutnya
   (paling banyak lima) setelah ia menyetujui sendiri; saat mendaftar hanya satu wajah boleh
   terlihat. `skor_orang_lain` adalah skor wajah itu ke orang terdaftar lain.
4. Ganti **Lintasan berikutnya** sebelum memakai masker, foto, dan seterusnya.
5. **Ukur jarak**: tandai lantai di 1, 1,5, 2, dan 3 m dari kamera, tekan tombolnya, lalu ke
   tanda 1 m. Bunyi panjang: diam dan lihat ke kamera. Dua bunyi pendek: pindah ke tanda
   berikutnya. Tiga bunyi naik: selesai. Lakukan setelah pendaftaran agar skor pengenalan
   ikut diukur di tiap jarak.
6. Tutup jendela; ringkasan ditulis di akhir catatan.

Catatan pendaftaran memuat `diulang` (jumlah pengulangan per model), `pose_lemah`, dan
`kemiripan_acuan` antarpose. `skor_kenal` memakai template rata-rata lima gambar per pose; `skor_kenal_1_gambar` memakai
cara daftar lama pada wajah yang sama. `detik_sejak_jelas` dihitung dari gambar layak pertama,
`kecepatan_wajah` dalam lebar wajah per detik (0 berarti diam).

Bila `mobilefacenet.onnx` dan `iresnet50.onnx` sudah diunduh, keduanya menilai potongan wajah
yang sama dan skornya ditulis ke `wajah-*-model.csv`. Keputusan di layar tetap dari SFace.
Lisensi keduanya hanya untuk riset non-komersial.

`wajah-*-gambar.csv` berisi angka tiap gambar pada uji pengenalan (sudut, ketajaman, skor),
untuk membandingkan cara memilih gambar. Tidak ada citra atau vektor di dalamnya.

Lebar wajah dan skor memakai gambar asli kamera (1080p). Angka berakhiran `_720p` memakai
gambar kecil sebagai pembanding. `sebab` menjelaskan lintasan yang wajahnya kurang jelas;
`lintasan_terputus` menghitung lintasan lain yang hilang sebelum melewati garis.

Uji: `uv run --all-packages pytest tests/test_face_trial.py -q`
