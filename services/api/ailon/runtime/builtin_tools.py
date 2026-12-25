"""Yerleşik 'function' tool'ları. Kurumsal sistemler api veya mcp türünde tool olarak bağlanır."""
from dataclasses import dataclass, field

from ..core import db
from ..core.config import settings
from ..core.i18n import t as _t
from .retrieval import search_knowledge


class ToolFailure(Exception):
    def __init__(self, message: str, retriable: bool = False):
        super().__init__(message)
        self.retriable = retriable


@dataclass
class ToolContext:
    org_id: object
    project_id: object
    tracer: object = None
    agent_id: object = None
    run_id: object = None
    workflow_run_id: object = None
    conversation_id: object = None
    external_user_id: str | None = None
    user_id: object = None
    allowlist: list[str] = field(default_factory=list)
    agent_policy: dict = field(default_factory=dict)
    knowledge_bases: list = field(default_factory=list)
    parent_span: str | None = None


HANDLERS = {}


def handler(name: str):
    def wrap(fn):
        HANDLERS[name] = fn
        return fn
    return wrap


@handler("search_knowledge_base")
async def search_kb(ctx: ToolContext, query: str, limit: int = 4) -> dict:
    hits = await search_knowledge(ctx.org_id, ctx.project_id, ctx.knowledge_bases, query, limit)
    return {"results": [{"source": h["source"], "knowledge_base": h["knowledge_base"], "score": h["score"], "content": h["content"]} for h in hits]}


@handler("request_human_handoff")
async def handoff(ctx: ToolContext, reason: str) -> dict:
    if not ctx.conversation_id:
        raise ToolFailure(_t("This run is not part of a conversation."))
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        await conn.execute("UPDATE conversations SET status = 'waiting_human', metadata = metadata || $2 WHERE id = $1",
                           ctx.conversation_id, {"handoff_reason": reason[:500]})
    return {"handoff": "requested"}


@handler("delegate_to_agent")
async def delegate(ctx: ToolContext, agent: str, task: str) -> dict:
    raise ToolFailure(_t("delegate_to_agent only works inside the agent runtime."))


# Yeni her projeye eklenen çekirdek tool'lar
CORE_TOOLS = [
    {"name": "search_knowledge_base", "description": "Searches the organization's knowledge base and returns the relevant document sections.", "tool_type": "function", "permissions": ["knowledge:read"],
     "input_schema": {"type": "object", "properties": {"query": {"type": "string", "minLength": 1}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, "required": ["query"], "additionalProperties": False},
     "execution": {"timeout_seconds": 10, "retry_count": 1, "rate_limit_per_minute": 300, "network_egress_allowed": False, "idempotent": True}},
    {"name": "request_human_handoff", "description": "Hands the conversation over to a human agent. Use it when the user asks or the problem cannot be solved.", "tool_type": "function", "permissions": [],
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"], "additionalProperties": False},
     "execution": {"timeout_seconds": 5, "retry_count": 1, "network_egress_allowed": False, "idempotent": True}},
]

if settings().demo_mode:
    from . import demo_tools  # noqa: E402, F401
