# Infrastruktur

Pemilik: ST. Rujukan: SSOT §7, §12, §16.1.

- `docker-compose.yml`, `setup-hub.sh`, `pasang-hub.sh`, `periksa-hub.sh`, `hub/` — hub (ST-02); lihat [runbook hub](../docs/runbooks/hub.md).
- `caddy/` — TLS, daftar rute portal, pembatas laju, pembuat sertifikat (ST-14, ST-16).
- `cloudflared/` — rute named tunnel (ST-14).
- `backup/` — cadangan dan pemulihan (ST-15); lihat [runbook cadangan](../docs/runbooks/cadangan.md).
- `systemd/` — layanan node dan timer cadangan (ST-18, ST-15).
- `vm/` — VM hub dan node di PC TU (ST-01); mulai dari [hari instalasi](../docs/runbooks/instalasi.md).
- `firewall.sh` — ufw untuk hub dan node (ST-16).

`.env` dan `secrets/` dibuat oleh skrip dan tidak boleh masuk Git.
