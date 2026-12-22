#!/usr/bin/env bash
# ST-02/ST-15/ST-16: periksa hub setelah dipasang atau saat ada keluhan.
#   sudo classgate-periksa
# Hanya membaca. Kode keluar 1 bila ada yang gagal.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[[ $EUID -eq 0 ]] || { echo "Jalankan dengan sudo." >&2; exit 1; }
failed=0
check() { # nama saran perintah...
  local name=$1 fix=$2
  shift 2
  if "$@" >/dev/null 2>&1; then
    echo "[ LULUS  ] $name"
  else
    echo "[ GAGAL  ] $name"
    echo "           -> $fix"
    failed=$((failed + 1))
  fi
}
env_value() { sed -n "s/^$1=//p" .env; }
crt=secrets/tls/hub.crt
address=$(env_value HUB_URL)
port=$(env_value HUB_PORT)
backups=$(env_value BACKUP_DIR)

containers_ok() {
  local service
  for service in db hub caddy; do
    docker compose ps --status running --services | grep -qx "$service" || return 1
  done
}
https_ok() { curl -fsS --max-time 10 --cacert secrets/ca/hub-ca.crt "https://$address:${port:-443}/healthz"; }
ip_ok() { ip -4 -o addr show | grep -qF " $address/"; }
fingerprint_ok() {
  [[ $(openssl x509 -in $crt -outform DER | sha256sum | cut -d' ' -f1) == "$(env_value HUB_CERT_FINGERPRINT)" ]]
}
backup_ok() { find "$backups/daily" -mindepth 1 -maxdepth 1 -type d -mtime -2 | grep -q .; }
disk_ok() { (($(df --output=avail -B1G / | tail -1) >= 10)); }
clock_ok() { chronyc -n waitsync 1 0.1; }
firewall_ok() { ufw status | grep -q "^Status: active"; }

check "Kontainer berjalan" "docker compose -f $PWD/docker-compose.yml logs --tail 50" containers_ok
check "Alamat hub masih $address" "IP berubah: jalankan sudo classgate-pasang" ip_ok
check "Halaman hub lewat HTTPS" "jalankan sudo classgate-pasang" https_ok
check "Sidik jari sertifikat untuk node" "jalankan sudo classgate-pasang" fingerprint_ok
check "Sertifikat berlaku lebih dari 30 hari" "lihat docs/runbooks/hub.md, bagian Sertifikat" \
  openssl x509 -in $crt -noout -checkend 2592000
check "Akun Admin TI" "jalankan sudo classgate-pasang" \
  docker compose exec -T hub python -m classgate_hub.create_admin --cek
check "Rantai event dan log audit utuh" "simpan cadangan terakhir dan hubungi tim" \
  docker compose exec -T hub python -m classgate_hub.integrity
check "Jam tersinkron" "periksa internet, lalu chronyc tracking" clock_ok
check "Firewall aktif" "jalankan sudo classgate-pasang" firewall_ok
check "Jadwal cadangan 16.00" "jalankan sudo classgate-pasang" systemctl is-active classgate-backup.timer
check "Cadangan kurang dari 2 hari" "sudo $PWD/backup/backup.sh" backup_ok
check "Sisa disk minimal 10 GB" "perbesar disk VM" disk_ok

echo
if ((failed)); then echo "$failed masalah perlu diperbaiki."; else echo "Hub siap."; fi
exit $((failed > 0))
