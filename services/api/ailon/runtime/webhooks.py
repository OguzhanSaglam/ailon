"""Giden webhook'lar: HMAC-SHA256 imza, üstel tekrar, teslimat geçmişi."""
import hashlib
import hmac
import time

from ..core import db, egress, secretstore
from ..core.audit import enqueue
from ..core.errors import AppError


def sign(secret: str, timestamp: int, body: bytes) -> str:
    return f"t={timestamp},v1=" + hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


async def fan_out(conn, ev: dict) -> None:
    """Olayı dinleyen uç noktalar için teslimat kaydı açar (aynı olay bir uç noktaya bir kez)."""
    payload = {"id": f"evt_{ev['id']}", "type": ev["type"], "created_at": ev["created_at"].isoformat(), "organization_id": str(ev["organization_id"]),
               "project_id": str(ev["project_id"]), "trace_id": ev["trace_id"], "data": ev["data"]}
    for h in await conn.fetch("SELECT id FROM webhook_endpoints WHERE project_id = $1 AND status = 'active' AND (events ? $2 OR events ? '*')", ev["project_id"], ev["type"]):
        did = await conn.fetchval("INSERT INTO webhook_deliveries (endpoint_id, event_id, event_type, payload) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING RETURNING id",
                                  h["id"], payload["id"], ev["type"], payload)
        if did:
            await enqueue(conn, org_id=ev["organization_id"], project_id=ev["project_id"], kind="webhook_delivery", ref_id=did, max_attempts=6)


async def deliver(job: dict) -> None:
    org, project = job["organization_id"], job["project_id"]
    async with db.tenant(org, project) as conn:
        d = await conn.fetchrow("SELECT d.*, w.url, w.secret_reference, w.status AS endpoint_status FROM webhook_deliveries d JOIN webhook_endpoints w ON w.id = d.endpoint_id WHERE d.id = $1", job["ref_id"])
        if not d or d["status"] == "delivered" or d["endpoint_status"] != "active":
            return
        secret = await secretstore.resolve(conn, org, d["secret_reference"])
        await conn.execute("UPDATE webhook_deliveries SET attempts = attempts + 1 WHERE id = $1", d["id"])
        external = (await conn.fetchval("SELECT settings FROM projects WHERE id = $1", project)).get("allow_external_webhooks", True)
    body = db.dumps(d["payload"]).encode()
    ts = int(time.time())
    headers = {"Content-Type": "application/json", "X-AILON-Event": d["event_type"], "X-AILON-Delivery": str(d["id"])}
    if secret:
        headers["X-AILON-Signature"] = sign(secret, ts, body)
    error = None
    try:
        r = await egress.request("POST", d["url"], allow_external=external, content=body, headers=headers, timeout=10)
        if r.status_code >= 300:
            error = f"HTTP {r.status_code}"
    except AppError as e:
        error = e.message
    except Exception as e:
        error = type(e).__name__
    async with db.tenant(org, project) as conn:
        await conn.execute("UPDATE webhook_deliveries SET status = $2::text, last_error = $3, delivered_at = CASE WHEN $2::text = 'delivered' THEN NOW() END WHERE id = $1",
                           d["id"], "delivered" if not error else "failed" if job["attempts"] >= job["max_attempts"] else "pending", error)
    if error:
        raise RuntimeError(error)
