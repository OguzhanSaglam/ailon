"""Workflow motoru. Durum workflow_node_runs satırlarındadır; her uyanışta grafikten kaldığı yer hesaplanır, tamamlanan node tekrar çalışmaz."""
import asyncio
from uuid import UUID

from ..core import bus, db, egress, schemas
from ..core.audit import emit, enqueue
from ..core.errors import AppError, invalid
from ..core.i18n import t as _t
from ..core.tracing import Span, Tracer, new_trace_id, now
from . import expr, models, retrieval, tools
from .agent import create_run
from .builtin_tools import ToolContext
from .resolve import resolve_version

SETTLED = ("completed", "failed", "skipped")
MAX_PARALLEL = 8


def validate_definition(d: dict) -> dict:
    """JSON Schema + grafik kuralları: tekil kimlik, geçerli kenar, döngüsüzlük, tür bazlı zorunlu alanlar."""
    schemas.validate("workflow-definition", d)
    ids = [n["id"] for n in d["nodes"]]
    problems = []
    if len(set(ids)) != len(ids):
        problems.append({"message": _t("Node IDs must be unique.")})
    need = {"agent": ("agent_id", _t("choose an agent")), "tool": ("tool_name", _t("choose a tool"))}
    cfg_need = {"condition": "expression", "llm": "prompt", "webhook": "url", "memory": "text"}
    for n in d["nodes"]:
        if n["type"] in need and not n.get(need[n["type"]][0]):
            problems.append({"node": n["id"], "message": f"{n['id']}: {need[n['type']][1]}."})
        if (k := cfg_need.get(n["type"])) and not n.get("config", {}).get(k):
            problems.append({"node": n["id"], "message": _t("{}: the '{}' field is empty.", n['id'], k)})
        if n["type"] == "condition" and n.get("config", {}).get("expression"):
            expr.parse(n["config"]["expression"])
    if "input" not in [n["type"] for n in d["nodes"]]:
        problems.append({"message": _t("An input node is required.")})
    for e in d["edges"]:
        for side in ("from", "to"):
            if e[side] not in ids:
                problems.append({"message": _t("A connection points to an unknown node: {}", e[side])})
        if e.get("condition") and e["condition"] not in ("true", "false", "error"):
            expr.parse(e["condition"])
    if not problems:
        indeg = {i: 0 for i in ids}
        for e in d["edges"]:
            indeg[e["to"]] += 1
        queue, seen = [i for i in ids if not indeg[i]], 0
        while queue:
            cur = queue.pop()
            seen += 1
            for e in d["edges"]:
                if e["from"] == cur:
                    indeg[e["to"]] -= 1
                    if not indeg[e["to"]]:
                        queue.append(e["to"])
        if seen != len(ids):
            problems.append({"message": _t("The workflow contains a cycle.")})
    if problems:
        raise invalid(problems[0]["message"], errors=problems)
    return d


async def start(conn, *, org_id, project_id, workflow: dict, version: int, input_: dict, trigger: str = "manual", step_mode: bool = False) -> dict:
    trace_id = new_trace_id()
    run_id = await conn.fetchval("INSERT INTO workflow_runs (workflow_id, project_id, status, input, trace_id, version, trigger, step_mode) "
                                 "VALUES ($1,$2,'queued',$3,$4,$5,$6,$7) RETURNING id", workflow["id"], project_id, input_, trace_id, version, trigger, step_mode)
    await enqueue(conn, org_id=org_id, project_id=project_id, kind="workflow_run", ref_id=run_id, concurrency_key=f"wf:{run_id}")
    await _changed(conn, org_id, project_id, run_id, "queued", trace_id)
    return {"run_id": run_id, "status": "queued", "trace_id": trace_id}


async def _changed(conn, org_id, project_id, run_id, status: str, trace_id: str) -> None:
    await emit(conn, org_id=org_id, project_id=project_id, type_="workflow.run.state_changed", data={"workflow_run_id": str(run_id), "status": status}, trace_id=trace_id)


