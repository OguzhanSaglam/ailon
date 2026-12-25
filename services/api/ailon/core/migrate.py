"""Migration çalıştırıcı: database/migrations/*.sql dosyalarını sırayla, checksum ile uygular.

    python -m ailon.core.migrate
"""
import asyncio
import hashlib
from pathlib import Path
from urllib.parse import unquote, urlparse

import asyncpg

from .config import settings


async def migrate() -> list[str]:
    s = settings()
    app = urlparse(s.database_url)
    conn = await asyncpg.connect(s.admin_database_url)
    applied: list[str] = []
    try:
        await conn.execute("SELECT pg_advisory_lock(4711)")
        if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = 'ailon_app'"):
            await conn.execute("CREATE ROLE ailon_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
        if app.username == "ailon_app" and app.password:
            pw = await conn.fetchval("SELECT quote_literal($1::text)", unquote(app.password))
            await conn.execute(f"ALTER ROLE ailon_app PASSWORD {pw}")
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                           "(name TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
        done = {r["name"]: r["checksum"] for r in await conn.fetch("SELECT name, checksum FROM schema_migrations")}
        for f in sorted(Path(s.migrations_dir).glob("*.sql")):
            sql = f.read_text()
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if f.name in done:
                if done[f.name] != checksum:
                    raise RuntimeError(f"{f.name} was changed after it was applied; add a new migration instead")
                continue
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations (name, checksum) VALUES ($1, $2)", f.name, checksum)
            applied.append(f.name)
    finally:
        await conn.close()
    return applied


if __name__ == "__main__":
    result = asyncio.run(migrate())
    print("\n".join(f"applied: {n}" for n in result) or "schema is up to date")
