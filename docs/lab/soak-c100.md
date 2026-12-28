# Menuntaskan soak kamera C100

ID tugas: J-06, SC-01. Rujukan: SSOT §4.3, §15.1; [catatan 27-12-2026](percakapan-kamera-relay-2026-12-27.md).

> Uji 60 menit dengan C100 asli **lulus** pada 28-12-2026 dari PC ber-LAN, di Windows dan Ubuntu (WSL2). Di sekolah belum diuji.

## Yang sudah diketahui

- Pada saringan 10 menit, dua putus berjumlah 410 dari 600 detik (68%), sedangkan frame hilang 70%.
  Jadi video hampir utuh saat tersambung; masalahnya kamera **menghilang**, bukan gambar tersendat.
- TCP 554 kamera pernah timeout dan `Host is down`. Pada saat itu perangkat lunak tidak bisa menyambung.
- Mac tertidur sekitar 04:28 hanya menjelaskan paling banyak 11 menit terakhir dari run 03:39–04:39.
- Dengan kamera tiruan yang macet 10 detik, relay kembali mengalir dalam ±12 detik. Relay tidak menjelaskan
  putus 5–38 menit.
- **28-12-2026, C100 lewat relay:** mengalir ±8 menit tanpa putus, lalu putus 331 detik mulai 00:34:36. Pada
  00:34:45–00:35:13 Mac sendiri tidak punya jaringan (`Network is unreachable`, 7 kali). Mac kembali dalam ±35 detik,
  kamera baru terjangkau lagi 00:40:06. Mac dan kamera hilang berdekatan, jadi yang pertama dicurigai adalah router/Wi-Fi.
- **28-12-2026, webcam lewat relay:** 0 putus dalam 5 menit. Frame "hilang" 36% karena webcam mengirim ±20 fps,
  sedangkan soak mengharapkan 30. Jalur Mac → VM tidak terbukti bermasalah.
- Belum diketahui: mengapa router/Wi-Fi di lokasi itu hilang, dan mengapa kamera butuh ±5 menit untuk kembali.

## Hasil di lokasi kedua (28-12-2026)

Kamera yang sama dipindah ke rumah lain: kamera di Wi-Fi 2,4 GHz, PC Windows di LAN, soak langsung ke kamera tanpa relay.
Susunan ini mirip sekolah (PC TU juga ber-LAN). Jaringan ke port 554: p95 26 ms, gagal 0%.

| Uji | Putus | Frame hilang | Hilang saat tersambung | FPS | Lulus ambang |
|---|---:|---:|---:|---:|---|
| 5 menit | 0 | 0,467% | 0% | 15,1 | ya |
| 30 menit | 0 | 0,070% | 0% | 15,0 | ya |
| 60 menit | 0 | 0,037% | 0% | 15,0 | ya |
| 60 menit, Ubuntu 22.04 di WSL2 | 0 | 1,981% (nyata ±0,04%) | 1,923% | 14,7 (nyata 14,99) | ya |

Angka WSL2 dilaporkan alat apa adanya. Jam `monotonic` WSL2 di PC itu terukur ±2,5% terlalu cepat terhadap Windows
(`monotonic_raw` tepat), sehingga uji "3600 s" selesai dalam 3530 s dan 52.930 frame tampak kurang. WSL2 juga memakai NAT
dan Ubuntu 22.04, sedangkan VM sekolah memakai *bridged* dan 24.04.

Kamera dan pembaca RTSP terbukti sanggup 60 menit. Penyebab putus di lokasi pertama kuat mengarah ke jaringannya, tetapi
laptop, relay, dan jenis sambungan juga berbeda, jadi router di sana belum terbukti sebagai satu-satunya sebab.

## Wi-Fi dimatikan 2 menit (28-12-2026)

Pembaca kamera dan HealthMonitor node dijalankan di PC ber-LAN; Wi-Fi 2,4 GHz router dimatikan, LAN tetap hidup.

| Jam (WIB) | Kejadian |
|---|---|
| ±05:59 | Wi-Fi dimatikan |
| 05:59:12 | Node melapor `DOWN` setelah 5 detik tanpa frame |
| 06:01:10 | Wi-Fi dinyalakan |
| 06:01:18 | Node kembali `OK` sendiri, 8 detik kemudian |

Dijalankan tanpa model wajah, hub, dan VM. Uji ini juga menemukan pembatas fps yang hanya meloloskan ±8 dari 12 fps, sehingga
status sempat `DEGRADED`; setelah diperbaiki, kamera yang sama terukur 11,98 fps.

## Batas jaringan (28-12-2026)

C100 asli lewat proxy TCP lokal yang membatasi laju atau menahan aliran; pembaca kamera node dengan batas 12 fps. Tiap laju diuji
sekali, 40 detik, dengan pemandangan hampir diam. Pemakaian normal ±1,2 Mbps.

| Laju maksimum | FPS node | Gambar terlambat di akhir uji |
|---:|---:|---:|
| tanpa batas | 12,0 | 0,4 s (galat ukur) |
| 2,0 Mbps | 11,0 | 0,4 s |
| 1,5 Mbps | 10,0 | 0,4 s |
| 1,2 Mbps | 8,9 | 1,0 s |
| 1,0 Mbps | 8,6 | 5,8 s |
| 0,8 Mbps | 8,2 | 5,6 s |
| 0,6 Mbps | 7,3 | 9,1 s |
| 0,4 Mbps | 4,6 | 12,3 s |

