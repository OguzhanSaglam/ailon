"""NATS: domain olayları ve worker uyandırma. Doğruluk PostgreSQL'dedir; NATS yoksa worker'lar yoklamaya döner."""
import asyncio
import json
import logging

import nats

from .config import settings

log = logging.getLogger("ailon.bus")
_nc: nats.NATS | None = None
_lock = asyncio.Lock()


async def client() -> nats.NATS | None:
    global _nc
    if not settings().nats_url:
        return None
    if _nc and _nc.is_connected:
        return _nc
    async with _lock:
        if _nc and not _nc.is_closed:
            return _nc if _nc.is_connected else None
        try:
            async def quiet(e):
                log.debug("nats: %s", e)
            _nc = await nats.connect(settings().nats_url, connect_timeout=2, max_reconnect_attempts=-1, error_cb=quiet)
        except Exception as e:  # NATS düşse de istek akışı sürer
            log.warning("NATS bağlantısı kurulamadı: %s", e)
            return None
    return _nc


async def publish(subject: str, payload: dict | None = None) -> None:
    nc = await client()
    if nc:
        try:
            await nc.publish(subject, json.dumps(payload or {}, default=str, ensure_ascii=False).encode())
        except Exception as e:
            log.warning("NATS yayını başarısız (%s): %s", subject, e)


class Wakeup:
    """Bir subject'i dinler; wait() mesajı ya da zaman aşımını bekler."""

    def __init__(self, *subjects: str, poll: float = 0.5):
        self.subjects, self.poll = subjects, poll
        self._event, self._subs = asyncio.Event(), []

    async def __aenter__(self):
        nc = await client()
        if nc:
            async def cb(_):
                self._event.set()
            for s in self.subjects:
                self._subs.append(await nc.subscribe(s, cb=cb))
        return self

    async def __aexit__(self, *_):
        for s in self._subs:
            try:
                await s.unsubscribe()
            except Exception:
                pass

    async def wait(self) -> None:
        # NATS varken seyrek, yokken sık yoklama
        try:
            await asyncio.wait_for(self._event.wait(), 2.0 if self._subs else self.poll)
        except TimeoutError:
            pass
        self._event.clear()


async def close() -> None:
    global _nc
    if _nc:
        await _nc.close()
        _nc = None
