# Kamera Tapo C100: survei, pemasangan, dan jalur cadangan

Pemilik: ST. ID tugas: ST-09. Rujukan: SSOT §4.3, §4.5; [ADR-0002](../adr/0002-kamera-tapo-c100-wifi.md).

> Belum ada pengukuran di sekolah. Kolom "Hasil" diisi saat survei.

## 1. Survei sebelum memasang

1. Tempelkan HP di calon posisi kamera, buka aplikasi analisis Wi-Fi, catat sinyal **2,4 GHz** SSID sekolah selama 1 menit.
2. Sambungkan laptop ke SSID yang sama di posisi pintu, lalu `ping <IP vm-node-x1>`. Bila gagal padahal internet jalan,
   AP memakai *client isolation*: minta pengecualian Admin TI atau pilih jalur A.

## 2. Pasang dan amankan

- [ ] Sandi akun TP-Link dan *Camera Account* (RTSP) kuat dan berbeda. Sandi RTSP hanya ada di `/etc/classgate/node.env`.
- [ ] Tidak ada kartu microSD.
- [ ] Perekaman awan, deteksi gerak, notifikasi, dan mikrofon dimatikan.
- [ ] Resolusi 1080p dan mode malam disetel ke **Siang**, bukan otomatis. Pada C100 lab (28 Desember 2026), mode otomatis
      membuat gambar ungu di ruangan siang hari; mode Siang mengembalikannya. Bila kamera pernah ungu, daftar ulang wajah
      yang direkam saat itu.
- [ ] Firmware diperbarui sekali, lalu pembaruan otomatis dimatikan.
- [ ] Reservasi DHCP untuk MAC kamera.
- [ ] Dudukan tanpa bor, tali pengaman terpasang, di luar jangkauan siswa.

## 3. Uji penerimaan pada jam pelajaran

```bash
ffprobe -v error -show_entries stream=codec_name,width,height -rtsp_transport tcp "$CAMERA_RTSP_URL"
ping -c 600 -q <IP kamera>
```

Uji kestabilan memakai mode `rtsp-soak` selama 60 menit; lihat [tools/benchmark/README.md](../../tools/benchmark/README.md).

| Ukuran | Lulus | Hasil |
|---|---|---|
| Sinyal 2,4 GHz di posisi kamera | ≥ −67 dBm | belum diukur |
| `ping` dan `ffprobe` dari VM node | berhasil, H.264 1920×1080 | belum diukur |
| `rtsp-soak` 60 menit | putus ≤ 1 kali, pulih ≤ 10 s, frame hilang ≤ 2% | belum diukur |
| `ping` 10 menit | p95 < 50 ms, hilang < 1% | belum diukur |

Bila kamera tidak menjawab `ping` padahal `ffprobe` berhasil (terjadi pada C100 lab), ukur lewat port RTSP:
`make lab-diagnosa` dengan `LAB_SOURCE=c100`. Ambangnya sama (p95 < 50 ms, gagal < 1%), sampelnya 30 detik.

`ping -q` hanya memberi rata-rata. Untuk p95: `ping -c 600 <IP> | sed -n 's/.*time=\([0-9.]*\).*/\1/p' | sort -n | sed -n 570p`.

## 4. Bila tidak lulus

| Gejala | Jalur | Tindakan |
|---|---|---|
| *Client isolation* atau Admin TI meminta pemisahan | A | SSID/VLAN khusus perangkat; ganti IP di `node.env` |
| Sinyal < −67 dBm atau sering putus | B1 | Repeater 2,4 GHz di dekat kelas, SSID sama |
| B1 gagal dan router TU terjangkau dari kelas | B2 | Router khusus di `Lan Local`; aktifkan vNIC2 `192.168.250.1`; kamera `.10` |
| Semua gagal | C | Tapo C202 dengan kabel Cat6 |

Catat pilihan sebagai ADR baru, ulangi bagian 3, lalu jalankan PQT lagi karena posisi atau gambar berubah.