class Engine:
    def __init__(self, job: dict, run: dict, definition: dict):
        self.job, self.run, self.d = job, run, definition
        self.org, self.project, self.id = job["organization_id"], run["project_id"], run["id"]
        self.nodes = {n["id"]: n for n in definition["nodes"]}
        self.state: dict[str, dict] = {}
        self.root = (run["trace_id"] or new_trace_id())[:16]
        self.tracer = Tracer(self.org, self.project, run["trace_id"], None, self.root)

    def tx(self):
        return db.tenant(self.org, self.project)

    async def load(self) -> None:
        async with self.tx() as conn:
            token = await conn.fetchval("SELECT lease_token FROM jobs WHERE id = $1", self.job["id"])
            if token != self.job["lease_token"]:
                raise RuntimeError(_t("lease lost"))
            self.status = await conn.fetchval("SELECT status FROM workflow_runs WHERE id = $1", self.id)
            self.state = {r["node_id"]: dict(r) for r in await conn.fetch("SELECT * FROM workflow_node_runs WHERE workflow_run_id = $1", self.id)}

    def scope(self) -> dict:
        nodes = {k: {"status": v["status"], "output": v["output"], "error": v["error"]} for k, v in self.state.items()}
        # Kısa yazım: {{node.output.x}} yanında {{nodes.node.output.x}}
        return {**{k: v for k, v in nodes.items() if k.isidentifier()}, "nodes": nodes, "input": self.run["input"] or {}}

    def edge_active(self, e: dict) -> bool:
        src, cond = self.state[e["from"]], e.get("condition")
        if src["status"] == "failed":
            return cond == "error"
        if src["status"] != "completed" or cond == "error":
            return False
        if not cond:
            return True
        if cond in ("true", "false"):
            return bool((src["output"] or {}).get("result")) is (cond == "true")
        return bool(expr.evaluate(cond, {**self.scope(), "output": src["output"], "result": (src["output"] or {}).get("result")}))

    def ready(self) -> tuple[list[dict], list[dict]]:
        run, skip = [], []
        for n in self.d["nodes"]:
            cur = self.state.get(n["id"])
            if cur and cur["status"] != "waiting":
                if cur["status"] in SETTLED or cur["status"] == "running":
                    if cur["status"] == "running":
                        run.append(n)  # worker çökmüş; node yeniden ele alınır
                    continue
            if cur and cur["status"] == "waiting":
                run.append(n)
                continue
            incoming = [e for e in self.d["edges"] if e["to"] == n["id"]]
            if any(self.state.get(e["from"], {}).get("status") not in SETTLED for e in incoming):
                continue
            (run if not incoming or any(self.edge_active(e) for e in incoming) else skip).append(n)
        return run, skip

    async def put(self, node: dict, status: str, **kw) -> None:
        sets = "".join(f", {k} = excluded.{k}" for k in kw)
        cols, vals = "".join(f", {k}" for k in kw), "".join(f", ${i}" for i in range(5, 5 + len(kw)))
        async with self.tx() as conn:
            r = await conn.fetchrow(
                f"""INSERT INTO workflow_node_runs (workflow_run_id, node_id, node_type, status, started_at{cols}) VALUES ($1,$2,$3,$4, NOW(){vals})
                    ON CONFLICT (workflow_run_id, node_id) DO UPDATE SET status = excluded.status{sets} RETURNING *""", self.id, node["id"], node["type"], status, *kw.values())
        self.state[node["id"]] = dict(r)

    async def step(self, node: dict) -> None:
        prev = self.state.get(node["id"])
        attempts = (prev or {}).get("attempts") or 0
        retry = node.get("retry", {})
        cfg = node.get("config", {})
        try:
            data = prev["input"] if prev and prev["input"] is not None else expr.render({k: v for k, v in cfg.items() if k != "expression"}, self.scope())
        except AppError as e:
            return await self.put(node, "failed", error={"code": e.code, "message": e.message}, completed_at=now())
        while True:
            if not prev or prev["status"] != "waiting":
                await self.put(node, "running", input=data)
            span = Span(f"node.{node['id']}", "workflow_node", attributes={"type": node["type"], "input": data})
            try:
                result = await self.run_node(node, data)
            except AppError as e:
                result, err = None, {"code": e.code, "message": e.message}
            except Exception as e:
                result, err = None, {"code": "NODE_FAILED", "message": f"{type(e).__name__}: {e}"[:500]}
            else:
                if result is None:  # dış olay bekleniyor
                    return
                span.set(output=result)
                await self.tracer.record(span)
                return await self.put(node, "completed", output=result, completed_at=now())
            span.status = "error"
            span.set(error=err["message"])
            await self.tracer.record(span)
            attempts += 1
            if attempts > retry.get("max_attempts", 0) or err["code"] in ("PERMISSION_DENIED", "APPROVAL_INVALID", "VALIDATION_ERROR"):
                return await self.put(node, "failed", error=err, attempts=attempts, completed_at=now())
            await self.put(node, "running", attempts=attempts, agent_run_id=None)
            prev = None
            await asyncio.sleep(min(30, retry.get("backoff_seconds", 1) * 2 ** (attempts - 1)))

    async def run_node(self, node: dict, data: dict) -> dict | None:
        """Çıktı döner; None dış olayın beklendiğini bildirir."""
        cur, kind = self.state[node["id"]], node["type"]
        if kind == "input":
            return self.run["input"] or {}
        if kind == "output":
            if "value" in data:
                return {"value": data["value"]}
            return {"value": {e["from"]: self.state[e["from"]]["output"] for e in self.d["edges"] if e["to"] == node["id"] and self.state[e["from"]]["status"] == "completed"}}
        if kind == "parallel":
            return {"started": now().isoformat()}
        if kind == "error_retry":
            failed = next((self.state[e["from"]] for e in self.d["edges"] if e["to"] == node["id"] and self.state[e["from"]]["status"] == "failed"), None)
            return {"handled": failed is not None, "error": failed["error"] if failed else None, **data}
        if kind == "condition":
            return {"result": bool(expr.evaluate(node["config"]["expression"], self.scope()))}
        if kind == "llm":
            async with self.tx() as conn:
                pid = data.get("provider_id") or await conn.fetchval("SELECT id FROM model_providers WHERE project_id = $1 AND status = 'active' ORDER BY created_at LIMIT 1", self.project)
                if not pid:
                    raise invalid(_t("This project has no active model provider."))
                mid = data.get("model_id") or await conn.fetchval("SELECT model_name FROM model_catalog WHERE provider_id = $1 AND status = 'active' ORDER BY model_name LIMIT 1", UUID(str(pid)))
            msgs = ([{"role": "system", "content": data["system"]}] if data.get("system") else []) + [{"role": "user", "content": str(data["prompt"])}]
            r = await models.chat(self.org, self.project, {"provider_id": pid, "model_id": mid, "temperature": data.get("temperature", 0.2),
                                                           "max_output_tokens": data.get("max_output_tokens", 1024)}, msgs)
            async with self.tx() as conn:
                await conn.execute("INSERT INTO usage_events (project_id, provider_id, model_name, input_tokens, output_tokens, cost) VALUES ($1,$2,$3,$4,$5,$6)",
                                   self.project, r.provider_id, r.model, r.input_tokens, r.output_tokens, r.cost)
            return {"text": r.content, "model": r.model, "tokens": r.input_tokens + r.output_tokens}
        if kind == "memory":
            if data.get("operation", "search") == "write":
                async with self.tx() as conn:
                    mid = await retrieval.write_memory(conn, org_id=self.org, project_id=self.project, memory_type=data.get("memory_type", "semantic"), text=str(data["text"]),
                                                       source={"workflow_run_id": str(self.id)})
                return {"memory_id": str(mid)}
            hits = await retrieval.search_memory(self.org, self.project, str(data["text"]), limit=int(data.get("limit", 5)))
            return {"results": [{"text": h["content"]["text"], "type": h["memory_type"], "similarity": h["similarity"]} for h in hits]}
        if kind == "webhook":
            r = await egress.request(data.get("method", "POST"), data["url"], allow_external=await self.external_allowed(), headers=data.get("headers"),
                                     json=data.get("body", self.run["input"]), timeout=float(data.get("timeout_seconds", 10)))
            if r.status_code >= 400:
                raise AppError("WEBHOOK_FAILED", f"HTTP {r.status_code}", 502)
            try:
                return {"status": r.status_code, "body": r.json()}
            except ValueError:
                return {"status": r.status_code, "body": r.text[:5000]}
        if kind == "agent":
            return await self.agent_node(node, data, cur)
        if kind == "approval":
            return await self.approval_node(node, data)
        if kind == "tool":
            ctx = ToolContext(org_id=self.org, project_id=self.project, tracer=self.tracer, workflow_run_id=self.id, allowlist=[node["tool_name"]])
            if node["tool_name"] == "search_knowledge_base":
                async with self.tx() as conn:
                    ctx.knowledge_bases = [r["id"] for r in await conn.fetch("SELECT id FROM knowledge_bases WHERE project_id = $1", self.project)]
            out = await tools.invoke(ctx, node["tool_name"], data.get("input", data), f"{self.id}:{node['id']}:{cur['attempts']}")
            if out.status == "waiting_approval":
                await self.put(node, "waiting")
                return None
            if out.status != "completed":
                raise AppError(out.code or "TOOL_EXECUTION_FAILED", out.message, 502)
            return out.output if isinstance(out.output, dict) else {"value": out.output}
        raise invalid(_t("Unknown node type: {}", kind))

    async def external_allowed(self) -> bool:
        async with self.tx() as conn:
            p = await tools.policy.effective_policy(conn, self.project, None)
        return bool((p or {}).get("external_network", False))

    async def agent_node(self, node: dict, data: dict, cur: dict) -> dict | None:
        async with self.tx() as conn:
            if cur["agent_run_id"]:
                r = await conn.fetchrow("SELECT status, output, error FROM agent_runs WHERE id = $1", cur["agent_run_id"])
                if r["status"] == "completed":
                    return {"text": r["output"]["content"], "sources": r["output"].get("sources", []), "run_id": str(cur["agent_run_id"])}
                if r["status"] in ("failed", "timed_out", "cancelled"):
                    raise AppError("AGENT_RUN_FAILED", (r["error"] or {}).get("message", r["status"]), 502)
                return None
            agent_id = UUID(node["agent_id"])
            if not await conn.fetchval("SELECT 1 FROM agents WHERE id = $1 AND project_id = $2", agent_id, self.project):
                raise AppError("AGENT_NOT_FOUND", _t("The agent was not found in this project."), 404)
            version = await resolve_version(conn, agent_id, data.get("environment", "production"), str(self.id))
            text = data.get("prompt") or (self.run["input"] or {}).get("text") or db.dumps(self.run["input"])
            rid = await create_run(conn, org_id=self.org, project_id=self.project, agent_id=agent_id, version_id=version, content=str(text), trace_id=self.run["trace_id"],
                                   workflow_run_id=self.id, metadata={"parent_span": self.root, "node_id": node["id"]})
            # Aynı transaction: worker burada çökse bile ikinci bir alt run açılmaz
            await conn.execute("UPDATE workflow_node_runs SET agent_run_id = $3, status = 'waiting' WHERE workflow_run_id = $1 AND node_id = $2", self.id, node["id"], rid)
        await tools.nudge("agent_run")
        return None

    async def approval_node(self, node: dict, data: dict) -> dict | None:
        async with self.tx() as conn:
            a = await conn.fetchrow("SELECT * FROM approvals WHERE workflow_run_id = $1 AND node_id = $2", self.id, node["id"])
            action = {"title": data.get("title") or node["id"], "details": data.get("details"), "workflow": self.d["name"]}
            digest = schemas.checksum({"node": node["id"], "run": str(self.id), "action": action})
            if not a:
                ctx = ToolContext(org_id=self.org, project_id=self.project, tracer=self.tracer, workflow_run_id=self.id)
                await tools.request_approval(conn, ctx, action=action, digest=digest, impact=data.get("impact"), node_id=node["id"], ttl_hours=data.get("timeout_hours"))
        if not a or a["status"] == "pending":
            await self.put(node, "waiting")
            return None
        if a["action_checksum"] != digest:
            raise AppError("APPROVAL_INVALID", _t("The approved content has changed; the approval is not valid."), 409)
        # Red bir hata değil karardır: 'false' kenarı varsa oradan devam eder
        if a["status"] != "approved" and not any(e["from"] == node["id"] and e.get("condition") for e in self.d["edges"]):
            raise AppError("PERMISSION_DENIED", _t("The approval was rejected.") if a["status"] == "rejected" else _t("The approval expired."), 403)
        return {"result": a["status"] == "approved", "decision": a["status"], "comment": a["decision_comment"], "decided_by": str(a["decided_by"] or "")}

    async def advance(self) -> None:
        await self.load()
        if self.status in ("completed", "failed", "cancelled", "timed_out"):
            return
        async with self.tx() as conn:
            await conn.execute("UPDATE workflow_runs SET status = 'running', started_at = coalesce(started_at, NOW()) WHERE id = $1", self.id)
        before_waiting = {k for k, v in self.state.items() if v["status"] == "waiting"}
        while True:
            run, skip = self.ready()
            for n in skip:
                await self.put(n, "skipped", completed_at=now())
            if skip:
                continue
            fresh = [n for n in run if self.state.get(n["id"], {}).get("status") != "waiting" or n["id"] in before_waiting]
            before_waiting -= {n["id"] for n in fresh}
            if not fresh:
                break
            for i in range(0, len(fresh), MAX_PARALLEL):
                await asyncio.gather(*(self.step(n) for n in fresh[i:i + MAX_PARALLEL]))
            await self.load()
            if self.status == "cancelled":
                return
            unhandled = [k for k, v in self.state.items() if v["status"] == "failed" and not any(e["from"] == k and e.get("condition") == "error" for e in self.d["edges"])]
            if unhandled:
                return await self.close("failed", error={"node": unhandled[0], **(self.state[unhandled[0]]["error"] or {})})
            if self.run["step_mode"] and self.ready()[0]:
                return await self.pause()
        if any(v["status"] == "waiting" for v in self.state.values()):
            return await self.pause()
        outs = {n["id"]: self.state[n["id"]]["output"] for n in self.d["nodes"] if n["type"] == "output" and self.state.get(n["id"], {}).get("status") == "completed"}
        last = outs or {k: v["output"] for k, v in self.state.items() if v["status"] == "completed" and not any(e["from"] == k for e in self.d["edges"])}
        await self.close("completed", output=next(iter(last.values())) if len(last) == 1 else last)

    async def pause(self) -> None:
        async with self.tx() as conn:
            await conn.execute("UPDATE workflow_runs SET status = 'waiting' WHERE id = $1 AND status = 'running'", self.id)
            await _changed(conn, self.org, self.project, self.id, "waiting", self.run["trace_id"])
            # Beklenen olay biz yazarken gerçekleşmişse uyan
            if await conn.fetchval("""SELECT EXISTS (SELECT 1 FROM approvals WHERE workflow_run_id = $1 AND status <> 'pending' AND decided_at > NOW() - interval '30 seconds'
                                        AND EXISTS (SELECT 1 FROM workflow_node_runs n WHERE n.workflow_run_id = $1 AND n.status = 'waiting' AND (n.node_id = approvals.node_id OR approvals.node_id IS NULL)))
                                   OR EXISTS (SELECT 1 FROM workflow_node_runs n JOIN agent_runs r ON r.id = n.agent_run_id
                                        WHERE n.workflow_run_id = $1 AND n.status = 'waiting' AND r.status IN ('completed','failed','cancelled','timed_out'))""", self.id):
                await wake(conn, self.org, self.project, self.id)

    async def close(self, status: str, output=None, error=None) -> None:
        async with self.tx() as conn:
            r = await conn.fetchrow("UPDATE workflow_runs SET status = $2, output = $3, error = $4, completed_at = NOW() WHERE id = $1 AND status <> 'cancelled' RETURNING started_at", self.id, status, output, error)
            if not r:
                return
            await _changed(conn, self.org, self.project, self.id, status, self.run["trace_id"])
        s = Span("workflow.run", "workflow", span_id=self.root, status="ok" if status == "completed" else "error", started_at=r["started_at"],
                 attributes={"workflow": self.d["name"], "version": self.run["version"], "input": self.run["input"], "output": output, **({"error": error} if error else {})})
        await self.tracer.record(s, parent="")
        await bus.publish(f"ailon.workflows.{self.id}")


async def wake(conn, org_id, project_id, run_id) -> None:
    if not await conn.fetchval("SELECT 1 FROM jobs WHERE ref_id = $1 AND kind = 'workflow_run' AND status = 'queued'", run_id):
        await enqueue(conn, org_id=org_id, project_id=project_id, kind="workflow_run", ref_id=run_id, concurrency_key=f"wf:{run_id}", priority=5)


async def execute(job: dict) -> None:
    async with db.tenant(job["organization_id"], job["project_id"]) as conn:
        run = db.row(await conn.fetchrow("SELECT * FROM workflow_runs WHERE id = $1", job["ref_id"]))
        definition = await conn.fetchval("SELECT definition FROM workflow_versions WHERE workflow_id = $1 AND version = $2", run["workflow_id"], run["version"]) if run else None
    if not run or run["status"] in ("completed", "failed", "cancelled", "timed_out"):
        return
    eng = Engine(job, run, definition)
    if job["attempts"] > job["max_attempts"]:
        return await eng.close("failed", error={"code": "EXECUTION_FAILED", "message": _t("The workflow was interrupted repeatedly.")})
    await eng.advance()


