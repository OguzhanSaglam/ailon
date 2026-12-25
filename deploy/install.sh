#!/usr/bin/env bash
# AILON production install. Safe to run again: an existing .env and data are kept.
#   ./deploy/install.sh --domain ailon.example.com --org "Your Company" --email admin@example.com [--lang en|tr] [--tls internal|certs] [--no-build]
set -euo pipefail
cd "$(dirname "$0")/.."
DOMAIN= ORG= EMAIL= TLS= LANGUAGE_=en BUILD=1
while [ $# -gt 0 ]; do case "$1" in
  --domain) DOMAIN=$2; shift 2 ;; --org) ORG=$2; shift 2 ;; --email) EMAIL=$2; shift 2 ;; --tls) TLS=$2; shift 2 ;; --lang) LANGUAGE_=$2; shift 2 ;; --no-build) BUILD=; shift ;;
  *) echo "unknown option: $1" >&2; exit 2 ;; esac; done
case "$LANGUAGE_" in en|tr) ;; *) echo "--lang must be en or tr" >&2; exit 2 ;; esac
need() { command -v "$1" >/dev/null || { echo "$1 not found" >&2; exit 1; }; }
need docker; need openssl
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 is required" >&2; exit 1; }
rand() { openssl rand -hex "${1:-24}"; }
if [ ! -f .env ]; then
  [ -n "$DOMAIN" ] || { echo "--domain is required" >&2; exit 2; }
  case "$TLS" in "") tls= ;; internal) tls="tls internal" ;; certs) tls="tls /certs/tls.crt /certs/tls.key"; [ -f deploy/certs/tls.crt ] && [ -f deploy/certs/tls.key ] || { echo "deploy/certs/tls.crt and tls.key are required" >&2; exit 1; } ;; *) echo "--tls must be internal or certs" >&2; exit 2 ;; esac
  umask 077
  cat > .env <<ENV
# AILON secret settings. Back this file up and keep it out of Git: without MASTER_KEY the stored secrets cannot be opened.
AILON_DOMAIN=$DOMAIN
AILON_TLS="$tls"
AILON_VERSION=1.0.0
# Language of server messages when a request or organization sets none: en | tr
DEFAULT_LANGUAGE=$LANGUAGE_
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
# Internal hosts that tools may reach, comma-separated: erp.example.local,10.0.4.12:8080
INTERNAL_TOOL_HOSTS=
# SSO: docker compose --profile sso up -d, then uncomment the next two lines
#OIDC_ISSUER=https://$DOMAIN/auth/realms/ailon
#OIDC_INTERNAL_ISSUER=http://keycloak:8080/auth/realms/ailon
# Monitoring: docker compose --profile observability up -d, then
#OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
#PROMETHEUS_URL=http://prometheus:9090
ENV
  echo ".env created"
fi
set -a; . ./.env; set +a
[ -z "$BUILD" ] || docker compose build --pull migrate web
docker compose up -d --wait --wait-timeout 300
if [ -n "$EMAIL" ]; then
  pw=${AILON_ADMIN_PASSWORD:-$(openssl rand -base64 15 | tr '+/' 'xy')}
  docker compose run --rm --no-deps -e AILON_ADMIN_PASSWORD="$pw" migrate \
    python -m ailon.seed bootstrap --org "${ORG:-$AILON_DOMAIN}" --slug "$(printf %s "${AILON_DOMAIN%%:*}" | tr -c 'a-z0-9\n' '-' | sed 's/^-*//;s/-*$//')" --email "$EMAIL"
  [ -n "${AILON_ADMIN_PASSWORD:-}" ] || echo "Administrator password (shown once, change it after signing in): $pw"
fi
echo "AILON is ready: https://$AILON_DOMAIN"
