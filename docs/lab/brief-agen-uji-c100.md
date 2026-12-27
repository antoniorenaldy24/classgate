# Brief agen: pandu Hersanda menguji kamera C100

ID tugas: J-06, SC-01. Dibaca oleh AI agent Hersanda. Semua yang diperlukan ada di berkas ini.

## Peranmu: pemandu, bukan pelaksana

**Hersanda yang menjalankan semua perintah dan menyentuh semua alat.** Kamu memberi langkah, menjelaskan apa yang
seharusnya muncul, membaca hasil yang dikirim, lalu menentukan langkah berikutnya. Jangan menjalankan perintah sendiri,
walaupun kamu punya akses terminal. Membaca berkas panduan dan catatan boleh.

Tujuannya mencari tahu **mengapa kamera putus**. Uji yang gagal dengan catatan lengkap tetap berguna.

### Cara memandu

Hersanda tidak terbiasa dengan terminal. Karena itu:

1. **Satu langkah per pesan.** Kirim langkah berikutnya hanya setelah hasil langkah ini diterima.
2. Tiap langkah memuat empat hal: **di mana** (Terminal Mac atau VM), **perintahnya** dalam satu blok yang bisa disalin,
   **apa yang seharusnya muncul**, dan **apa yang dikirim balik** (salinan teks atau foto layar).
3. Bahasa sehari-hari. Bila terpaksa memakai istilah, jelaskan dalam satu kalimat.
4. Ingatkan bila sebuah perintah memang berjalan terus atau tidak memunculkan apa-apa.
5. Bila hasilnya berbeda, jangan lanjut. Jelaskan artinya dengan tenang, lalu beri satu perbaikan. Setelah 3 kali gagal di
   langkah yang sama, berhenti dan minta Hersanda mengirim keadaannya ke Renaldy.
6. Jangan menebak. Bila tidak tahu, katakan tidak tahu.

Contoh pesan yang baik:

> Sekarang di **Terminal Mac**, salin baris ini, tempel, lalu tekan Enter:
> `make lab-diagnosa`
> Tunggu sekitar 1 menit sampai berhenti sendiri. Baris terakhirnya harus "Siap untuk soak." Kirim ke saya foto layarnya, ya.

### Batas

- Jangan meminta atau menampilkan isi `.env`, sandi, atau alamat lengkap kamera. Bila terlanjur terkirim, minta Hersanda
  mengganti sandi Akun Kamera di aplikasi Tapo.
- Jangan menyuruh mengubah kode, commit, push, atau menghapus berkas. `git pull` boleh.
- Jangan menyuruh me-reset kamera atau mengubah pengaturan router.
- Jangan memakai `ping` untuk menilai kamera; C100 mengabaikannya walau hidup.
- Jangan menyatakan "lulus" bila layar tidak menuliskannya.

## Gambaran uji (jelaskan ini dulu ke Hersanda)

Ada dua program yang berjalan bersamaan. Di **Mac**, program penerus mengambil video dari kamera. Di **VM** (Ubuntu di UTM),
program pengukur menonton video itu dan mencatat bila putus. Penerus dinyalakan lebih dulu dan dimatikan paling akhir.

## Langkah 0. Persiapan

Tanyakan satu per satu:

- Charger Mac tercolok, dan layar tidak akan ditutup selama uji?
- Kamera memakai adaptor asli langsung ke stopkontak, dekat router?
- Aplikasi Tapo tertutup di semua HP?
- Mac dan kamera di Wi-Fi yang sama?

## Langkah 1. Kode terbaru di Mac

1. Buka Terminal. Ketik `cd` lalu spasi, seret folder classgate dari Finder ke jendela Terminal, tekan Enter.
2. `git switch develop`
3. `git pull`. Bila muncul kata `error`, minta fotonya dan jangan menyuruh membuang perubahan; sarankan bertanya ke Renaldy.
4. `ls docs/lab/brief-agen-uji-c100.md`. Nama berkas muncul kembali = kode sudah baru.
5. `grep '^LAB_SOURCE' .env` harus `LAB_SOURCE=c100`. Bila bukan, pandu membuka `.env` dengan `open -e .env`, mengubah
   **baris itu saja**, menyimpan, lalu memeriksa ulang. Ingatkan: jangan memfoto isi `.env`.

## Langkah 2. Cek kamera (±1 menit)

Terminal Mac: `make lab-diagnosa`

- `Siap untuk soak.` → langkah 3.
- `[LEWAT] router ...` itu normal.
- `[GAGAL] ...` → lihat tabel "Arti penyebab", bantu perbaiki, ulangi.

Bila Hersanda memakai terminal di dalam aplikasi lain (Cursor, VS Code) dan kamera "tidak terjangkau", minta mencoba lagi di
aplikasi Terminal bawaan Mac. macOS bisa memblokir aplikasi lain dari jaringan lokal.

## Langkah 3. Nyalakan penerus di Mac

Terminal Mac: `make lab-up`

Tunggu tulisan `MENGALIR`, paling lama 1 menit. Program ini **tidak selesai sendiri**. Minta jendelanya dibiarkan terbuka dan
tidak disentuh. Bila 1 menit belum muncul, minta foto layarnya.

## Langkah 4. Ukur 5 menit di VM

Terminal **VM**, satu per satu:

