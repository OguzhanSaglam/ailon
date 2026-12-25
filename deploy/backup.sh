#!/usr/bin/env bash
# Tutarlı yedek: veritabanı + dosyalar + checksum. Cron örneği: 15 * * * * /opt/ailon/deploy/backup.sh
#   BACKUP_DIR (varsayılan ./backups)  KEEP (varsayılan 48 yedek)
# Compose dışında: BACKUP_DATABASE_URL ve BACKUP_FILES_DIR verin.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && [ -z "${BACKUP_DATABASE_URL:-}" ] && { set -a; . ./.env; set +a; }
DIR=${BACKUP_DIR:-backups}; KEEP=${KEEP:-48}; umask 077
name=ailon-$(date -u +%Y%m%dT%H%M%SZ); tmp="$DIR/.$name"; mkdir -p "$tmp"; trap 'rm -rf "$tmp"' EXIT
if [ -n "${BACKUP_DATABASE_URL:-}" ]; then
  pg_dump --format=custom --no-owner --file="$tmp/db.dump" "$BACKUP_DATABASE_URL"
  tar -C "${BACKUP_FILES_DIR:?}" -cf "$tmp/files.tar" .
else
  docker compose exec -T postgres pg_dump -U ailon --format=custom --no-owner ailon > "$tmp/db.dump"
  docker run --rm --network none --user 0 -v ailon_miniodata:/data:ro --entrypoint tar "${AILON_REGISTRY:-}ailon/api:${AILON_VERSION:-1.0.0}" -C /data -cf - . > "$tmp/files.tar"
fi
(cd "$tmp" && sha256sum db.dump files.tar > SHA256SUMS)
mv "$tmp" "$DIR/$name"; trap - EXIT
ls -1d "$DIR"/ailon-* | sort -r | tail -n +"$((KEEP + 1))" | xargs -r rm -rf --
echo "$DIR/$name"