| Aliran ditahan | Akibat |
|---:|---|
| 1–4 s | Tidak menyambung ulang; frame tertunda tetap sampai |
| 6, 10, 20 s | Menyambung ulang; gambar kembali 1,2–2,1 s setelah jaringan kembali |

- Di bawah ±1,2 Mbps gambar tertinggal dan keterlambatannya menumpuk.
- Pada 0,8–1,0 Mbps fps masih di atas batas `DEGRADED` (8), jadi dulu HealthMonitor tidak melihat gambar yang terlambat ±6 s.
  Sejak SSOT 1.13.0 node mengukur keterlambatan: > 1,5 s selama 5 s → `DEGRADED` dan menyambung ulang.

| Setelah perbaikan | Ditandai terlambat | Status |
|---|---|---|
| 0,8 Mbps, 75 s | tiap ±13 s; paling terlambat 4,5 s | `DEGRADED` |
| 1,2 dan 2,0 Mbps, 75 s | tidak | `OK` |
| Ditahan 4 s | tidak | `OK` |
| Tanpa batas, 15 menit di Windows | tidak | `OK` |
| Tanpa batas, 10 menit di Ubuntu WSL2 | tidak | `OK` |

- Belum diuji: sinyal lemah, Wi-Fi ramai, dan pemandangan dengan banyak gerakan (laju video akan naik).

## Cara mengisolasi: ubah satu hal per uji

Colok charger, layar Mac terbuka, tutup aplikasi Tapo di semua HP. Tiap uji 5 menit.

| Uji | Susunan | Bila gagal | Bila lulus |
|---|---|---|---|
| 0 | `make lab-diagnosa` | Perbaiki baris `GAGAL` dulu | Lanjut 1 |
| 1 | `LAB_SOURCE=webcam`, `make lab-up`, soak dari VM | Masalah di Mac/VM, bukan kamera | Lanjut 2 |
| 2 | Relay dimatikan, soak langsung ke URL kamera | Masalah di kamera/Wi-Fi, bukan relay | Lanjut 3 |
| 3 | `LAB_SOURCE=c100`, `make lab-up`, soak dari VM | Baca `var/lab/relay-*.log` | Naik ke 30 lalu 60 menit |

Bila uji 2 gagal, ulangi dengan kamera ±2 m dari router dan adaptor asli langsung ke stopkontak. Bila masih gagal,
coba router atau hotspot 2,4 GHz lain. Gagal di dua jaringan dengan adaptor asli mengarah ke kamera atau adaptornya.

```sh
# di VM; URL kamera hanya di variabel lingkungan
uv run --all-packages python -m tools.benchmark --mode rtsp-soak \
  --source env:CLASSGATE_RTSP_URL --machine vm-node-x1 --label internal --duration-s 300
```

## Berkas yang dikirim setelah uji

| Mesin | Berkas | Isi |
|---|---|---|
| Mac | `var/lab/diagnosa-*.log` | Hasil `make lab-diagnosa` |
| Mac | `var/lab/relay-*.log` | Jam, lama, dan penyebab tiap putus, serta log ffmpeg/MediaMTX |
| VM | `reports/benchmark-*.log` | Kejadian soak saat berjalan |
| VM | `reports/benchmark-*.json` dan `.md` | Laporan akhir |

- Tiap baris langsung ditulis ke disk, dengan kabar tiap 5 menit. Relay menolak mulai bila berkasnya tidak bisa dibuat.
- `Ctrl+C`, `kill`, atau terminal yang ditutup tetap menghasilkan ringkasan dan laporan sebagian (`completed: false`).
- Bila Mac atau VM mati mendadak, yang tersisa adalah catatan `.log` sampai saat itu, tanpa laporan JSON.
- Sandi dan alamat kamera disamarkan di catatan relay. Laporan soak langsung ke kamera memuat IP lokal kamera:
  kirim lewat pesan pribadi, jangan di-commit.

## Arti penyebab di catatan relay

| Penyebab | Tindakan |
|---|---|
| laptop tidur | Charger, layar terbuka |
| laptop dan kamera sama-sama kehilangan jaringan | Router/Wi-Fi: cek lampu dan *uptime* router, listriknya, dan pengaturan saluran otomatis. Ulangi di jaringan lain |
| laptop kehilangan jaringan | Kunci Wi-Fi Mac ke satu SSID, matikan sambung otomatis lainnya |
| kamera tidak terjangkau | Lihat lampu kamera saat putus. Mati: adaptor/kabel. Berkedip mencari jaringan: Wi-Fi. Menyala normal: cek IP, buat reservasi DHCP |
| layanan RTSP menolak | Aktifkan lagi Akun Kamera di aplikasi Tapo |
| sandi Akun Kamera ditolak | Perbaiki URL di `.env` |
| port terbuka tetapi video berhenti | Tutup aplikasi Tapo dan pembaca RTSP lain; dekatkan ke router |

## Syarat selesai

- **J-06** (TASKS.md): node membaca C100 lewat Wi-Fi 60 menit dan jumlah putus serta frame hilang **tercatat**.
- **Ambang SSOT §4.3** (putus ≤ 1, pulih ≤ 10 s, hilang ≤ 2%) adalah uji penerimaan di titik pasang sekolah (ST-09).
