# Memasang dan merawat hub

Pemilik: ST. ID tugas: ST-02, ST-14, ST-16. Rujukan: SSOT §5.3, §11.1, §12.

## Pasang

Langkah hari instalasi: [instalasi.md](instalasi.md). VM disiapkan dengan `infra/vm/provision.sh hub`, lalu di sekolah:

```bash
sudo classgate-pasang
```

Skrip membaca IP sendiri, membuat sandi acak dan sertifikat, menyalakan hub, firewall, dan cadangan harian, lalu meminta
sandi Admin TI pertama. Aman diulang; data dan sandi dipertahankan.

Setelah itu:

1. Pindahkan `infra/secrets/ca/hub-ca.key` ke penyimpanan luring milik Admin TI.
2. Pasang `infra/secrets/ca/hub-ca.crt` di perangkat guru sebagai CA tepercaya.

## Perbarui

```bash
cd /opt/classgate && sudo infra/backup/backup.sh && sudo git pull --ff-only && sudo TANPA_BANGUN= classgate-pasang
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

Berlaku 820 hari. Memperbarui: kembalikan sementara `infra/secrets/ca/hub-ca.key`, hapus `infra/secrets/tls/hub.crt`, jalankan `sudo classgate-pasang`, lalu buat kode pasang
baru di layar Perangkat dan jalankan `sudo classgate-pasang` di setiap node.

## Pemeriksaan

```bash
sudo classgate-periksa
```

Setiap baris `GAGAL` disertai tindakannya. Rincian galat: `cd /opt/classgate/infra && sudo docker compose logs --since 1h hub`.

Bila rantai event atau log audit rusak: jangan mengubah basis data, simpan cadangan
terakhir, dan hubungi tim.
