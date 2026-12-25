"""Tool Gateway: policy → onay → çalıştırma (timeout, retry, idempotency, circuit breaker) → audit."""
import asyncio
import json
import random
import re
import time
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote
from uuid import UUID

from ..core import bus, cache, db, egress, secretstore
from ..core.audit import audit, emit
from ..core.config import settings
from ..core.errors import AppError
from ..core.i18n import t as _t
from ..core.schemas import checksum
from ..core.security import redact
from ..core.tracing import now
from . import policy
from .builtin_tools import HANDLERS, ToolContext, ToolFailure


@dataclass
class Outcome:
    status: str  # completed | failed | denied | timed_out | waiting_approval
    output: object = None
    code: str = ""
    message: str = ""
    execution_id: UUID | None = None
    approval_id: UUID | None = None

    def for_model(self) -> str:
        """LLM'e dönen içerik. Tool çıktısı talimat değil, veri olarak işaretlenir."""
        if self.status == "completed":
            return db.dumps({"status": "ok", "data": self.output})[:20_000]
        return db.dumps({"status": self.status, "error": {"code": self.code, "message": self.message}})


def action_checksum(tool: str, args, agent_id, origin) -> str:
    return checksum({"tool": tool, "input": args, "agent_id": str(agent_id or ""), "origin": str(origin)})


async def _call_api(ctx: ToolContext, tool: dict, args: dict) -> object:
    c, args = tool["execution_config"].get("connection", {}), dict(args)

    def sub(m: re.Match) -> str:
        return quote(str(args.pop(m.group(1), "")), safe="")
    url = re.sub(r"\{(\w+)\}", sub, c["url"])
    headers = dict(c.get("headers", {}))
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        secret = await secretstore.resolve(conn, ctx.org_id, tool["secret_reference"])
    if secret:
        headers[c.get("auth_header", "Authorization")] = c.get("auth_prefix", "Bearer ") + secret
    method = c.get("method", "GET")
    body = {} if not args else {"params": args} if method == "GET" else {"json": args}
    r = await egress.request(method, url, allow_external=bool(tool["execution_config"].get("network_egress_allowed")), headers=headers,
                             timeout=tool["execution_config"].get("timeout_seconds", 10), **body)
    if r.status_code >= 400:
        raise ToolFailure(f"HTTP {r.status_code}", retriable=r.status_code >= 500 or r.status_code == 429)
    try:
        return r.json()
    except ValueError:
        return {"text": r.text[:10_000]}


async def mcp_request(url: str, method: str, params: dict, *, allow_external: bool, token: str | None = None, timeout: float = 10) -> dict:
    """MCP Streamable HTTP: initialize + tek istek."""
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async def rpc(payload: dict) -> tuple[dict, dict]:
        r = await egress.request("POST", url, allow_external=allow_external, headers=headers, json=payload, timeout=timeout)
        if r.status_code >= 400:
            raise ToolFailure(_t("MCP server HTTP {}", r.status_code), retriable=r.status_code >= 500)
        if "id" not in payload:
            return {}, dict(r.headers)
        text = r.text
        if "text/event-stream" in r.headers.get("content-type", ""):
            msgs = [json.loads(ln[5:]) for ln in text.splitlines() if ln.startswith("data:")]
            data = next((m for m in msgs if m.get("id") == payload["id"]), {})
        else:
            data = json.loads(text)
        if "error" in data:
            raise ToolFailure(f"MCP: {data['error'].get('message', '')}")
        return data.get("result", {}), dict(r.headers)

    _, h = await rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ailon", "version": "1.0.0"}}})
    if sid := h.get("mcp-session-id"):
        headers["Mcp-Session-Id"] = sid
    await rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return (await rpc({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}))[0]


async def _call_mcp(ctx: ToolContext, tool: dict, args: dict) -> object:
    c = tool["execution_config"].get("connection", {})
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        token = await secretstore.resolve(conn, ctx.org_id, tool["secret_reference"])
    r = await mcp_request(c["url"], "tools/call", {"name": c.get("remote_name", tool["name"]), "arguments": args}, token=token,
                          allow_external=bool(tool["execution_config"].get("network_egress_allowed")),
                          timeout=tool["execution_config"].get("timeout_seconds", 10))
    if r.get("isError"):
        raise ToolFailure(_t("MCP tool error: ") + str(r.get("content"))[:300])
    return r.get("structuredContent") or {"content": r.get("content")}


async def _dispatch(ctx: ToolContext, tool: dict, args: dict) -> object:
    if tool["tool_type"] == "function":
        fn = HANDLERS.get(tool["execution_config"].get("connection", {}).get("handler", tool["name"]))
        if not fn:
            raise ToolFailure(_t("No handler is registered for this function tool."))
        return await fn(ctx, **args)
    if tool["tool_type"] == "api":
        return await _call_api(ctx, tool, args)
    if tool["tool_type"] == "mcp":
        return await _call_mcp(ctx, tool, args)
    raise ToolFailure(_t("The '{}' type cannot run in this version.", tool['tool_type']))


