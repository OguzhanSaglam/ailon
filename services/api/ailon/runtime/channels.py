"""Kanal adapter'ları. Runtime kanal tipini bilmez; burada ChannelMessage'a çevrilir ve yanıt geri gönderilir."""
import asyncio
import logging

import httpx

from ..core import db, secretstore
from ..core.config import settings
from ..core.errors import AppError
from ..core.i18n import t as _t
from .resolve import after_receive, receive

log = logging.getLogger("ailon.channels")


class DeliveryError(Exception):
    pass


async def telegram_call(token: str, method: str, payload: dict | None = None, timeout: float = 15) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"{settings().telegram_api_base}/bot{token}/{method}", json=payload or {})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        # Hata metni URL'yi, URL de bot belirtecini içerir; olduğu gibi yazılmaz
        raise DeliveryError(_t("Telegram could not be reached: {}", type(e).__name__)) from None
    if not data.get("ok"):
        raise DeliveryError(f"Telegram: {data.get('description', r.status_code)}")
    return data["result"]


def telegram_message(update: dict) -> dict | None:
    """Telegram update → ChannelMessage. Metin dışı güncellemeler yok sayılır."""
    m = update.get("message")
    if not m or not m.get("text"):
        return None
    return {"channel": "telegram", "external_user_id": str(m["from"]["id"]), "external_conversation_id": str(m["chat"]["id"]), "external_message_id": str(m["message_id"]),
            "message": {"type": "text", "text": m["text"][:8000]}, "metadata": {"locale": m["from"].get("language_code"), "display_name": m["from"].get("first_name")}}


async def ingest_telegram(org_id, project_id, channel: dict, update: dict) -> dict | None:
    msg = telegram_message(update)
    if not msg:
        return None
    async with db.tenant(org_id, project_id) as conn:
        r = await receive(conn, org_id=org_id, project_id=project_id, channel=channel, external_user_id=msg["external_user_id"],
                          external_conversation_id=msg["external_conversation_id"], text=msg["message"]["text"], external_message_id=msg["external_message_id"], metadata=msg["metadata"])
    return await after_receive(r)


async def deliver(job: dict) -> None:
    """Giden mesajı kanala iletir; hata olursa iş üstel beklemeyle yeniden denenir."""
    async with db.tenant(job["organization_id"], job["project_id"]) as conn:
        m = await conn.fetchrow("""SELECT m.id, m.content, m.delivery_status, c.external_conversation_id, ch.id AS channel_id, ch.channel_type, ch.secret_reference
                                   FROM messages m JOIN conversations c ON c.id = m.conversation_id JOIN channels ch ON ch.id = c.channel_id WHERE m.id = $1""", job["ref_id"])
        if not m or m["delivery_status"] == "delivered" or m["channel_type"] != "telegram":
            return
        token = await secretstore.resolve(conn, job["organization_id"], m["secret_reference"])
    try:
        await telegram_call(token, "sendMessage", {"chat_id": m["external_conversation_id"], "text": m["content"].get("text", "")[:4096]})
    except DeliveryError as e:
        async with db.tenant(job["organization_id"], job["project_id"]) as conn:
            await conn.execute("UPDATE messages SET delivery_status = 'failed' WHERE id = $1", m["id"])
            await conn.execute("UPDATE channels SET last_error = $2 WHERE id = $1", m["channel_id"], str(e)[:500])
        raise
    async with db.tenant(job["organization_id"], job["project_id"]) as conn:
        await conn.execute("UPDATE messages SET delivery_status = 'delivered' WHERE id = $1", m["id"])
        await conn.execute("UPDATE channels SET last_error = NULL WHERE id = $1 AND last_error IS NOT NULL", m["channel_id"])


async def poll_telegram(stop: asyncio.Event) -> None:
    """Dışarıdan erişilemeyen on-prem kurulum için: webhook yerine getUpdates ile uzun yoklama."""
    tasks: dict = {}

    async def loop(ch: dict) -> None:
        offset = 0
        while not stop.is_set():
            try:
                async with db.tenant(ch["organization_id"], ch["project_id"]) as conn:
                    c = db.row(await conn.fetchrow("SELECT * FROM channels WHERE id = $1 AND status = 'active'", ch["id"]))
                    if not c or c["config"].get("mode") != "polling":
                        return
                    token = await secretstore.resolve(conn, ch["organization_id"], c["secret_reference"])
                for u in await telegram_call(token, "getUpdates", {"offset": offset, "timeout": 20, "allowed_updates": ["message"]}, timeout=30):
                    offset = u["update_id"] + 1
                    await ingest_telegram(ch["organization_id"], ch["project_id"], c, u)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                message = e.message if isinstance(e, AppError) else str(e)
                log.warning("telegram polling error (%s): %s", ch["id"], message)
                async with db.tenant(ch["organization_id"], ch["project_id"]) as conn:
                    await conn.execute("UPDATE channels SET last_error = $2 WHERE id = $1", ch["id"], message[:500])
                await asyncio.sleep(5)
    while not stop.is_set():
        async with db.system() as conn:
            active = [dict(r) for r in await conn.fetch("SELECT * FROM fn_polling_channels()")]
        for ch in active:
            if ch["id"] not in tasks or tasks[ch["id"]].done():
                tasks[ch["id"]] = asyncio.create_task(loop(ch))
        try:
            await asyncio.wait_for(stop.wait(), 5)
        except TimeoutError:
            pass
    for t in tasks.values():
        t.cancel()
