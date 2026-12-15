# Infrastruktur

Tujuan: menampung konfigurasi dan prosedur infrastruktur hub, node, dan jaringan.

Pemilik: ST. ID tugas terkait: ST-01, ST-02, ST-14, ST-15, ST-18.
Rujukan: SSOT §7, §12, §16.1.

Kerangka ini belum membuat `docker-compose.yml`, Caddyfile, config cloudflared, atau unit systemd. Subfolder:

- `caddy/` — reverse proxy dan TLS internal (ST-14).
- `cloudflared/` — named tunnel (ST-14).
- `systemd/` — layanan node (ST-18).
- `vm/` — pembuatan VM node (ST-01).
- `backup/` — cadangan dan pemulihan (ST-15).

Jangan menaruh kredensial tunnel, kunci, atau konfigurasi berisi rahasia di Git.
