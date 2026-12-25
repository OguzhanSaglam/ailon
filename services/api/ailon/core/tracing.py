"""Trace/span kaydı. Kimlikler W3C/OpenTelemetry biçimindedir; kayıtlar PostgreSQL'e yazılır, tanımlıysa OTLP'ye de gönderilir."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from . import db
from .config import settings
from .security import redact

log = logging.getLogger("ailon.trace")


def new_trace_id() -> str:
    return os.urandom(16).hex()


def new_span_id() -> str:
    return os.urandom(8).hex()


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Span:
    name: str
    kind: str
    span_id: str = field(default_factory=new_span_id)
    status: str = "ok"
    attributes: dict = field(default_factory=dict)
    started_at: datetime = field(default_factory=now)

    def set(self, **kw) -> None:
        self.attributes.update(kw)


class Tracer:
    def __init__(self, org_id, project_id, trace_id: str, run_id=None, parent: str | None = None):
        self.org_id, self.project_id, self.trace_id, self.run_id, self.parent = org_id, project_id, trace_id, run_id, parent

    async def record(self, s: Span, parent: str | None = None, ended_at: datetime | None = None) -> None:
        end = ended_at or now()
        attrs = redact(s.attributes)
        ms = max(0, round((end - s.started_at).total_seconds() * 1000))
        parent = parent if parent is not None else self.parent
        async with db.tenant(self.org_id, self.project_id) as conn:
            await conn.execute(
                """INSERT INTO trace_spans (span_id, trace_id, parent_span_id, project_id, run_id, name, kind, status, attributes, started_at,
                   ended_at, duration_ms) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                   ON CONFLICT (span_id) DO UPDATE SET status = excluded.status, attributes = excluded.attributes,
                     ended_at = excluded.ended_at, duration_ms = excluded.duration_ms""",
                s.span_id, self.trace_id, parent, self.project_id, self.run_id, s.name[:200], s.kind, s.status, attrs, s.started_at, end, ms)
        exporter.add(self, s, parent, end, attrs)

    @asynccontextmanager
    async def span(self, name: str, kind: str, parent: str | None = None, **attributes):
        s = Span(name, kind, attributes=attributes)
        try:
            yield s
        except Exception as e:
            s.status = "error"
            s.attributes.setdefault("error", str(e)[:500])
            raise
        finally:
            await self.record(s, parent)


class Exporter:
    """OTLP/HTTP JSON. Kuyruk doluysa düşürür; gözlem katmanı agent çalışmasını durdurmaz."""

    def __init__(self):
        self.queue: list[dict] = []

    def add(self, t: Tracer, s: Span, parent: str | None, end: datetime, attrs: dict) -> None:
        if not settings().otel_exporter_otlp_endpoint or len(self.queue) > 5000:
            return

        def val(v):
            if isinstance(v, bool):
                return {"boolValue": v}
            if isinstance(v, int):
                return {"intValue": str(v)}
            if isinstance(v, float):
                return {"doubleValue": v}
            return {"stringValue": v if isinstance(v, str) else db.dumps(v)}
        base = {"ailon.project_id": str(t.project_id), "ailon.organization_id": str(t.org_id), "ailon.kind": s.kind,
                "ailon.run_id": str(t.run_id or "")}
        self.queue.append({
            "traceId": t.trace_id, "spanId": s.span_id, "parentSpanId": parent or "", "name": s.name, "kind": 1,
            "startTimeUnixNano": str(int(s.started_at.timestamp() * 1e9)), "endTimeUnixNano": str(int(end.timestamp() * 1e9)),
            "attributes": [{"key": k, "value": val(v)} for k, v in {**base, **attrs}.items()],
            "status": {"code": 2 if s.status == "error" else 1}})

    async def flush(self) -> None:
        if not self.queue:
            return
        batch, self.queue = self.queue[:500], self.queue[500:]
        body = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "ailon"}}]},
                                   "scopeSpans": [{"scope": {"name": "ailon"}, "spans": batch}]}]}
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
                (await c.post(f"{settings().otel_exporter_otlp_endpoint.rstrip('/')}/v1/traces", json=body)).raise_for_status()
        except httpx.HTTPError as e:
            log.warning("OTLP aktarımı başarısız: %s", e)

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(2)
            await self.flush()


exporter = Exporter()
