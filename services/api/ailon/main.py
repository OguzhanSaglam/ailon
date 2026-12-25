"""AILON API: control plane + dış kanallar."""
import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.exceptions import HTTPException

from .core import bus, cache, db, i18n
from .core.config import settings
from .core.errors import AppError
from .core.i18n import t as _t
from .core.tracing import exporter
from .modules import (
    agents,
    conversations,
    evaluations,
    governance,
    identity,
    knowledge,
    model_registry,
    observability,
    organization,
    runs,
    tool_hub,
    workflows,
)

log = logging.getLogger("ailon.api")
REQS = Counter("ailon_http_requests_total", "HTTP requests", ["method", "route", "status"])
LAT = Histogram("ailon_http_request_seconds", "HTTP request duration", ["route"], buckets=(.01, .025, .05, .1, .2, .3, .5, 1, 2.5, 5))
QUEUE = Gauge("ailon_queue_jobs", "Jobs in the queue", ["kind", "status"])


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings().check()
    await db.connect()
    t = asyncio.create_task(exporter.loop())
    yield
    t.cancel()
    await bus.close()
    await db.close()


app = FastAPI(title="AILON API", version="1.0.0", lifespan=lifespan, openapi_url="/api/v1/openapi.json", docs_url="/api/docs", redoc_url=None,
              description="Enterprise Agentic AI Operations Platform. Error format: {error: {code, message, request_id, details}}. Messages follow Accept-Language (en, tr).")
if settings().allowed_origins:
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings().allowed_origins.split(",")], allow_methods=["*"], allow_headers=["*"], allow_credentials=True)


def error(request: Request, status: int, code: str, message: str, details: dict | None = None, headers: dict | None = None) -> JSONResponse:
    h = {"X-Request-ID": getattr(request.state, "request_id", ""), **(headers or {})}
    return JSONResponse({"error": {"code": code, "message": message, "request_id": h["X-Request-ID"], "details": details or {}}}, status, headers=h)


@app.exception_handler(AppError)
async def on_app_error(request: Request, e: AppError):
    headers = dict(e.headers)
    # Widget hatası da tarayıcıda okunabilsin; veri içermez
    if "/public/widget/" in request.url.path and (o := request.headers.get("origin")):
        headers.setdefault("Access-Control-Allow-Origin", o)
    return error(request, e.status, e.code, e.message, e.details, headers)


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, e: RequestValidationError):
    errs = [{"path": "/".join(str(x) for x in d["loc"][1:]), "message": d["msg"]} for d in e.errors()][:20]
    return error(request, 400, "VALIDATION_ERROR", f"{errs[0]['path']}: {errs[0]['message']}" if errs else _t("The request is not valid."), {"errors": errs})


@app.exception_handler(HTTPException)
async def on_http(request: Request, e: HTTPException):
    return error(request, e.status_code, {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(e.status_code, "HTTP_ERROR"), str(e.detail), headers=e.headers)


@app.exception_handler(Exception)
async def on_crash(request: Request, e: Exception):
    log.exception("unexpected error %s", request.url.path)
    return error(request, 500, "INTERNAL_ERROR", _t("An unexpected error occurred."))


@app.middleware("http")
async def gateway(request: Request, call_next):
    """İstek kimliği, rate limit, metrik."""
    rid = request.headers.get("x-request-id", "")
    request.state.request_id = rid if re.fullmatch(r"[\w-]{8,64}", rid) else f"req_{uuid4().hex[:20]}"
    i18n.use(i18n.from_header(request.headers.get("accept-language")))
    started = time.perf_counter()
    path, limit_headers = request.url.path, {}
    if path.startswith("/api/v1") and "/public/" not in path:
        cred = request.headers.get("x-api-key") or request.headers.get("authorization") or request.cookies.get("ailon_session") or (request.client.host if request.client else "-")
        limit = settings().api_rate_limit_per_minute
        ok, left, reset = await cache.rate_limit(f"api:{hash_key(cred)}", limit)
        limit_headers = {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(left), "X-RateLimit-Reset": str(reset)}
        if not ok:
            return error(request, 429, "RATE_LIMIT_EXCEEDED", _t("Request limit exceeded."), headers={**limit_headers, "Retry-After": str(reset)})
    try:
        response = await call_next(request)
    except Exception as e:
        response = await on_crash(request, e)
    route = getattr(request.scope.get("route"), "path", "other")
    REQS.labels(request.method, route, response.status_code).inc()
    LAT.labels(route).observe(time.perf_counter() - started)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    for k, v in limit_headers.items():
        response.headers[k] = v
    return response


def hash_key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


for m in (identity, organization, agents, runs, model_registry, tool_hub, conversations, knowledge, workflows, governance, evaluations, observability):
    app.include_router(m.router, prefix="/api/v1")
app.include_router(conversations.public, prefix="/api/v1")


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    try:
        async with db.system() as conn:
            await conn.fetchval("SELECT 1")
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
        return Response(json.dumps({"status": _t("database unavailable")}), 503, media_type="application/json")
    return {"status": "ready", "nats": bool(await bus.client()) if settings().nats_url else None}


@app.get("/metrics", include_in_schema=False)
async def metrics():
    async with db.system() as conn:
        rs = await conn.fetch("SELECT * FROM fn_queue_stats()")
    QUEUE.clear()
    for r in rs:
        QUEUE.labels(r["kind"], r["status"]).set(r["n"])
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
