#!/usr/bin/env bash
# Restore from a backup. OVERWRITES existing data.
#   ./deploy/restore.sh backups/ailon-20261225T120000Z --yes
# Outside Compose: set RESTORE_DATABASE_URL (admin) and RESTORE_FILES_DIR.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=${1:?backup folder is required}; [ "${2:-}" = --yes ] || { echo "Existing data will be deleted. Add --yes to confirm." >&2; exit 2; }
(cd "$SRC" && sha256sum --check --quiet SHA256SUMS) || { echo "Backup is damaged: checksum does not match" >&2; exit 1; }
if [ -n "${RESTORE_DATABASE_URL:-}" ]; then
  psql "$RESTORE_DATABASE_URL" -v ON_ERROR_STOP=1 -qc "DROP SCHEMA IF EXISTS keycloak CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public;" \
    -c "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ailon_app') THEN CREATE ROLE ailon_app LOGIN NOSUPERUSER NOBYPASSRLS; END IF; END \$\$"
  pg_restore --no-owner --exit-on-error --dbname="$RESTORE_DATABASE_URL" "$SRC/db.dump"
  mkdir -p "${RESTORE_FILES_DIR:?}"; find "$RESTORE_FILES_DIR" -mindepth 1 -delete; tar -C "$RESTORE_FILES_DIR" -xf "$SRC/files.tar"
else
  set -a; . ./.env; set +a
  docker compose --profile sso stop proxy api agent-worker channel-worker document-worker keycloak
  docker compose up -d --wait postgres minio
  docker compose exec -T postgres psql -U ailon -d ailon -v ON_ERROR_STOP=1 -q <<'SQL'
DROP SCHEMA IF EXISTS keycloak CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ailon_app') THEN CREATE ROLE ailon_app LOGIN NOSUPERUSER NOBYPASSRLS; END IF; END $$;
SQL
  docker compose exec -T postgres pg_restore -U ailon --no-owner --exit-on-error --dbname=ailon < "$SRC/db.dump"
  docker compose stop minio
  docker run --rm -i --network none --user 0 -v ailon_miniodata:/data --entrypoint sh "${AILON_REGISTRY:-}ailon/api:${AILON_VERSION:-1.0.0}" -c 'find /data -mindepth 1 -delete; tar -C /data -xf -' < "$SRC/files.tar"
  docker compose up -d --wait
fi
echo "Restored: $SRC"
