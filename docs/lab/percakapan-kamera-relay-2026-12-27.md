# Percakapan troubleshooting kamera C100 dan relay (soak 60 menit)

Tanggal: 2026-12-27 (WIB)
Konteks: J-06 / SC-01 — relay kamera C100 ke MediaMTX lalu dibaca node di VM
`vm-node-x1` dengan mode `rtsp-soak`.

> **Status: J-06 belum lulus.** Dokumen ini adalah ringkasan percakapan dan
> troubleshooting yang sudah disensor. Laporan benchmark mentah tetap disimpan
> di VM dan tidak disalin ke repo ini. Tidak ada SSID, IP perangkat, kredensial,
> URL kamera lengkap, atau isi `.env` yang dicatat di sini.

## Ringkasan hasil uji

| Perkiraan waktu | Uji | Durasi | Putus | Pulih maks | Frame hilang | Hasil |
|---|---|---:|---:|---:|---:|---|
| 03:39–04:39 | soak awal (file default) | 3600 s | 3 | 2284,553 s | 83,861% (45.285/54.000) | gagal |
| 14:26–15:26 | soak ulang (`soak-run3`) | 3600 s | 17 | 996,529 s | 74,917% (40.455/54.000) | gagal |
| ±19:45–19:56 | saringan (`soak-cek`) | 600 s | 2 | 339,323 s | 70,133% (6.312/9.000) | gagal |
| ±20:04–20:09 | saringan (`soak-cek2`) | 300 s | 3 | 124,381 s | 59,778% (2.690/4.500) | gagal |
| ±20:38–20:43 | saringan (`soak-5m-1338`) | 300 s | 0 | 0,000 s | 0,067% (3/4.500) | lulus saringan |

Catatan:
- File `benchmark-2026-12-27-vm-node-x1.json` di VM berisi run 60 menit yang
  gagal (putus 3, frame hilang 83,861%). Nama default itu menimpa laporan
  saringan 5 menit yang sempat lulus lebih awal; pelajarannya: selalu pakai
  `--out-json` dan `--out-md` dengan nama unik.
- Hasil `soak-cek`: `recovery_times_s = [70.73]`, `unrecovered_outages = 1`,
  `connection_failures = 87`. Putus terakhir berlangsung 339,323 s dan belum
  pulih sampai tes selesai.
- Hasil 5 menit yang lulus tersimpan di VM sebagai
  `/home/classgate/soak-5m-1338.json` dan `.md`; ini hanya saringan awal,
  bukan bukti final J-06.

## Kronologi percakapan dan tindakan

- **Awal:** soak 60 menit mulai di background VM. Mac dipakai sebagai relay
  `make lab-up`; kamera C100 diarahkan ke relay MediaMTX.
- **Gagal pertama:** hasil 60 menit gagal berat. Log Mac menunjukkan
  `Clamshell Sleep` sekitar pukul 04:28 (layar ditutup, baterai), sehingga
  relay berhenti di akhir tes. Ada pula putus panjang di tengah tes.
- **Perbaikan relay:** patch lab membatasi timeout input C100 menjadi 3 detik
  dan mengecilkan paket RTP (`pkt_size 1400`); supervisor ffmpeg memakai
  backoff restart 1–5 detik.
- **Gagal kedua:** soak 60 menit berikutnya tetap gagal (putus 17). Tidak ada
  sleep Mac pada jendela tes, tetapi ffmpeg relay terus restart dan kamera
  tidak stabil.
- **Reset kamera:** C100 di-reset dan dipasangkan ulang. Setelah reset,
  **Akun Kamera** harus diaktifkan lagi untuk RTSP; pengaturan lain:
  tanpa microSD, cloud/Tapo Care mati, deteksi gerak/orang mati, notifikasi
  mati, UPnP mati, mikrofon mati, auto-update firmware mati.
- **Kamera sempat tidak terjangkau:** setelah reset/re-pair, TCP 554 kamera
  timeout/`Host is down`; relay mengembalikan 404. Penyebab yang diperiksa:
  kamera belum tersambung ke Wi-Fi 2,4 GHz yang sama dengan Mac, atau alamat
  kamera berubah setelah reset (sesuaikan `.env` di lokal tanpa commit).
- **Pemeriksaan yang benar:** jangan memakai `ping` ICMP ke C100 karena kamera
  tidak menjawab ICMP walau RTSP hidup. Patokannya TCP 554 dan `ffprobe` ke
  relay. Relay yang sehat menampilkan `h264,1920,1080,15/1`.
