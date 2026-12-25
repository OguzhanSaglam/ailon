"""AILON Python SDK.

    from ailon_sdk import Ailon
    ailon = Ailon("https://ailon.kurum.com", api_key="ailon_...")
    print(ailon.agents.run(agent_id, "I can't reach my server")["output"]["content"])
"""
import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from typing import Any

import httpx

END = ("run.completed", "run.failed", "run.cancelled", "run.timed_out")


class AilonError(Exception):
    def __init__(self, status: int, code: str, message: str, request_id: str = "", details: dict | None = None):
        super().__init__(f"{code}: {message}")
        self.status, self.code, self.request_id, self.details = status, code, request_id, details or {}


class Ailon:
    def __init__(self, base_url: str, *, api_key: str | None = None, token: str | None = None, timeout: float = 30, verify: Any = True):
        headers = {"X-API-Key": api_key} if api_key else {"Authorization": f"Bearer {token}"} if token else {}
        self._c = httpx.Client(base_url=base_url.rstrip("/") + "/api/v1", headers=headers, timeout=timeout, verify=verify)
        self.agents, self.workflows, self.knowledge = Agents(self), Workflows(self), Knowledge(self)

    def request(self, method: str, path: str, **kw: Any) -> Any:
        r = self._c.request(method, path, **kw)
        data = r.json() if "json" in r.headers.get("content-type", "") else {}
        if r.status_code >= 400 or (isinstance(data, dict) and "error" in data and "code" in (data["error"] or {}) and len(data) == 1):
            e = data.get("error", {})
            raise AilonError(r.status_code, e.get("code", "HTTP_ERROR"), e.get("message", r.text[:200]), e.get("request_id", ""), e.get("details"))
        return data

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.request("POST", path, json=body if body is not None else {}, **kw)

    def close(self) -> None:
        self._c.close()


class Agents:
    def __init__(self, c: Ailon):
        self.c = c

    def list(self, project_id: str, **filters: Any) -> list[dict]:
        return self.c.get("/agents", project_id=project_id, page_size=100, **filters)["items"]

    def create(self, project_id: str, **definition: Any) -> dict:
        return self.c.post(f"/projects/{project_id}/agents", definition)

    def update(self, agent_id: str, **changes: Any) -> dict:
        """Creates a new version; the published version does not change."""
        return self.c.request("PATCH", f"/agents/{agent_id}", json=changes)

    def export(self, agent_id: str, version: int | None = None) -> dict:
        return self.c.get(f"/agents/{agent_id}/export", version=version)

    def deploy(self, agent_id: str, version: int, environment: str = "production", timeout: float = 60, **options: Any) -> dict:
        """Publishes and waits for the pre-flight checks."""
        d = self.c.post(f"/agents/{agent_id}/deployments", {"version": version, "environment": environment, **options})
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            r = self.c.get(f"/deployments/{d['deployment_id']}")
            if r["status"] == "active":
                return r
            if r["status"] == "failed":
                raise AilonError(409, "DEPLOYMENT_FAILED", json.dumps([c for c in r["runtime_config"]["checks"] if not c["ok"]], ensure_ascii=False))
            time.sleep(0.3)
        raise TimeoutError("the deployment did not finish in time")

    def start(self, agent_id: str, text: str, *, conversation_id: str | None = None, metadata: dict | None = None, idempotency_key: str | None = None) -> dict:
        return self.c.post(f"/agents/{agent_id}/runs", {"input": {"type": "text", "content": text}, "conversation_id": conversation_id, "metadata": metadata or {}},
                           headers={"Idempotency-Key": idempotency_key} if idempotency_key else {})

    def stream(self, agent_id: str, text: str, **kw: Any) -> Iterator[dict]:
        """{"event", "data"} events. Resumes where it left off if the connection drops. The stream stays open while waiting for approval."""
        yield from self.events(self.start(agent_id, text, **kw)["run_id"])

    def events(self, run_id: str) -> Iterator[dict]:
        last, failures = "", 0
        while failures < 5:
            try:
                with self.c._c.stream("GET", f"/runs/{run_id}/events", headers={"Last-Event-ID": last} if last else {}, timeout=httpx.Timeout(30, read=60)) as r:
                    if r.status_code >= 400:
                        r.read()
                        e = r.json()["error"]
                        raise AilonError(r.status_code, e["code"], e["message"], e["request_id"])
                    ev: dict[str, str] = {}
                    for line in r.iter_lines():
                        if line and not line.startswith(":"):
                            k, _, v = line.partition(": ")
                            ev[k] = v
                        elif not line and "event" in ev:
                            last, failures = ev.get("id", last), 0
                            yield {"event": ev["event"], "data": json.loads(ev.get("data", "{}"))}
                            if ev["event"] in END:
                                return
                            ev = {}
            except httpx.TransportError:
                pass
            failures += 1
            time.sleep(min(5, 0.5 * 2**failures))
        raise AilonError(0, "STREAM_LOST", "The event stream could not be resumed.")

    def run(self, agent_id: str, text: str, **kw: Any) -> dict:
        """Runs the agent and waits for the result."""
        run_id = self.start(agent_id, text, **kw)["run_id"]
        for _ in self.events(run_id):
            pass
        return self.c.get(f"/runs/{run_id}")


class Workflows:
    def __init__(self, c: Ailon):
        self.c = c

    def create(self, project_id: str, definition: dict) -> dict:
        return self.c.post("/workflows", {"project_id": project_id, "definition": definition})

    def publish(self, workflow_id: str, version: int | None = None) -> dict:
        return self.c.post(f"/workflows/{workflow_id}/publish", {"version": version})

    def run(self, workflow_id: str, input: dict | None = None, version: int | None = None) -> dict:
        return self.c.post(f"/workflows/{workflow_id}/runs", {"input": input or {}, "version": version})

    def get_run(self, run_id: str) -> dict:
        return self.c.get(f"/workflow-runs/{run_id}")


class Knowledge:
    def __init__(self, c: Ailon):
        self.c = c

    def upload(self, knowledge_base_id: str, path: str) -> dict:
        with open(path, "rb") as f:
            return self.c.request("POST", f"/knowledge-bases/{knowledge_base_id}/documents", files={"file": f})

    def search(self, knowledge_base_id: str, query: str, limit: int = 5) -> list[dict]:
        return self.c.post(f"/knowledge-bases/{knowledge_base_id}/search", {"query": query, "limit": limit})["items"]


def verify_webhook(secret: str, signature: str, body: bytes, tolerance: int = 300) -> bool:
    """Verifies X-AILON-Signature. body must be the raw request body."""
    try:
        parts = dict(p.split("=", 1) for p in signature.split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    good = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return abs(time.time() - ts) <= tolerance and hmac.compare_digest(good, parts.get("v1", ""))
