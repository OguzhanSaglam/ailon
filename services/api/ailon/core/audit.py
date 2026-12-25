"""Denetim kaydı ve domain olayları. İkisi de iş verisiyle aynı transaction'da yazılır."""
from uuid import UUID

from .security import redact


async def audit(conn, *, org_id, action: str, resource_type: str, resource_id=None, result: str = "success", project_id=None,
                actor_type: str = "system", actor_id=None, request_id: str | None = None, ip: str | None = None,
                metadata: dict | None = None) -> None:
    await conn.execute(
        """INSERT INTO audit_logs (organization_id, project_id, actor_type, actor_id, action, resource_type, resource_id, result,
                                   request_id, ip_address, metadata) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::text::inet,$11)""",
        org_id, project_id, actor_type, actor_id, action, resource_type, resource_id, result, request_id, ip, redact(metadata or {}))


async def emit(conn, *, org_id, project_id, type_: str, data: dict, trace_id: str | None = None) -> UUID:
    return await conn.fetchval("INSERT INTO events (organization_id, project_id, type, trace_id, data) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                               org_id, project_id, type_, trace_id, data)


async def enqueue(conn, *, org_id, project_id, kind: str, ref_id=None, payload: dict | None = None, concurrency_key: str | None = None,
                  delay: float = 0, max_attempts: int = 5, priority: int = 0) -> UUID:
    return await conn.fetchval(
        """INSERT INTO jobs (organization_id, project_id, kind, ref_id, payload, concurrency_key, max_attempts, priority, run_after, created_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8, clock_timestamp() + make_interval(secs => $9), clock_timestamp()) RETURNING id""",
        org_id, project_id, kind, ref_id, payload or {}, concurrency_key, max_attempts, priority, float(delay))
