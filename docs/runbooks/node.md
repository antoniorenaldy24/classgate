# Memasang dan merawat node kelas

Pemilik: ST. ID tugas: ST-07, ST-11, ST-18, ST-19. Rujukan: SSOT §5.2, §8.6.

Langkah hari instalasi: [instalasi.md](instalasi.md). VM: [infra/vm/README.md](../../infra/vm/README.md).

## Hubungkan ke hub

1. Di hub, layar Perangkat → **Buat kode pasang**.
2. Di node, jawab pertanyaannya:

   ```bash
   sudo classgate-pasang
   ```

Kunci, sertifikat hub, dan kelas diatur dari kode itu. Gambar kamera diperiksa di akhir. Jalankan lagi bila IP atau sandi kamera
berubah; tekan Enter untuk isian yang tetap. Lampu ESP32 diisi manual: `LED_URL` dan `LED_TOKEN` di `/etc/classgate/node.env`.

Sampai model berstatus `terkunci` di `models/manifest.yaml` (SC-17) dan profil penempatan lulus PQT, node melapor `DEGRADED` dan tidak mencatat kehadiran. Itu disengaja.

## Verifikasi saat hub mati

Guru membuka `https://<IP node>:8443` dan masuk dengan akun yang sama. Browser memberi peringatan sertifikat pada kunjungan
pertama; cocokkan sidik jarinya dengan:

```bash
sudo openssl x509 -in /var/lib/classgate/fallback_cert.pem -noout -fingerprint -sha256
```

Hasil dikirim otomatis saat hub kembali. Alamatnya tampil di layar Perangkat; tempelkan di kelas.

## Perbarui

```bash
cd /opt/classgate && sudo git pull --ff-only && sudo infra/systemd/install-node.sh
```

## Pemeriksaan

| Tujuan | Perintah |
|---|---|
| Semua sekaligus | `sudo classgate-periksa` |
| Log layanan | `journalctl -u classgate-node -n 50` |
| Rantai event utuh | `sudo -u classgate /opt/classgate/.venv/bin/python -m classgate_node.cli --data-dir /var/lib/classgate verify` |
| Tidak ada citra di disk (TC-36) | `sudo /opt/classgate/tools/audit_disk.sh` |

Bila `audit_disk.sh` menemukan citra: hentikan layanan, jangan menyalin berkasnya, dan hubungi tim.
