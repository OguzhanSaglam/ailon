"""Organizasyon ve proje."""
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter
from pydantic import Field

from ..core import db, i18n
from ..core.auth import Auth, Principal, project_of, scope_sql
from ..core.errors import conflict, denied, invalid
from ..core.i18n import t as _t
from ..runtime.builtin_tools import CORE_TOOLS
from .common import SLUG, Body
from .tool_hub import upsert_tool

router = APIRouter(tags=["Organizations", "Projects"])

DEFAULT_ALERTS = [("High agent error rate", "error_rate", 20, 15, "critical"), ("Model provider is not responding", "model_down", 1, 5, "critical"),
                  ("Queue is building up", "queue_depth", 100, 5, "warning"), ("Approval has been waiting a long time", "approval_age", 60, 60, "warning"),
                  ("High tool error rate", "tool_error_rate", 25, 15, "warning")]


class OrgCreate(Body):
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(pattern=SLUG)
    settings: dict = {}


class OrgPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    language: Literal["en", "tr"] | None = Field(default=None, description="Language of agent platform messages, alerts and notifications")


class ProjectCreate(Body):
    organization_id: UUID | None = None
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(pattern=SLUG)
    description: str | None = None


class ProjectSettings(Body):
    allow_external_models: bool | None = None
    allow_external_webhooks: bool | None = None
    min_eval_pass_rate: float | None = Field(default=None, ge=0, le=1)


class ProjectPatch(Body):
    name: str | None = None
    description: str | None = None
    status: str | None = Field(default=None, pattern="^(active|archived)$")
    settings: ProjectSettings | None = None


@router.get("/organizations")
async def organizations(p: Principal = Auth):
    if p.can("system:manage"):
        async with db.system() as conn:
            items = db.rows(await conn.fetch("SELECT * FROM fn_list_organizations()"))
    else:
        async with p.tx() as conn:
            items = db.rows(await conn.fetch("SELECT id, name, slug, status, settings, created_at FROM organizations"))
    return {"items": items, "total": len(items), "page": 1, "page_size": 100}


@router.post("/organizations", status_code=201)
async def create_organization(body: OrgCreate, p: Principal = Auth):
    p.require("system:manage")
    async with p.tx() as conn:
        try:
            async with conn.transaction():
                oid = await conn.fetchval("SELECT fn_create_organization($1,$2,$3)", body.name, body.slug, {"language": i18n.language(), **body.settings})
        except asyncpg.UniqueViolationError as e:
            raise conflict(_t("This short name is already in use.")) from e
        await p.audit(conn, "organization.created", "organization", oid, slug=body.slug)
    return {"id": oid, "name": body.name, "slug": body.slug, "status": "active"}


@router.patch("/organizations/current")
async def patch_organization(body: OrgPatch, p: Principal = Auth):
    p.require("policies:write")
    async with p.tx() as conn:
        if body.name:
            await conn.execute("UPDATE organizations SET name = $2 WHERE id = $1", p.org_id, body.name)
        if "retention_days" in body.model_fields_set:
            await conn.execute("UPDATE organizations SET settings = settings || $2 WHERE id = $1", p.org_id, {"retention_days": body.retention_days})
        if body.language:
            await conn.execute("UPDATE organizations SET settings = settings || $2 WHERE id = $1", p.org_id, {"language": body.language})
            i18n.forget_org(p.org_id)
        await p.audit(conn, "organization.updated", "organization", p.org_id, **body.model_dump(exclude_unset=True))
        return db.row(await conn.fetchrow("SELECT id, name, slug, settings FROM organizations"))


@router.get("/projects")
async def projects(p: Principal = Auth):
    args: list = []
    where = scope_sql(p, args, None, col="p.id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"""SELECT p.*, (SELECT count(*) FROM agents a WHERE a.project_id = p.id AND a.status <> 'archived') AS agents,
                                  (SELECT count(*) FROM workflows w WHERE w.project_id = p.id AND w.status <> 'archived') AS workflows,
                                  (SELECT count(*) FROM agent_runs r WHERE r.project_id = p.id AND r.created_at > NOW() - interval '7 days') AS runs_7d
                                  FROM projects p WHERE {where} ORDER BY p.created_at""", *args)
    return {"items": db.rows(rs), "total": len(rs), "page": 1, "page_size": 100}


@router.post("/projects", status_code=201)
async def create_project(body: ProjectCreate, p: Principal = Auth):
    p.require("projects:create")
    if body.organization_id and body.organization_id != p.org_id:
        raise denied(_t("You cannot create a project in another organization."))
    async with p.tx() as conn:
        try:
            r = await conn.fetchrow("INSERT INTO projects (organization_id, name, slug, description) VALUES ($1,$2,$3,$4) RETURNING *", p.org_id, body.name, body.slug, body.description)
        except asyncpg.UniqueViolationError as e:
            raise conflict(_t("This short name is already in use.")) from e
        await conn.executemany("INSERT INTO alert_rules (project_id, name, metric, threshold, window_minutes, severity) VALUES ($1,$2,$3,$4,$5,$6)", [(r["id"], _t(name), *rest) for name, *rest in DEFAULT_ALERTS])
        for d in CORE_TOOLS:
            await upsert_tool(conn, r["id"], {**d, "description": _t(d["description"])})
        await p.audit(conn, "project.created", "project", r["id"], r["id"], slug=body.slug)
    return dict(r)


@router.patch("/projects/{project_id}")
async def patch_project(project_id: UUID, body: ProjectPatch, p: Principal = Auth):
    async with p.tx(project_id) as conn:
        await project_of(conn, p, project_id, "projects:create")
        v = body.model_dump(exclude_unset=True)
        if (st := v.pop("settings", None)) is not None:
            p.require("policies:write", project_id)
            await conn.execute("UPDATE projects SET settings = settings || $2 WHERE id = $1", project_id, st)
        if v.get("name") == "":
            raise invalid(_t("The name cannot be empty."))
        await db.patch(conn, "projects", project_id, v)
        await p.audit(conn, "project.updated", "project", project_id, project_id, **body.model_dump(exclude_unset=True))
        return db.row(await conn.fetchrow("SELECT * FROM projects WHERE id = $1", project_id))
