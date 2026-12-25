"""Agent çalıştırma, SSE/WebSocket akışı, iptal, geri bildirim."""
import asyncio
import json
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import Field, ValidationError

from ..core import bus, db
from ..core.auth import COOKIE, Auth, Principal, authenticate, owned, scope_sql
from ..core.config import settings
from ..core.errors import AppError, not_found
from ..core.i18n import t as _t
from ..core.tracing import new_trace_id
from ..runtime.agent import TERMINAL, create_run, on_closed
from ..runtime.resolve import resolve_version
from ..runtime.tools import nudge
from .common import Body, Page, PageSize

router = APIRouter(tags=["Runs"])


class RunInput(Body):
    type: Literal["text"] = "text"
    content: str = Field(min_length=1, max_length=32_000)


class RunRequest(Body):
    input: RunInput
    conversation_id: UUID | None = None
    stream: bool = True
    metadata: dict = {}
    version: int | None = None
    environment: Literal["dev", "staging", "production"] = "production"


async def start_run(p: Principal, agent_id: UUID, body: RunRequest, key: str | None) -> dict:
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "tools:execute" if body.version else "read", "Agent", "AGENT_NOT_FOUND")
        if key and (old := await conn.fetchrow("SELECT id, trace_id, status FROM agent_runs WHERE agent_id = $1 AND idempotency_key = $2", agent_id, key)):
            return {"run_id": old["id"], "status": old["status"], "trace_id": old["trace_id"], "stream_url": f"/api/v1/runs/{old['id']}/events", "duplicate": True}
        limit = await conn.fetchval("SELECT (definition->'limits'->>'max_concurrent_runs')::int FROM agent_versions WHERE id = $1", a["active_version_id"])
        if limit and await conn.fetchval("SELECT count(*) FROM agent_runs WHERE agent_id = $1 AND status IN ('queued','running')", agent_id) >= limit:
            raise AppError("QUOTA_EXCEEDED", _t("The agent has reached its concurrent run limit ({}).", limit), 429, headers={"Retry-After": "2"})
        if body.version:  # Studio testi: yayınlanmamış sürüm de denenebilir
            version = await conn.fetchval("SELECT id FROM agent_versions WHERE agent_id = $1 AND version_number = $2", agent_id, body.version)
            if not version:
                raise not_found("Version")
        else:
            version = await resolve_version(conn, agent_id, body.environment, str(body.conversation_id or ""))
        if body.conversation_id:
            c = await owned(conn, p, "conversations", body.conversation_id, "conversations:read", "Conversation")
            if c["agent_id"] != agent_id:
                raise not_found("Conversation")
        trace, meta = new_trace_id(), {k: v for k, v in body.metadata.items() if k not in ("evaluation_id", "case_id", "parent_span", "depth", "message_id")}
        if body.conversation_id:
            meta["message_id"] = str(await conn.fetchval("INSERT INTO messages (conversation_id, direction, sender_type, content, created_at) VALUES ($1,'inbound','user',$2, clock_timestamp()) RETURNING id",
                                                         body.conversation_id, {"text": body.input.content}))
            await conn.execute("UPDATE conversations SET updated_at = NOW() WHERE id = $1", body.conversation_id)
        try:
            async with conn.transaction():
                rid = await create_run(conn, org_id=p.org_id, project_id=a["project_id"], agent_id=agent_id, version_id=version, content=body.input.content, trace_id=trace,
                                       conversation_id=body.conversation_id, metadata=meta, environment=body.environment, idempotency_key=key, priority=1)
        except asyncpg.UniqueViolationError as e:
            raise AppError("CONFLICT", _t("Another request with the same Idempotency-Key is in progress."), 409) from e
    await nudge("agent_run")
    return {"run_id": rid, "status": "queued", "trace_id": trace, "stream_url": f"/api/v1/runs/{rid}/events"}


@router.post("/agents/{agent_id}/runs", status_code=202, summary="Run an agent; the answer streams over SSE from stream_url")
async def create(agent_id: UUID, body: RunRequest, p: Principal = Auth, idempotency_key: str | None = Header(default=None, max_length=255)):
    return await start_run(p, agent_id, body, idempotency_key)


async def tail(org_id, project_id, run_id: UUID, after: int = 0, disconnected=None):
    """Kalıcı run_events tablosunu izler; bağlantı kopsa da Last-Event-ID ile devam edilir."""
    async with bus.Wakeup(f"ailon.runs.{run_id}", poll=0.15) as wake:
        idle = 0.0
        while True:
            async with db.tenant(org_id, project_id) as conn:
                evs = await conn.fetch("SELECT id, type, data FROM run_events WHERE run_id = $1 AND id > $2 ORDER BY id LIMIT 200", run_id, after)
            for e in evs:
                after, idle = e["id"], 0.0
                yield e["id"], e["type"], e["data"]
                if e["type"] in ("run.completed", "run.failed", "run.cancelled", "run.timed_out"):
                    return
            if disconnected and await disconnected():
                return
            if not evs:
                await wake.wait()
                idle += 0.15
                if idle > 5:
                    idle = 0.0
                    yield None, "ping", {}


def sse(gen):
    async def body():
        async for i, t, d in gen:
            yield ": ping\n\n" if i is None else f"id: {i}\nevent: {t}\ndata: {json.dumps(d, ensure_ascii=False, default=str)}\n\n"
    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.get("/runs", summary="List runs")
