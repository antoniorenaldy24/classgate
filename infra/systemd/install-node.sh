#!/usr/bin/env bash
# ST-18: pasang atau perbarui layanan node di Ubuntu 24.04.
#   sudo infra/systemd/install-node.sh     # juga setelah git pull di /opt/classgate
# Aman dijalankan berulang: kunci, node.db, dan node.env yang ada tidak diubah.
# Menghubungkan node ke hub dan kamera dilakukan classgate-pasang.
set -euo pipefail

ROOT=/opt/classgate
ENV_FILE=/etc/classgate/node.env
DATA=/var/lib/classgate
UNIT=classgate-node.service

[[ $EUID -eq 0 ]] || { echo "Jalankan dengan sudo." >&2; exit 1; }
[[ -f $ROOT/uv.lock ]] || { echo "Repo harus ada di $ROOT." >&2; exit 1; }
command -v uv >/dev/null || { echo "Pasang uv dulu; lihat infra/vm/README.md." >&2; exit 1; }

id classgate &>/dev/null ||
  useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin classgate
install -d -m 0700 -o classgate -g classgate "$DATA"
install -d -m 0750 /etc/classgate

cd "$ROOT"
uv sync --frozen --no-dev --package classgate-node --python /usr/bin/python3.12

if [[ ! -f $ENV_FILE ]]; then
  install -m 0600 /dev/null "$ENV_FILE"
  sed -n '/^# Node:/,/^LED_TOKEN=/p' .env.example | grep -v '^NODE_DATA_DIR=\|^NODE_ID=' >"$ENV_FILE"
fi

install -m 0644 "infra/systemd/$UNIT" "/etc/systemd/system/$UNIT"
for item in pasang:setup periksa:doctor; do
  printf '#!/bin/sh\ncd %s && exec .venv/bin/python -m classgate_node.%s "$@"\n' "$ROOT" "${item#*:}" \
    >"/usr/local/bin/classgate-${item%:*}"
  chmod 0755 "/usr/local/bin/classgate-${item%:*}"
done
systemctl daemon-reload
systemctl enable "$UNIT"

if [[ ! -f $DATA/node.db ]] || ! grep -q '^CAMERA_RTSP_URL=.' "$ENV_FILE"; then
  echo "Terpasang. Hubungkan ke hub dan kamera dengan: sudo classgate-pasang"
  exit 0
fi
systemctl restart "$UNIT"
systemctl --no-pager --lines=5 status "$UNIT"
