"""Worker süreci.

    python -m ailon.workers.main                          bütün işler + zamanlayıcı (tek node)
    python -m ailon.workers.main --kinds agent_run,workflow_run
    python -m ailon.workers.main --kinds document --no-scheduler
"""
import argparse
import asyncio
import logging
import os
import signal
import socket
import time

import asyncpg
import psutil
from prometheus_client import Counter, Gauge, Histogram, start_http_server

from ..core import bus, cache, db, i18n
from ..core.config import settings
from ..core.tracing import exporter
from ..runtime import agent, channels, deploy, documents, evaluation, webhooks, workflow
from . import scheduler

log = logging.getLogger("ailon.worker")
HANDLERS = {"agent_run": agent.execute, "workflow_run": workflow.execute, "document": documents.process, "evaluation": evaluation.run,
            "deployment": deploy.run, "channel_delivery": channels.deliver, "webhook_delivery": webhooks.deliver}
JOBS = Counter("ailon_jobs_total", "Completed jobs", ["kind", "result"])
DURATION = Histogram("ailon_job_seconds", "Job duration", ["kind"], buckets=(.05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60, 300))
ACTIVE = Gauge("ailon_jobs_active", "Running jobs")


class Worker:
    def __init__(self, kinds: list[str], concurrency: int):
        self.kinds, self.concurrency = kinds, concurrency
        self.id = f"{socket.gethostname()}:{os.getpid()}"
        self.stop = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.done = 0

    async def claim(self) -> dict | None:
        try:
            async with db.system() as conn:
                return db.row(await conn.fetchrow("SELECT * FROM fn_claim_job($1, $2)", self.kinds, settings().job_lease_seconds))
        except asyncpg.UniqueViolationError:
            return None  # aynı konuşmanın işi başka worker'da; sonraki turda alınır

    async def _heartbeat(self, job: dict, task: asyncio.Task) -> None:
        while True:
            await asyncio.sleep(settings().job_lease_seconds / 3)
            async with db.tenant(job["organization_id"]) as conn:
                ok = await conn.fetchval("UPDATE jobs SET lease_expires_at = NOW() + make_interval(secs => $3) WHERE id = $1 AND lease_token = $2 AND status = 'running' RETURNING 1",
                                         job["id"], job["lease_token"], settings().job_lease_seconds)
            if not ok:
                log.warning("lease lost: %s %s", job["kind"], job["id"])
                task.cancel()
                return

    async def _finish(self, job: dict, sql: str, *args) -> None:
        async with db.tenant(job["organization_id"]) as conn:
            await conn.execute(f"UPDATE jobs SET lease_token = NULL, lease_expires_at = NULL, {sql} WHERE id = $1 AND lease_token = $2", job["id"], job["lease_token"], *args)

    async def run(self, job: dict) -> None:
        started = time.monotonic()
        beat = asyncio.create_task(self._heartbeat(job, asyncio.current_task()))
        kind, result = job["kind"], "ok"
        ACTIVE.inc()
        try:
            await i18n.use_org(job["organization_id"])
            await HANDLERS[kind](job)
            await self._finish(job, "status = 'done', finished_at = NOW()")
        except evaluation.Later as e:
            await self._finish(job, "status = 'queued', attempts = 0, run_after = NOW() + make_interval(secs => $3)", e.seconds)
        except agent.LeaseLost:
            result = "lease_lost"
        except asyncio.CancelledError:
            result = "cancelled"
            raise
        except Exception as e:
            result = "error"
            log.exception("job failed: %s %s", kind, job["id"])
            if job["attempts"] >= job["max_attempts"] and kind not in ("agent_run", "workflow_run") or job["attempts"] > job["max_attempts"]:
                await self._finish(job, "status = 'dead', finished_at = NOW(), last_error = $3", str(e)[:1000])
            else:
                await self._finish(job, "status = 'queued', last_error = $3, run_after = NOW() + make_interval(secs => $4)", str(e)[:1000], min(300.0, 1.5 * 2 ** job["attempts"]))
        finally:
            beat.cancel()
            ACTIVE.dec()
            self.done += 1
            JOBS.labels(kind, result).inc()
            DURATION.labels(kind).observe(time.monotonic() - started)

    async def report(self) -> None:
        psutil.cpu_percent()
        while True:
            vm, disk = psutil.virtual_memory(), psutil.disk_usage("/")
            stats = {"active": len(self.tasks), "done": self.done, "concurrency": self.concurrency, "cpu_percent": psutil.cpu_percent(), "cpu_count": psutil.cpu_count(),
                     "memory_percent": vm.percent, "memory_total": vm.total, "disk_percent": disk.percent, "disk_total": disk.total}
            async with db.system() as conn:
                await conn.execute("INSERT INTO workers (id, kinds, host, stats) VALUES ($1,$2,$3,$4) ON CONFLICT (id) DO UPDATE SET stats = excluded.stats, last_seen = NOW()",
                                   self.id, self.kinds, socket.gethostname(), stats)
                await conn.execute("DELETE FROM workers WHERE last_seen < NOW() - interval '10 minutes'")
            await asyncio.sleep(5)

    async def main(self, with_scheduler: bool) -> None:
        loop = asyncio.get_running_loop()
        for s in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(s, self.stop.set)
        await db.connect()
        side = [asyncio.create_task(self.report()), asyncio.create_task(exporter.loop())]
        if with_scheduler:
            side.append(asyncio.create_task(scheduler.loop(self.stop)))
        if "channel_delivery" in self.kinds:
            side.append(asyncio.create_task(channels.poll_telegram(self.stop)))
        log.info("worker ready: %s kinds=%s", self.id, ",".join(self.kinds))
        async with bus.Wakeup("ailon.jobs.*", poll=0.2) as wake:
            while not self.stop.is_set():
                try:
                    if len(self.tasks) >= self.concurrency:
                        await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
                        continue
                    job = await self.claim()
                except (asyncpg.PostgresError, OSError, asyncpg.InterfaceError) as e:
                    log.error("could not read the queue: %s", e)
                    await asyncio.sleep(2)
                    continue
                if job:
                    t = asyncio.create_task(self.run(job))
                    self.tasks.add(t)
                    t.add_done_callback(self.tasks.discard)
                    t.add_done_callback(lambda _: wake._event.set())
                else:
                    wake.poll = 0.2
                    waiter = asyncio.create_task(wake.wait())
                    stopper = asyncio.create_task(self.stop.wait())
                    await asyncio.wait({waiter, stopper}, return_when=asyncio.FIRST_COMPLETED, timeout=0.5)
                    waiter.cancel()
                    stopper.cancel()
        log.info("shutting down: waiting for %d jobs", len(self.tasks))
        if self.tasks:
            _, left = await asyncio.wait(self.tasks, timeout=20)
            for t in left:  # yarım kalan işi lease süresi dolunca başka worker devralır
                t.cancel()
        for t in side:
            t.cancel()
        await asyncio.gather(*side, return_exceptions=True)
        await exporter.flush()
        await bus.close()
        await db.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kinds", default=",".join(HANDLERS))
    ap.add_argument("--no-scheduler", action="store_true")
    ap.add_argument("--concurrency", type=int, default=settings().worker_concurrency)
    a = ap.parse_args()
    logging.basicConfig(level=settings().log_level.upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings().check()
    cache.client()
    if settings().metrics_port:
        try:
            start_http_server(settings().metrics_port)
        except OSError as e:
            log.warning("could not open the metrics port: %s", e)
    asyncio.run(Worker(a.kinds.split(","), a.concurrency).main(not a.no_scheduler))


if __name__ == "__main__":
    main()
