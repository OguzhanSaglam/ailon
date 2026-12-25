"""Yük testi: N eşzamanlı agent çalışması, uçtan uca (kuyruk → worker → model → kayıt).

    python tests/performance/load.py --api http://localhost:8000/api/v1 --key ailon_... --agent <id> --runs 1000
Model gecikmesi sonuca dahildir; AILON'un kendi yükünü ölçmek için hızlı bir model (demo sunucusu, test-scripted) kullanın.
"""
import argparse
import asyncio
import statistics
import time

import httpx


async def main(a) -> None:
    async with httpx.AsyncClient(base_url=a.api, headers={"X-API-Key": a.key}, timeout=120, limits=httpx.Limits(max_connections=a.clients)) as c:
        t0 = time.perf_counter()
        lat: list[float] = []

        async def start(i: int) -> str:
            t = time.perf_counter()
            r = await c.post(f"/agents/{a.agent}/runs", json={"input": {"content": f"yük {i}"}})
            r.raise_for_status()
            lat.append(time.perf_counter() - t)
            return r.json()["run_id"]
        ids = await asyncio.gather(*(start(i) for i in range(a.runs)))
        t1 = time.perf_counter()
        want, done = set(ids), {}
        while len(done) < a.runs:
            await asyncio.sleep(0.5)
            page = 1
            while True:
                r = (await c.get("/runs", params={"agent_id": a.agent, "page": page, "page_size": 100})).json()
                for x in r["items"]:
                    if x["id"] in want and x["status"] in ("completed", "failed", "timed_out"):
                        done[x["id"]] = x
                if page * 100 >= min(r["total"], a.runs):
                    break
                page += 1
            if time.perf_counter() - t1 > a.timeout:
                break
        t2 = time.perf_counter()
        ok = sum(x["status"] == "completed" for x in done.values())
        q = statistics.quantiles(lat, n=100)
        dur = sorted(x["duration_ms"] for x in done.values())
        print(f"{a.runs} çalışma: {ok} başarılı, {len(done) - ok} hatalı, {a.runs - len(done)} bitmedi")
        print(f"kabul: {t1 - t0:.1f} sn, p50 {q[49] * 1000:.0f} ms, p95 {q[94] * 1000:.0f} ms")
        print(f"tamamlanma: {t2 - t0:.1f} sn, {len(done) / (t2 - t0):.0f} çalışma/sn; run süresi (kuyruk dahil) p50 {dur[len(dur) // 2]} ms, p95 {dur[int(len(dur) * .95)]} ms")


p = argparse.ArgumentParser()
p.add_argument("--api", default="http://localhost:8000/api/v1")
p.add_argument("--key", required=True)
p.add_argument("--agent", required=True)
p.add_argument("--runs", type=int, default=1000)
p.add_argument("--clients", type=int, default=50)
p.add_argument("--timeout", type=float, default=600)
asyncio.run(main(p.parse_args()))
