"""Dashboard metrikleri, trace explorer, alarm, altyapı."""
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter
from pydantic import Field

from ..core import db
from ..core.auth import Auth, Principal, owned, scope_sql
from ..core.config import settings
from ..core.errors import not_found
from .common import Body, Page, PageSize

router = APIRouter(tags=["Traces"])
RANGES = {"24h": ("24 hours", "1 hour"), "7d": ("7 days", "6 hours"), "30d": ("30 days", "1 day")}
LIVE = "NOT metadata ? 'evaluation_id'"


@router.get("/metrics/overview", summary="Dashboard: counters, time series, distributions")
async def overview(project_id: UUID | None = None, range: Literal["24h", "7d", "30d"] = "24h", p: Principal = Auth):
    args: list = []
    where = scope_sql(p, args, project_id)
    span, step = RANGES[range]

    async def stats(conn, a: str, b: str) -> dict:
        return dict(await conn.fetchrow(f"""SELECT count(*) AS runs, count(*) FILTER (WHERE status = 'completed') AS completed, count(*) FILTER (WHERE status IN ('failed','timed_out')) AS failed,
            count(*) FILTER (WHERE status IN ('queued','running')) AS active, count(*) FILTER (WHERE status = 'waiting') AS waiting, coalesce(sum(coalesce(input_tokens,0)+coalesce(output_tokens,0)),0)::bigint AS tokens,
            coalesce(sum(cost_usd),0) AS cost, round(percentile_cont(0.5) WITHIN GROUP (ORDER BY (state->>'elapsed')::float8) FILTER (WHERE status = 'completed') * 1000)::int AS p50_ms,
            round(percentile_cont(0.95) WITHIN GROUP (ORDER BY (state->>'elapsed')::float8) FILTER (WHERE status = 'completed') * 1000)::int AS p95_ms
            FROM agent_runs WHERE {where} AND {LIVE} AND created_at > NOW() - interval '{a}' AND created_at <= NOW() - interval '{b}'""", *args))
    async with p.tx() as conn:
        double = {"24h": "48 hours", "7d": "14 days", "30d": "60 days"}[range]
        cur, prev = await stats(conn, span, "0 hours"), await stats(conn, double, span)
        series = await conn.fetch(f"""SELECT b AS t, count(r.id) FILTER (WHERE r.status = 'completed') AS completed, count(r.id) FILTER (WHERE r.status IN ('failed','timed_out')) AS failed,
            count(r.id) FILTER (WHERE r.status IN ('waiting','queued','running','cancelled')) AS other, coalesce(sum(coalesce(r.input_tokens,0)+coalesce(r.output_tokens,0)),0)::bigint AS tokens, coalesce(sum(r.cost_usd),0) AS cost
            FROM generate_series(date_bin('{step}', NOW() - interval '{span}', '2026-01-01') + interval '{step}', NOW(), interval '{step}') b
            LEFT JOIN (SELECT * FROM agent_runs WHERE {where} AND {LIVE}) r ON r.created_at >= b AND r.created_at < b + interval '{step}' GROUP BY b ORDER BY b""", *args)
        counts = dict(await conn.fetchrow(f"""SELECT (SELECT count(*) FROM agents WHERE {where} AND status = 'active') AS agents, (SELECT count(*) FROM workflows WHERE {where} AND status = 'active') AS workflows,
            (SELECT count(*) FROM approvals WHERE {where} AND status = 'pending') AS pending_approvals, (SELECT count(*) FROM conversations WHERE {where} AND status = 'waiting_human') AS waiting_human,
            (SELECT count(*) FROM conversations WHERE {where} AND status IN ('open','waiting_human')) AS open_conversations, (SELECT count(*) FROM alerts WHERE {where} AND status = 'firing') AS alerts""", *args))
        chans = await conn.fetch(f"SELECT coalesce(metadata->>'channel','rest_api') AS channel, count(*) AS n FROM agent_runs WHERE {where} AND {LIVE} AND created_at > NOW() - interval '{span}' GROUP BY 1 ORDER BY 2 DESC", *args)
        agents = await conn.fetch(f"""SELECT a.id, a.name, count(*) AS runs, count(*) FILTER (WHERE r.status IN ('failed','timed_out')) AS failed, coalesce(sum(r.cost_usd),0) AS cost, round(avg((r.state->>'elapsed')::float8 * 1000))::int AS avg_ms
            FROM agent_runs r JOIN agents a ON a.id = r.agent_id WHERE {where.replace('project_id', 'r.project_id')} AND NOT r.metadata ? 'evaluation_id' AND r.created_at > NOW() - interval '{span}' GROUP BY a.id, a.name ORDER BY runs DESC LIMIT 8""", *args)
        tools = await conn.fetch(f"""SELECT t.name, count(*) AS calls, count(*) FILTER (WHERE e.status IN ('failed','timed_out')) AS failed, count(*) FILTER (WHERE e.status = 'denied') AS denied, round(avg(e.duration_ms))::int AS avg_ms
            FROM tool_executions e JOIN tools t ON t.id = e.tool_id WHERE {where.replace('project_id', 'e.project_id')} AND e.created_at > NOW() - interval '{span}' GROUP BY t.name ORDER BY calls DESC LIMIT 10""", *args)
        llm = await conn.fetch(f"""SELECT attributes->>'model' AS model, count(*) AS calls, count(*) FILTER (WHERE status = 'error') AS failed, round(avg(duration_ms))::int AS avg_ms, round(percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms))::int AS p95_ms,
            coalesce(sum((attributes->>'cost_usd')::float8),0) AS cost, coalesce(sum((attributes->>'input_tokens')::int + (attributes->>'output_tokens')::int),0)::bigint AS tokens FROM trace_spans WHERE {where} AND kind = 'llm' AND started_at > NOW() - interval '{span}' GROUP BY 1 ORDER BY 2 DESC""", *args)
        rag = dict(await conn.fetchrow(f"SELECT count(*) AS lookups, count(*) FILTER (WHERE coalesce((attributes->>'hits')::int, jsonb_array_length(attributes#>'{{output,results}}'), 0) > 0) AS hits, round(avg(duration_ms))::int AS avg_ms FROM trace_spans WHERE {where} AND (kind IN ('memory','rag') OR name = 'tool.search_knowledge_base') AND started_at > NOW() - interval '{span}'", *args))
        conv = dict(await conn.fetchrow(f"SELECT count(*) AS total, count(*) FILTER (WHERE status IN ('resolved','closed')) AS resolved, count(*) FILTER (WHERE status = 'waiting_human' OR metadata ? 'handoff_reason') AS handoff FROM conversations WHERE {where} AND created_at > NOW() - interval '{span}'", *args))
        fb = dict(await conn.fetchrow(f"SELECT count(*) FILTER (WHERE feedback->>'rating' = 'up') AS up, count(*) FILTER (WHERE feedback->>'rating' = 'down') AS down FROM agent_runs WHERE {where} AND created_at > NOW() - interval '{span}'", *args))
    return {"range": range, "current": cur, "previous": prev, "counts": counts, "series": db.rows(series), "channels": db.rows(chans), "agents": db.rows(agents), "tools": db.rows(tools), "models": db.rows(llm), "retrieval": rag,
            "business": {**conv, **fb}}


