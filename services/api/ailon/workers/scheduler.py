"""Zamanlanmış işler: olay dağıtımı, onay süresi, cron, model sağlığı, alarm, saklama süresi. Tek lider çalışır (advisory lock)."""
import asyncio
import logging
from datetime import UTC, datetime

import asyncpg
from croniter import croniter

from ..core import bus, db, i18n
from ..core.audit import audit, emit
from ..core.config import settings
from ..runtime import agent as agent_rt
from ..runtime import models, webhooks, workflow

log = logging.getLogger("ailon.scheduler")


async def dispatch_events() -> int:
    """Outbox → webhook teslimatı + olay tetikli workflow + NATS. En az bir kez teslim."""
    async with db.system() as conn:
        evs = [dict(e) for e in await conn.fetch("SELECT * FROM fn_claim_events(100)")]
        for ev in evs:
            await db.set_tenant(conn, ev["organization_id"], ev["project_id"])
            await webhooks.fan_out(conn, ev)
            if not ev["type"].startswith("workflow."):  # workflow olayları workflow tetiklemez: sonsuz döngü olur
                for t in await conn.fetch("""SELECT t.input, w.id, w.published_version FROM workflow_triggers t JOIN workflows w ON w.id = t.workflow_id
                                             WHERE t.project_id = $1 AND t.kind = 'event' AND t.enabled AND t.event_type = $2 AND w.status = 'active' AND w.published_version IS NOT NULL""", ev["project_id"], ev["type"]):
                    if ev["data"].get("workflow_id") != str(t["id"]):
                        await workflow.start(conn, org_id=ev["organization_id"], project_id=ev["project_id"], workflow={"id": t["id"]}, version=t["published_version"],
                                             input_={**t["input"], "event": {"type": ev["type"], **ev["data"]}}, trigger="event")
    for ev in evs:
        await bus.publish(f"ailon.{ev['type']}", {"id": f"evt_{ev['id']}", "type": ev["type"], "created_at": ev["created_at"].isoformat(), "organization_id": str(ev["organization_id"]),
                                                  "project_id": str(ev["project_id"]), "trace_id": ev["trace_id"], "data": ev["data"]})
    if evs:
        await bus.publish("ailon.jobs.any")
    return len(evs)


async def _projects() -> list[dict]:
    async with db.system() as conn:
        return [dict(r) for r in await conn.fetch("SELECT * FROM fn_active_projects()")]


async def expire_approvals(p: dict) -> None:
    async with db.tenant(p["organization_id"], p["id"]) as conn:
        for a in await conn.fetch("UPDATE approvals SET status = 'expired', decided_at = NOW() WHERE project_id = $1 AND status = 'pending' AND expires_at < NOW() RETURNING *", p["id"]):
            await audit(conn, org_id=p["organization_id"], project_id=p["id"], action="approval.expired", resource_type="approval", resource_id=a["id"], result="denied")
            await emit(conn, org_id=p["organization_id"], project_id=p["id"], type_="approval.decided", data={"approval_id": str(a["id"]), "decision": "expired"})
            await resume_after(conn, p["organization_id"], a)


async def resume_after(conn, org_id, approval) -> None:
    if approval["agent_run_id"]:
        await agent_rt.requeue(conn, org_id, approval["project_id"], approval["agent_run_id"])
    elif approval["workflow_run_id"]:
        await workflow.wake(conn, org_id, approval["project_id"], approval["workflow_run_id"])


async def run_schedules(p: dict) -> None:
    now = datetime.now(UTC)
    async with db.tenant(p["organization_id"], p["id"]) as conn:
        for t in await conn.fetch("""SELECT t.*, w.published_version, w.status AS wf_status FROM workflow_triggers t JOIN workflows w ON w.id = t.workflow_id
                                     WHERE t.project_id = $1 AND t.kind = 'schedule' AND t.enabled AND (t.next_run_at IS NULL OR t.next_run_at <= NOW()) FOR UPDATE OF t""", p["id"]):
            due = t["next_run_at"] is not None
            await conn.execute("UPDATE workflow_triggers SET next_run_at = $2, last_run_at = CASE WHEN $3 THEN NOW() ELSE last_run_at END WHERE id = $1", t["id"], croniter(t["cron"], now).get_next(datetime), due)
            if due and t["wf_status"] == "active" and t["published_version"]:
                await workflow.start(conn, org_id=p["organization_id"], project_id=p["id"], workflow={"id": t["workflow_id"]}, version=t["published_version"], input_=t["input"], trigger="schedule")


