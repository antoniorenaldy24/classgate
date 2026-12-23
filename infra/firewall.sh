#!/usr/bin/env bash
# ST-16: ufw sesuai SSOT §12.1. Contoh:
#   sudo infra/firewall.sh hub  192.168.1.0/24
#   sudo infra/firewall.sh node 192.168.1.0/24
# Port yang dipublikasikan Docker melewati ufw; compose hanya membuka 443 di hub.
set -euo pipefail
case ${1:-} in
  hub) port=443 ;;
  node) port=8443 ;;
  *) echo "Pakai: $0 hub|node <subnet LAN> [subnet admin SSH]" >&2; exit 1 ;;
esac
lan=${2:?sebutkan subnet LAN, contoh 192.168.1.0/24}
ssh_from=${3:-$lan}
ufw default deny incoming
ufw default allow outgoing
ufw allow from "$lan" to any port "$port" proto tcp comment "ClassGate $1"
ufw limit from "$ssh_from" to any port 22 proto tcp comment "SSH admin"
ufw --force enable
ufw status verbose
