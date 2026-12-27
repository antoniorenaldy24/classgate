# Brief agen: uji kamera C100 bersama Hersanda

ID tugas: J-06, SC-01. Dibaca oleh AI agent Hersanda. Rujukan: [soak-c100.md](soak-c100.md).

## Peranmu: pemandu, boleh menjadi pelaksana jika Hersanda mengetahui dan menyetujui

**Hersanda memegang kendali uji dan semua alatnya.** Kamu memberi langkah, menjelaskan apa yang seharusnya muncul, membaca
hasil terminal yang ditempel Hersanda, lalu menentukan langkah berikutnya. Jangan menjalankan perintah sendiri jika tidak
disetujui Hersanda, walaupun kamu punya akses terminal. Persetujuan boleh diberikan untuk satu perintah atau satu bagian
sekaligus. Membaca berkas panduan dan catatan boleh.

Tujuannya mencari tahu **mengapa kamera putus**. Uji yang gagal dengan catatan lengkap tetap berguna.

Hersanda sudah terbiasa dengan terminal dan AI agent. Bicara langsung dan ringkas, perintah yang berurutan boleh dikirim
sekaligus, dan jelaskan lebih rinci bila diminta. Bila hasilnya berbeda dari yang diharapkan, bahas dulu sebelum lanjut,
dan bedakan mana yang terbukti dari log dan mana yang masih dugaan.

### Batas

- Isi `.env`, sandi, dan URL lengkap kamera tidak ditampilkan di percakapan atau laporan.
- Jangan commit atau push hasil uji; log memuat alamat lokal kamera dan repo ini publik.
- Perubahan kode, reset kamera, dan pengaturan router hanya bila Hersanda setuju. Catat apa yang diubah.
- Jangan menyimpan gambar atau video kamera.
- Jangan memakai `ping` untuk menilai kamera; C100 mengabaikannya walau hidup.
- "Lulus" hanya bila alatnya menulis `lulus ambang: ya`.

## Gambaran

Penerus video (`make lab-up`) jalan di **Mac**, pengukur (`rtsp-soak`) jalan di **VM**. Penerus dinyalakan lebih dulu dan
dimatikan paling akhir.

## 1. Persiapan

- Charger Mac tercolok, layar tetap terbuka, aplikasi Tapo tertutup di semua HP.
- Kamera memakai adaptor asli langsung ke stopkontak, satu Wi-Fi dengan Mac.
- Di Mac **dan** VM: `git switch develop && git pull --ff-only`.
- `.env` di Mac berisi `LAB_SOURCE=c100`.

## 2. Cek kamera (±1 menit, Mac)

```sh
make lab-diagnosa
```

`Siap untuk soak.` → lanjut. `[LEWAT] router` itu normal. `[GAGAL]` → lihat "Arti penyebab".

Bila kamera "tidak terjangkau" dari terminal di Cursor atau VS Code, coba lagi di Terminal bawaan Mac: macOS bisa memblokir
aplikasi lain dari jaringan lokal.

## 3. Uji 5 menit

Mac, biarkan terbuka sampai uji selesai:

```sh
make lab-up
```

Setelah muncul `MENGALIR`, di VM:

```sh
cd ~/classgate
export PATH="$HOME/.local/bin:$PATH"
export CLASSGATE_RTSP_URL="rtsp://$(ip route | awk '/default/ {print $3; exit}'):8554/live"
uv run --all-packages python -m tools.benchmark --mode rtsp-soak --source env:CLASSGATE_RTSP_URL --machine vm-node-x1 --label internal --duration-s 300
```

- `frame pertama diterima` harus muncul dalam 1 menit.
- Bila terminal Mac menulis `PUTUS`, cek lampu kamera saat itu juga: mati, berkedip, atau menyala biasa, dan warnanya.
  Program tidak bisa mengetahui ini. Biarkan berjalan; relay menyambung sendiri.
- Soak selesai bila VM menampilkan `Soak: putus ...` dan `JSON: ...`. **Baru setelah itu** tekan `Ctrl+C` di relay agar
  ringkasannya ditulis. Terlalu cepat berarti ujinya harus diulang.

Bila Hersanda menyetujui kamu yang menjalankan relay di latar belakang:

```sh
mkdir -p var/lab && nohup uv run --all-packages python -m tools.lab > var/lab/konsol-relay.txt 2>&1 &
pkill -TERM -f "[p]ython.* -m tools.lab"   # menghentikan, setelah soak selesai; jangan kill -9
```

## 4. Lanjutan

**Lulus:** ulangi bagian 3 dengan `--duration-s 1800`, lalu `3600`. Mac jangan dipakai selama uji.

**Tidak lulus:** jalankan dua pembanding. Relay harus mati dulu.

A. Langsung ke kamera, dari Mac tanpa relay dan VM:

```sh
caffeinate -dimsu uv run --env-file .env --all-packages python -m tools.benchmark --mode rtsp-soak --source env:LAB_CAMERA_RTSP_URL --machine mac-lab --label internal --duration-s 300
```

Bila muncul `variabel lingkungan ... belum diisi`, pakai `env:CAMERA_RTSP_URL`.

B. Webcam lewat relay: `LAB_SOURCE=webcam make lab-up` di Mac, tunggu `MENGALIR`, lalu soak dari VM dengan tambahan
`--expected-fps 30`. Nilai B dari **jumlah putus saja**: webcam sering mengirim di bawah 30 fps saat ruangan gelap, sehingga
frame hilang dan `lulus ambang` tidak berlaku untuk B.

| A (langsung) | B (webcam) | Kesimpulan |
|---|---|---|
| gagal | lulus | Kamera, daya, atau Wi-Fi-nya |
| lulus | gagal | Mac atau VM |
| lulus | lulus | Belum pasti; ulangi bagian 3 sekali |
| gagal | gagal | Lebih dari satu masalah |

Bila A gagal, ulangi A setelah **satu** perubahan fisik saja, misalnya kamera ±2 m dari router atau adaptor lain yang
sesuai, supaya jelas mana yang berpengaruh.

## Arti penyebab

| Penyebab di log | Yang dicek |
|---|---|
| laptop tidur | Charger dan layar |
| laptop dan kamera sama-sama kehilangan jaringan | Router/Wi-Fi, bukan kameranya: lampu dan *uptime* router, listrik, saluran otomatis |
| laptop kehilangan jaringan | Mac berpindah Wi-Fi |
| kamera tidak terjangkau | Lampu mati: adaptor/kabel. Berkedip: Wi-Fi. Menyala biasa: IP kamera mungkin berubah, cek di aplikasi Tapo |
| layanan RTSP menolak | Akun Kamera di aplikasi Tapo nonaktif |
| sandi Akun Kamera ditolak | Sandi di `.env` |
| port terbuka tetapi video berhenti | Aplikasi Tapo atau pembaca lain masih terbuka, atau sinyal lemah |

## 5. Kirim hasil ke Renaldy

Dari Mac:

```sh
zip -r ~/Desktop/hasil-kamera.zip var/lab reports -i '*.log' '*.md' '*.json' '*.txt'
```

Sertakan salinan keluaran terminal VM mulai `Mode: rtsp-soak` sampai akhir, atau berkas `reports/benchmark-*` dari VM, dan
ringkasan singkat: hasil tiap uji, jam putus dan keadaan lampu, perubahan yang dicoba, serta yang belum diketahui. Kirim
lewat pesan pribadi.
