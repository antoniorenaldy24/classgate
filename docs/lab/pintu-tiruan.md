# Pintu tiruan (L2) — tata letak dan checklist

Pemilik: ST dan SC. ID tugas: J-06 (tata letak) dan SC-02 (rekaman).
Rujukan: SSOT §4.3, §15.1, §17; TASKS.md J-06.

> **Jangan memuat wajah orang, nama asli, atau data pribadi di dokumen atau foto
> ini.** Rekaman L2 hanya untuk anggota tim/relawan dewasa yang sudah
> menandatangani persetujuan tertulis; video rekaman disimpan terenkripsi di
> luar Git.

## Tata letak target

| Unsur | Target | Catatan |
|---|---|---|
| Tinggi kamera dari lantai | ±2,2 m | Ukur dari lantai ke lensa; catat aktual |
| Sudut kamera | menunduk 15–20° | Ukur dengan aplikasi inklinometer/HP |
| Jarak lintasan | 1,5–3 m dari kamera | Jalur lurus melewati gate line |
| Gate line | lakban melintang jalur | Tegak lurus arah jalan; tandai batas masuk/keluar |
| Pencahayaan | pagi dan siang | Catat kondisi jendela/lampu; hindari backlight ekstrem |
| Wi-Fi kamera | 2,4 GHz | Sinyal diukur sesuai `docs/runbooks/kamera.md` |

Denah sederhana (tampak samping):

```text
           kamera C100 (tinggi ±2,2 m, menunduk 15–20°)
                    \
                     \  jarak 1,5–3 m
                      \
   =================== | ====================  lantai
                       ^
                   gate line (lakban)
             arah jalan masuk/keluar tegak lurus lakban
```

## Checklist pengukuran

Isi angka aktual saat tata letak dibuat; jangan menebak.

- [ ] Tinggi lensa kamera: ______ cm (target ±220 cm)
- [ ] Sudut menunduk: ______° (target 15–20°)
- [ ] Jarak kamera ke gate line: ______ m (target 1,5–3 m)
- [ ] Panjang lakban gate line: ______ cm; tegak lurus jalur: ya/tidak
- [ ] Label arah masuk/keluar terpasang dan tidak tertukar
- [ ] Area lintasan bebas kabel/barang; pencahayaan pagi/siang dicatat
- [ ] Kamera tersambung Wi-Fi 2,4 GHz dan lolos pemeriksaan `docs/runbooks/kamera.md`
- [ ] Mikrofon/audio kamera diabaikan; tidak ada microSD, cloud, deteksi gerak, atau notifikasi
- [ ] Kamera tidak dapat dijangkau siswa tanpa pengawasan

## Foto tata letak (tanpa wajah)

Ambil foto dalam keadaan **tanpa orang** atau tanpa wajah/refleksi wajah di
frame. Jangan memotret layar ponsel yang menampilkan wajah. Simpan berkas di
folder ini hanya setelah dipastikan tidak memuat wajah, nama, atau data pribadi.

| Slot | Isi yang diharapkan | Status |
|---|---|---|
| Foto 1 — tampak depan | Posisi kamera, tinggi, dan latar pintu tiruan tanpa orang | belum diambil |
| Foto 2 — tampak samping | Sudut menunduk dan jarak ke gate line | belum diambil |
| Foto 3 — lantai | Lakban gate line dan arah jalur | belum diambil |

Nama berkas usulan setelah diambil: `pintu-tiruan-01-depan.jpg`,
`pintu-tiruan-02-samping.jpg`, `pintu-tiruan-03-gate-line.jpg`. Periksa ulang
setiap foto sebelum commit; bila ada wajah/refleksi, jangan commit.

## Uji J-06 setelah tata letak siap

- [ ] `.env` berisi `LAB_SOURCE=webcam` atau `LAB_SOURCE=c100`; URL/kredensial tidak di-commit.
- [ ] `make lab-up` berjalan dan mencetak `url_node` yang sama untuk kedua sumber.
- [ ] Node di VM membaca `url_node`; ganti sumber webcam ↔ C100 hanya dengan mengubah `.env`.
- [ ] Soak 60 menit di VM (`tools/benchmark` mode `rtsp-soak`): catat jumlah putus, waktu pulih, dan % frame hilang.
- [ ] Matikan AP 2 menit → HealthMonitor melaporkan DOWN; setelah AP hidup, node pulih sendiri.
- [ ] Hasil pengukuran dan bukti dicatat di kartu Trello J-06 (bukan di repo ini).

Lihat [tools/lab/README.md](../../tools/lab/README.md) untuk konfigurasi relay
dan [docs/runbooks/kamera.md](../runbooks/kamera.md) untuk pengerasan kamera.
