#!/usr/bin/env bash
# ST-01: siapkan VM Ubuntu Server 24.04 menjadi node kelas. Aman diulang.
#   sudo ./provision-node.sh node-x1 192.168.1.0/24
# Rujukan: SSOT §4.2, §12.1; langkah VMware ada di infra/vm/README.md.
set -euo pipefail
NODE_ID=${1:?sebutkan ID node, contoh node-x1}
LAN=${2:?sebutkan subnet LAN, contoh 192.168.1.0/24}
REPO=https://github.com/antoniorenaldy24/classgate.git
BRANCH=${CLASSGATE_BRANCH:-develop}
UV=0.11.7

[[ $EUID -eq 0 ]] || { echo "Jalankan dengan sudo." >&2; exit 1; }
. /etc/os-release
[[ $VERSION_ID == 24.04 ]] || { echo "Skrip ini untuk Ubuntu 24.04, bukan $VERSION_ID." >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -qy open-vm-tools chrony ufw git curl ca-certificates python3.12 python3.12-venv ffmpeg

timedatectl set-timezone Asia/Jakarta
systemctl enable --now chrony
# Hanya satu sumber waktu: chrony, bukan host VMware.
if [[ $(systemd-detect-virt) == vmware ]]; then vmware-toolbox-cmd timesync disable || true; fi

if [[ $(uv --version 2>/dev/null | cut -d' ' -f2) != "$UV" ]]; then
  work=$(mktemp -d)
  file=uv-x86_64-unknown-linux-gnu.tar.gz
  base=https://github.com/astral-sh/uv/releases/download/$UV
  curl -fsSL --output-dir "$work" -O "$base/$file" -O "$base/$file.sha256"
  (cd "$work" && sha256sum --check --quiet "$file.sha256" && tar -xzf "$file")
  install -m 0755 "$work"/uv-*/uv /usr/local/bin/uv
  rm -rf "$work"
fi

[[ -d /opt/classgate/.git ]] || git clone --branch "$BRANCH" "$REPO" /opt/classgate
/opt/classgate/infra/systemd/install-node.sh "$NODE_ID"
/opt/classgate/infra/firewall.sh node "$LAN"
chronyc tracking | grep -E "System time|Leap status"
