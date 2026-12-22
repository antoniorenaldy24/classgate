# Memasang dan merawat hub

Pemilik: ST. ID tugas: ST-02, ST-14, ST-16. Rujukan: SSOT §5.3, §11.1, §12.

## Pasang

Prasyarat: Ubuntu 24.04 dengan Docker Engine dan Compose v2 (`vm-hub` atau server ruang TI), IP reservasi, repo di `/opt/classgate`.

```bash
cd /opt/classgate
infra/setup-hub.sh hub.sekolah.lan 192.168.1.10
sudo infra/firewall.sh hub 192.168.1.0/24
```

Skrip membuat `infra/.env` dengan sandi acak, CA dan sertifikat hub, lalu menunggu sampai hub sehat.
Catat `HUB_CERT_FINGERPRINT` yang ditampilkan; setiap node membutuhkannya.

Setelah itu:

1. Pindahkan `infra/secrets/ca/hub-ca.key` ke penyimpanan luring milik Admin TI.
2. Pasang `infra/secrets/ca/hub-ca.crt` di perangkat guru sebagai CA tepercaya.
3. Buat akun Admin TI pertama:

   ```bash
   cd infra && docker compose exec hub python -m classgate_hub.create_admin admin-ti "Admin TI"
   ```

## Perbarui

```bash
cd /opt/classgate && infra/backup/backup.sh && git pull --ff-only && infra/setup-hub.sh
```

Migrasi basis data dijalankan otomatis oleh layanan `migrate` sebelum hub dimulai.

## Portal lewat Cloudflare Tunnel (ST-14)

Belum diuji terhadap akun Cloudflare: domain (IT-03) dan izin (IT-16) belum ada.

1. `cloudflared tunnel login`, lalu `cloudflared tunnel create classgate`.
2. Salin berkas kredensial ke `infra/secrets/cloudflared.json` (mode 600). Jangan masukkan ke Git.
3. `cloudflared tunnel route dns classgate portal.<domain>`.
4. Isi `PORTAL_HOST`, `PORTAL_URL`, dan `TUNNEL_ID` di `infra/.env`.
5. `cd infra && docker compose up -d caddy && docker compose --profile tunnel up -d`
6. Uji TC-25 dari jaringan seluler: `/portal/login` terbuka; `/`, `/admin`, dan `/api/v1/sesi/aktif` menjawab 404.

Rute diperiksa dua kali: di `infra/cloudflared/config.yml` dan di `infra/caddy/Caddyfile`. Ubah keduanya bersamaan.
Percobaan masuk portal dibatasi 10 kali per menit per alamat IP.

## Sertifikat

Berlaku 820 hari. Memperbarui: jalankan `infra/caddy/make-cert.sh <nama yang sama>`, `docker compose restart caddy`,
lalu ganti `HUB_CERT_FINGERPRINT` di semua node dan mulai ulang layanannya.

## Pemeriksaan

```bash
cd /opt/classgate/infra
docker compose ps
docker compose exec hub python -m classgate_hub.integrity
docker compose logs --since 1h hub | grep '"level": "ERROR"'
```

`integrity` menjawab `UTUH`, atau `RUSAK` beserta baris yang berubah. Bila rusak: jangan mengubah basis data, simpan cadangan
terakhir, dan hubungi tim.
