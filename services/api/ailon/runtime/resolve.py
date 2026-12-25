"""Agent Resolver ve gelen mesaj hattı: ChannelMessage → konuşma → aktif sürüm → run."""
import zlib
from uuid import UUID

from ..core import bus
from ..core.audit import emit
from ..core.errors import AppError
from ..core.i18n import t as _t
from ..core.tracing import Span, Tracer, new_trace_id
from .agent import create_run


async def resolve_version(conn, agent_id: UUID, environment: str = "production", sticky: str = "") -> UUID:
    """Ortamdaki aktif sürüm. Canary varsa konuşma kimliğine göre sabit bir yüzde yeni sürüme gider."""
    if not await conn.fetchval("SELECT 1 FROM agents WHERE id = $1 AND status NOT IN ('archived','paused')", agent_id):
        raise AppError("AGENT_NOT_DEPLOYED", _t("The agent is paused or archived."), 409)
    rs = await conn.fetch("SELECT agent_version_id, strategy, runtime_config FROM deployments WHERE agent_id = $1 AND environment = $2 AND status = 'active' "
                          "ORDER BY deployed_at DESC", agent_id, environment)
    if not rs:
        raise AppError("AGENT_NOT_DEPLOYED", _t("The agent is not published in the {} environment.", environment), 409)
    if rs[0]["strategy"] == "canary" and len(rs) > 1:
        bucket = zlib.crc32(f"{agent_id}:{sticky}".encode()) % 100
        return rs[0]["agent_version_id"] if bucket < rs[0]["runtime_config"].get("canary_percent", 10) else rs[1]["agent_version_id"]
    return rs[0]["agent_version_id"]


async def receive(conn, *, org_id, project_id, channel: dict, external_user_id: str | None, external_conversation_id: str | None, text: str,
                  external_message_id: str | None = None, metadata: dict | None = None, conversation_id: UUID | None = None) -> dict:
    """Kanal tipinden bağımsız giriş. Aynı external_message_id ikinci kez gelirse yeni run açılmaz."""
    trace_id = new_trace_id()
    span = Span("channel.receive", "channel", attributes={"channel": channel["channel_type"], "text": text})
    if conversation_id:
        conv = await conn.fetchrow("SELECT * FROM conversations WHERE id = $1 FOR UPDATE", conversation_id)
    else:
        conv = await conn.fetchrow(
            """INSERT INTO conversations (project_id, channel_id, agent_id, external_user_id, external_conversation_id, metadata) VALUES ($1,$2,$3,$4,$5,$6)
               ON CONFLICT (channel_id, external_conversation_id) WHERE external_conversation_id IS NOT NULL DO UPDATE SET updated_at = NOW() RETURNING *""",
            project_id, channel["id"], channel["agent_id"], external_user_id, external_conversation_id, metadata or {})
    mid = await conn.fetchval(
        """INSERT INTO messages (conversation_id, direction, sender_type, content, external_message_id, created_at) VALUES ($1,'inbound','user',$2,$3, clock_timestamp())
           ON CONFLICT (conversation_id, external_message_id) WHERE external_message_id IS NOT NULL DO NOTHING RETURNING id""",
        conv["id"], {"text": text}, external_message_id)
    if mid is None:
        prev = await conn.fetchrow("SELECT r.id, r.trace_id FROM agent_runs r JOIN messages m ON r.metadata->>'message_id' = m.id::text "
                                   "WHERE m.conversation_id = $1 AND m.external_message_id = $2 AND r.conversation_id = $1", conv["id"], external_message_id)
        return {"conversation_id": conv["id"], "duplicate": True, "run_id": prev["id"] if prev else None, "trace_id": prev["trace_id"] if prev else None}
    status = conv["status"]
    if status in ("resolved", "closed"):
        status = "open"
    await conn.execute("UPDATE conversations SET updated_at = NOW(), status = $2 WHERE id = $1", conv["id"], status)
    await emit(conn, org_id=org_id, project_id=project_id, type_="conversation.message.received", data={"conversation_id": str(conv["id"]), "message_id": str(mid)}, trace_id=trace_id)
    result = {"conversation_id": conv["id"], "message_id": mid, "duplicate": False, "run_id": None, "trace_id": None}
    agent_id = conv["agent_id"] or channel["agent_id"]
    if status == "waiting_human" or not agent_id:
        return {**result, "handled_by": "human"}
    env = channel["config"].get("environment", "production")
    version = await resolve_version(conn, agent_id, env, str(conv["id"]))
    run_id = await create_run(conn, org_id=org_id, project_id=project_id, agent_id=agent_id, version_id=version, content=text, trace_id=trace_id,
                              conversation_id=conv["id"], environment=env, priority=1,
                              metadata={"message_id": str(mid), "channel": channel["channel_type"], "parent_span": span.span_id, "external_user_id": external_user_id})
    result.update(run_id=run_id, trace_id=trace_id, _span=(Tracer(org_id, project_id, trace_id, run_id), span))
    return result


async def after_receive(result: dict) -> dict:
    """Commit sonrası: trace kökü ve worker uyandırma."""
    if span := result.pop("_span", None):
        await span[0].record(span[1], parent="")
        await bus.publish("ailon.jobs.agent_run")
    return result
