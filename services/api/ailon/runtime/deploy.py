"""Asenkron deployment: ön kontroller geçerse sürüm ortamda etkinleşir, geçmezse mevcut sürüm yerinde kalır."""
from uuid import UUID

from ..core import db
from ..core.audit import audit, emit
from ..core.i18n import t as _t
from . import models


async def _checks(conn, dep: dict, definition: dict) -> list[dict]:
    out = []
    names = definition.get("tools", [])
    have = {r["name"] for r in await conn.fetch("SELECT name FROM tools WHERE project_id = $1 AND status = 'active' AND name = ANY($2::text[])", dep["project_id"], names)}
    missing = [n for n in names if n not in have]
    out.append({"check": "tools", "ok": not missing, "detail": ", ".join(missing)})
    kbs = [UUID(k) for k in definition.get("knowledge_bases", [])]
    n = await conn.fetchval("SELECT count(*) FROM knowledge_bases WHERE project_id = $1 AND id = ANY($2::uuid[])", dep["project_id"], kbs)
    out.append({"check": "knowledge_bases", "ok": n == len(kbs), "detail": ""})
    need = (await conn.fetchval("SELECT settings FROM projects WHERE id = $1", dep["project_id"])).get("min_eval_pass_rate")
    if need and dep["environment"] == "production" and not dep["runtime_config"].get("rollback_of"):
        rate = await conn.fetchval("SELECT metrics->>'pass_rate' FROM evaluations WHERE agent_version_id = $1 AND status = 'completed' ORDER BY completed_at DESC LIMIT 1", dep["agent_version_id"])
        ok = rate is not None and float(rate) >= float(need)
        out.append({"check": "evaluation_gate", "ok": ok, "detail": _t("required {:.0%}, ", float(need)) + (_t("measured {:.0%}", float(rate)) if rate is not None else _t("no evaluation for this version"))})
    return out


async def run(job: dict) -> None:
    org, project = job["organization_id"], job["project_id"]
    async with db.tenant(org, project) as conn:
        dep = db.row(await conn.fetchrow("SELECT d.*, v.definition, v.version_number FROM deployments d JOIN agent_versions v ON v.id = d.agent_version_id WHERE d.id = $1", job["ref_id"]))
        if not dep or dep["status"] not in ("pending", "deploying"):
            return
        await conn.execute("UPDATE deployments SET status = 'deploying' WHERE id = $1", dep["id"])
        checks = await _checks(conn, dep, dep["definition"])
    m = dep["definition"]["model"]
    ok = False
    for pid in filter(None, (m["provider_id"], m.get("fallback", {}).get("provider_id"))):
        h = await models.check_health(org, project, UUID(pid))
        ok = ok or h["status"] != "down"
    checks.append({"check": "model", "ok": ok, "detail": "" if ok else _t("Model provider is not responding")})
    async with db.tenant(org, project) as conn:
        await conn.execute("SELECT 1 FROM agents WHERE id = $1 FOR UPDATE", dep["agent_id"])
        good = all(c["ok"] for c in checks)
        cfg = {**dep["runtime_config"], "checks": checks}
        if good:
            if dep["strategy"] == "canary":  # önceki tek kararlı sürüm yanında kalır
                keep = await conn.fetchval("SELECT id FROM deployments WHERE agent_id = $1 AND environment = $2 AND status = 'active' AND strategy <> 'canary' ORDER BY deployed_at DESC LIMIT 1", dep["agent_id"], dep["environment"])
            else:
                keep = None
            await conn.execute("UPDATE deployments SET status = 'disabled' WHERE agent_id = $1 AND environment = $2 AND status = 'active' AND id IS DISTINCT FROM $3", dep["agent_id"], dep["environment"], keep)
            if old := dep["runtime_config"].get("rollback_of"):
                await conn.execute("UPDATE deployments SET status = 'rolled_back' WHERE id = $1", UUID(old))
            await conn.execute("UPDATE deployments SET status = 'active', deployed_at = clock_timestamp(), runtime_config = $2 WHERE id = $1", dep["id"], cfg)
            if dep["environment"] == "production" and dep["strategy"] != "canary":
                await conn.execute("UPDATE agents SET status = 'active', active_version_id = $2 WHERE id = $1", dep["agent_id"], dep["agent_version_id"])
            else:
                await conn.execute("UPDATE agents SET status = 'testing' WHERE id = $1 AND status = 'draft'", dep["agent_id"])
        else:
            await conn.execute("UPDATE deployments SET status = 'failed', runtime_config = $2 WHERE id = $1", dep["id"], cfg)
        await audit(conn, org_id=org, project_id=project, action="deployment.activated" if good else "deployment.failed", resource_type="deployment", resource_id=dep["id"],
                    result="success" if good else "failure", metadata={"version": dep["version_number"], "environment": dep["environment"], "checks": checks})
        await emit(conn, org_id=org, project_id=project, type_="agent.deployment." + ("activated" if good else "failed"),
                   data={"deployment_id": str(dep["id"]), "agent_id": str(dep["agent_id"]), "version": dep["version_number"], "environment": dep["environment"]})