async def _execute(ctx: ToolContext, tool: dict, args: dict) -> Outcome:
    cfg = tool["execution_config"]
    timeout, breaker = cfg.get("timeout_seconds", 10), f"cb:tool:{tool['id']}"
    # Onaylı/yan etkili işlem idempotent ilan edilmediyse tekrar denenmez
    retries = cfg.get("retry_count", 0) if cfg.get("idempotent") or not tool["approval_required"] else 0
    if await cache.get_int(breaker) >= 5:
        return Outcome("failed", code="TOOL_EXECUTION_FAILED", message=_t("The tool failed repeatedly and has been paused for a while."))
    outcome = Outcome("failed", code="TOOL_EXECUTION_FAILED")
    for attempt in range(retries + 1):
        try:
            async with asyncio.timeout(timeout):
                out = await _dispatch(ctx, tool, args)
            await cache.delete(breaker)
            return Outcome("completed", out)
        except TimeoutError:
            outcome = Outcome("timed_out", code="EXECUTION_TIMEOUT", message=_t("The tool did not respond within {} s.", timeout))
            retriable = True
        except ToolFailure as e:
            outcome = Outcome("failed", code="TOOL_EXECUTION_FAILED", message=str(e))
            retriable = e.retriable
        except AppError as e:
            return Outcome("denied" if e.code == "EGRESS_DENIED" else "failed", code=e.code, message=e.message)
        except Exception as e:
            outcome = Outcome("failed", code="TOOL_EXECUTION_FAILED", message=type(e).__name__)
            retriable = True
        if not retriable:
            return outcome
        await cache.incr(breaker, 60)
        if attempt < retries:
            await asyncio.sleep(min(8, 0.25 * 2**attempt) * (0.5 + random.random()))
    return outcome


