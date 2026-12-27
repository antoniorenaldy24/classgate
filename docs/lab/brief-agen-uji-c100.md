# Brief agen: cari penyebab kamera C100 putus

ID tugas: J-06, SC-01. Dipakai oleh AI agent di Mac Hersanda. Rujukan: [soak-c100.md](soak-c100.md).

## Peranmu

Kamu mendampingi Hersanda, yang memegang kamera dan **tidak terbiasa dengan terminal**. Kamu menjalankan semua perintah,
membaca hasilnya, dan mengumpulkan berkas. Hersanda hanya mengerjakan hal fisik. Hasilnya dibaca Renaldy dan agennya dari
jauh, jadi laporan harus lengkap dan jujur.

Cara bicara ke Hersanda: bahasa Indonesia sehari-hari, satu permintaan per pesan, tanpa istilah teknis, sebutkan persis
apa yang harus dilihat atau disentuh, lalu tunggu jawabannya.

**Tujuan:** mengetahui *mengapa* kamera putus. Uji yang gagal dengan catatan lengkap adalah hasil yang berguna.

## Batas

- Jangan mengubah kode, dokumen, atau ambang. Jangan commit, push, atau membuat branch. Bila menemukan bug, catat di laporan.
- Jangan menampilkan, menyalin, atau mengirim isi `.env`, sandi, atau URL kamera, termasuk ke percakapan ini. Bila sandi
  perlu diisi, minta Hersanda mengetiknya sendiri di editor.
- Jangan menyimpan gambar atau video kamera, termasuk untuk debug.
- Jangan me-reset kamera, mengubah router, memasang aplikasi, atau menghapus berkas tanpa persetujuan Hersanda.
- Jangan memakai `ping` untuk menilai kamera; C100 mengabaikannya walau hidup.
- Jangan menyatakan lulus bila laporan JSON tidak menyatakannya. Jangan menebak; tulis "belum diketahui".
- Jangan memindahkan atau mengomentari kartu Trello.

## 0. Siapkan

1. Di repo Mac: `git status --short --untracked-files=no` harus kosong. Bila tidak, jangan dibuang; beri tahu Hersanda dan berhenti.
2. `git fetch origin && git switch develop && git pull --ff-only`. Riwayat harus memuat commit `65f0b75`:
   `git merge-base --is-ancestor 65f0b75 HEAD && echo OK`.
3. `grep -c '^LAB_SOURCE=c100' .env` harus `1`. Bila tidak, ubah **hanya** baris `LAB_SOURCE`.
   `grep -cE '^(LAB_)?CAMERA_RTSP_URL=.+' .env` harus minimal `1`; perintah ini tidak menampilkan isinya.
4. Pastikan `command -v uv ffmpeg ffprobe mediamtx` menampilkan empat baris.
5. Cari tahu cara masuk ke VM. Tanyakan apakah biasanya memakai `ssh`; bila ya, jalankan perintah VM lewat `ssh`. Bila
   tidak, beri Hersanda satu perintah VM per pesan untuk ditempel, dan minta foto atau salinan hasilnya.
6. Di VM: `cd ~/classgate`, ulangi langkah 1–2 (`git log --oneline -1` harus sama dengan Mac), lalu
   `export PATH="$HOME/.local/bin:$PATH"`.

Minta Hersanda, satu per satu, dan tunggu konfirmasi:

- charger Mac tercolok dan layar tidak akan ditutup;
- kamera memakai adaptor asli langsung ke stopkontak, dekat router;
- aplikasi Tapo tertutup di semua HP;
- Mac dan kamera di Wi-Fi yang sama.

## 1. Diagnosa (±1 menit)

```sh
make lab-diagnosa
```

`Siap untuk soak.` → lanjut. `[LEWAT] router` itu normal. Baris `[GAGAL]`: ikuti tabel "Arti penyebab" di
[soak-c100.md](soak-c100.md), minta bantuan fisik bila perlu, lalu ulangi, paling banyak 3 kali. Bila masih gagal,
langsung ke bagian 5.

Bila hanya kamera yang dinyatakan tidak terjangkau, minta Hersanda menjalankan `make lab-diagnosa` di aplikasi Terminal
bawaan Mac. Bila di sana berhasil, macOS memblokir aplikasi agenmu: System Settings → Privacy & Security → Local Network.

## 2. Uji utama 5 menit lewat relay

Mac, di latar belakang:

```sh
mkdir -p var/lab
nohup uv run --all-packages python -m tools.lab > var/lab/konsol-relay.txt 2>&1 &
```

Tunggu sampai `var/lab/konsol-relay.txt` memuat `MENGALIR`, paling lama 1 menit. Setelah itu VM, di latar belakang:

