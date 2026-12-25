"""Redis: rate limit ve circuit breaker sayaçları. Redis yoksa süreç içi sayaca düşer (tek node geliştirme)."""
import time
from collections import defaultdict

from redis import asyncio as aioredis
from redis.exceptions import RedisError

from .config import settings

_client: aioredis.Redis | None = None
_local: dict[str, tuple[int, float]] = defaultdict(lambda: (0, 0.0))


def client() -> aioredis.Redis | None:
    global _client
    if _client is None and settings().redis_url:
        _client = aioredis.from_url(settings().redis_url, socket_timeout=1, socket_connect_timeout=1, decode_responses=True)
    return _client


async def incr(key: str, ttl: int) -> int:
    c = client()
    if c:
        try:
            async with c.pipeline(transaction=True) as p:
                n, _ = await p.incr(key).expire(key, ttl, nx=True).execute()
            return n
        except RedisError:
            pass
    count, until = _local[key]
    now = time.monotonic()
    count, until = (1, now + ttl) if until < now else (count + 1, until)
    _local[key] = (count, until)
    if len(_local) > 50_000:
        for k in [k for k, (_, u) in _local.items() if u < now]:
            _local.pop(k, None)
    return count


async def get_int(key: str) -> int:
    c = client()
    if c:
        try:
            return int(await c.get(key) or 0)
        except RedisError:
            pass
    count, until = _local.get(key, (0, 0.0))
    return count if until >= time.monotonic() else 0


async def delete(key: str) -> None:
    c = client()
    if c:
        try:
            await c.delete(key)
        except RedisError:
            pass
    _local.pop(key, None)


async def rate_limit(key: str, limit: int) -> tuple[bool, int, int]:
    """(izin, kalan, sıfırlanma_sn) — dakikalık sabit pencere."""
    now = int(time.time())
    reset = 60 - now % 60
    n = await incr(f"rl:{key}:{now // 60}", 70)
    return n <= limit, max(0, limit - n), reset