async def invoke(ctx: ToolContext, name: str, args, key: str) -> Outcome:
    """Bir tool çağrısını uçtan uca yürütür. key aynı kaldıkça işlem bir kez çalışır; onay sonrası aynı key ile yeniden çağrılır."""
    origin = ctx.run_id or ctx.workflow_run_id

    async def log(conn, result: str, exec_id, **meta):
        await audit(conn, org_id=ctx.org_id, project_id=ctx.project_id, actor_type="agent" if ctx.agent_id else "user" if ctx.user_id else "system",
                    actor_id=ctx.agent_id or ctx.user_id, action=f"tool.{name}"[:150], resource_type="tool_execution", resource_id=exec_id, result=result,
                    metadata={"run_id": str(origin), "input": args, **meta})

    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        t = await conn.fetchrow("SELECT * FROM tools WHERE project_id = $1 AND name = $2", ctx.project_id, name)
        if not t:
            await log(conn, "denied", None, reason=_t("no such tool"))
            return Outcome("denied", code="PERMISSION_DENIED", message=_t("There is no tool named '{}'.", name))
        tool = dict(t)
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"{tool['id']}:{key}")
        prev = await conn.fetchrow("SELECT * FROM tool_executions WHERE project_id = $1 AND tool_id = $2 AND idempotency_key = $3", ctx.project_id, tool["id"], key)
        approved = None
        if prev:
            if prev["status"] == "completed":
                return Outcome("completed", prev["output_redacted"], execution_id=prev["id"])
            if prev["status"] in ("failed", "denied", "timed_out"):
                e = prev["error"] or {}
                return Outcome(prev["status"], code=e.get("code", ""), message=e.get("message", ""), execution_id=prev["id"])
            if prev["status"] == "running" and not tool["execution_config"].get("idempotent") and tool["approval_required"]:
                # Worker işlem sırasında kapanmış: sonucu bilinmeyen yan etkili işlem kendiliğinden tekrarlanmaz
                err = {"code": "TOOL_EXECUTION_FAILED", "message": _t("The action was interrupted and its result could not be verified; check it manually.")}
                await conn.execute("UPDATE tool_executions SET status = 'failed', error = $2, completed_at = NOW() WHERE id = $1", prev["id"], err)
                await log(conn, "failure", prev["id"], reason=_t("result unknown"))
                return Outcome("failed", execution_id=prev["id"], **err)
            if prev["status"] == "waiting_approval":
                approved = await conn.fetchrow("SELECT * FROM approvals WHERE tool_execution_id = $1 ORDER BY created_at DESC LIMIT 1", prev["id"])
                if approved["status"] == "pending":
                    return Outcome("waiting_approval", execution_id=prev["id"], approval_id=approved["id"])
        d = await policy.evaluate(conn, project_id=ctx.project_id, agent_id=ctx.agent_id, allowlist=ctx.allowlist, agent_policy=ctx.agent_policy,
                                  tool=tool, args=args)
        digest = action_checksum(name, args, ctx.agent_id, origin)
        if approved and d.effect != "deny":
            if approved["status"] != "approved":
                word = _t("rejected") if approved["status"] == "rejected" else _t("expired")
                note = _t(" Note: {}", approved['decision_comment']) if approved["decision_comment"] else ""
                d = policy.Decision("deny", "PERMISSION_DENIED", _t("Human approval {}.{}", word, note), d.checks)
            elif approved["action_checksum"] != digest:
                d = policy.Decision("deny", "APPROVAL_INVALID", _t("The approved parameters have changed; the approval is not valid."), d.checks)
            else:
                d = policy.Decision("allow", checks=d.checks)
        exec_id = prev["id"] if prev else await conn.fetchval(
            """INSERT INTO tool_executions (project_id, agent_run_id, workflow_run_id, tool_id, status, input_redacted, idempotency_key, requested_by)
               VALUES ($1,$2,$3,$4,'pending',$5,$6,$7) RETURNING id""",
            ctx.project_id, ctx.run_id, ctx.workflow_run_id, tool["id"], redact(args), key, ctx.user_id)
        if d.effect == "deny":
            await conn.execute("UPDATE tool_executions SET status = 'denied', error = $2, completed_at = NOW() WHERE id = $1",
                               exec_id, {"code": d.code, "message": d.reason, "checks": d.checks})
            await log(conn, "denied", exec_id, reason=d.reason)
            return Outcome("denied", code=d.code, message=d.reason, execution_id=exec_id)
        if d.effect == "approval":
            await conn.execute("UPDATE tool_executions SET status = 'waiting_approval' WHERE id = $1", exec_id)
            aid = await request_approval(conn, ctx, action={"tool": name, "input": redact(args), "description": tool["description"]}, digest=digest,
                                         execution_id=exec_id, impact=tool["execution_config"].get("impact") or tool["description"])
            await log(conn, "success", exec_id, approval_id=str(aid), event="approval_requested")
            return Outcome("waiting_approval", execution_id=exec_id, approval_id=aid)
        await conn.execute("UPDATE tool_executions SET status = 'running' WHERE id = $1", exec_id)

    started = time.monotonic()
    out = await _execute(ctx, tool, args)
    out.execution_id = exec_id
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        await conn.execute("UPDATE tool_executions SET status = $2, output_redacted = $3, error = $4, duration_ms = $5, completed_at = NOW() WHERE id = $1",
                           exec_id, out.status, redact(json.loads(db.dumps(out.output))) if out.status == "completed" else None,
                           None if out.status == "completed" else {"code": out.code, "message": out.message}, round((time.monotonic() - started) * 1000))
        if approved:
            await conn.execute("UPDATE approvals SET result = $2 WHERE id = $1", approved["id"], {"status": out.status, "message": out.message})
        await log(conn, {"completed": "success", "denied": "denied"}.get(out.status, "failure"), exec_id, **({"error": out.message} if out.message else {}))
        await emit(conn, org_id=ctx.org_id, project_id=ctx.project_id, type_="tool.execution.completed",
                   data={"tool": name, "status": out.status, "execution_id": str(exec_id), "run_id": str(origin)},
                   trace_id=ctx.tracer.trace_id if ctx.tracer else None)
    return out


async def request_approval(conn, ctx: ToolContext, *, action: dict, digest: str, execution_id=None, impact: str | None = None, node_id: str | None = None,
                           ttl_hours: float | None = None) -> UUID:
    aid = await conn.fetchval(
        """INSERT INTO approvals (project_id, agent_run_id, workflow_run_id, node_id, tool_execution_id, requested_action, action_checksum,
                                  requested_by_agent_id, impact, expires_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id""",
        ctx.project_id, ctx.run_id, ctx.workflow_run_id, node_id, execution_id, action, digest, ctx.agent_id, impact,
        now() + timedelta(hours=ttl_hours or settings().approval_ttl_hours))
    title = _t("Waiting for approval: {}", action.get('tool') or action.get('title', _t("action")))
    await conn.execute("INSERT INTO notifications (project_id, type, title, body, payload) VALUES ($1,'approval',$2,$3,$4)",
                       ctx.project_id, title[:255], impact, {"approval_id": str(aid)})
    await emit(conn, org_id=ctx.org_id, project_id=ctx.project_id, type_="approval.requested",
               data={"approval_id": str(aid), "action": action}, trace_id=ctx.tracer.trace_id if ctx.tracer else None)
    return aid


async def nudge(kind: str) -> None:
    """Commit sonrası worker'ı uyandırır."""
    await bus.publish(f"ailon.jobs.{kind}")
