#!/usr/bin/env bash
# ST-15: pulihkan satu cadangan ke basis data KOSONG. Contoh:
#   infra/backup/restore.sh /var/backups/classgate/daily/2027-01-11
# Basis data yang sudah berisi tidak pernah ditimpa; lihat docs/runbooks/cadangan.md.
set -euo pipefail
SOURCE=$(realpath "${1:?sebutkan folder cadangan}")
cd "$(dirname "$0")/.."
(cd "$SOURCE" && sha256sum --check --quiet SHA256SUMS)

docker compose stop caddy hub >/dev/null 2>&1 || true
docker compose up -d --wait db
tables=$(docker compose exec -T db psql -U classgate -d classgate -Atc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
if [[ $tables != 0 ]]; then
  echo "Basis data sudah berisi $tables tabel; pemulihan dibatalkan." >&2
  echo "Jalankan 'docker compose start hub caddy' untuk melanjutkan hub yang ada." >&2
  exit 1
fi
# Hak akses dibuat ulang oleh layanan migrate, bukan dari dump.
docker compose exec -T db pg_restore -U classgate -d classgate \
  --no-owner --no-privileges --exit-on-error --single-transaction <"$SOURCE/db.dump"
docker compose up -d --build --wait hub
docker compose exec -T hub tar -C /data -xf - <"$SOURCE/uploads.tar"
docker compose exec -T hub python -m classgate_hub.integrity
docker compose up -d --wait caddy
echo "Pemulihan dari $SOURCE selesai."