METRICS = {
    "error_rate": """SELECT CASE WHEN count(*) >= 5 THEN 100.0 * count(*) FILTER (WHERE status IN ('failed','timed_out')) / count(*) END FROM agent_runs
                     WHERE project_id = $1 AND created_at > NOW() - make_interval(mins => $2) AND NOT metadata ? 'evaluation_id'""",
    "tool_error_rate": """SELECT CASE WHEN count(*) >= 5 THEN 100.0 * count(*) FILTER (WHERE status IN ('failed','timed_out')) / count(*) END FROM tool_executions
                          WHERE project_id = $1 AND created_at > NOW() - make_interval(mins => $2)""",
    "avg_latency_ms": """SELECT avg(duration_ms) FROM trace_spans WHERE project_id = $1 AND kind = 'llm' AND started_at > NOW() - make_interval(mins => $2)""",
    "queue_depth": "SELECT count(*) FROM jobs WHERE project_id = $1 AND status = 'queued' AND run_after <= NOW() AND $2::int IS NOT NULL",
    "approval_age": "SELECT extract(epoch FROM NOW() - min(created_at)) / 60 FROM approvals WHERE project_id = $1 AND status = 'pending' AND $2::int IS NOT NULL",
    "model_down": "SELECT count(*) FROM model_providers WHERE project_id = $1 AND status = 'active' AND health->>'status' = 'down' AND $2::int IS NOT NULL",
}
UNITS = {"error_rate": "{:.0f}% errors", "tool_error_rate": "{:.0f}% tool errors", "avg_latency_ms": "{:.0f} ms on average", "queue_depth": "{:.0f} jobs waiting",
         "approval_age": "an approval has been waiting for {:.0f} minutes", "model_down": "{:.0f} model providers not responding"}


async def evaluate_alerts(p: dict) -> None:
    async with db.tenant(p["organization_id"], p["id"]) as conn:
        for r in await conn.fetch("SELECT * FROM alert_rules WHERE project_id = $1 AND enabled", p["id"]):
            value = await conn.fetchval(METRICS[r["metric"]], p["id"], r["window_minutes"])
            firing = value is not None and float(value) >= float(r["threshold"])
            open_ = await conn.fetchrow("SELECT id FROM alerts WHERE rule_id = $1 AND status <> 'resolved'", r["id"])
            if firing and not open_:
                detail = i18n.t(UNITS[r["metric"]], float(value))
                aid = await conn.fetchval("INSERT INTO alerts (project_id, rule_id, severity, title, detail, value) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", p["id"], r["id"], r["severity"], r["name"], detail, float(value))
                await conn.execute("INSERT INTO notifications (project_id, type, title, body, payload) VALUES ($1,'alert',$2,$3,$4)", p["id"], r["name"], detail, {"alert_id": str(aid)})
                await emit(conn, org_id=p["organization_id"], project_id=p["id"], type_="alert.fired", data={"alert_id": str(aid), "metric": r["metric"], "value": float(value), "severity": r["severity"]})
            elif not firing and open_:
                await conn.execute("UPDATE alerts SET status = 'resolved', resolved_at = NOW() WHERE id = $1", open_["id"])


async def check_models(p: dict) -> None:
    async with db.tenant(p["organization_id"], p["id"]) as conn:
        ids = [r["id"] for r in await conn.fetch("SELECT id FROM model_providers WHERE project_id = $1 AND status = 'active'", p["id"])]
    for i in ids:
        await models.check_health(p["organization_id"], p["id"], i)


async def retention(p: dict) -> None:
    """Kurum ayarı retention_days: kapanmış konuşmalar, trace ve olaylar silinir. Audit kayıtlarına dokunulmaz."""
    async with db.tenant(p["organization_id"], p["id"]) as conn:
        days = (await conn.fetchval("SELECT settings FROM organizations")).get("retention_days")
        await conn.execute("DELETE FROM memory_records WHERE project_id = $1 AND expires_at < NOW()", p["id"])
        await conn.execute("DELETE FROM jobs WHERE project_id = $1 AND status = 'done' AND finished_at < NOW() - interval '2 days'", p["id"])
        await conn.execute("DELETE FROM run_events WHERE project_id = $1 AND created_at < NOW() - interval '7 days'", p["id"])
        if days:
            n = await conn.fetchval("""WITH d AS (DELETE FROM conversations WHERE project_id = $1 AND status IN ('resolved','closed') AND updated_at < NOW() - make_interval(days => $2) RETURNING id)
                                       SELECT count(*) FROM d""", p["id"], int(days))
            await conn.execute("DELETE FROM trace_spans WHERE project_id = $1 AND started_at < NOW() - make_interval(days => $2)", p["id"], int(days))
            await conn.execute("DELETE FROM events WHERE project_id = $1 AND created_at < NOW() - make_interval(days => $2)", p["id"], int(days))
            if n:
                await audit(conn, org_id=p["organization_id"], project_id=p["id"], action="retention.purge", resource_type="conversation", metadata={"deleted": n, "days": days})


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass


async def _lead(lock: asyncpg.Connection, stop: asyncio.Event) -> None:
    """Liderlik bu bağlantıya bağlıdır; bağlantı düşerse SELECT 1 hata verir ve başka süreç devralır."""
    tick = 0
    while not stop.is_set():
        await lock.fetchval("SELECT 1", timeout=5)
        while await dispatch_events() == 100:
            pass
        if tick % 4 == 0:
            for p in await _projects():
                await i18n.use_org(p["organization_id"])
                await expire_approvals(p)
                await run_schedules(p)
                if tick % 60 == 0:
                    await check_models(p)
                if tick % 20 == 0:
                    await evaluate_alerts(p)
                if tick % 7200 == 0:
                    await retention(p)
        tick += 1
        await _wait(stop, 0.5)


async def loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        lock = None
        try:
            lock = await asyncpg.connect(settings().database_url, timeout=10)
            while not stop.is_set() and not await lock.fetchval("SELECT pg_try_advisory_lock(471101)"):
                await _wait(stop, 3)
            await _lead(lock, stop)
        except Exception:
            log.exception("scheduler error; reconnecting")
            await _wait(stop, 3)
        finally:
            if lock:
                lock.terminate()
