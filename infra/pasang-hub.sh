#!/usr/bin/env bash
# ST-02: pasang hub di sekolah tanpa mengetik alamat apa pun.
#   sudo classgate-pasang
# Jalankan lagi bila IP hub berubah. Data dan sandi dipertahankan.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[[ $EUID -eq 0 ]] || { echo "Jalankan dengan sudo." >&2; exit 1; }

device=$(ip -4 route show default | awk '{print $5; exit}')
[[ -n $device ]] || { echo "Belum ada jaringan. Periksa kabel dan mode Bridged VM." >&2; exit 1; }
cidr=$(ip -4 -o addr show dev "$device" scope global | awk '{print $4; exit}')
address=${cidr%/*}
network=$(python3 -c 'import ipaddress, sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "$cidr")
name=${HUB_NAME:-$(hostname).local}
echo "Alamat hub: $address (jaringan $network)"

crt=secrets/tls/hub.crt
if [[ -f $crt ]] && ! openssl x509 -in "$crt" -noout -checkip "$address" | grep -q "does match"; then
  echo "IP hub berubah, sertifikat dibuat ulang."
  echo "Setiap node yang sudah terpasang perlu kode pasang baru (menu Perangkat, tombol Ganti node)."
  ./caddy/make-cert.sh "$name" "$address" >/dev/null
fi
export TANPA_BANGUN=${TANPA_BANGUN-1}
./setup-hub.sh "$name" "$address"
docker compose restart caddy

./firewall.sh hub "$network" >/dev/null
install -m 0644 systemd/classgate-backup.service systemd/classgate-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now classgate-backup.timer

if ! docker compose exec -T hub python -m classgate_hub.create_admin --cek; then
  echo
  echo "Buat akun Admin TI pertama (username: admin-ti)."
  until docker compose exec hub python -m classgate_hub.create_admin admin-ti "Admin TI"; do :; done
fi
backups=$(sed -n 's/^BACKUP_DIR=//p' .env)
[[ -d $backups/daily ]] || ./backup/backup.sh >/dev/null
echo
./periksa-hub.sh || true
echo
echo "Buka https://$address dari perangkat di jaringan ini."
echo "Salin infra/secrets/ca/hub-ca.key ke penyimpanan luring, lalu hapus dari server ini."
