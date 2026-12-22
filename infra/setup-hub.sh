#!/usr/bin/env bash
# ST-02: pasang atau perbarui hub. Contoh:
#   infra/setup-hub.sh hub.sekolah.lan 192.168.1.10
#   infra/setup-hub.sh             # setelah git pull
#   infra/setup-hub.sh --siapkan   # hanya sandi dan image, sebelum dibawa ke sekolah
# Aman diulang: sandi, sertifikat, dan data yang ada dipertahankan.
# TANPA_BANGUN=1 memakai image yang sudah ada (tanpa internet).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
umask 077

[[ -f .env ]] || cp .env.example .env
chmod 600 .env
set_env() { # kunci nilai
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >>.env; fi
}
for key in DB_PASSWORD APP_DB_PASSWORD RETENSI_DB_PASSWORD SESSION_SECRET; do
  if ! grep -q "^$key=." .env; then set_env "$key" "$(openssl rand -hex 32)"; fi
done
grep -q "^SECRETS_UID=." .env || set_env SECRETS_UID "$(id -u)"

if [[ ${1:-} == --siapkan ]]; then
  docker compose build
  docker compose --profile tunnel pull --ignore-buildable
  exit 0
fi

if [[ ! -f secrets/tls/hub.crt ]]; then
  [[ $# -ge 1 ]] || { echo "Sebutkan nama host hub, contoh: $0 hub.sekolah.lan 192.168.1.10" >&2; exit 1; }
  ./caddy/make-cert.sh "$@"
fi
# Hub membuktikan sidik jari ini kepada node yang dipasang dengan kode.
set_env HUB_CERT_FINGERPRINT "$(openssl x509 -in secrets/tls/hub.crt -outform DER | sha256sum | cut -d' ' -f1)"
if [[ $# -ge 1 ]]; then set_env HUB_URL "${!#}"; fi

build=--build
[[ -z ${TANPA_BANGUN:-} ]] || build=--no-build
docker compose up -d "$build" --wait --wait-timeout 300
docker compose ps