@router.get("/traces", summary="List traces")
async def traces(p: Principal = Auth, project_id: UUID | None = None, agent_id: UUID | None = None, status: str | None = None, q: str | None = None, page: Page = 1, page_size: PageSize = 25):
    args: list = []
    where = scope_sql(p, args, project_id, "traces:read", "r.project_id")
    if agent_id:
        args.append(agent_id)
        where += f" AND r.agent_id = ${len(args)}"
    if status:
        args.append(status)
        where += f" AND r.status = ${len(args)}"
    if q:
        args.append(f"%{q}%")
        where += f" AND (r.trace_id ILIKE ${len(args)} OR r.input->>'content' ILIKE ${len(args)} OR a.name ILIKE ${len(args)})"
    async with p.tx() as conn:
        return await db.page(conn, f"""SELECT r.trace_id, r.id AS run_id, a.name AS agent, r.status, r.input->>'content' AS input, r.model_name, coalesce(r.input_tokens,0)+coalesce(r.output_tokens,0) AS tokens, r.cost_usd, r.created_at,
            round((r.state->>'elapsed')::float8 * 1000)::int AS active_ms, round(extract(epoch FROM r.completed_at - r.created_at) * 1000)::int AS duration_ms, r.metadata->>'channel' AS channel, r.metadata ? 'evaluation_id' AS evaluation, s.spans, s.tools, s.strip
            FROM agent_runs r JOIN agents a ON a.id = r.agent_id LEFT JOIN LATERAL (SELECT count(*) AS spans, count(*) FILTER (WHERE kind = 'tool') AS tools,
                jsonb_agg(jsonb_build_object('k', kind, 'd', duration_ms, 's', status) ORDER BY started_at) FILTER (WHERE kind IN ('llm','tool','memory','rag','queue')) AS strip
                FROM trace_spans s WHERE s.trace_id = r.trace_id AND s.run_id = r.id) s ON TRUE WHERE {where}""", args, page, page_size, "created_at DESC")


