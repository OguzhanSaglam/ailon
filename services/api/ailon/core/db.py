"""PostgreSQL erişimi. Bütün iş sorguları tenant() içinde çalışır; bağlam yoksa RLS hiçbir satır göstermez."""
import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import asyncpg

from .config import settings

_pool: asyncpg.Pool | None = None


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


async def _init(conn: asyncpg.Connection) -> None:
    for t in ("jsonb", "json"):
        await conn.set_type_codec(t, encoder=dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("numeric", encoder=str, decoder=float, schema="pg_catalog", format="text")


async def connect() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(settings().database_url, min_size=1, max_size=settings().db_pool_size, init=_init,
                                          command_timeout=30)
    return _pool


async def close() -> None:
    global _pool
    if _pool:
        try:
            await asyncio.wait_for(_pool.close(), 5)
        except TimeoutError:
            _pool.terminate()
        _pool = None


async def set_tenant(conn: asyncpg.Connection, org_id: UUID | str, project_id: UUID | str | None = None) -> None:
    await conn.execute(
        "SELECT set_config('app.current_organization_id', $1, true), set_config('app.current_project_id', $2, true)",
        str(org_id), str(project_id or ""))


@asynccontextmanager
async def tenant(org_id: UUID | str, project_id: UUID | str | None = None):
    """Tenant bağlamlı transaction."""
    pool = await connect()
    async with pool.acquire() as conn, conn.transaction():
        await set_tenant(conn, org_id, project_id)
        yield conn


@asynccontextmanager
async def system():
    """Tenant bağlamı olmadan; yalnızca fn_* SECURITY DEFINER fonksiyonları iş görür."""
    pool = await connect()
    async with pool.acquire() as conn, conn.transaction():
        yield conn


def row(r: asyncpg.Record | None) -> dict | None:
    return dict(r) if r is not None else None


def rows(rs: list[asyncpg.Record]) -> list[dict]:
    return [dict(r) for r in rs]


async def page(conn, sql: str, args: list, page: int, page_size: int, order: str) -> dict:
    total = await conn.fetchval(f"SELECT count(*) FROM ({sql}) q", *args)
    items = await conn.fetch(f"{sql} ORDER BY {order} LIMIT {int(page_size)} OFFSET {int((page - 1) * page_size)}", *args)
    return {"items": rows(items), "total": total, "page": page, "page_size": page_size}


async def patch(conn, table: str, id_: UUID | str, values: dict, jsonb: tuple[str, ...] = ()) -> None:
    """table ve kolon adları yalnızca koddan gelir, istekten değil."""
    if not values:
        return
    sets = ", ".join(f"{k} = ${i}" for i, k in enumerate(values, 2))
    await conn.execute(f"UPDATE {table} SET {sets} WHERE id = $1", id_, *values.values())
