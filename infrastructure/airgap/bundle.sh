#!/usr/bin/env bash
# İnternetsiz kurulum paketi: imajlar + kurulum dosyaları + checksum listesi. İnternete bağlı makinede çalıştırın.
#   ./infrastructure/airgap/bundle.sh dist/ailon-airgap-1.0.0
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=${1:-dist/ailon-airgap-1.0.0}; rm -rf "$OUT"; mkdir -p "$OUT/images"
if [ -n "${IMAGES:-}" ]; then list=$IMAGES; else
  export AILON_DOMAIN=x APP_DB_PASSWORD=x POSTGRES_PASSWORD=x REDIS_PASSWORD=x NATS_PASSWORD=x MINIO_PASSWORD=x GRAFANA_PASSWORD=x KEYCLOAK_PASSWORD=x OIDC_CLIENT_SECRET=x
  touched=; [ -f .env ] || { : > .env; touched=1; }
  docker compose --profile '*' build --pull migrate web
  docker compose --profile '*' pull --ignore-buildable
  list=$(docker compose --profile '*' config --images | sort -u)
  [ -z "$touched" ] || rm -f .env
fi
for i in $list; do f="$OUT/images/$(echo "$i" | tr '/:' '__').tar"; docker save -o "$f" "$i"; echo "$i"; done > "$OUT/images.txt"
tar -cf "$OUT/ailon.tar" --exclude=deploy/certs/* docker-compose.yml deploy infrastructure docs README.md
# Bağımlılık listesi: kilit dosyaları; imaj SBOM'u için syft kuruluysa ek olarak üretilir
cp services/api/requirements.lock "$OUT/python-dependencies.txt"; cp apps/web-console/package-lock.json "$OUT/node-dependencies.json"
if command -v syft >/dev/null; then for i in $list; do syft -q "$i" -o spdx-json > "$OUT/images/$(echo "$i" | tr '/:' '__').spdx.json"; done; fi
cp infrastructure/airgap/load.sh "$OUT/"
(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
if [ -n "${SIGNING_KEY:-}" ]; then openssl dgst -sha256 -sign "$SIGNING_KEY" -out "$OUT/SHA256SUMS.sig" "$OUT/SHA256SUMS"; fi
echo "Paket hazır: $OUT" >&2
