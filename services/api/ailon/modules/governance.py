"""Onay, policy, audit, webhook, bildirim."""
import csv
import io
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import Field

from ..core import db, schemas
from ..core.audit import emit
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import conflict, invalid, not_found
from ..core.i18n import t as _t
from ..core.secretstore import check_reference
from ..runtime.tools import nudge
from ..workers.scheduler import resume_after
from .common import Body, Page, PageSize
from .model_registry import check_endpoint

router = APIRouter()
AP, WH, G = ["Approvals"], ["Webhooks"], ["Governance"]


class Decision(Body):
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


@router.get("/approvals", tags=AP)
async def approvals(p: Principal = Auth, project_id: UUID | None = None, status: str | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, col="ap.project_id")
    if status:
        args.append(status)
        where += f" AND ap.status = ${len(args)}"
    async with p.tx() as conn:
        return await db.page(conn, f"""SELECT ap.*, a.name AS agent, u.display_name AS decided_by_name, r.conversation_id, coalesce(r.trace_id, wr.trace_id) AS trace_id, w.name AS workflow, t.permissions
            FROM approvals ap LEFT JOIN agents a ON a.id = ap.requested_by_agent_id LEFT JOIN users u ON u.id = ap.decided_by LEFT JOIN agent_runs r ON r.id = ap.agent_run_id
            LEFT JOIN workflow_runs wr ON wr.id = ap.workflow_run_id LEFT JOIN workflows w ON w.id = wr.workflow_id
            LEFT JOIN tool_executions te ON te.id = ap.tool_execution_id LEFT JOIN tools t ON t.id = te.tool_id WHERE {where}""", args, page, page_size, "created_at DESC")


@router.post("/approvals/{approval_id}/decision", tags=AP, summary="Approve or reject; who decided and when is written to the audit log")
async def decide(approval_id: UUID, body: Decision, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "approvals", approval_id, "approvals:decide", "Approval")
        r = await conn.fetchrow("UPDATE approvals SET status = $2, decided_by = $3, decision_comment = $4, decided_at = NOW() WHERE id = $1 AND status = 'pending' AND (expires_at IS NULL OR expires_at > NOW()) RETURNING *",
                                approval_id, body.decision, p.user_id, body.comment)
        if not r:
            raise conflict(_t("This approval is no longer pending."), status=a["status"])
        await p.audit(conn, f"approval.{body.decision}", "approval", approval_id, a["project_id"], action=a["requested_action"], comment=body.comment, checksum=a["action_checksum"])
        await emit(conn, org_id=p.org_id, project_id=a["project_id"], type_="approval.decided", data={"approval_id": str(approval_id), "decision": body.decision, "decided_by": str(p.id)})
        await resume_after(conn, p.org_id, r)
    await nudge("any")
    return {"id": approval_id, "status": body.decision, "decided_at": r["decided_at"]}


# --- Policy -----------------------------------------------------------------
class PolicyBody(Body):
    project_id: UUID
    agent_id: UUID | None = None
    name: str = Field(min_length=1, max_length=255)
    permissions: dict


@router.get("/policies", tags=G)
async def policies(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="pl.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"SELECT pl.*, a.name AS agent FROM policies pl LEFT JOIN agents a ON a.id = pl.agent_id WHERE {where} ORDER BY pl.created_at", *args)
    return {"items": db.rows(rs), "total": len(rs)}


@router.put("/policies", tags=G, summary="Write an agent or project policy")
async def put_policy(body: PolicyBody, p: Principal = Auth):
    d = {"agent_id": str(body.agent_id or "*"), "permissions": body.permissions}
    schemas.validate("policy-profile", d)
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "policies:write")
        if body.agent_id and not await conn.fetchval("SELECT 1 FROM agents WHERE id = $1 AND project_id = $2", body.agent_id, body.project_id):
            raise not_found("Agent", "AGENT_NOT_FOUND")
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"policy:{body.project_id}:{body.agent_id}")
        old = await conn.fetchrow("SELECT id, definition FROM policies WHERE project_id = $1 AND agent_id IS NOT DISTINCT FROM $2 AND status = 'active'", body.project_id, body.agent_id)
        pid = await conn.fetchval("UPDATE policies SET name = $2, definition = $3, updated_at = NOW() WHERE id = $1 RETURNING id", old["id"], body.name, d) if old else \
            await conn.fetchval("INSERT INTO policies (project_id, agent_id, name, definition) VALUES ($1,$2,$3,$4) RETURNING id", body.project_id, body.agent_id, body.name, d)
        await p.audit(conn, "policy.updated" if old else "policy.created", "policy", pid, body.project_id, before=old["definition"] if old else None, after=d)
    return {"id": pid, "definition": d}


