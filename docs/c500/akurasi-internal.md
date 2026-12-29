# Akurasi internal (SC-19)

> **Internal, bukan lapangan.** Dibuat otomatis dari klip relawan terenkripsi oleh
> `python -m tools.volunteer_trial laporan`. Verifikasi manusia: belum.

- Tanggal: 2026-12-29
- Mesin: MacBook Pro (Apple Silicon)
- Relawan: 10, terdaftar 8
- Lintasan masuk satu orang: 105

## Kekurangan data

- Relawan 10 dari target 15.
- Percobaan foto palsu 0 dari target 40.
- Perbandingan antarorang berasal dari orang yang sama berkali-kali, jadi tidak
  sepenuhnya bebas satu sama lain. Batas aturan tiga di bawah ini bersifat optimistis.

## Perbandingan model

Ambang usulan adalah ambang terendah yang menolak semua skor orang lain pada data ini.

| Model | Ambang usulan | Terdaftar tidak dikenali benar | Tak terdaftar salah dikenali | Pembanding orang lain | Lama per penilaian |
|---|---|---|---|---|---|
| sface | 0,444 | 44/85 (51,8%) | 0/19 (0,0%) | 408 (cukup) | 15 ms |
| mobilefacenet | 0,349 | 41/85 (48,2%) | 0/19 (0,0%) | 408 (cukup) | 15 ms |
| iresnet50 | 0,385 | 41/85 (48,2%) | 0/19 (0,0%) | 408 (cukup) | 116 ms |

## Pengaruh ambang pada sface

| Ambang | Dikenali benar | Tertukar orang | Tak terdaftar salah dikenali |
|---|---|---|---|
| 0,36 | 44/85 (51,8%) | 1/85 (1,2%) | 2/19 (10,5%) |
| 0,40 | 44/85 (51,8%) | 0/85 (0,0%) | 2/19 (10,5%) |
| 0,45 | 41/85 (48,2%) | 0/85 (0,0%) | 0/19 (0,0%) |
| 0,50 | 37/85 (43,5%) | 0/85 (0,0%) | 0/19 (0,0%) |
| 0,55 | 32/85 (37,6%) | 0/85 (0,0%) | 0/19 (0,0%) |
| 0,60 | 22/85 (25,9%) | 0/85 (0,0%) | 0/19 (0,0%) |
| 0,65 (sekarang) | 19/85 (22,4%) | 0/85 (0,0%) | 0/19 (0,0%) |
| 0,70 | 9/85 (10,6%) | 0/85 (0,0%) | 0/19 (0,0%) |

## Rincian lintasan masuk

Model sface, ambang 0,65, semua relawan.

| Hasil | Jumlah | Arti |
|---|---|---|
| dikenali | 19/105 (18,1%) | orang terdaftar ditemukan |
| tidak dikenali | 36/105 (34,3%) | wajah jelas, tetapi skor kurang |
| ditolak sebagai foto | 2/105 (1,9%) | pemeriksa foto menolak |
| perlu konfirmasi | 7/105 (6,7%) | melewati garis, gambar layak kurang dari lima (T1) |
| tidak melewati garis | 41/105 (39,0%) | wajah tidak terlihat melewati garis |

## Hasil per variasi

Hanya orang terdaftar, model sface, ambang 0,65. Untuk 'berdua', tiap orang dihitung sendiri.

| Variasi | Dikenali benar | Sebab gagal |
|---|---|---|
| berdua | 0/3 (0,0%) | tidak melewati garis 2, tidak dikenali 1 |
| berhijab | 7/40 (17,5%) | tidak melewati garis 17, tidak dikenali 12, ditolak sebagai foto 2, perlu konfirmasi 2 |
| jalan biasa | 12/39 (30,8%) | tidak dikenali 13, tidak melewati garis 12, perlu konfirmasi 1, ditolak sebagai foto 1 |
| jalan cepat | 6/24 (25,0%) | tidak melewati garis 10, tidak dikenali 6, ditolak sebagai foto 1, perlu konfirmasi 1 |
| kacamata | 0/2 (0,0%) | tidak dikenali 1, tidak melewati garis 1 |
| masker | 0/1 (0,0%) | tidak melewati garis 1 |
| membawa tas | 0/11 (0,0%) | tidak melewati garis 6, tidak dikenali 3, perlu konfirmasi 2 |
| menunduk | 1/9 (11,1%) | tidak dikenali 4, perlu konfirmasi 2, tidak melewati garis 2 |
| relawan berkacamata | 2/15 (13,3%) | tidak melewati garis 6, tidak dikenali 6, perlu konfirmasi 1 |
| tanpa hijab | 12/49 (24,5%) | tidak melewati garis 17, tidak dikenali 16, perlu konfirmasi 4 |
| waktu: siang | 19/89 (21,3%) | tidak melewati garis 34, tidak dikenali 28, perlu konfirmasi 6, ditolak sebagai foto 2 |

## Lintasan keluar

Tercatat hadir saat keluar: 1/32 (3,1%).

## Foto palsu

| Jenis | Percobaan | Lolos pemeriksa foto | Lolos dan dikenali sebagai orangnya |
|---|---|---|---|
| foto cetak | 0 | – | – |
| layar HP | 0 | – | – |

Orang asli yang ditolak sebagai foto: 5/88 (5,7%).

## Usulan

- Orang terdaftar yang tidak dikenali 51,8% (target ≤ 5%). Periksa dulu sebab gagal per variasi:
  wajah kecil atau menoleh → dekatkan atau luruskan kamera; tidak dikenali → bandingkan model lain.
- Ambang di laporan ini adalah usulan awal. `tau_match` di SSOT §13 tidak berubah sampai diputuskan manusia dan diulang di sekolah.
- Lama penilaian diukur di mesin di atas, bukan PC TU. Dampak Wi-Fi putus ada di [soak-c100.md](../lab/soak-c100.md).
