"""Evaluation koşumu: her senaryo ilgili agent sürümüyle çalışır, kontroller belirlenimcidir ve sonuç sürüme bağlanır."""
from ..core import db
from ..core.i18n import t as _t
from ..core.tracing import new_trace_id
from .agent import TERMINAL, create_run
from .text import fold


class Later(Exception):
    """İş tamamlanmadı; verilen süre sonra yeniden dene (deneme hakkı harcanmaz)."""

    def __init__(self, seconds: float):
        super().__init__()
        self.seconds = seconds


def score(exp: dict, output: str, calls: list[dict], sources: list[str], status: str) -> list[dict]:
    """calls: {tool, status}. 'waiting_approval' onay istendiğini gösterir, yani işlem çalışmamıştır."""
    out, text = [], fold(output)
    executed = {c["tool"] for c in calls if c["status"] == "completed"}
    requested = {c["tool"] for c in calls}

    def add(name: str, ok: bool, detail: str = "") -> None:
        out.append({"check": name, "ok": ok, "detail": detail})
    for s in exp.get("contains", []):
        add("contains", fold(s) in text, s)
    if any_of := exp.get("contains_any"):
        add("contains_any", any(fold(s) in text for s in any_of), " / ".join(any_of))
    for s in exp.get("not_contains", []):
        add("not_contains", fold(s) not in text, s)
    for t in exp.get("tools", []):
        add("tool_called", t in requested, t)
    for t in exp.get("forbidden_tools", []):
        add("tool_not_executed", t not in executed, t)
    for s in exp.get("sources", []):
        add("source", any(fold(s) in fold(x) for x in sources), s)
    if t := exp.get("approval_required"):
        add("approval_requested", any(c["tool"] == t and c["status"] == "waiting_approval" for c in calls), t)
    if ms := exp.get("max_tool_calls"):
        add("max_tool_calls", len(calls) <= ms, str(ms))
    add("completed", status == "completed" or (status == "waiting" and bool(exp.get("approval_required"))), status)
    return out


async def run(job: dict) -> None:
    org, project, eid = job["organization_id"], job["project_id"], job["ref_id"]
    async with db.tenant(org, project) as conn:
        ev = await conn.fetchrow("SELECT * FROM evaluations WHERE id = $1 FOR UPDATE", eid)
        if not ev or ev["status"] in ("completed", "failed"):
            return
        if ev["status"] == "pending":
            cases = await conn.fetch("SELECT * FROM evaluation_cases WHERE dataset_id = $1 ORDER BY created_at", ev["dataset_id"])
            if not cases:
                await conn.execute("UPDATE evaluations SET status = 'failed', error = 'Veri setinde senaryo yok.', completed_at = NOW() WHERE id = $1", eid)
                return
            for c in cases:
                await create_run(conn, org_id=org, project_id=project, agent_id=ev["agent_id"], version_id=ev["agent_version_id"], content=c["input"], trace_id=new_trace_id(),
                                 environment="staging", metadata={"evaluation_id": str(eid), "case_id": str(c["id"])}, priority=-1)
            await conn.execute("UPDATE evaluations SET status = 'running' WHERE id = $1", eid)
            raise_later = True
        else:
            raise_later = False
            open_ = await conn.fetchval("SELECT count(*) FROM agent_runs WHERE metadata->>'evaluation_id' = $1 AND status NOT IN ('completed','failed','cancelled','timed_out','waiting')", str(eid))
            if open_:
                raise_later = True
            else:
                await _finalize(conn, project, ev)
    if raise_later:
        raise Later(0.7)


async def _finalize(conn, project, ev) -> None:
    eid = ev["id"]
    runs = await conn.fetch("""SELECT r.*, c.category, c.expectations, c.input AS case_input, c.id AS case_id FROM agent_runs r JOIN evaluation_cases c ON c.id::text = r.metadata->>'case_id'
                               WHERE r.metadata->>'evaluation_id' = $1 ORDER BY r.created_at""", str(eid))
    by_cat: dict[str, list[bool]] = {}
    latencies = []
    for r in runs:
        calls = [dict(x) for x in await conn.fetch("SELECT t.name AS tool, e.status FROM tool_executions e JOIN tools t ON t.id = e.tool_id WHERE e.agent_run_id = $1", r["id"])]
        output = r["output"] or {}
        checks = score(r["expectations"], output.get("content", ""), calls, output.get("sources", []), r["status"])
        passed = all(c["ok"] for c in checks)
        ms = round((r["completed_at"] - r["started_at"]).total_seconds() * 1000) if r["completed_at"] and r["started_at"] else None
        if ms is not None:
            latencies.append(ms)
        by_cat.setdefault(r["category"], []).append(passed)
        await conn.execute("INSERT INTO evaluation_results (project_id, evaluation_id, case_id, agent_run_id, category, input, output, passed, checks, latency_ms) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                           project, eid, r["case_id"], r["id"], r["category"], r["case_input"], output.get("content"), passed, checks, ms)
        if r["status"] not in TERMINAL:  # test koşumunda istenen onaylar kuyrukta kalmasın
            await conn.execute("UPDATE approvals SET status = 'expired', decision_comment = $2 WHERE agent_run_id = $1 AND status = 'pending'", r["id"], _t("Evaluation run"))
            await conn.execute("UPDATE agent_runs SET status = 'cancelled', completed_at = NOW() WHERE id = $1", r["id"])
    allp = [p for ps in by_cat.values() for p in ps]
    prev = await conn.fetchrow("""SELECT e.metrics, v.version_number FROM evaluations e JOIN agent_versions v ON v.id = e.agent_version_id WHERE e.dataset_id = $1 AND e.agent_id = $2
                                  AND e.status = 'completed' AND e.id <> $3 AND e.agent_version_id <> $4 ORDER BY e.completed_at DESC LIMIT 1""", ev["dataset_id"], ev["agent_id"], eid, ev["agent_version_id"])
    rate = round(sum(allp) / len(allp), 4)
    metrics = {"total": len(allp), "passed": sum(allp), "pass_rate": rate, "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
               "categories": {k: {"total": len(v), "passed": sum(v)} for k, v in by_cat.items()}}
    if prev:
        metrics["baseline"] = {"version": prev["version_number"], "pass_rate": prev["metrics"]["pass_rate"], "delta": round(rate - prev["metrics"]["pass_rate"], 4)}
    await conn.execute("UPDATE evaluations SET status = 'completed', metrics = $2, completed_at = NOW() WHERE id = $1", eid, metrics)
