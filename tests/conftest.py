"""Testler gerçek PostgreSQL, Redis ve NATS üzerinde; API, worker ve model sunucusu ayrı süreçlerde çalışır. Hiçbir AILON bileşeni taklit edilmez."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg_compat as pg
import pytest

ROOT = Path(__file__).resolve().parents[1]
API, LLM, STUB = 8100, 9910, 9911
ADMIN = os.environ.get("TEST_ADMIN_URL", "postgresql://ailon:ailon_dev_password@localhost:5432")
DB = "ailon_test"
PW = "test-parola-2026"
ENV = {**os.environ, "ADMIN_DATABASE_URL": f"{ADMIN}/{DB}", "DATABASE_URL": f"{ADMIN.replace('ailon:ailon_dev_password', 'ailon_app:ailon_app_dev')}/{DB}",
       "REDIS_URL": os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/5"), "NATS_URL": os.environ.get("TEST_NATS_URL", ""), "STORAGE_PATH": "/tmp/ailon-test-files",
       "INTERNAL_TOOL_HOSTS": f"localhost:{STUB},127.0.0.1:{STUB}", "TELEGRAM_API_BASE": f"http://localhost:{STUB}/telegram", "LLM_TIMEOUT_SECONDS": "3", "JOB_LEASE_SECONDS": "4",
       "METRICS_PORT": "0", "API_RATE_LIMIT_PER_MINUTE": "100000", "LOGIN_RATE_LIMIT_PER_MINUTE": "1000", "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://localhost:{STUB}",
       "OIDC_ISSUER": f"http://localhost:{STUB}/oidc", "PUBLIC_URL": "http://localhost:3000", "AILON_SECRET_TEST": "env-gizli", "DEMO_MODE": "true", "VAULT_ADDR": f"http://localhost:{STUB}", "VAULT_TOKEN": "kok", "AGENT_RUNTIME": os.environ.get("AGENT_RUNTIME", "native")}
BASE = f"http://localhost:{API}/api/v1"


class Client:
    """Kısa HTTP istemcisi; beklenmeyen durum kodunda gövdeyi gösterir."""

    def __init__(self, token: str | None = None, headers: dict | None = None):
        self.c = httpx.Client(base_url=BASE, timeout=30, trust_env=False, headers={**({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})})

    def __call__(self, method: str, path: str, expect: int | tuple = (200, 201, 202, 204), **kw):
        r = self.c.request(method, path, **kw)
        codes = expect if isinstance(expect, tuple) else (expect,)
        assert r.status_code in codes, f"{method} {path} → {r.status_code} {r.text[:600]}"
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else r

    def err(self, method: str, path: str, status: int, code: str, **kw) -> dict:
        e = self(method, path, status, **kw)["error"]
        assert e["code"] == code, e
        assert e["request_id"]
        return e

    def until(self, path: str, done, timeout: float = 20, every: float = 0.1):
        end = time.time() + timeout
        while time.time() < end:
            r = self("GET", path)
            if done(r):
                return r
            time.sleep(every)
        raise AssertionError(f"zaman aşımı {path}: {str(r)[:800]}")

    def run_done(self, run_id: str, *states: str, timeout: float = 20) -> dict:
        states = states or ("completed", "failed", "timed_out", "cancelled", "waiting")
        return self.until(f"/runs/{run_id}", lambda r: r["status"] in states, timeout)


def spawn(*cmd: str, cwd: str, log: str, env: dict | None = None) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", *cmd], cwd=ROOT / cwd, env={**ENV, **(env or {})}, stdout=open(f"/tmp/ailon-test-{log}.log", "w"), stderr=subprocess.STDOUT)


def spawn_worker(log: str = "worker", **env) -> subprocess.Popen:
    return spawn("ailon.workers.main", cwd="services/api", log=log, env=env)


def wait_http(url: str) -> None:
    for _ in range(100):
        try:
            if httpx.get(url, trust_env=False).status_code < 500:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"ayağa kalkmadı: {url}")


@pytest.fixture(scope="session")
def stack():
    pg.run(f"{ADMIN}/postgres", f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)", f"CREATE DATABASE {DB}")
    subprocess.run([sys.executable, "-m", "ailon.core.migrate"], cwd=ROOT / "services/api", env=ENV, check=True, stdout=subprocess.DEVNULL)
    procs = {"llm": spawn("uvicorn", "server:app", "--port", str(LLM), "--log-level", "warning", "--timeout-graceful-shutdown", "2", cwd="services/mock-llm", log="llm"),
             "stub": spawn("uvicorn", "stub:app", "--port", str(STUB), "--log-level", "warning", "--timeout-graceful-shutdown", "2", cwd="tests", log="stub"),
             "api": spawn("uvicorn", "ailon.main:app", "--port", str(API), "--log-level", "warning", "--timeout-graceful-shutdown", "2", cwd="services/api", log="api"), "worker": spawn_worker()}
    wait_http(f"http://localhost:{API}/readyz")
    wait_http(f"http://localhost:{LLM}/v1/models")
    wait_http(f"http://localhost:{STUB}/ping")
    yield procs
    for p in procs.values():
        p.send_signal(signal.SIGTERM)
    for p in procs.values():
        try:
            p.wait(25)
        except subprocess.TimeoutExpired:
            p.kill()


def make_org(slug: str) -> Client:
    subprocess.run([sys.executable, "-m", "ailon.seed", "bootstrap", "--org", slug.title(), "--slug", slug, "--email", f"owner@{slug}.com.tr"], cwd=ROOT / "services/api",
                   env={**ENV, "AILON_ADMIN_PASSWORD": PW}, check=True, stdout=subprocess.DEVNULL)
    return login(f"owner@{slug}.com.tr")


def login(email: str) -> Client:
    return Client(Client()("POST", "/auth/login", json={"email": email, "password": PW})["access_token"])


@pytest.fixture(scope="session")
def a(stack) -> Client:
    return make_org("alfa")


@pytest.fixture(scope="session")
def b(stack) -> Client:
    return make_org("beta")


class World:
    """Bir tenant için hazır proje: model, tool'lar, bilgi tabanı."""

    def __init__(self, c: Client, slug: str):
        from ailon.seed import DEMO, TOOLS
        self.c = c
        self.pid = c("POST", "/projects", json={"name": slug, "slug": slug})["id"]
        self.prov = c("POST", "/models/providers", json={"project_id": self.pid, "name": "mock", "provider_type": "openai_compatible", "endpoint": f"http://localhost:{LLM}/v1",
                                                         "models": [{"model_name": "ailon-demo", "input_per_1k": 0.001, "output_per_1k": 0.002}]})["id"]
        self.tools = {t["name"]: c("POST", "/tools", json={"project_id": self.pid, "definition": t})["id"] for t in TOOLS}
        self.tools |= {t["name"]: t["id"] for t in c("GET", f"/tools?project_id={self.pid}")["items"]}
        self.kb = c("POST", "/knowledge-bases", json={"project_id": self.pid, "name": "IT"})["id"]
        for kind, recs in DEMO.items():
            for k, d in recs.items():
                pg.insert_demo(f"{ADMIN}/{DB}", self.pid, kind, k, d)

    def model(self, name: str = "test-scripted", **kw) -> dict:
        return {"provider_id": self.prov, "model_id": name, **kw}

    def agent(self, name: str, tools: list[str] = (), model: dict | None = None, deploy: bool = True, **kw) -> dict:
        g = self.c("POST", f"/projects/{self.pid}/agents", json={"name": name, "instructions": "Test agent'ı.", "model_config": model or self.model(), "tools": list(tools), **kw})
        if deploy:
            self.deploy(g["id"], 1)
        return g

    def deploy(self, agent_id: str, version: int, want: str = "active", **kw) -> dict:
        d = self.c("POST", f"/agents/{agent_id}/deployments", json={"version": version, "environment": "production", **kw})
        assert d["status"] == "pending"
        r = self.c.until(f"/deployments/{d['deployment_id']}", lambda x: x["status"] in ("active", "failed"))
        assert r["status"] == want, r
        return r

    def policy(self, agent_id: str | None, allowed: list[str], scopes: list[str] = (), approval: list[str] = (), denied: list[str] = (), external: bool = False) -> None:
        self.c("PUT", "/policies", json={"project_id": self.pid, "agent_id": agent_id, "name": "p", "permissions": {"tools": {"allowed": allowed, "denied": list(denied)}, "data_access": {"allowed_scopes": list(scopes)},
                                                                                                                    "external_network": external, "human_approval": list(approval)}})

    def run(self, agent_id: str, text: str, wait: bool = True, headers: dict | None = None, **kw) -> dict:
        r = self.c("POST", f"/agents/{agent_id}/runs", json={"input": {"type": "text", "content": text}, **kw}, headers=headers or {})
        return self.c.run_done(r["run_id"]) if wait else r

    def approvals(self, run_id: str) -> list[dict]:
        return [x for x in self.c("GET", f"/approvals?project_id={self.pid}&page_size=100")["items"] if x["agent_run_id"] == run_id]


@pytest.fixture(scope="session")
def wa(a) -> World:
    return World(a, "alfa-it")


@pytest.fixture(scope="session")
def wb(b) -> World:
    return World(b, "beta-it")


@pytest.fixture
def stub(stack):
    c = httpx.Client(base_url=f"http://localhost:{STUB}", trust_env=False)
    c.post("/reset")
    return c


def sql(q: str, *args):
    return pg.fetch(f"{ADMIN}/{DB}", q, *args)


def app_sql(q: str, *args, org: str | None = None):
    """Uygulama rolüyle (RLS etkin) doğrudan sorgu."""
    return pg.fetch(ENV["DATABASE_URL"], q, *args, org=org)