@router.get("/traces/{trace_id}", summary="Trace details (span tree; sensitive fields masked)")
async def trace(trace_id: str, p: Principal = Auth):
    async with p.tx() as conn:
        spans = db.rows(await conn.fetch("SELECT * FROM trace_spans WHERE trace_id = $1 ORDER BY started_at", trace_id))
        run = await conn.fetchrow("SELECT r.*, a.name AS agent, v.version_number AS version FROM agent_runs r JOIN agents a ON a.id = r.agent_id JOIN agent_versions v ON v.id = r.agent_version_id WHERE r.trace_id = $1 AND r.parent_run_id IS NULL ORDER BY r.created_at LIMIT 1", trace_id)
        wf = await conn.fetchrow("SELECT r.id, r.project_id, r.status, r.workflow_id, w.name, r.created_at, r.completed_at FROM workflow_runs r JOIN workflows w ON w.id = r.workflow_id WHERE r.trace_id = $1", trace_id)
        if not spans and not run and not wf:
            raise not_found("Trace")
        p.require("traces:read", (wf or run or spans[0])["project_id"])
        audit = db.rows(await conn.fetch("SELECT created_at, action, result, metadata FROM audit_logs WHERE metadata->>'run_id' IN (SELECT id::text FROM agent_runs WHERE trace_id = $1 UNION SELECT id::text FROM workflow_runs WHERE trace_id = $1) ORDER BY created_at", trace_id))
    start = min((s["started_at"] for s in spans), default=None)
    end = max((s["ended_at"] for s in spans), default=None)
    for s in spans:
        s["offset_ms"] = round((s["started_at"] - start).total_seconds() * 1000)
    root = wf or run
    return {"trace_id": trace_id, "root_run_id": root["id"] if root else None, "status": root["status"] if root else "running", "duration_ms": round((end - start).total_seconds() * 1000) if spans else 0,
            "started_at": start, "spans": spans, "logs": audit, "workflow": {"id": wf["workflow_id"], "run_id": wf["id"], "name": wf["name"]} if wf else None,
            "run": {k: run[k] for k in ("id", "agent_id", "agent", "version", "status", "conversation_id", "model_name", "input_tokens", "output_tokens", "cost_usd", "environment", "error", "feedback")} if run else None}


