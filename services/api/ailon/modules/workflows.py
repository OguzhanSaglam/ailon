"""Workflow tanımı, sürüm, tetikleyici ve çalıştırma."""
from typing import Literal
from uuid import UUID

from croniter import croniter
from fastapi import APIRouter
from pydantic import Field

from ..core import db, schemas
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import conflict, invalid, not_found
from ..core.i18n import t as _t
from ..runtime import workflow as engine
from ..runtime.tools import nudge
from .common import Body, Page, PageSize

router = APIRouter(tags=["Workflows"])


class WorkflowCreate(Body):
    project_id: UUID
    description: str | None = None
    definition: dict


class WorkflowPatch(Body):
    description: str | None = None
    definition: dict | None = None
    status: Literal["active", "paused", "archived"] | None = None


class Publish(Body):
    version: int | None = None


class RunBody(Body):
    input: dict = {}
    version: int | None = None
    step_mode: bool = False


class TriggerCreate(Body):
    kind: Literal["schedule", "event"]
    cron: str | None = None
    event_type: str | None = Field(default=None, max_length=100)
    input: dict = {}


async def _save(conn, p: Principal, wid: UUID, project_id: UUID, d: dict) -> int:
    n = await conn.fetchval("SELECT coalesce(max(version),0)+1 FROM workflow_versions WHERE workflow_id = $1", wid)
    d = {**d, "version": n}
    engine.validate_definition(d)
    for node in d["nodes"]:
        if node["type"] == "agent":
            try:
                ok = await conn.fetchval("SELECT 1 FROM agents WHERE id = $1 AND project_id = $2", UUID(node["agent_id"]), project_id)
            except ValueError:
                ok = None
            if not ok:
                raise invalid(_t("{}: the agent is not in this project.", node['id']), errors=[{"node": node["id"], "message": _t("the agent is not in this project")}])
        if node["type"] == "tool" and not await conn.fetchval("SELECT 1 FROM tools WHERE name = $1 AND project_id = $2", node["tool_name"], project_id):
            raise invalid(_t("{}: the tool is not in this project.", node['id']), errors=[{"node": node["id"], "message": _t("the tool is not in this project")}])
    await conn.execute("INSERT INTO workflow_versions (workflow_id, version, definition, checksum, created_by) VALUES ($1,$2,$3,$4,$5)", wid, n, d, schemas.checksum(d), p.user_id)
    await conn.execute("UPDATE workflows SET definition = $2, version = $3, name = $4 WHERE id = $1", wid, d, n, d["name"])
    return n


