# Memasang dan merawat node kelas

Pemilik: ST. ID tugas: ST-07, ST-11, ST-18, ST-19. Rujukan: SSOT §5.2, §8.6.

Siapkan VM lebih dulu: [infra/vm/README.md](../../infra/vm/README.md).

## Hubungkan ke hub

1. Tampilkan kunci publik node:

   ```bash
   sudo -u classgate /opt/classgate/.venv/bin/python -m classgate_node.cli --data-dir /var/lib/classgate pubkey
   ```

2. Daftarkan di hub sebagai Admin TI (`POST /api/v1/admin/nodes`; layarnya menyusul di RPL-14).
3. Isi `/etc/classgate/node.env`: `HUB_URL`, `HUB_CERT_FINGERPRINT`, `CAMERA_RTSP_URL`, `FALLBACK_HOSTS` (IP node), dan lampu bila ada.
4. `sudo systemctl restart classgate-node && journalctl -u classgate-node -f`

Sampai model terdaftar (SC-17) dan profil penempatan lulus PQT, node melapor `DEGRADED` dan tidak mencatat kehadiran. Itu disengaja.

## Verifikasi saat hub mati

Guru membuka `https://<IP node>:8443` dan masuk dengan akun yang sama. Browser memberi peringatan sertifikat pada kunjungan
pertama; cocokkan sidik jarinya dengan:

```bash
sudo openssl x509 -in /var/lib/classgate/fallback_cert.pem -noout -fingerprint -sha256
```

Hasil dikirim otomatis saat hub kembali. Tempelkan alamat ini di kelas: hub belum menampilkan tautannya.

## Perbarui

```bash
cd /opt/classgate && sudo git pull --ff-only && sudo infra/systemd/install-node.sh
```

## Pemeriksaan

| Tujuan | Perintah |
|---|---|
| Layanan hidup | `systemctl status classgate-node` |
| Rantai event utuh | `sudo -u classgate /opt/classgate/.venv/bin/python -m classgate_node.cli --data-dir /var/lib/classgate verify` |
| Tidak ada citra di disk (TC-36) | `sudo /opt/classgate/tools/audit_disk.sh` |
| Selisih jam | `chronyc tracking` |

Bila `audit_disk.sh` menemukan citra: hentikan layanan, jangan menyalin berkasnya, dan hubungi tim.
