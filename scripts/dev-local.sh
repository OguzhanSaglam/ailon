#!/usr/bin/env bash
# Docker olmadan yerel çalıştırma: API + worker + demo model. PostgreSQL (pgvector), Redis ve NATS hazır olmalı.
set -euo pipefail
cd "$(dirname "$0")/.."
RUN=${RUN_DIR:-.run}; mkdir -p "$RUN"
export DEMO_MODE=${DEMO_MODE-true} REDIS_URL=${REDIS_URL-redis://localhost:6379/0} NATS_URL=${NATS_URL-nats://localhost:4222} STORAGE_PATH=${STORAGE_PATH:-$PWD/$RUN/files}
stop() { for f in "$RUN"/*.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; done; }
case "${1:-start}" in
  stop) stop ;;
  start)
    stop
    (cd services/api && python -m ailon.core.migrate)
    (cd services/mock-llm && exec python -m uvicorn server:app --port 9900 --log-level warning) >"$RUN/llm.log" 2>&1 & echo $! >"$RUN/llm.pid"
    (cd services/api && exec python -m uvicorn ailon.main:app --port 8000 --log-level warning) >"$RUN/api.log" 2>&1 & echo $! >"$RUN/api.pid"
    (cd services/api && exec python -m ailon.workers.main) >"$RUN/worker.log" 2>&1 & echo $! >"$RUN/worker.pid"
    for _ in $(seq 60); do curl -fsS localhost:8000/readyz >/dev/null 2>&1 && curl -fsS localhost:9900/v1/models >/dev/null 2>&1 && break; sleep 0.25; done
    curl -fsS localhost:8000/readyz; echo ;;
  *) echo "kullanım: $0 [start|stop]"; exit 1 ;;
esac