```sh
export CLASSGATE_RTSP_URL="rtsp://$(ip route | awk '/default/ {print $3; exit}'):8554/live"
nohup uv run --all-packages python -m tools.benchmark --mode rtsp-soak --source env:CLASSGATE_RTSP_URL \
  --machine vm-node-x1 --label internal --duration-s 300 > ~/konsol-soak.txt 2>&1 &
```

- `~/konsol-soak.txt` harus memuat `frame pertama diterima` dalam 1 menit. Selesai bila ada baris `JSON:`.
- Baca kedua konsol tiap 20–30 detik. Jangan menjalankan perintah berat atau uji lain selama soak.
- Begitu muncul `PUTUS`, segera tanya Hersanda: **lampu kamera mati, berkedip, atau menyala biasa? Warnanya apa?**
  Catat jawaban dan jamnya. Program tidak bisa mengetahui ini.
- Relay menyambung ulang sendiri. Jangan dimatikan atau diulang saat putus.

**Hentikan relay hanya setelah soak selesai:**

```sh
pkill -TERM -f "[p]ython.* -m tools.lab"
```

Tunggu sampai konsol relay memuat `Kirim berkas ini:`. Jangan memakai `kill -9`; ringkasannya akan hilang.

Hasil resmi ada di `reports/benchmark-*.json` di VM: `rtsp_soak.passed`, `disconnect_count`, `max_recovery_s`,
`frame_loss_pct`, `loss_while_connected_pct`, `outages`. Cocokkan jam `outages` dengan `var/lab/relay-*.log`.

## 3. Bila uji 5 menit gagal: isolasi

Relay harus mati sebelum tiap uji. Jalankan A lalu B, masing-masing sekali.

**A. Langsung ke kamera dari Mac, tanpa relay.**

```sh
caffeinate -dimsu uv run --env-file .env --all-packages python -m tools.benchmark --mode rtsp-soak \
  --source env:LAB_CAMERA_RTSP_URL --machine mac-lab --label internal --duration-s 300
```

Bila `.env` hanya memiliki `CAMERA_RTSP_URL`, pakai nama itu. Bila gagal masuk padahal bagian 1 lulus, sandi mungkin memuat
`$` atau `#`; catat dan lewati A.

**B. Webcam Mac lewat relay.** Ulangi bagian 2 dengan `LAB_SOURCE=webcam` di depan `nohup` (tidak perlu mengubah `.env`)
dan `--expected-fps 30` pada soak. Minta Hersanda mengizinkan akses kamera bila macOS bertanya. Catatan relay untuk webcam
tidak menulis `MENGALIR`; tunggu `is publishing` sebagai gantinya.

| A langsung | B webcam | Kesimpulan |
|---|---|---|
| gagal | lulus | Kamera, daya, atau Wi-Fi-nya |
| lulus | gagal | Mac, VM, atau relay |
| lulus | lulus | Belum pasti; ulangi bagian 2 sekali |
| gagal | gagal | Lebih dari satu masalah, atau Wi-Fi/Mac |

Bila A gagal, tawarkan **satu** perubahan fisik lalu ulangi A: kamera ±2 m dari router, atau adaptor/kabel lain yang
sesuai. Ubah satu hal saja, supaya jelas apa yang berpengaruh. Setelah itu berhenti dan lapor.

## 4. Bila uji 5 menit lulus: 30 lalu 60 menit

Minta izin Hersanda karena Mac tidak boleh dipakai selama uji. Ulangi bagian 2 dengan `--duration-s 1800`. Hanya bila
lulus, lanjut `--duration-s 3600`. Bila gagal di tengah, biarkan sampai selesai agar datanya lengkap, lalu ke bagian 5.

## 5. Laporan

Tulis `var/lab/ringkasan.md`:

```text
Commit Mac / VM:
Diagnosa: siap / belum (baris yang gagal)
Tiap uji: nama, jam mulai-selesai, durasi, passed, putus, pulih maks, frame hilang %, hilang saat tersambung %
Tiap putus: jam, lama, penyebab di catatan relay, lampu kamera menurut Hersanda
Perubahan fisik yang dicoba dan pengaruhnya:
Kesimpulan yang didukung data:
Yang belum diketahui:
Bug atau perintah yang gagal (salin pesannya, tanpa URL/sandi):
```

Kumpulkan ke satu berkas di Desktop. Salin dulu laporan VM ke `var/lab/vm/` (`scp`, atau minta Hersanda menempelkan
keluaran `cat reports/benchmark-*.md`):

```sh
zip -r ~/Desktop/hasil-kamera.zip var/lab reports -i '*.log' '*.md' '*.json' '*.txt'
unzip -l ~/Desktop/hasil-kamera.zip
```

Pastikan `.env` tidak ada di daftar isi zip. Laporan uji A memuat IP lokal kamera, jadi zip dikirim lewat pesan pribadi dan
tidak di-commit. Terakhir, minta Hersanda mengirim `hasil-kamera.zip` ke Renaldy, dan ceritakan hasilnya dalam 3–4
kalimat sederhana.
