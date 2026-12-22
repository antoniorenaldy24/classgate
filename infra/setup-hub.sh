#!/usr/bin/env bash
# ST-02: pasang atau perbarui hub. Contoh:
#   infra/setup-hub.sh hub.sekolah.lan 192.168.1.10
# Aman diulang: sandi, sertifikat, dan data yang ada dipertahankan.
set -euo pipefail
cd "$(dirname "$0")"
umask 077

[[ -f .env ]] || cp .env.example .env
chmod 600 .env
for key in DB_PASSWORD APP_DB_PASSWORD RETENSI_DB_PASSWORD SESSION_SECRET; do
  if grep -q "^$key=$" .env; then sed -i "s|^$key=$|$key=$(openssl rand -hex 32)|" .env; fi
done
sed -i "s|^SECRETS_UID=$|SECRETS_UID=$(id -u)|" .env

if [[ ! -f secrets/tls/hub.crt ]]; then
  [[ $# -ge 1 ]] || { echo "Sebutkan nama host hub, contoh: $0 hub.sekolah.lan 192.168.1.10" >&2; exit 1; }
  ./caddy/make-cert.sh "$@"
fi
docker compose up -d --build --wait --wait-timeout 300
docker compose ps
