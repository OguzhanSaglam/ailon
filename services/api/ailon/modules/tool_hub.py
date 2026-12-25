"""Tool registry ve manuel çalıştırma."""
from uuid import UUID, uuid4

import asyncpg
import httpx
from fastapi import APIRouter
from pydantic import Field

from ..core import db, schemas
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import AppError, conflict, invalid
from ..core.i18n import t as _t
from ..core.secretstore import check_reference, resolve
from ..runtime.builtin_tools import HANDLERS, ToolContext, ToolFailure
from ..runtime.tools import invoke, mcp_request
from .common import Body
from .model_registry import check_endpoint

router = APIRouter(prefix="/tools", tags=["Tools"])


class ToolCreate(Body):
    project_id: UUID
    definition: dict


class ExecuteBody(Body):
    agent_run_id: UUID
    input: dict
    idempotency_key: str | None = Field(default=None, max_length=255)


class StatusBody(Body):
    status: str = Field(pattern="^(active|disabled)$")


def check_definition(d: dict) -> dict:
    schemas.validate("tool-definition", d)
    schemas.check_schema(d["input_schema"])
    kind, c = d.get("tool_type", "function"), d.get("connection", {})
    if kind == "function" and c.get("handler", d["name"]) not in HANDLERS:
        raise invalid(_t("No registered handler: {}", c.get('handler', d['name'])), handlers=sorted(HANDLERS))
    if kind in ("api", "mcp"):
        if not c.get("url"):
            raise invalid(_t("connection.url is required."))
        check_endpoint(c["url"].replace("{", "").replace("}", ""))
        if "{" in c["url"].split("/", 3)[2]:
            raise invalid(_t("The host name cannot contain a template."))
    if kind in ("database", "code"):
        raise invalid(_t("The '{}' type is not supported in this version. Running code needs a separate sandbox, and database access needs a parameterized API.", kind))
    if any(h.lower() in ("authorization", "x-api-key", "cookie") for h in c.get("headers", {})):
        raise invalid(_t("Do not put credentials in headers; use secret_reference."))
    check_reference(d.get("secret_reference"))
    return d


def to_row(d: dict) -> tuple:
    cfg = {**d["execution"], **({"connection": d["connection"]} if d.get("connection") else {}), **({"impact": d["impact"]} if d.get("impact") else {})}
    return d["name"], d["description"], d.get("tool_type", "function"), d["input_schema"], d.get("output_schema"), cfg, d["permissions"], d.get("approval_required", False), d.get("secret_reference")


async def upsert_tool(conn, project_id: UUID, d: dict) -> UUID:
    return await conn.fetchval("INSERT INTO tools (project_id, name, description, tool_type, input_schema, output_schema, execution_config, permissions, approval_required, secret_reference) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id", project_id, *to_row(d))


