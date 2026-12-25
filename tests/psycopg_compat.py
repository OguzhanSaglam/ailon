"""asyncpg'yi eşzamanlı testlerden kullanmak için ince sarmalayıcı."""
import asyncio
import json

import asyncpg


async def _with(url, fn):
    c = await asyncpg.connect(url)
    try:
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        return await fn(c)
    finally:
        await c.close()


def run(url, *stmts):
    async def f(c):
        for s in stmts:
            await c.execute(s)
    asyncio.run(_with(url, f))


def fetch(url, q, *args, org=None):
    async def f(c):
        async with c.transaction():
            if org:
                await c.execute("SELECT set_config('app.current_organization_id', $1, true)", str(org))
            return [dict(r) for r in await c.fetch(q, *args)]
    return asyncio.run(_with(url, f))


def insert_demo(url, pid, kind, key, data):
    fetch(url, "INSERT INTO demo_resources VALUES ($1::text::uuid,$2,$3,$4)", pid, kind, key, data)