async def runs(p: Principal = Auth, project_id: UUID | None = None, agent_id: UUID | None = None, status: str | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, "traces:read", "r.project_id")
    for col, val in (("r.agent_id", agent_id), ("r.status", status)):
        if val:
            args.append(val)
            where += f" AND {col} = ${len(args)}"
    async with p.tx(project_id) as conn:
        return await db.page(conn, f"""SELECT r.id, r.agent_id, a.name AS agent, v.version_number AS version, r.status, r.input->>'content' AS input, r.trace_id, r.model_name, r.input_tokens, r.output_tokens,
            r.cost_usd, r.conversation_id, r.environment, r.metadata->>'channel' AS channel, r.metadata ? 'evaluation_id' AS evaluation, r.error, r.created_at, r.started_at, r.completed_at,
            round(extract(epoch FROM r.completed_at - r.created_at) * 1000)::int AS duration_ms
            FROM agent_runs r JOIN agents a ON a.id = r.agent_id JOIN agent_versions v ON v.id = r.agent_version_id WHERE {where}""", args, page, page_size, "created_at DESC")


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "agent_runs", run_id, "read", "Run")
        r.pop("state")
        r["tool_executions"] = db.rows(await conn.fetch("SELECT e.id, t.name AS tool, e.status, e.input_redacted AS input, e.output_redacted AS output, e.error, e.duration_ms, e.created_at FROM tool_executions e JOIN tools t ON t.id = e.tool_id WHERE e.agent_run_id = $1 ORDER BY e.created_at", run_id))
    return r


@router.get("/runs/{run_id}/events", summary="SSE stream")
async def events(run_id: UUID, request: Request, p: Principal = Auth, last_event_id: str | None = Header(default=None)):
    async with p.tx() as conn:
        r = await owned(conn, p, "agent_runs", run_id, "read", "Run")
    after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    return sse(tail(p.org_id, r["project_id"], run_id, after, request.is_disconnected))


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel(run_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "agent_runs", run_id, "tools:execute", "Run")
        if r["status"] not in TERMINAL:
            await conn.execute("UPDATE agent_runs SET status = 'cancelled', completed_at = NOW() WHERE id = $1", run_id)
            await conn.execute("UPDATE approvals SET status = 'expired', decided_at = NOW(), decision_comment = $2 WHERE agent_run_id = $1 AND status = 'pending'", run_id, _t("Run cancelled"))
            await conn.execute("INSERT INTO run_events (run_id, project_id, type, data) VALUES ($1,$2,'run.cancelled','{}')", run_id, r["project_id"])
            await on_closed(conn, p.org_id, r["project_id"], r)
            await p.audit(conn, "run.cancelled", "agent_run", run_id, r["project_id"])
    await bus.publish(f"ailon.runs.{run_id}")
    return {"run_id": run_id, "status": "cancelled"}


class Feedback(Body):
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/runs/{run_id}/feedback")
async def feedback(run_id: UUID, body: Feedback, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "agent_runs", run_id, "conversations:read", "Run")
        await conn.execute("UPDATE agent_runs SET feedback = $2 WHERE id = $1", run_id, body.model_dump())
    return {"run_id": run_id, **body.model_dump()}


@router.websocket("/ws")
async def ws(sock: WebSocket):
    """İki yönlü akış. İlk mesaj {"type":"auth","token"|"api_key"}, sonra {"type":"run","agent_id",...} veya {"type":"cancel","run_id"}."""
    origin = sock.headers.get("origin")
    await sock.accept()
    tasks: set[asyncio.Task] = set()

    async def pump(p: Principal, project_id, run_id):
        async for i, t, d in tail(p.org_id, project_id, run_id):
            if i:
                await sock.send_text(json.dumps({"run_id": str(run_id), "event": t, "data": d}, ensure_ascii=False, default=str))
    try:
        first = await asyncio.wait_for(sock.receive_json(), 10)
        token = first.get("token")
        if not token and not first.get("api_key") and origin in _origins():
            token = sock.cookies.get(COOKIE)
        p = await authenticate(token, first.get("api_key"))
        await sock.send_json({"event": "ready"})
        while True:
            m = await sock.receive_json()
            try:
                if m.get("type") == "run":
                    aid = UUID(m["agent_id"])
                    r = await start_run(p, aid, RunRequest(**{k: v for k, v in m.items() if k not in ("type", "agent_id", "idempotency_key")}), m.get("idempotency_key"))
                    async with p.tx() as conn:
                        project = await conn.fetchval("SELECT project_id FROM agent_runs WHERE id = $1", r["run_id"])
                    await sock.send_text(json.dumps({"event": "accepted", **r}, default=str))
                    t = asyncio.create_task(pump(p, project, r["run_id"]))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
                elif m.get("type") == "cancel":
                    await cancel(UUID(m["run_id"]), p)
                else:
                    await sock.send_json({"event": "error", "code": "VALIDATION_ERROR", "message": _t("type must be run or cancel")})
            except AppError as e:
                await sock.send_json({"event": "error", "code": e.code, "message": e.message})
            except (ValidationError, ValueError, KeyError) as e:
                await sock.send_json({"event": "error", "code": "VALIDATION_ERROR", "message": str(e)[:300]})
    except AppError as e:
        await sock.send_json({"event": "error", "code": e.code, "message": e.message})
        await sock.close(4401)
    except (WebSocketDisconnect, TimeoutError, ValueError, RuntimeError):
        pass
    finally:
        for t in tasks:
            t.cancel()


def _origins() -> set[str]:
    return {settings().public_url, *[o.strip() for o in settings().allowed_origins.split(",") if o.strip()]}
