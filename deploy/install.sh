#!/usr/bin/env bash
# AILON production kurulumu. Tekrar çalıştırmak güvenlidir: mevcut .env ve veriler korunur.
#   ./deploy/install.sh --domain ailon.kurum.com --org "Kurum Adı" --email yonetici@kurum.com [--tls internal|certs] [--no-build]
set -euo pipefail
cd "$(dirname "$0")/.."
DOMAIN= ORG= EMAIL= TLS= BUILD=1
while [ $# -gt 0 ]; do case "$1" in
  --domain) DOMAIN=$2; shift 2 ;; --org) ORG=$2; shift 2 ;; --email) EMAIL=$2; shift 2 ;; --tls) TLS=$2; shift 2 ;; --no-build) BUILD=; shift ;;
  *) echo "bilinmeyen seçenek: $1" >&2; exit 2 ;; esac; done
need() { command -v "$1" >/dev/null || { echo "$1 bulunamadı" >&2; exit 1; }; }
need docker; need openssl
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 gerekli" >&2; exit 1; }
rand() { openssl rand -hex "${1:-24}"; }
if [ ! -f .env ]; then
  [ -n "$DOMAIN" ] || { echo "--domain gerekli" >&2; exit 2; }
  case "$TLS" in "") tls= ;; internal) tls="tls internal" ;; certs) tls="tls /certs/tls.crt /certs/tls.key"; [ -f deploy/certs/tls.crt ] && [ -f deploy/certs/tls.key ] || { echo "deploy/certs/tls.crt ve tls.key gerekli" >&2; exit 1; } ;; *) echo "--tls internal veya certs olmalı" >&2; exit 2 ;; esac
  umask 077
  cat > .env <<ENV
# AILON gizli ayarları. Bu dosyayı yedekleyin ve Git'e eklemeyin: MASTER_KEY kaybolursa kasadaki secret'lar açılamaz.
AILON_DOMAIN=$DOMAIN
AILON_TLS="$tls"
AILON_VERSION=1.0.0
JWT_SECRET=$(rand 32)
MASTER_KEY=$(rand 32)
POSTGRES_PASSWORD=$(rand)
APP_DB_PASSWORD=$(rand)
REDIS_PASSWORD=$(rand)
NATS_PASSWORD=$(rand)
MINIO_PASSWORD=$(rand)
GRAFANA_PASSWORD=$(rand 12)
KEYCLOAK_PASSWORD=$(rand 12)
OIDC_CLIENT_SECRET=$(rand)
# Tool'ların erişebileceği kurum içi host'lar, virgülle: erp.kurum.local,10.0.4.12:8080
INTERNAL_TOOL_HOSTS=
# SSO: docker compose --profile sso up -d, sonra aşağıdaki iki satırı açın
#OIDC_ISSUER=https://$DOMAIN/auth/realms/ailon
#OIDC_INTERNAL_ISSUER=http://keycloak:8080/auth/realms/ailon
# İzleme: docker compose --profile observability up -d, sonra
#OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
#PROMETHEUS_URL=http://prometheus:9090
ENV
  echo ".env oluşturuldu"
fi
set -a; . ./.env; set +a
[ -z "$BUILD" ] || docker compose build --pull migrate web
docker compose up -d --wait --wait-timeout 300
if [ -n "$EMAIL" ]; then
  pw=${AILON_ADMIN_PASSWORD:-$(openssl rand -base64 15 | tr '+/' 'xy')}
  docker compose run --rm --no-deps -e AILON_ADMIN_PASSWORD="$pw" migrate \
    python -m ailon.seed bootstrap --org "${ORG:-$AILON_DOMAIN}" --slug "$(printf %s "${AILON_DOMAIN%%:*}" | tr -c 'a-z0-9\n' '-' | sed 's/^-*//;s/-*$//')" --email "$EMAIL"
  [ -n "${AILON_ADMIN_PASSWORD:-}" ] || echo "Yönetici parolası (bir kez gösterilir, girişten sonra değiştirin): $pw"
fi
echo "AILON hazır: https://$AILON_DOMAIN"