@router.get("")
async def tools(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="t.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"""SELECT t.*, s.calls_24h, s.failed_24h, s.denied_24h, s.avg_ms, (SELECT count(*) FROM agent_tools a WHERE a.tool_id = t.id) AS agents FROM tools t
                                  LEFT JOIN LATERAL (SELECT count(*) AS calls_24h, count(*) FILTER (WHERE status IN ('failed','timed_out')) AS failed_24h, count(*) FILTER (WHERE status = 'denied') AS denied_24h,
                                       round(avg(duration_ms))::int AS avg_ms FROM tool_executions e WHERE e.tool_id = t.id AND e.created_at > NOW() - interval '24 hours') s ON TRUE
                                  WHERE {where} ORDER BY t.name""", *args)
    return {"items": db.rows(rs), "total": len(rs), "handlers": sorted(HANDLERS)}


@router.post("", status_code=201)
async def create_tool(body: ToolCreate, p: Principal = Auth):
    d = check_definition(body.definition)
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "tools:write")
        try:
            async with conn.transaction():
                tid = await upsert_tool(conn, body.project_id, d)
        except asyncpg.UniqueViolationError as e:
            raise conflict(_t("A tool with this name already exists.")) from e
        await p.audit(conn, "tool.created", "tool", tid, body.project_id, name=d["name"], tool_type=d.get("tool_type", "function"))
    return {"id": tid, "name": d["name"]}


@router.put("/{tool_id}")
async def update_tool(tool_id: UUID, body: ToolCreate, p: Principal = Auth):
    d = check_definition(body.definition)
    async with p.tx() as conn:
        t = await owned(conn, p, "tools", tool_id, "tools:write", "Tool")
        if t["name"] != d["name"]:
            raise invalid(_t("A tool cannot be renamed; agent definitions depend on its name."))
        # Onay zorunluluğunu kaldırmak politika yetkisi ister
        if t["approval_required"] and not d.get("approval_required", False):
            p.require("policies:write", t["project_id"])
        await conn.execute("UPDATE tools SET name=$2, description=$3, tool_type=$4, input_schema=$5, output_schema=$6, execution_config=$7, permissions=$8, approval_required=$9, secret_reference=$10 WHERE id=$1", tool_id, *to_row(d))
        await p.audit(conn, "tool.updated", "tool", tool_id, t["project_id"], name=d["name"])
    return {"id": tool_id}


@router.patch("/{tool_id}")
async def tool_status(tool_id: UUID, body: StatusBody, p: Principal = Auth):
    async with p.tx() as conn:
        t = await owned(conn, p, "tools", tool_id, "tools:write", "Tool")
        await conn.execute("UPDATE tools SET status = $2 WHERE id = $1", tool_id, body.status)
        await p.audit(conn, f"tool.{body.status}", "tool", tool_id, t["project_id"], name=t["name"])
    return {"id": tool_id, "status": body.status}


@router.post("/{tool_id}/execute", summary="Execute a tool; goes through the same policy pipeline and opens an approval for critical actions")
async def execute(tool_id: UUID, body: ExecuteBody, p: Principal = Auth):
    async with p.tx() as conn:
        t = await owned(conn, p, "tools", tool_id, "tools:execute", "Tool")
        run = await owned(conn, p, "agent_runs", body.agent_run_id, "tools:execute", "Run")
        if run["project_id"] != t["project_id"]:
            raise AppError("TENANT_ACCESS_DENIED", _t("The run and the tool must be in the same project."), 403)
        d = await conn.fetchval("SELECT definition FROM agent_versions WHERE id = $1", run["agent_version_id"])
    ctx = ToolContext(org_id=p.org_id, project_id=t["project_id"], agent_id=run["agent_id"], run_id=run["id"], conversation_id=run["conversation_id"], user_id=p.user_id,
                      allowlist=d.get("tools", []), agent_policy=d.get("policy", {}), knowledge_bases=[UUID(k) for k in d.get("knowledge_bases", [])])
    out = await invoke(ctx, t["name"], body.input, f"manual:{body.idempotency_key or uuid4()}")
    if out.status == "waiting_approval":
        raise AppError("APPROVAL_REQUIRED", _t("The action is waiting for human approval."), 202, {"approval_id": str(out.approval_id), "execution_id": str(out.execution_id)})
    if out.status != "completed":
        raise AppError(out.code, out.message, {"denied": 403, "timed_out": 504}.get(out.status, 502) if out.code != "RATE_LIMIT_EXCEEDED" else 429, {"execution_id": str(out.execution_id or "")})
    return {"execution_id": out.execution_id, "status": out.status, "output": out.output}


class McpDiscover(Body):
    project_id: UUID
    url: str
    secret_reference: str | None = None


@router.post("/mcp/discover", summary="List the tools on an MCP server")
async def discover(body: McpDiscover, p: Principal = Auth):
    check_reference(body.secret_reference)
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "tools:write")
        token = await resolve(conn, p.org_id, body.secret_reference)
    try:
        r = await mcp_request(body.url, "tools/list", {}, allow_external=p.can("policies:write", body.project_id), token=token)
    except ToolFailure as e:
        raise AppError("TOOL_EXECUTION_FAILED", str(e), 502) from e
    except (httpx.HTTPError, ValueError) as e:
        raise AppError("TOOL_EXECUTION_FAILED", _t("The MCP server could not be reached or gave an unreadable answer."), 502) from e
    return {"tools": [{"name": t["name"], "description": t.get("description", ""), "input_schema": t.get("inputSchema", {"type": "object"})} for t in r.get("tools", [])]}