- **Saringan 10 menit dan 5 menit gagal:** setelah kamera sempat terjangkau,
  dua saringan berturut-turut gagal (putus 2 dan putus 3). Mac saat itu masih
  memakai baterai (charger belum tercolok) dan Wi-Fi Mac berada di channel 1,
  20 MHz.
- **Kamera putus lagi:** sekitar pukul 20:57 ffmpeg relay restart, TCP 554
  kamera timeout, dan relay `/live` kembali 404. Sampai akhir pencatatan
  (20:59) kamera belum stabil dan Mac masih `Battery Power` (±85%,
  discharging).
- **Saringan 5 menit terakhir lulus:** sekitar pukul 20:38–20:43, relay stabil
  dan uji 5 menit menghasilkan putus 0, pulih maks 0, frame hilang 0,067%.
  File laporan disimpan dengan nama unik `soak-5m-1338.*`. Setelah itu kamera
  kembali putus, jadi soak 60 menit belum dijalankan ulang.

## Hal teknis yang disepakati

- Relay dijalankan di Tab 1 Mac dengan `caffeinate -dimsu make lab-up` dan
  dibiarkan terbuka. Jangan menutup layar/lid atau memakai baterai saat soak.
- Mac dan kamera harus berada di subnet yang sama; jangan berpindah Wi-Fi,
  dan matikan auto-join jaringan lain/hotspot selama tes.
- Kamera memakai Wi-Fi 2,4 GHz, lebar 20 MHz, WPA2; channel yang disarankan
  6 atau 11. Sinyal di posisi kamera ditargetkan ≥ −67 dBm.
- Adaptor kamera sebaiknya langsung ke stopkontak, bukan kabel ekstensi/port
  USB; posisikan kamera dekat router saat isolasi masalah.
- Di sisi Mac, `caffeinate` mencegah idle sleep tetapi tidak mencegah
  clamshell sleep saat layar ditutup.

## Perintah yang dipakai (tersensor)

Tab 1 — Mac (relay):

```sh
cd "/Users/<pengguna>/SEMESTER 5/CAPSTONE/classgate"
caffeinate -dimsu make lab-up
```

Tab 2 — Mac (cek relay lokal):

```sh
ffprobe -v error -rtsp_transport tcp -i rtsp://127.0.0.1:8554/live \
  -show_entries stream=codec_name,width,height,avg_frame_rate \
  -read_intervals '%+2' -of csv=p=0
```

Tab 3 — VM (saringan 5 menit; nama laporan unik):

```sh
cd ~/classgate
export PATH="$HOME/.local/bin:$PATH"
MAC_IP=$(ip route | awk '/default/ {print $3}')
export CLASSGATE_RTSP_URL="rtsp://$MAC_IP:8554/live"

STAMP=$(date +%H%M)
uv run --all-packages python -m tools.benchmark \
  --mode rtsp-soak --source env:CLASSGATE_RTSP_URL \
  --machine vm-node-x1 --label internal \
  --duration-s 300 --expected-fps 15 \
  --out-json "$HOME/soak-5m-$STAMP.json" \
  --out-md "$HOME/soak-5m-$STAMP.md"
```

Untuk uji final J-06, ganti `--duration-s 300` menjadi `--duration-s 3600`
dan gunakan nama file unik lain. Ambang SSOT §4.3: putus ≤ 1, pulih maks
≤ 10 s, frame hilang ≤ 2%, dan tidak ada putus yang belum pulih.

## Tindak lanjut

- [ ] Colok charger Mac sampai `AC Power`; layar tetap terbuka.
- [ ] Pastikan kamera berada dekat router dengan adaptor asli langsung ke
  stopkontak; cek TCP 554 dan stream relay sebelum tes.
- [ ] Bila masih putus berulang setelah isolasi fisik, catat sebagai blocker
  hardware/link dan gunakan sumber webcam L1 untuk demo/serah terima.
- [ ] Selesaikan soak 60 menit sekali; setelah lulus baru penuhi item J-06
  lain: AP mati 2 menit → HealthMonitor DOWN lalu pulih, 3 foto pintu tiruan
  tanpa wajah, dan checklist `docs/lab/pintu-tiruan.md`.
- [ ] Bukti akhir J-06 dicatat di kartu Trello (ringkasan tersensor), bukan
  menyalin laporan benchmark mentah ke repo.
