#!/usr/bin/env bash
# ST-15: cadangan harian basis data dan lampiran, rotasi 14 harian + 8 mingguan.
# Rujukan: SSOT §5.3, §10.3. Dijalankan classgate-backup.timer pukul 16.00 WIB.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
KEEP_DAILY=14 KEEP_WEEKLY=8
ROOT=${BACKUP_DIR:-$(sed -n 's/^BACKUP_DIR=//p' .env)}
[[ -n $ROOT ]] || { echo "BACKUP_DIR belum diisi di infra/.env" >&2; exit 1; }
DAY=${BACKUP_DAY:-$(TZ=Asia/Jakarta date +%F)}
mkdir -p "$ROOT/daily" "$ROOT/weekly"
WORK=$(mktemp -d "$ROOT/.tulis-XXXXXX")
trap 'rm -rf "$WORK"' EXIT

docker compose exec -T db pg_dump -U classgate -Fc classgate >"$WORK/db.dump"
docker compose exec -T hub tar -C /data -cf - uploads >"$WORK/uploads.tar"
git -C .. rev-parse HEAD >"$WORK/versi.txt" 2>/dev/null || echo "tidak diketahui" >"$WORK/versi.txt"

# Rantai yang rusak tetap dicadangkan, tetapi layanan ini berakhir gagal supaya terlihat.
status=0
anchor=$(cat "$ROOT/jangkar.json" 2>/dev/null || true)
docker compose exec -T hub python -m classgate_hub.integrity ${anchor:+--anchor "$anchor"} \
  >"$WORK/integritas.txt" || status=1
cat "$WORK/integritas.txt"
(cd "$WORK" && sha256sum db.dump uploads.tar versi.txt integritas.txt >SHA256SUMS)

rm -rf "$ROOT/daily/$DAY"
mv "$WORK" "$ROOT/daily/$DAY"
if [[ $(date -d "$DAY" +%u) == 7 ]]; then
  rm -rf "$ROOT/weekly/$DAY"
  cp -al "$ROOT/daily/$DAY" "$ROOT/weekly/$DAY"
fi
[[ $status -ne 0 ]] || sed -n 's/^UTUH[^{]*//p' "$ROOT/daily/$DAY/integritas.txt" >"$ROOT/jangkar.json"

rotate() { # folder jumlah; hanya menyentuh folder bernama tanggal
  find "$ROOT/$1" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
    -regex '.*/[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort -r | tail -n "+$(($2 + 1))" | xargs -r rm -rf
}
rotate daily $KEEP_DAILY
rotate weekly $KEEP_WEEKLY
echo "Cadangan $ROOT/daily/$DAY selesai ($(du -sh "$ROOT/daily/$DAY" | cut -f1))."
exit $status
