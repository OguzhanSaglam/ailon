"""Agent tanımı, değişmez sürümler, şablonlar, import/export, deployment."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from ..core import db, schemas
from ..core.audit import enqueue
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import AppError, conflict, invalid, not_found
from ..core.i18n import t as _t
from ..runtime.tools import nudge
from .common import Body, Page, PageSize
from .templates import TEMPLATES, localized

router = APIRouter()
A, D = ["Agents"], ["Deployments"]


class Fallback(Body):
    provider_id: UUID | None = None
    model_id: str


class ModelCfg(Body):
    provider_id: UUID
    model_id: str = Field(min_length=1)
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_output_tokens: int = Field(default=2048, ge=1, le=200_000)
    fallback_model_id: str | None = None
    fallback: Fallback | None = None


class Limits(Body):
    max_execution_seconds: int = Field(default=60, ge=1, le=3600)
    max_tool_calls: int = Field(default=10, ge=0, le=100)
    max_concurrent_runs: int | None = Field(default=None, ge=1)


class Memory(Body):
    enabled: bool = False
    profile: str | None = None
    types: list[Literal["working", "episodic", "semantic", "procedural", "temporal", "entity", "shared"]] | None = None


class AgentPolicy(Body):
    external_network: bool = False
    human_approval_for: list[str] = []
    pii_redaction: bool = True


class AgentFields(Body):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    agent_type: Literal["conversational", "task", "workflow", "multi_agent"] | None = None
    role: str | None = None
    instructions: str | None = Field(default=None, min_length=1, max_length=50_000)
    model_cfg: ModelCfg | None = Field(default=None, alias="model_config")
    limits: Limits | None = None
    memory: Memory | None = None
    tools: list[str] | None = None
    knowledge_bases: list[UUID] | None = None
    policy: AgentPolicy | None = None


class AgentCreate(AgentFields):
    template_id: str | None = None


class DeploymentCreate(Body):
    version: int = Field(ge=1)
    environment: Literal["dev", "staging", "production"]
    deployment_strategy: Literal["rolling", "blue_green", "canary"] = "rolling"
    replicas: int = Field(default=1, ge=1, le=100)
    canary_percent: int = Field(default=10, ge=1, le=99)


class CloneBody(Body):
    name: str | None = None


class StatusBody(Body):
    status: Literal["active", "paused"]


def merge(base: dict, f: AgentFields) -> dict:
    d = dict(base)
    v = f.model_dump(exclude_unset=True, mode="json", exclude={"template_id"})
    m = v.pop("model_cfg", None)
    for k, x in v.items():
        if x is None:
            d.pop(k, None)
        else:
            d[k] = {a: b for a, b in x.items() if b is not None} if isinstance(x, dict) else x
    if m:
        full = f.model_cfg.model_dump(mode="json")
        fb = full["fallback"] or ({"provider_id": full["provider_id"], "model_id": full["fallback_model_id"]} if full["fallback_model_id"] else None)
        d["model"] = {k: full[k] for k in ("provider_id", "model_id", "temperature", "max_output_tokens")}
        if fb:
            d["model"]["fallback"] = {"provider_id": fb.get("provider_id") or full["provider_id"], "model_id": fb["model_id"]}
    d.setdefault("agent_type", "conversational")
    d.setdefault("limits", {"max_execution_seconds": 60, "max_tool_calls": 10})
    return d


async def check_refs(conn, project_id: UUID, d: dict) -> None:
    """Tanımdaki provider, tool ve bilgi tabanı aynı projede mi?"""
    m = d["model"]
    for pid in {m["provider_id"], m.get("fallback", {}).get("provider_id", m["provider_id"])}:
        if not await conn.fetchval("SELECT 1 FROM model_providers WHERE id = $1 AND project_id = $2", UUID(str(pid)), project_id):
            raise invalid(_t("The model provider was not found in this project."), provider_id=str(pid))
    names = d.get("tools", [])
    have = {r["name"] for r in await conn.fetch("SELECT name FROM tools WHERE project_id = $1 AND name = ANY($2::text[])", project_id, names)}
    if missing := [n for n in names if n not in have]:
        raise invalid(_t("Tool not found: {}", ', '.join(missing)), tools=missing)
    kbs = [UUID(str(k)) for k in d.get("knowledge_bases", [])]
    if await conn.fetchval("SELECT count(*) FROM knowledge_bases WHERE project_id = $1 AND id = ANY($2::uuid[])", project_id, kbs) != len(set(kbs)):
        raise invalid(_t("The knowledge base was not found in this project."))


async def add_version(conn, p: Principal, agent: dict, d: dict) -> tuple[dict, bool]:
    schemas.validate("agent-definition", d)
    await check_refs(conn, agent["project_id"], d)
    digest = schemas.checksum(d)
    await conn.execute("SELECT 1 FROM agents WHERE id = $1 FOR UPDATE", agent["id"])
    if same := await conn.fetchrow("SELECT id, version_number, checksum, created_at FROM agent_versions WHERE agent_id = $1 AND checksum = $2", agent["id"], digest):
        return dict(same), False
    v = await conn.fetchrow(
        """INSERT INTO agent_versions (agent_id, version_number, instructions, model_config, memory_config, tool_config, knowledge_config, limits, definition, checksum, created_by)
           VALUES ($1, (SELECT coalesce(max(version_number),0)+1 FROM agent_versions WHERE agent_id = $1), $2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id, version_number, checksum, created_at""",
        agent["id"], d["instructions"], d["model"], d.get("memory", {}), d.get("tools", []), d.get("knowledge_bases", []), d["limits"], d, digest, p.user_id)
    await conn.execute("UPDATE agents SET name = $2, description = $3, agent_type = $4 WHERE id = $1", agent["id"], d["name"], d.get("description"), d["agent_type"])
    await conn.execute("DELETE FROM agent_tools WHERE agent_id = $1", agent["id"])
    await conn.execute("INSERT INTO agent_tools SELECT $1, id FROM tools WHERE project_id = $2 AND name = ANY($3::text[])", agent["id"], agent["project_id"], d.get("tools", []))
    await conn.execute("DELETE FROM agent_knowledge_bases WHERE agent_id = $1", agent["id"])
    await conn.execute("INSERT INTO agent_knowledge_bases SELECT $1, id FROM knowledge_bases WHERE project_id = $2 AND id = ANY($3::uuid[])", agent["id"], agent["project_id"],
                       [UUID(str(k)) for k in d.get("knowledge_bases", [])])
    await p.audit(conn, "agent.version_created", "agent", agent["id"], agent["project_id"], version=v["version_number"], checksum=digest)
    return dict(v), True


async def view(conn, agent_id: UUID) -> dict:
    a = await conn.fetchrow("""SELECT a.*, v.version_number AS version, v.id AS latest_version_id, v.definition, v.checksum, av.version_number AS active_version FROM agents a
                               JOIN LATERAL (SELECT * FROM agent_versions WHERE agent_id = a.id ORDER BY version_number DESC LIMIT 1) v ON TRUE
                               LEFT JOIN agent_versions av ON av.id = a.active_version_id WHERE a.id = $1""", agent_id)
    return dict(a)


async def create(conn, p: Principal, project_id: UUID, d: dict) -> dict:
    a = await conn.fetchrow("INSERT INTO agents (project_id, organization_id, name, description, agent_type, created_by) VALUES ($1,$2,$3,$4,$5,$6) RETURNING *",
                            project_id, p.org_id, d["name"], d.get("description"), d["agent_type"], p.user_id)
    await add_version(conn, p, dict(a), d)
    await p.audit(conn, "agent.created", "agent", a["id"], project_id, name=d["name"])
    return await view(conn, a["id"])


@router.get("/agent-templates", tags=A)
async def templates(_: Principal = Auth):
    return {"items": [{"id": k, **v} for k, v in localized().items()]}


@router.post("/projects/{project_id}/agents", status_code=201, tags=A, summary="Create an agent")
async def create_agent(project_id: UUID, body: AgentCreate, p: Principal = Auth):
    async with p.tx(project_id) as conn:
        await project_of(conn, p, project_id, "agents:write")
        base: dict = {}
        if body.template_id:
            if body.template_id not in TEMPLATES:
                raise not_found("Template")
            t = localized()[body.template_id]
            have = {r["name"] for r in await conn.fetch("SELECT name FROM tools WHERE project_id = $1", project_id)}
            base = {**t["definition"], "tools": [x for x in t["definition"]["tools"] if x in have]}
        d = merge(base, body)
        for need, label in (("name", "Name"), ("instructions", "Instructions"), ("model", "Model")):
            if not d.get(need):
                raise invalid(_t("{} is required.", _t(label)), field=need)
        return await create(conn, p, project_id, d)


@router.get("/agents", tags=A)
async def list_agents(p: Principal = Auth, project_id: UUID | None = None, status: str | None = None, q: str | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, col="a.project_id")
    if status:
        args.append(status)
        where += f" AND a.status = ${len(args)}"
    else:
        where += " AND a.status <> 'archived'"
    if q:
        args.append(f"%{q}%")
        where += f" AND (a.name ILIKE ${len(args)} OR a.description ILIKE ${len(args)})"
    async with p.tx(project_id) as conn:
        return await db.page(conn, f"""SELECT a.id, a.project_id, a.name, a.description, a.agent_type, a.status, a.active_version_id, a.created_at, a.updated_at, av.version_number AS active_version,
            (SELECT max(version_number) FROM agent_versions v WHERE v.agent_id = a.id) AS version,
            (SELECT v.definition->'model'->>'model_id' FROM agent_versions v WHERE v.agent_id = a.id ORDER BY version_number DESC LIMIT 1) AS model_id, s.runs_24h, s.failed_24h, s.last_run_at
            FROM agents a LEFT JOIN agent_versions av ON av.id = a.active_version_id
            LEFT JOIN LATERAL (SELECT count(*) FILTER (WHERE created_at > NOW() - interval '24 hours') AS runs_24h,
                 count(*) FILTER (WHERE created_at > NOW() - interval '24 hours' AND status IN ('failed','timed_out')) AS failed_24h, max(created_at) AS last_run_at FROM agent_runs r WHERE r.agent_id = a.id) s ON TRUE
            WHERE {where}""", args, page, page_size, "updated_at DESC")


@router.get("/agents/{agent_id}", tags=A)
async def get_agent(agent_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "read", "Agent", "AGENT_NOT_FOUND")
        out = await view(conn, agent_id)
        out["deployments"] = db.rows(await conn.fetch("SELECT d.*, v.version_number AS version FROM deployments d JOIN agent_versions v ON v.id = d.agent_version_id WHERE d.agent_id = $1 ORDER BY d.created_at DESC LIMIT 20", agent_id))
        out["channels"] = db.rows(await conn.fetch("SELECT id, name, channel_type, status FROM channels WHERE agent_id = $1", agent_id))
        out["policy"] = db.row(await conn.fetchrow("SELECT id, name, definition FROM policies WHERE project_id = $1 AND status = 'active' AND (agent_id = $2 OR agent_id IS NULL) ORDER BY agent_id NULLS LAST LIMIT 1", a["project_id"], agent_id))
    return out


@router.patch("/agents/{agent_id}", tags=A, summary="Update an agent; creates a new version")
async def patch_agent(agent_id: UUID, body: AgentFields, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "agents:write", "Agent", "AGENT_NOT_FOUND")
        if a["status"] == "archived":
            raise conflict(_t("An archived agent cannot be changed."))
        cur = await view(conn, agent_id)
        v, created = await add_version(conn, p, a, merge(cur["definition"], body))
        return {**await view(conn, agent_id), "version_created": created, "saved_version": v["version_number"]}


@router.post("/agents/{agent_id}/versions", status_code=201, tags=A)
async def new_version(agent_id: UUID, body: AgentFields, p: Principal = Auth):
    return await patch_agent(agent_id, body, p)


@router.get("/agents/{agent_id}/versions", tags=A)
async def versions(agent_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "agents", agent_id, "read", "Agent", "AGENT_NOT_FOUND")
        rs = await conn.fetch("""SELECT v.id, v.version_number, v.checksum, v.definition, v.created_at, u.display_name AS created_by,
                                 (SELECT e.metrics FROM evaluations e WHERE e.agent_version_id = v.id AND e.status = 'completed' ORDER BY e.completed_at DESC LIMIT 1) AS evaluation,
                                 ARRAY(SELECT DISTINCT d.environment FROM deployments d WHERE d.agent_version_id = v.id AND d.status = 'active') AS live_in
                                 FROM agent_versions v LEFT JOIN users u ON u.id = v.created_by WHERE v.agent_id = $1 ORDER BY version_number DESC""", agent_id)
    return {"items": db.rows(rs), "total": len(rs)}


@router.delete("/agents/{agent_id}", status_code=204, tags=A)
async def archive_agent(agent_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "agents:write", "Agent", "AGENT_NOT_FOUND")
        await conn.execute("UPDATE agents SET status = 'archived' WHERE id = $1", agent_id)
        await conn.execute("UPDATE deployments SET status = 'disabled' WHERE agent_id = $1 AND status = 'active'", agent_id)
        await p.audit(conn, "agent.archived", "agent", agent_id, a["project_id"])


@router.post("/agents/{agent_id}/status", tags=A, summary="Pause or resume a published agent")
async def set_status(agent_id: UUID, body: StatusBody, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "agents:deploy", "Agent", "AGENT_NOT_FOUND")
        if body.status == "active" and not a["active_version_id"]:
            raise AppError("AGENT_NOT_DEPLOYED", _t("Publish a version first."), 409)
        await conn.execute("UPDATE agents SET status = $2 WHERE id = $1", agent_id, body.status)
        await p.audit(conn, f"agent.{'paused' if body.status == 'paused' else 'resumed'}", "agent", agent_id, a["project_id"])
    return {"id": agent_id, "status": body.status}


@router.post("/agents/{agent_id}/clone", status_code=201, tags=A)
async def clone(agent_id: UUID, body: CloneBody | None = None, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "agents:write", "Agent", "AGENT_NOT_FOUND")
        d = {**(await view(conn, agent_id))["definition"]}
        d["name"] = (body.name if body and body.name else _t("{} (copy)", d['name']))[:255]
        return await create(conn, p, a["project_id"], d)


@router.get("/agents/{agent_id}/export", tags=A)
async def export(agent_id: UUID, version: int | None = None, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "agents", agent_id, "read", "Agent", "AGENT_NOT_FOUND")
        v = await conn.fetchrow("SELECT definition, checksum, version_number FROM agent_versions WHERE agent_id = $1 AND ($2::int IS NULL OR version_number = $2) ORDER BY version_number DESC LIMIT 1", agent_id, version)
        if not v:
            raise not_found("Version")
        kbs = {str(r["id"]): r["name"] for r in await conn.fetch("SELECT id, name FROM knowledge_bases WHERE id = ANY($1::uuid[])", [UUID(k) for k in v["definition"].get("knowledge_bases", [])])}
    return {"kind": "ailon.agent/v1", "version": v["version_number"], "checksum": v["checksum"], "definition": v["definition"], "references": {"knowledge_bases": kbs}}


class ImportBody(Body):
    kind: Literal["ailon.agent/v1"] = "ailon.agent/v1"
    version: int | None = None
    checksum: str | None = None
    definition: dict
    references: dict = {}
    provider_id: UUID | None = None


@router.post("/projects/{project_id}/agents/import", status_code=201, tags=A, summary="Import an exported definition; provider and knowledge bases are mapped to this project")
async def import_agent(project_id: UUID, body: ImportBody, p: Principal = Auth):
    if body.checksum and schemas.checksum(body.definition) != body.checksum:
        raise invalid(_t("The checksum does not match; the file has been changed."))
    schemas.validate("agent-definition", body.definition)
    async with p.tx(project_id) as conn:
        await project_of(conn, p, project_id, "agents:write")
        d = {**body.definition, "model": dict(body.definition["model"])}
        known = await conn.fetchval("SELECT 1 FROM model_providers WHERE project_id = $1 AND id::text = $2", project_id, d["model"]["provider_id"])
        if not known:
            pid = body.provider_id or await conn.fetchval("SELECT id FROM model_providers WHERE project_id = $1 ORDER BY created_at LIMIT 1", project_id)
            if not pid:
                raise invalid(_t("This project has no model provider."))
            d["model"]["provider_id"] = str(pid)
            d["model"].pop("fallback", None)
        names = list(body.references.get("knowledge_bases", {}).values())
        if d.get("knowledge_bases"):
            d["knowledge_bases"] = [str(r["id"]) for r in await conn.fetch("SELECT id FROM knowledge_bases WHERE project_id = $1 AND (id::text = ANY($2::text[]) OR name = ANY($3::text[]))", project_id, d["knowledge_bases"], names)]
        return await create(conn, p, project_id, d)


# --- Deployment -------------------------------------------------------------
async def _deploy(conn, p: Principal, agent: dict, version_id: UUID, env: str, strategy: str, replicas: int, cfg: dict) -> dict:
    did = await conn.fetchval("INSERT INTO deployments (project_id, agent_id, agent_version_id, environment, strategy, replicas, runtime_config, deployed_by) VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id",
                              agent["project_id"], agent["id"], version_id, env, strategy, replicas, cfg, p.user_id)
    await enqueue(conn, org_id=p.org_id, project_id=agent["project_id"], kind="deployment", ref_id=did, concurrency_key=f"deploy:{agent['id']}", priority=3)
    return {"deployment_id": did, "status": "pending", "environment": env}


@router.post("/agents/{agent_id}/deployments", status_code=202, tags=D, summary="Publish an agent (asynchronous)")
async def deploy(agent_id: UUID, body: DeploymentCreate, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", agent_id, "agents:deploy", "Agent", "AGENT_NOT_FOUND")
        if a["status"] == "archived":
            raise conflict(_t("An archived agent cannot be published."))
        v = await conn.fetchval("SELECT id FROM agent_versions WHERE agent_id = $1 AND version_number = $2", agent_id, body.version)
        if not v:
            raise not_found("Version")
        out = await _deploy(conn, p, a, v, body.environment, body.deployment_strategy, body.replicas, {"canary_percent": body.canary_percent} if body.deployment_strategy == "canary" else {})
        await p.audit(conn, "deployment.requested", "deployment", out["deployment_id"], a["project_id"], version=body.version, environment=body.environment)
    await nudge("deployment")
    return out


@router.get("/deployments", tags=D)
async def deployments(p: Principal = Auth, project_id: UUID | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, col="d.project_id")
    async with p.tx() as conn:
        return await db.page(conn, f"SELECT d.*, a.name AS agent, v.version_number AS version FROM deployments d JOIN agents a ON a.id = d.agent_id JOIN agent_versions v ON v.id = d.agent_version_id WHERE {where}", args, page, page_size, "created_at DESC")


@router.get("/deployments/{deployment_id}", tags=D)
async def deployment(deployment_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        return await owned(conn, p, "deployments", deployment_id, "read", "Deployment")


@router.post("/deployments/{deployment_id}/rollback", status_code=202, tags=D, summary="Roll back to the version before this deployment")
async def rollback(deployment_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        d = await owned(conn, p, "deployments", deployment_id, "agents:deploy", "Deployment")
        if d["status"] != "active":
            raise conflict(_t("Only an active deployment can be rolled back."))
        prev = await conn.fetchrow("""SELECT agent_version_id FROM deployments WHERE agent_id = $1 AND environment = $2 AND id <> $3 AND status IN ('disabled','active')
                                      AND agent_version_id <> $4 AND deployed_at IS NOT NULL AND deployed_at < $5 ORDER BY deployed_at DESC LIMIT 1""",
                                   d["agent_id"], d["environment"], deployment_id, d["agent_version_id"], d["deployed_at"])
        if not prev:
            raise conflict(_t("There is no earlier version to roll back to."))
        a = await owned(conn, p, "agents", d["agent_id"], "agents:deploy", "Agent")
        out = await _deploy(conn, p, a, prev["agent_version_id"], d["environment"], "rolling", d["replicas"], {"rollback_of": str(deployment_id)})
        await p.audit(conn, "deployment.rollback", "deployment", deployment_id, a["project_id"])
    await nudge("deployment")
    return out