@router.get("/events", summary="Recent events")
async def events(p: Principal = Auth, project_id: UUID | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id)
    async with p.tx() as conn:
        return await db.page(conn, f"SELECT id, type, trace_id, data, created_at FROM events WHERE {where}", args, page, page_size, "created_at DESC")


# --- Alarm ------------------------------------------------------------------
class RulePatch(Body):
    threshold: float | None = Field(default=None, ge=0)
    window_minutes: int | None = Field(default=None, ge=1, le=1440)
    severity: Literal["info", "warning", "critical"] | None = None
    enabled: bool | None = None


@router.get("/alerts")
async def alerts(p: Principal = Auth, project_id: UUID | None = None, status: str | None = None, page: Page = 1, page_size: PageSize = 30):
    args: list = []
    where = scope_sql(p, args, project_id, col="a.project_id")
    if status:
        args.append(status)
        where += f" AND a.status = ${len(args)}"
    async with p.tx() as conn:
        out = await db.page(conn, f"SELECT a.*, r.metric, r.threshold, u.display_name AS acknowledged_by_name FROM alerts a LEFT JOIN alert_rules r ON r.id = a.rule_id LEFT JOIN users u ON u.id = a.acknowledged_by WHERE {where}", args, page, page_size, "fired_at DESC")
        a2: list = []
        out["rules"] = db.rows(await conn.fetch(f"SELECT * FROM alert_rules WHERE {scope_sql(p, a2, project_id)} ORDER BY severity, name", *a2))
    return out


@router.post("/alerts/{alert_id}/acknowledge")
async def acknowledge(alert_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "alerts", alert_id, "traces:read", "Alert")
        await conn.execute("UPDATE alerts SET status = 'acknowledged', acknowledged_by = $2 WHERE id = $1 AND status = 'firing'", alert_id, p.user_id)
        await p.audit(conn, "alert.acknowledged", "alert", alert_id, a["project_id"])
    return {"id": alert_id, "status": "acknowledged"}


@router.patch("/alert-rules/{rule_id}")
async def patch_rule(rule_id: UUID, body: RulePatch, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "alert_rules", rule_id, "agents:deploy", "Alert rule")
        await db.patch(conn, "alert_rules", rule_id, body.model_dump(exclude_unset=True, exclude_none=True))
        await p.audit(conn, "alert_rule.updated", "alert_rule", rule_id, r["project_id"], **body.model_dump(exclude_unset=True))
    return {"id": rule_id}


@router.get("/infrastructure", tags=["Infrastructure"], summary="Worker, queue and GPU status")
async def infrastructure(p: Principal = Auth):
    async with p.tx() as conn:
        ws = db.rows(await conn.fetch("SELECT *, last_seen > NOW() - interval '20 seconds' AS alive FROM workers ORDER BY started_at"))
        q = db.rows(await conn.fetch("SELECT * FROM fn_queue_stats()"))
        size = await conn.fetchval("SELECT pg_database_size(current_database())")
    gpus, gpu_source = [], None
    if settings().prometheus_url:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                async def query(m: str) -> dict:
                    r = await c.get(f"{settings().prometheus_url}/api/v1/query", params={"query": m})
                    return {(x["metric"].get("Hostname", ""), x["metric"].get("gpu", "")): float(x["value"][1]) for x in r.json()["data"]["result"]}
                util, used, free = await query("DCGM_FI_DEV_GPU_UTIL"), await query("DCGM_FI_DEV_FB_USED"), await query("DCGM_FI_DEV_FB_FREE")
                gpus = [{"host": k[0], "gpu": k[1], "utilization": v, "vram_used_mb": used.get(k), "vram_total_mb": used.get(k, 0) + free.get(k, 0)} for k, v in util.items()]
                gpu_source = "prometheus"
        except (httpx.HTTPError, KeyError, ValueError):
            gpu_source = "unreachable"
    return {"workers": ws, "queue": q, "database_bytes": size, "gpus": gpus, "gpu_source": gpu_source}