@router.get("/workflows")
async def workflows(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="w.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"""SELECT w.id, w.project_id, w.name, w.description, w.version, w.published_version, w.status, w.updated_at, jsonb_array_length(w.definition->'nodes') AS nodes,
            (SELECT count(*) FROM workflow_triggers t WHERE t.workflow_id = w.id AND t.enabled) AS triggers, r.runs_7d, r.failed_7d, r.waiting, r.last_run_at FROM workflows w
            LEFT JOIN LATERAL (SELECT count(*) FILTER (WHERE created_at > NOW() - interval '7 days') AS runs_7d, count(*) FILTER (WHERE status = 'failed' AND created_at > NOW() - interval '7 days') AS failed_7d,
                 count(*) FILTER (WHERE status = 'waiting') AS waiting, max(created_at) AS last_run_at FROM workflow_runs r WHERE r.workflow_id = w.id) r ON TRUE
            WHERE {where} AND w.status <> 'archived' ORDER BY w.updated_at DESC""", *args)
    return {"items": db.rows(rs), "total": len(rs)}


@router.post("/workflows", status_code=201)
async def create(body: WorkflowCreate, p: Principal = Auth):
    engine.validate_definition({**body.definition, "version": 1})
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "agents:write")
        wid = await conn.fetchval("INSERT INTO workflows (project_id, name, description, definition, created_by) VALUES ($1,$2,$3,$4,$5) RETURNING id", body.project_id, body.definition["name"], body.description, body.definition, p.user_id)
        await _save(conn, p, wid, body.project_id, body.definition)
        await p.audit(conn, "workflow.created", "workflow", wid, body.project_id, name=body.definition["name"])
    return {"id": wid, "version": 1, "status": "draft"}


@router.post("/workflows/validate")
async def validate(body: dict, _: Principal = Auth):
    engine.validate_definition({"version": 1, **body})
    return {"valid": True}


@router.get("/workflows/{workflow_id}")
async def get(workflow_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        w = await owned(conn, p, "workflows", workflow_id, "read", "Workflow")
        w["versions"] = db.rows(await conn.fetch("SELECT v.version, v.checksum, v.created_at, u.display_name AS created_by FROM workflow_versions v LEFT JOIN users u ON u.id = v.created_by WHERE workflow_id = $1 ORDER BY version DESC", workflow_id))
        w["triggers"] = db.rows(await conn.fetch("SELECT * FROM workflow_triggers WHERE workflow_id = $1 ORDER BY created_at", workflow_id))
    return w


@router.get("/workflows/{workflow_id}/versions/{version}")
async def get_version(workflow_id: UUID, version: int, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "workflows", workflow_id, "read", "Workflow")
        v = await conn.fetchrow("SELECT version, definition, checksum, created_at FROM workflow_versions WHERE workflow_id = $1 AND version = $2", workflow_id, version)
    if not v:
        raise not_found("Version")
    return dict(v)


@router.patch("/workflows/{workflow_id}", summary="Save; creates a new version if the definition changed")
async def patch(workflow_id: UUID, body: WorkflowPatch, p: Principal = Auth):
    async with p.tx() as conn:
        w = await owned(conn, p, "workflows", workflow_id, "agents:write", "Workflow")
        version = w["version"]
        if body.definition and {**body.definition, "version": 0} != {**w["definition"], "version": 0}:
            version = await _save(conn, p, workflow_id, w["project_id"], body.definition)
        if body.status:
            p.require("agents:deploy", w["project_id"])
            if body.status == "active" and not w["published_version"]:
                raise conflict(_t("Publish a version first."))
        await db.patch(conn, "workflows", workflow_id, {k: v for k, v in (("description", body.description), ("status", body.status)) if v is not None})
        await p.audit(conn, "workflow.updated", "workflow", workflow_id, w["project_id"], version=version, status=body.status)
    return {"id": workflow_id, "version": version}


@router.post("/workflows/{workflow_id}/publish", summary="Publish a version; giving an older version rolls back")
async def publish(workflow_id: UUID, body: Publish | None = None, p: Principal = Auth):
    async with p.tx() as conn:
        w = await owned(conn, p, "workflows", workflow_id, "agents:deploy", "Workflow")
        v = (body.version if body else None) or w["version"]
        if not await conn.fetchval("SELECT 1 FROM workflow_versions WHERE workflow_id = $1 AND version = $2", workflow_id, v):
            raise not_found("Version")
        await conn.execute("UPDATE workflows SET published_version = $2, status = 'active' WHERE id = $1", workflow_id, v)
        await p.audit(conn, "workflow.published", "workflow", workflow_id, w["project_id"], version=v, previous=w["published_version"])
    return {"id": workflow_id, "published_version": v, "status": "active"}


@router.post("/workflows/{workflow_id}/runs", status_code=202)
async def run(workflow_id: UUID, body: RunBody | None = None, p: Principal = Auth):
    b = body or RunBody()
    async with p.tx() as conn:
        w = await owned(conn, p, "workflows", workflow_id, "tools:execute", "Workflow")
        v = b.version or w["published_version"] or (w["version"] if b.step_mode else None)
        if not v:
            raise conflict(_t("There is no published version. Set version to try one."))
        if not await conn.fetchval("SELECT 1 FROM workflow_versions WHERE workflow_id = $1 AND version = $2", workflow_id, v):
            raise not_found("Version")
        out = await engine.start(conn, org_id=p.org_id, project_id=w["project_id"], workflow=w, version=v, input_=b.input, step_mode=b.step_mode)
        await p.audit(conn, "workflow.run_started", "workflow_run", out["run_id"], w["project_id"], version=v)
    await nudge("workflow_run")
    return out


@router.get("/workflow-runs")
async def runs(p: Principal = Auth, project_id: UUID | None = None, workflow_id: UUID | None = None, status: str | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, col="r.project_id")
    for col, val in (("r.workflow_id", workflow_id), ("r.status", status)):
        if val:
            args.append(val)
            where += f" AND {col} = ${len(args)}"
    async with p.tx() as conn:
        return await db.page(conn, f"SELECT r.*, w.name AS workflow, round(extract(epoch FROM r.completed_at - r.created_at) * 1000)::int AS duration_ms FROM workflow_runs r JOIN workflows w ON w.id = r.workflow_id WHERE {where}", args, page, page_size, "created_at DESC")


@router.get("/workflow-runs/{run_id}")
async def get_run(run_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "workflow_runs", run_id, "read", "Workflow run")
        r["definition"] = await conn.fetchval("SELECT definition FROM workflow_versions WHERE workflow_id = $1 AND version = $2", r["workflow_id"], r["version"])
        r["nodes"] = db.rows(await conn.fetch("SELECT * FROM workflow_node_runs WHERE workflow_run_id = $1 ORDER BY started_at", run_id))
        r["approvals"] = db.rows(await conn.fetch("SELECT id, node_id, status, requested_action, impact FROM approvals WHERE workflow_run_id = $1", run_id))
    return r


@router.post("/workflow-runs/{run_id}/step", status_code=202, summary="Run the next nodes in step mode")
async def step(run_id: UUID, resume: bool = False, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "workflow_runs", run_id, "tools:execute", "Workflow run")
        if not r["step_mode"] or r["status"] != "waiting":
            raise conflict(_t("The run is not waiting for a step."))
        if resume:
            await conn.execute("UPDATE workflow_runs SET step_mode = FALSE WHERE id = $1", run_id)
        await engine.wake(conn, p.org_id, r["project_id"], run_id)
    await nudge("workflow_run")
    return {"run_id": run_id}


@router.post("/workflow-runs/{run_id}/cancel", status_code=202)
async def cancel(run_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "workflow_runs", run_id, "tools:execute", "Workflow run")
        if r["status"] in ("completed", "failed", "cancelled", "timed_out"):
            raise conflict(_t("The run has already finished."))
        await conn.execute("UPDATE workflow_runs SET status = 'cancelled', completed_at = NOW() WHERE id = $1", run_id)
        await conn.execute("UPDATE approvals SET status = 'expired', decided_at = NOW(), decision_comment = 'Workflow iptal edildi' WHERE workflow_run_id = $1 AND status = 'pending'", run_id)
        await conn.execute("UPDATE agent_runs SET status = 'cancelled', completed_at = NOW() WHERE workflow_run_id = $1 AND status IN ('queued','running','waiting')", run_id)
        await p.audit(conn, "workflow.run_cancelled", "workflow_run", run_id, r["project_id"])
    return {"run_id": run_id, "status": "cancelled"}


@router.post("/workflows/{workflow_id}/triggers", status_code=201, summary="Schedule (cron, UTC) or event trigger")
async def add_trigger(workflow_id: UUID, body: TriggerCreate, p: Principal = Auth):
    if body.kind == "schedule" and not (body.cron and len(body.cron.split()) == 5 and croniter.is_valid(body.cron)):
        raise invalid(_t("Enter a valid 5-field cron expression."))
    if body.kind == "event" and not body.event_type:
        raise invalid(_t("event_type is required."))
    async with p.tx() as conn:
        w = await owned(conn, p, "workflows", workflow_id, "agents:deploy", "Workflow")
        tid = await conn.fetchval("INSERT INTO workflow_triggers (project_id, workflow_id, kind, cron, event_type, input) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", w["project_id"], workflow_id, body.kind, body.cron, body.event_type, body.input)
        await p.audit(conn, "workflow.trigger_created", "workflow", workflow_id, w["project_id"], kind=body.kind, cron=body.cron, event_type=body.event_type)
    return {"id": tid}


@router.delete("/workflows/{workflow_id}/triggers/{trigger_id}", status_code=204)
async def delete_trigger(workflow_id: UUID, trigger_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "workflows", workflow_id, "agents:deploy", "Workflow")
        if not await conn.fetchval("DELETE FROM workflow_triggers WHERE id = $1 AND workflow_id = $2 RETURNING 1", trigger_id, workflow_id):
            raise not_found("Trigger")
