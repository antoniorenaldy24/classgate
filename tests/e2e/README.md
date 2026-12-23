# Uji end-to-end

Tujuan: menguji alur dari kamera pintu sampai layar guru, portal wali murid, dan laporan.

Pemilik: RPL. ID tugas: J-04, RPL-18, RPL-19. Rujukan: SSOT §9, §14, §16.8.

| Berkas | Isi |
|---|---|
| `test_skeleton.py` | Gambar tiruan melewati pipeline visi, node, dan hub sampai angka di layar G-02 (J-04) |
| `test_golden.py` | Semua skenario di `contracts/fixtures/scenarios/`: status, kasus AIG, keputusan PNC, ESS |
| `test_school_day.py` | Satu hari sekolah: impor, izin, jaringan putus, verifikasi, pesan wali murid, laporan |
| `test_screens.py` | Semua layar hub pada satu hari sekolah: nama kontrol, urutan judul, istilah, dan kata terlarang (RPL-18) |
| `school_day.py` | Alat bantu: sekolah, jam virtual, pengguna, dan jaringan |

Hub, node, dan jadwal kerjanya memakai kode asli. Yang ditiru: jam, jaringan (panggilan
langsung, bisa diputus), kamera, dan model wajah. Pengguna selalu bertindak lewat API.
Uji ini tidak membuktikan akurasi pengenalan wajah, Wi-Fi sekolah, atau pengiriman WhatsApp.

## Menjalankan

```bash
make e2e-skeleton   # J-04 saja, beberapa detik
make e2e            # semuanya, sekitar dua menit di SQLite
```

Bila `CLASSGATE_TEST_PG_URL` diisi (nama basis data harus berakhiran `_uji`), setiap uji juga
berjalan di PostgreSQL dengan migrasi asli dan hak akses aplikasi, seperti di CI.

`make e2e` harus lulus sebelum rilis milestone (J-05).