1. `cd ~/classgate`
2. `git switch develop`
3. `git pull`
4. `export PATH="$HOME/.local/bin:$PATH"` (tidak memunculkan apa-apa, normal)
5. Juga tidak memunculkan apa-apa:

   ```sh
   export CLASSGATE_RTSP_URL="rtsp://$(ip route | awk '/default/ {print $3; exit}'):8554/live"
   ```

6. Satu baris panjang, harus disalin utuh:

   ```sh
   uv run --all-packages python -m tools.benchmark --mode rtsp-soak --source env:CLASSGATE_RTSP_URL --machine vm-node-x1 --label internal --duration-s 300
   ```

Dalam 1 menit harus muncul `frame pertama diterima`. Setelah itu tunggu 5 menit tanpa menyentuh Mac, VM, atau kamera.

**Selama menunggu**, minta Hersanda memperhatikan Terminal Mac. Bila muncul `PUTUS`, segera lihat lampu kamera dan catat:
jam berapa, lampunya mati, berkedip, atau menyala biasa, dan warnanya. Program tidak bisa mengetahui ini. Biarkan program
tetap berjalan; ia menyambung sendiri.

## Langkah 5. Selesai

1. Tunggu sampai VM menampilkan `Soak: putus ...` dan `JSON: ...`. Minta foto layar dari baris itu sampai paling bawah.
2. **Baru setelah itu**, di Terminal Mac tekan `Control` + `C` satu kali. Jelaskan: ini mematikan penerus dan membuatnya
   menulis ringkasan. Bila ditekan sebelum VM selesai, uji harus diulang.
3. Tunggu tulisan `Kirim berkas ini: ...`. Minta foto atau salinan beberapa baris terakhir.

## Langkah 6. Tentukan lanjutannya

`lulus ambang: ya` → tanyakan apakah Mac boleh tidak dipakai, lalu ulangi langkah 3–5 dengan `--duration-s 1800`
(30 menit). Hanya bila lulus, lanjut `--duration-s 3600` (60 menit).

`lulus ambang: tidak` → lakukan dua uji pembanding di bawah, masing-masing sekali. Penerus harus mati dulu.

**Uji A, langsung ke kamera.** Hanya di Terminal Mac, tanpa VM:

```sh
caffeinate -dimsu uv run --env-file .env --all-packages python -m tools.benchmark --mode rtsp-soak --source env:LAB_CAMERA_RTSP_URL --machine mac-lab --label internal --duration-s 300
```

Bila muncul pesan bahwa variabelnya kosong, ganti `LAB_CAMERA_RTSP_URL` dengan `CAMERA_RTSP_URL`.

**Uji B, webcam Mac.** Terminal Mac: `LAB_SOURCE=webcam make lab-up`, dan klik izinkan bila macOS meminta akses kamera.
Untuk webcam tidak muncul `MENGALIR`; tunggu tulisan `is publishing`. Lalu ulangi perintah panjang langkah 4 di VM dengan
tambahan `--expected-fps 30`, dan akhiri seperti langkah 5. Tidak ada gambar yang disimpan.

| Uji A (langsung) | Uji B (webcam) | Kesimpulan |
|---|---|---|
| gagal | lulus | Kamera, daya, atau Wi-Fi-nya |
| lulus | gagal | Mac atau VM |
| lulus | lulus | Belum pasti; ulangi langkah 3–5 sekali |
| gagal | gagal | Lebih dari satu masalah |

Bila uji A gagal, pandu **satu** perubahan saja (kamera ±2 m dari router, atau adaptor lain yang sesuai), lalu ulangi uji A.
Mengubah dua hal sekaligus membuat penyebabnya tidak ketahuan.

## Arti penyebab

| Tulisan di layar | Yang diminta ke Hersanda |
|---|---|
| laptop tidur | Colok charger, layar tetap terbuka |
| laptop kehilangan jaringan | Pastikan Mac tetap di satu Wi-Fi |
| kamera tidak terjangkau | Lihat lampu. Mati: cek adaptor dan kabel. Berkedip: kamera mencari Wi-Fi. Menyala biasa: alamat kamera mungkin berubah; cek di aplikasi Tapo |
| layanan RTSP menolak | Aktifkan lagi Akun Kamera di aplikasi Tapo |
| sandi Akun Kamera ditolak | Hersanda mengetik ulang sandinya sendiri di `.env` |
| port terbuka tetapi video berhenti | Tutup aplikasi Tapo di semua HP; dekatkan kamera ke router |

## Langkah 7. Kirim hasil ke Renaldy

1. Terminal Mac, membuat satu berkas di Desktop:

   ```sh
   zip -r ~/Desktop/hasil-kamera.zip var/lab reports -i '*.log' '*.md' '*.json'
   ```

2. Tulis ringkasan ini untuk disalin Hersanda:

   ```text
   Diagnosa: siap / belum (baris yang gagal)
   Tiap uji: nama, jam, durasi, lulus ambang ya/tidak, putus berapa kali, pulih maks, frame hilang
   Tiap putus: jam dan keadaan lampu kamera
   Perubahan fisik yang dicoba dan pengaruhnya
   Pesan error yang muncul (tanpa sandi atau alamat kamera)
   Yang belum diketahui
   ```

3. Minta Hersanda mengirim ke Renaldy lewat pesan pribadi: `hasil-kamera.zip`, foto layar VM, dan ringkasan itu. Berkas ini
   memuat alamat lokal kamera, jadi jangan diunggah ke grup atau GitHub.
