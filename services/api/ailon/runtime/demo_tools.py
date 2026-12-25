"""ÖRNEK entegrasyonlar. Yalnızca DEMO_MODE=true iken yüklenir; veri demo_resources tablosundan gelir, gerçek bir sisteme bağlanmaz."""
from ..core import db
from .builtin_tools import ToolContext, ToolFailure, handler


async def _demo(ctx: ToolContext, kind: str, key: str) -> dict:
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        data = await conn.fetchval("SELECT data FROM demo_resources WHERE project_id = $1 AND kind = $2 AND lower(key) = lower($3)",
                                   ctx.project_id, kind, key)
    if data is None:
        raise ToolFailure(f"Kayıt bulunamadı: {key}")
    return data


@handler("get_server_status")
async def server_status(ctx: ToolContext, hostname: str) -> dict:
    return {"hostname": hostname, **await _demo(ctx, "server", hostname)}


@handler("restart_service")
async def restart_service(ctx: ToolContext, hostname: str, service: str) -> dict:
    async with db.tenant(ctx.org_id, ctx.project_id) as conn:
        data = await conn.fetchval("SELECT data FROM demo_resources WHERE project_id = $1 AND kind = 'server' AND lower(key) = lower($2) FOR UPDATE",
                                   ctx.project_id, hostname)
        if data is None:
            raise ToolFailure(f"Sunucu bulunamadı: {hostname}")
        if service not in data["services"]:
            raise ToolFailure(f"{hostname} üzerinde '{service}' servisi yok.")
        before = data["services"][service]
        data["services"][service] = "up"
        data["restarts"] = data.get("restarts", 0) + 1
        data["reachable"] = all(s == "up" for s in data["services"].values())
        await conn.execute("UPDATE demo_resources SET data = $3 WHERE project_id = $1 AND kind = 'server' AND lower(key) = lower($2)",
                           ctx.project_id, hostname, data)
    return {"hostname": hostname, "service": service, "before": before, "after": "up", "reachable": data["reachable"]}


@handler("get_customer")
async def get_customer(ctx: ToolContext, customer_id: str) -> dict:
    return {"customer_id": customer_id, **await _demo(ctx, "customer", customer_id)}


@handler("get_order_status")
async def get_order(ctx: ToolContext, order_id: str) -> dict:
    return {"order_id": order_id, **await _demo(ctx, "order", order_id)}
