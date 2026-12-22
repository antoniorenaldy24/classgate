#!/usr/bin/env bash
# ST-01/ST-02: siapkan VM Ubuntu Server 24.04 di rumah, sebelum dibawa ke sekolah.
#   sudo bash provision.sh node
#   sudo bash provision.sh hub
# Butuh internet. Di sekolah tinggal: sudo classgate-pasang. Aman diulang.
set -euo pipefail
ROLE=${1:-}
[[ $ROLE == node || $ROLE == hub ]] || { echo "Pakai: sudo bash $0 node|hub" >&2; exit 1; }
REPO=https://github.com/antoniorenaldy24/classgate.git
BRANCH=${CLASSGATE_BRANCH:-develop}
UV=0.11.7

[[ $EUID -eq 0 ]] || { echo "Jalankan dengan sudo." >&2; exit 1; }
. /etc/os-release
[[ $VERSION_ID == 24.04 ]] || { echo "Skrip ini untuk Ubuntu 24.04, bukan $VERSION_ID." >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
packages=(open-vm-tools chrony ufw git curl ca-certificates openssl)
if [[ $ROLE == node ]]; then
  packages+=(python3.12 python3.12-venv ffmpeg)
else
  packages+=(docker.io docker-compose-v2 docker-buildx)
fi
apt-get update -q
apt-get install -qy "${packages[@]}"

timedatectl set-timezone Asia/Jakarta
systemctl enable --now chrony
# Hanya satu sumber waktu: chrony, bukan host VMware.
if [[ $(systemd-detect-virt) == vmware ]]; then vmware-toolbox-cmd timesync disable || true; fi

[[ -d /opt/classgate/.git ]] || git clone --branch "$BRANCH" "$REPO" /opt/classgate

if [[ $ROLE == hub ]]; then
  /opt/classgate/infra/setup-hub.sh --siapkan
  ln -sf /opt/classgate/infra/pasang-hub.sh /usr/local/bin/classgate-pasang
  ln -sf /opt/classgate/infra/periksa-hub.sh /usr/local/bin/classgate-periksa
else
  if [[ $(uv --version 2>/dev/null | cut -d' ' -f2) != "$UV" ]]; then
    work=$(mktemp -d)
    file=uv-x86_64-unknown-linux-gnu.tar.gz
    base=https://github.com/astral-sh/uv/releases/download/$UV
    curl -fsSL --output-dir "$work" -O "$base/$file" -O "$base/$file.sha256"
    (cd "$work" && sha256sum --check --quiet "$file.sha256" && tar -xzf "$file")
    install -m 0755 "$work"/uv-*/uv /usr/local/bin/uv
    rm -rf "$work"
  fi
  /opt/classgate/infra/systemd/install-node.sh
fi
echo
echo "VM $ROLE siap dibawa. Di sekolah jalankan: sudo classgate-pasang"
