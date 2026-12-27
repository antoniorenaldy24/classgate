# Lab uji internal (J-06)

Relay MediaMTX untuk lab L1/L2: webcam laptop atau kamera C100 menjadi **satu
URL RTSP** yang dibaca node. Pemilik: ST dan SC. ID tugas: J-06.
Rujukan: SSOT §4.3, §15.1, §17; TASKS.md J-06.

> Jangan menulis URL kamera, kredensial, IP perangkat, atau isi `.env` ke repo,
> chat, Trello, atau log. `.env` sudah diabaikan Git; jaga izin berkasnya `0600`.

## Prasyarat

- `ffmpeg` dan `ffprobe` di `PATH`.
- MediaMTX v1.23.x di `PATH` dengan nama `mediamtx`, atau tunjuk path-nya
  lewat `LAB_MEDIAMTX_BIN`. Unduh/pasang manual dari rilis resmi MediaMTX;
  alat ini tidak mengunduh berkas apa pun.
- Python workspace lewat `uv run --all-packages`.

Contoh di macOS:

```sh
brew install ffmpeg mediamtx   # bila tersedia di brew Anda
# atau letakkan binary resmi MediaMTX dan set LAB_MEDIAMTX_BIN=/path/ke/mediamtx
```

## Konfigurasi `.env`

Salin `.env.example` menjadi `.env` (jangan di-commit), lalu atur sumber:

**L1 — webcam laptop:**

```dotenv
LAB_SOURCE=webcam
LAB_WEBCAM_DEVICE=0
```

**L2 — kamera C100:**

```dotenv
LAB_SOURCE=c100
LAB_CAMERA_RTSP_URL=rtsp://<user>:<pass>@<ip-kamera>:554/stream1
```

`LAB_CAMERA_RTSP_URL` boleh memakai `CAMERA_RTSP_URL` yang sudah ada di
`.env`; nilai `LAB_CAMERA_RTSP_URL` diutamakan. Untuk webcam, `LAB_WEBCAM_DEVICE`
default `0` di macOS (`avfoundation`) dan `/dev/video0` di Linux (`v4l2`).

Variabel opsional:

| Variabel | Default | Arti |
|---|---|---|
| `LAB_RTSP_PORT` | `8554` | Port RTSP relay MediaMTX |
| `LAB_RTSP_PATH` | `live` | Path relay, mis. `/live` |
| `LAB_RTSP_HOST` | `127.0.0.1` | Host yang dicetak di URL node; isi IP LAN laptop agar VM bisa membaca |
| `LAB_ENV_FILE` | `.env` di akar repo | Berkas env alternatif |
| `LAB_MEDIAMTX_BIN` | `mediamtx` dari `PATH` | Path binary MediaMTX |
| `LAB_FFMPEG_BIN` | `ffmpeg` dari `PATH` | Path binary ffmpeg |
| `LAB_FFPROBE_BIN` | `ffprobe` dari `PATH` | Path binary ffprobe untuk `--diagnosa` |

## Menjalankan

```sh
make lab-up
```

atau pemeriksaan konfigurasi tanpa menjalankan relay/kamera:

```sh
uv run --all-packages python -m tools.lab --check
```

Saat berjalan, MediaMTX mendengarkan di semua antarmuka pada
`LAB_RTSP_PORT` (transport TCP) dan ffmpeg mengambil sumber lalu menerbitkan
video saja ke MediaMTX. Untuk C100, ffmpeg menarik RTSP kamera lewat TCP dengan
`-timeout 3000000` (3 s) agar stream kamera yang macet cepat terdeteksi,
lalu `-map 0:v:0 -an -c:v copy`; audio kamera tidak diteruskan. Output RTSP
memakai TCP dengan `-pkt_size 1400` agar paket RTP tidak melebihi batas
MediaMTX. Untuk webcam macOS (`avfoundation`), ffmpeg memakai
`-framerate 30 -video_size 1280x720` sebelum `-i` agar cocok dengan mode
webcam Mac, lalu mengodekan ulang ke H.264.

Arahkan node di VM ke URL relay yang dicetak (`url_node`), misalnya di
`/etc/classgate/node.env` VM (jangan di repo):

```dotenv
CAMERA_RTSP_URL=rtsp://<LAB_RTSP_HOST>:8554/live
```

Ganti sumber L1 ↔ L2 cukup dengan mengubah `LAB_SOURCE` dan URL kamera di
`.env`, lalu jalankan ulang `make lab-up`; URL yang dibaca node tidak berubah.

Hentikan dengan `Ctrl+C`. ffmpeg dijalankan ulang otomatis dengan backoff bila
sumber terputus; MediaMTX dan ffmpeg dihentikan saat CLI berhenti. Saat C100
memutus RTSP (mis. sesi kamera habis atau Wi-Fi terganggu), timeout input
membuat ffmpeg keluar dalam beberapa detik lalu supervisor menyambung ulang;
putus tetap tercatat oleh soak sebagai kegagalan fisik jika melewati ambang.

## Mencari penyebab putus

```sh
make lab-diagnosa   # ±45 detik: daya, router, port kamera, mutu jaringan, video
```

Kode keluar `0` berarti siap untuk soak, `1` berarti ada pemeriksaan yang gagal.

Selama `make lab-up` dengan C100, setiap putus dicatat ke layar dan ke
`var/lab/relay-<waktu>.log` (diabaikan Git, tanpa host/kredensial): jam WIB,
penyebab, lama putus, dan log ffmpeg/MediaMTX. Ringkasannya ditulis saat
`Ctrl+C`, `kill`, atau terminal ditutup. Kamera diperiksa
hanya ketika stream putus, supaya stream sehat tidak terganggu. ffmpeg yang
hidup tetapi 15 detik tanpa video dijalankan ulang. Di macOS relay menyalakan
`caffeinate` sendiri dan memperingatkan bila memakai baterai; menutup layar
tetap menidurkan Mac.

Urutan uji dan arti tiap penyebab: [docs/lab/soak-c100.md](../../docs/lab/soak-c100.md).

## Keamanan dan batasan

- Konfigurasi MediaMTX ditulis ke `var/lab/mediamtx.yml` (diabaikan Git) dan
  tidak memuat URL/kredensial kamera. MediaMTX dijalankan dengan path config
  eksplisit, hanya RTSP/TCP aktif, dan API/metrik/playback/UI/SRT/RTMP/HLS/
  WebRTC/MoQ dimatikan.
- Relay tidak memakai autentikasi dan mendengarkan di semua antarmuka pada
  `LAB_RTSP_PORT`. Jalankan hanya di jaringan lab tepercaya (laptop/VM); jangan
  buka port tersebut ke internet atau jaringan sekolah.
- URL kamera hanya diteruskan ke argv ffmpeg; log ffmpeg/MediaMTX disanitasi
  menjadi penanda `rtsp://<disamarkan>`/`tcp://<disamarkan>` sehingga host/IP
  dan kredensial tidak tercetak.
- `--check` hanya memvalidasi konfigurasi dan keberadaan binary; tidak membuka
  kamera dan tidak mencetak kredensial.
- `make lab-up` tidak melakukan koneksi ke hub dan tidak mengubah data siswa.
- Uji unit memakai konfigurasi palsu tanpa kamera: `uv run --all-packages
  pytest tests/test_lab.py -q`.
- Uji fisik J-06 (posisi kamera, soak 60 menit, AP dimatikan 2 menit, foto
  tata letak tanpa wajah) ada di [docs/lab/pintu-tiruan.md](../../docs/lab/pintu-tiruan.md).
