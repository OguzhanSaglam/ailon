"""Model sağlayıcıları ve katalog."""
import ipaddress
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import asyncpg
from fastapi import APIRouter
from pydantic import Field

from ..core import db
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import conflict, invalid
from ..core.i18n import t as _t
from ..core.secretstore import check_reference
from ..runtime.models import check_health
from .common import Body

router = APIRouter(prefix="/models", tags=["Models"])


def check_endpoint(url: str) -> str:
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username:
        raise invalid(_t("The endpoint must look like http(s)://...; provide credentials through secret_reference."))
    try:
        if ipaddress.ip_address(u.hostname).is_link_local:
            raise invalid(_t("Link-local addresses cannot be used."))
    except ValueError:
        pass
    return url


class ModelEntry(Body):
    model_name: str = Field(min_length=1, max_length=255)
    context_limit: int | None = None
    input_per_1k: float | None = Field(default=None, ge=0)
    output_per_1k: float | None = Field(default=None, ge=0)
    capabilities: dict = {}


class ProviderCreate(Body):
    project_id: UUID
    name: str = Field(min_length=1, max_length=255)
    provider_type: Literal["openai_compatible", "vllm", "ollama", "llama_cpp", "custom"]
    endpoint: str
    secret_reference: str | None = None
    external: bool = False
    internal_cost_per_1k: float | None = Field(default=None, ge=0)
    models: list[ModelEntry] = []


class ProviderPatch(Body):
    name: str | None = None
    endpoint: str | None = None
    secret_reference: str | None = None
    status: Literal["active", "disabled"] | None = None
    internal_cost_per_1k: float | None = Field(default=None, ge=0)


@router.get("/providers")
async def providers(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="p.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"""SELECT p.*, coalesce((SELECT jsonb_agg(jsonb_build_object('id', c.id, 'model_name', c.model_name, 'context_limit', c.context_limit, 'pricing', c.pricing_config, 'status', c.status) ORDER BY c.model_name)
                                  FROM model_catalog c WHERE c.provider_id = p.id), '[]') AS models,
                                  (SELECT count(*) FROM usage_events u WHERE u.provider_id = p.id AND u.created_at > NOW() - interval '24 hours') AS calls_24h
                                  FROM model_providers p WHERE {where} ORDER BY p.created_at""", *args)
    return {"items": db.rows(rs), "total": len(rs)}


async def _models(conn, pid: UUID, entries: list[ModelEntry]) -> None:
    for m in entries:
        price = {k: getattr(m, k) for k in ("input_per_1k", "output_per_1k") if getattr(m, k) is not None}
        await conn.execute("INSERT INTO model_catalog (provider_id, model_name, capabilities, context_limit, pricing_config) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (provider_id, model_name) DO UPDATE SET context_limit = excluded.context_limit, pricing_config = excluded.pricing_config, capabilities = excluded.capabilities",
                           pid, m.model_name, m.capabilities, m.context_limit, price)


@router.post("/providers", status_code=201)
async def add_provider(body: ProviderCreate, p: Principal = Auth):
    check_endpoint(body.endpoint)
    check_reference(body.secret_reference)
    cfg: dict = {"external": body.external}
    if body.internal_cost_per_1k is not None:
        cfg["internal_cost_per_1k"] = body.internal_cost_per_1k
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "tools:write")
        pid = await conn.fetchval("INSERT INTO model_providers (project_id, name, provider_type, endpoint, secret_reference, config) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id",
                                  body.project_id, body.name, body.provider_type, body.endpoint, body.secret_reference, cfg)
        await _models(conn, pid, body.models)
        await p.audit(conn, "model_provider.created", "model_provider", pid, body.project_id, name=body.name, endpoint=body.endpoint)
    health = await check_health(p.org_id, body.project_id, pid)
    if not body.models and health["models"]:
        async with p.tx(body.project_id) as conn:
            await _models(conn, pid, [ModelEntry(model_name=m) for m in health["models"][:50]])
    return {"id": pid, "name": body.name, "health": health}


@router.patch("/providers/{provider_id}")
async def patch_provider(provider_id: UUID, body: ProviderPatch, p: Principal = Auth):
    v = body.model_dump(exclude_unset=True)
    if v.get("endpoint"):
        check_endpoint(v["endpoint"])
    check_reference(v.get("secret_reference"))
    async with p.tx() as conn:
        r = await owned(conn, p, "model_providers", provider_id, "tools:write", "Model provider")
        if "internal_cost_per_1k" in v:
            v["config"] = {**r["config"], "internal_cost_per_1k": v.pop("internal_cost_per_1k")}
        await db.patch(conn, "model_providers", provider_id, v)
        await p.audit(conn, "model_provider.updated", "model_provider", provider_id, r["project_id"], fields=list(v))
    return {"id": provider_id}


@router.post("/providers/{provider_id}/models", status_code=201)
async def add_model(provider_id: UUID, body: ModelEntry, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "model_providers", provider_id, "tools:write", "Model provider")
        await _models(conn, provider_id, [body])
    return {"model_name": body.model_name}


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "model_providers", provider_id, "tools:write", "Model provider")
        used = await conn.fetch("SELECT DISTINCT a.name FROM agents a JOIN agent_versions v ON v.id = a.active_version_id WHERE a.project_id = $1 AND a.status <> 'archived' AND v.definition->'model'->>'provider_id' = $2", r["project_id"], str(provider_id))
        if used:
            raise conflict(_t("Published agents are using this provider."), agents=[u["name"] for u in used])
        try:
            await conn.execute("DELETE FROM model_providers WHERE id = $1", provider_id)
        except asyncpg.ForeignKeyViolationError as e:
            raise conflict(_t("This provider is in use.")) from e
        await p.audit(conn, "model_provider.deleted", "model_provider", provider_id, r["project_id"], name=r["name"])


@router.get("/providers/{provider_id}/health")
async def health(provider_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        r = await owned(conn, p, "model_providers", provider_id, "read", "Model provider")
    return await check_health(p.org_id, r["project_id"], provider_id)
