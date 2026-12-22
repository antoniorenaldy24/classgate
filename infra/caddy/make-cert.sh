#!/usr/bin/env bash
# ST-16: CA hub dan sertifikat server. Contoh:
#   infra/caddy/make-cert.sh hub.sekolah.lan 192.168.1.10
# CA dibuat sekali. Menjalankan ulang memperbarui sertifikat server, dan
# HUB_CERT_FINGERPRINT di setiap node harus ikut diganti.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# -ge 1 ]] || { echo "Pakai: $0 <nama-host> [nama/IP lain ...]" >&2; exit 1; }
umask 077
mkdir -p secrets/ca secrets/tls
CA=secrets/ca/hub-ca TLS=secrets/tls/hub

if [[ -f $CA.crt && ! -f $CA.key ]]; then
  # CA baru akan membuat semua perangkat guru menolak hub.
  echo "Kembalikan dulu $PWD/$CA.key dari penyimpanan luring, lalu ulangi." >&2
  exit 1
fi
if [[ ! -f $CA.key ]]; then
  openssl ecparam -name prime256v1 -genkey -noout -out $CA.key
  openssl req -x509 -new -key $CA.key -sha256 -days 3650 -subj "/CN=ClassGate Hub CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" -out $CA.crt
fi

names=()
for name in "$@"; do
  if [[ $name =~ ^[0-9.]+$ || $name == *:* ]]; then names+=("IP:$name"); else names+=("DNS:$name"); fi
done
san=$(IFS=,; echo "${names[*]}")
openssl ecparam -name prime256v1 -genkey -noout -out $TLS.key
openssl req -new -key $TLS.key -subj "/CN=$1" -out $TLS.csr
# 820 hari: batas yang masih diterima perangkat Apple.
openssl x509 -req -in $TLS.csr -CA $CA.crt -CAkey $CA.key -sha256 -days 820 -out $TLS.crt \
  -extfile <(printf 'basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' "$san") 2>/dev/null
rm $TLS.csr
chmod 644 $CA.crt $TLS.crt
echo "Pasang secrets/ca/hub-ca.crt di perangkat guru agar browser percaya."
echo "Simpan secrets/ca/hub-ca.key di luar server ini."
echo "Isi di setiap node:"
echo "HUB_CERT_FINGERPRINT=$(openssl x509 -in $TLS.crt -outform DER | sha256sum | cut -d' ' -f1)"