@router.delete("/policies/{policy_id}", status_code=204, tags=G)
async def delete_policy(policy_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        pl = await owned(conn, p, "policies", policy_id, "policies:write", "Policy")
        await conn.execute("DELETE FROM policies WHERE id = $1", policy_id)
        await p.audit(conn, "policy.deleted", "policy", policy_id, pl["project_id"], before=pl["definition"])


# --- Audit ------------------------------------------------------------------
async def _audit_query(p: Principal, action, result, actor_type, resource_id, since) -> tuple[str, list]:
    args: list = []
    where = "TRUE"
    if "audit:read" not in p.org_wide:
        allowed = p.visible_projects("audit:read")
        if not allowed:
            p.require("audit:read")
        args.append(allowed)
        where = "l.project_id = ANY($1::uuid[])"
    for sql, v in (("l.action ILIKE ?", f"%{action}%" if action else None), ("l.result = ?", result), ("l.actor_type = ?", actor_type), ("l.resource_id = ?", resource_id), ("l.created_at >= ?", since)):
        if v:
            args.append(v)
            where += " AND " + sql.replace("?", f"${len(args)}")
    return f"""SELECT l.id, l.created_at, l.actor_type, l.actor_id, coalesce(u.display_name, a.name, k.name) AS actor, l.action, l.resource_type, l.resource_id, l.result, l.request_id, host(l.ip_address) AS ip,
               l.metadata, l.project_id, pr.name AS project FROM audit_logs l LEFT JOIN users u ON u.id = l.actor_id LEFT JOIN agents a ON a.id = l.actor_id LEFT JOIN api_keys k ON k.id = l.actor_id
               LEFT JOIN projects pr ON pr.id = l.project_id WHERE {where}""", args


@router.get("/audit-logs", tags=G)
async def audit_logs(p: Principal = Auth, action: str | None = None, result: str | None = None, actor_type: str | None = None, resource_id: UUID | None = None, since: datetime | None = None, page: Page = 1, page_size: PageSize = 50):
    sql, args = await _audit_query(p, action, result, actor_type, resource_id, since)
    async with p.tx() as conn:
        return await db.page(conn, sql, args, page, page_size, "created_at DESC")


@router.get("/audit-logs/export", tags=G, summary="Export as CSV")
async def audit_export(p: Principal = Auth, action: str | None = None, result: str | None = None, actor_type: str | None = None, since: datetime | None = None):
    sql, args = await _audit_query(p, action, result, actor_type, None, since)
    async with p.tx() as conn:
        rs = await conn.fetch(sql + " ORDER BY l.created_at DESC LIMIT 50000", *args)
        await p.audit(conn, "audit.exported", "audit_log", None, rows=len(rs))
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow([_t("time"), _t("actor type"), _t("actor"), _t("action"), _t("resource"), _t("resource id"), _t("result"), _t("request id"), "ip", _t("details")])
    for r in rs:
        cells = [r["created_at"].isoformat(), r["actor_type"], r["actor"], r["action"], r["resource_type"], r["resource_id"], r["result"], r["request_id"], r["ip"], db.dumps(r["metadata"])]
        w.writerow(["'" + c if isinstance(c, str) and c[:1] in "=+-@" and c else c for c in cells])  # tabloda formül olarak yorumlanmasın
    return Response("\ufeff" + f.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=ailon-audit.csv"})


# --- Webhook ----------------------------------------------------------------
EVENTS = ["agent.run.created", "agent.run.completed", "agent.run.failed", "agent.deployment.activated", "agent.deployment.failed", "tool.execution.completed", "conversation.message.received", "approval.requested",
          "approval.decided", "workflow.run.state_changed", "knowledge.document.processed", "alert.fired"]


class WebhookCreate(Body):
    project_id: UUID
    url: str
    events: list[str] = Field(min_length=1)
    secret_reference: str


@router.get("/webhooks", tags=WH)
async def hooks(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="w.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"SELECT w.*, (SELECT count(*) FROM webhook_deliveries d WHERE d.endpoint_id = w.id AND d.status = 'delivered') AS delivered, (SELECT count(*) FROM webhook_deliveries d WHERE d.endpoint_id = w.id AND d.status = 'failed') AS failed FROM webhook_endpoints w WHERE {where} ORDER BY w.created_at", *args)
    return {"items": db.rows(rs), "total": len(rs), "event_types": EVENTS}


@router.post("/webhooks", status_code=201, tags=WH)
async def create_hook(body: WebhookCreate, p: Principal = Auth):
    check_endpoint(body.url)
    check_reference(body.secret_reference)
    if bad := [e for e in body.events if e != "*" and e not in EVENTS]:
        raise invalid(_t("Unknown event type."), events=bad)
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "tools:write")
        wid = await conn.fetchval("INSERT INTO webhook_endpoints (project_id, url, events, secret_reference) VALUES ($1,$2,$3,$4) RETURNING id", body.project_id, body.url, body.events, body.secret_reference)
        await p.audit(conn, "webhook.created", "webhook", wid, body.project_id, url=body.url, events=body.events)
    return {"id": wid}


@router.get("/webhooks/{webhook_id}/deliveries", tags=WH)
async def deliveries(webhook_id: UUID, p: Principal = Auth, page: Page = 1, page_size: PageSize = 20):
    async with p.tx() as conn:
        await owned(conn, p, "webhook_endpoints", webhook_id, "read", "Webhook")
        return await db.page(conn, "SELECT id, event_id, event_type, status, attempts, last_error, created_at, delivered_at FROM webhook_deliveries WHERE endpoint_id = $1", [webhook_id], page, page_size, "created_at DESC")


@router.delete("/webhooks/{webhook_id}", status_code=204, tags=WH)
async def delete_hook(webhook_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        w = await owned(conn, p, "webhook_endpoints", webhook_id, "tools:write", "Webhook")
        await conn.execute("DELETE FROM webhook_endpoints WHERE id = $1", webhook_id)
        await p.audit(conn, "webhook.deleted", "webhook", webhook_id, w["project_id"], url=w["url"])


@router.get("/notifications", tags=G)
async def notifications(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id)
    async with p.tx() as conn:
        rs = await conn.fetch(f"SELECT * FROM notifications WHERE {where} ORDER BY created_at DESC LIMIT 30", *args)
        unread = await conn.fetchval(f"SELECT count(*) FROM notifications WHERE {where} AND read_at IS NULL", *args)
    return {"items": db.rows(rs), "unread": unread}


@router.post("/notifications/read", status_code=204, tags=G)
async def read_notifications(project_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        await project_of(conn, p, project_id)
        await conn.execute("UPDATE notifications SET read_at = NOW() WHERE project_id = $1 AND read_at IS NULL", project_id)
