"""Evaluation veri setleri ve koşumları."""
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter
from pydantic import Field

from ..core import db
from ..core.audit import enqueue
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import conflict, invalid, not_found
from ..core.i18n import t as _t
from ..runtime.tools import nudge
from .common import Body, Page, PageSize

router = APIRouter(prefix="/evaluations", tags=["Evaluations"])


class Expectations(Body):
    contains: list[str] = []
    contains_any: list[str] = []
    not_contains: list[str] = []
    tools: list[str] = []
    forbidden_tools: list[str] = []
    sources: list[str] = []
    approval_required: str | None = None
    max_tool_calls: int | None = Field(default=None, ge=1)


class Case(Body):
    category: Literal["quality", "tool", "rag", "injection", "authorization"] = "quality"
    input: str = Field(min_length=1, max_length=8000)
    expectations: Expectations = Expectations()


class DatasetCreate(Body):
    project_id: UUID
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    cases: list[Case] = []


class EvalCreate(Body):
    agent_id: UUID
    dataset_id: UUID
    version: int | None = None


async def _add(conn, dataset: dict, c: Case, run_id: UUID | None = None) -> UUID:
    return await conn.fetchval("INSERT INTO evaluation_cases (project_id, dataset_id, category, input, expectations, source_run_id, created_at) VALUES ($1,$2,$3,$4,$5,$6, clock_timestamp()) RETURNING id",
                               dataset["project_id"], dataset["id"], c.category, c.input, c.expectations.model_dump(exclude_none=True), run_id)


@router.get("/datasets")
async def datasets(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="d.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"SELECT d.*, (SELECT count(*) FROM evaluation_cases c WHERE c.dataset_id = d.id) AS cases FROM evaluation_datasets d WHERE {where} ORDER BY d.created_at", *args)
    return {"items": db.rows(rs), "total": len(rs)}


@router.post("/datasets", status_code=201)
async def create_dataset(body: DatasetCreate, p: Principal = Auth):
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "agents:write")
        try:
            async with conn.transaction():
                d = dict(await conn.fetchrow("INSERT INTO evaluation_datasets (project_id, name, description) VALUES ($1,$2,$3) RETURNING *", body.project_id, body.name, body.description))
        except asyncpg.UniqueViolationError as e:
            raise conflict(_t("A dataset with this name already exists.")) from e
        for c in body.cases:
            await _add(conn, d, c)
    return {**d, "cases": len(body.cases)}


@router.get("/datasets/{dataset_id}/cases")
async def cases(dataset_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "evaluation_datasets", dataset_id, "read", "Dataset")
        return {"items": db.rows(await conn.fetch("SELECT * FROM evaluation_cases WHERE dataset_id = $1 ORDER BY created_at", dataset_id))}


@router.post("/datasets/{dataset_id}/cases", status_code=201)
async def add_case(dataset_id: UUID, body: Case, p: Principal = Auth):
    async with p.tx() as conn:
        d = await owned(conn, p, "evaluation_datasets", dataset_id, "agents:write", "Dataset")
        return {"id": await _add(conn, d, body)}


@router.delete("/datasets/{dataset_id}/cases/{case_id}", status_code=204)
async def delete_case(dataset_id: UUID, case_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        await owned(conn, p, "evaluation_datasets", dataset_id, "agents:write", "Dataset")
        if not await conn.fetchval("DELETE FROM evaluation_cases WHERE id = $1 AND dataset_id = $2 RETURNING 1", case_id, dataset_id):
            raise not_found("Test case")


@router.post("/datasets/{dataset_id}/from-run/{run_id}", status_code=201, summary="Turn a live run into a test case")
async def from_run(dataset_id: UUID, run_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        d = await owned(conn, p, "evaluation_datasets", dataset_id, "agents:write", "Dataset")
        r = await owned(conn, p, "agent_runs", run_id, "conversations:read", "Run")
        if r["project_id"] != d["project_id"]:
            raise invalid(_t("The run and the dataset must be in the same project."))
        ex = await conn.fetch("SELECT DISTINCT t.name, te.status, t.approval_required FROM tool_executions te JOIN tools t ON t.id = te.tool_id WHERE te.agent_run_id = $1", run_id)
        exp = Expectations(tools=[x["name"] for x in ex if x["status"] in ("completed", "waiting_approval")], sources=(r["output"] or {}).get("sources", []),
                           approval_required=next((x["name"] for x in ex if x["approval_required"]), None))
        return {"id": await _add(conn, d, Case(category="tool" if ex else "quality", input=r["input"]["content"], expectations=exp), run_id)}


@router.get("")
async def evaluations(p: Principal = Auth, project_id: UUID | None = None, agent_id: UUID | None = None, page: Page = 1, page_size: PageSize = 20):
    args: list = []
    where = scope_sql(p, args, project_id, col="e.project_id")
    if agent_id:
        args.append(agent_id)
        where += f" AND e.agent_id = ${len(args)}"
    async with p.tx() as conn:
        return await db.page(conn, f"SELECT e.*, a.name AS agent, v.version_number AS version, d.name AS dataset FROM evaluations e LEFT JOIN agents a ON a.id = e.agent_id LEFT JOIN agent_versions v ON v.id = e.agent_version_id LEFT JOIN evaluation_datasets d ON d.id = e.dataset_id WHERE {where}", args, page, page_size, "created_at DESC")


@router.post("", status_code=202)
async def start(body: EvalCreate, p: Principal = Auth):
    async with p.tx() as conn:
        a = await owned(conn, p, "agents", body.agent_id, "agents:write", "Agent", "AGENT_NOT_FOUND")
        d = await owned(conn, p, "evaluation_datasets", body.dataset_id, "read", "Dataset")
        if d["project_id"] != a["project_id"]:
            raise invalid(_t("The agent and the dataset must be in the same project."))
        v = await conn.fetchrow("SELECT id, version_number FROM agent_versions WHERE agent_id = $1 AND ($2::int IS NULL OR version_number = $2) ORDER BY version_number DESC LIMIT 1", body.agent_id, body.version)
        if not v:
            raise not_found("Version")
        eid = await conn.fetchval("INSERT INTO evaluations (project_id, agent_id, agent_version_id, dataset_id, dataset_ref) VALUES ($1,$2,$3,$4,$5) RETURNING id", a["project_id"], body.agent_id, v["id"], body.dataset_id, d["name"])
        await enqueue(conn, org_id=p.org_id, project_id=a["project_id"], kind="evaluation", ref_id=eid)
        await p.audit(conn, "evaluation.started", "evaluation", eid, a["project_id"], version=v["version_number"], dataset=d["name"])
    await nudge("evaluation")
    return {"id": eid, "status": "pending", "version": v["version_number"]}


@router.get("/{evaluation_id}")
async def get(evaluation_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        e = await owned(conn, p, "evaluations", evaluation_id, "read", "Evaluation")
        e.update(dict(await conn.fetchrow("SELECT a.name AS agent, v.version_number AS version FROM agents a, agent_versions v WHERE a.id = $1 AND v.id = $2", e["agent_id"], e["agent_version_id"])))
        e["results"] = db.rows(await conn.fetch("SELECT r.*, x.trace_id FROM evaluation_results r LEFT JOIN agent_runs x ON x.id = r.agent_run_id WHERE r.evaluation_id = $1 ORDER BY r.created_at", evaluation_id))
    return e
