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
2. Sesuaikan garis pintu dan arah gerak wajah di gambar, lalu berjalan melewatinya.
   Satu bunyi tinggi: dikenali. Dua bunyi rendah: tidak dikenali, ditolak, atau kurang jelas.
3. Ganti **Lintasan berikutnya** sebelum memakai masker, foto, dan seterusnya.
4. **Ukur jarak**: tandai lantai di 1, 1,5, 2, dan 3 m dari kamera, tekan tombolnya, lalu ke
   tanda 1 m. Bunyi panjang: diam dan lihat ke kamera. Dua bunyi pendek: pindah ke tanda
   berikutnya. Tiga bunyi naik: selesai.
5. Tutup jendela; ringkasan ditulis di akhir catatan.

`pad_potongan_rapat_median` di catatan adalah skor dengan cara lama (wajah dipotong rapat),
untuk membandingkan dengan potongan 2,7 kali yang sekarang dipakai node.

Uji: `uv run --all-packages pytest tests/test_face_trial.py -q`
