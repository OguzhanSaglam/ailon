"""Model Router: OpenAI uyumlu adapter, fallback, circuit breaker, maliyet ve embedding."""
import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

import httpx

from ..core import cache, db, secretstore
from ..core.config import settings
from ..core.errors import AppError
from ..core.i18n import t as _t
from .text import DIM, hash_embed

log = logging.getLogger("ailon.router")
BUILTIN_EMBEDDING = "ailon-hash-1536"
_FAILS, _FAIL_WINDOW, _OPEN_SECONDS = 3, 60, 30


class ModelError(Exception):
    def __init__(self, message: str, transient: bool = True):
        super().__init__(message)
        self.transient = transient


@dataclass
class LLMResult:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # {id, name, arguments: str}
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_tokens: bool = False
    finish_reason: str = ""
    provider_id: UUID | None = None
    provider_name: str = ""
    model: str = ""
    cost: float = 0.0
    latency_ms: int = 0
    fallback_from: str | None = None
    attempts: list[dict] = field(default_factory=list)


@dataclass
class Provider:
    id: UUID
    name: str
    type: str
    base_url: str
    key: str | None
    config: dict

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}


def base_url(provider_type: str, endpoint: str) -> str:
    url = endpoint.rstrip("/")
    return url if provider_type in ("openai_compatible", "custom") or url.endswith("/v1") else url + "/v1"


async def load_provider(org_id, project_id, provider_id) -> Provider:
    async with db.tenant(org_id, project_id) as conn:
        r = await conn.fetchrow("SELECT * FROM model_providers WHERE id = $1 AND project_id = $2", provider_id, project_id)
        if not r or r["status"] != "active":
            raise ModelError(_t("The model provider was not found or is disabled."), False)
        if r["config"].get("external") and not (await conn.fetchval("SELECT settings FROM projects WHERE id = $1", project_id)).get("allow_external_models", True):
            raise ModelError(_t("The project policy does not allow sending data to an external model provider."), False)
        key = await secretstore.resolve(conn, org_id, r["secret_reference"])
    return Provider(r["id"], r["name"], r["provider_type"], base_url(r["provider_type"], r["endpoint"]), key, r["config"])


async def is_open(provider_id) -> bool:
    return await cache.get_int(f"cb:open:{provider_id}") > 0


async def _failed(provider_id) -> None:
    if await cache.incr(f"cb:fail:{provider_id}", _FAIL_WINDOW) >= _FAILS:
        await cache.incr(f"cb:open:{provider_id}", _OPEN_SECONDS)
        await cache.delete(f"cb:fail:{provider_id}")


async def _stream(p: Provider, body: dict, on_delta: Callable[[str], Awaitable[None]] | None) -> LLMResult:
    out = LLMResult(provider_id=p.id, provider_name=p.name, model=body["model"])
    calls: dict[int, dict] = {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(settings().llm_timeout_seconds, connect=5), trust_env=False) as c:
            async with c.stream("POST", f"{p.base_url}/chat/completions", json=body, headers=p.headers) as r:
                if r.status_code >= 400:
                    text = (await r.aread()).decode(errors="replace")[:300]
                    raise ModelError(f"{p.name} HTTP {r.status_code}: {text}", r.status_code in (408, 409, 425, 429) or r.status_code >= 500)
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    d = json.loads(data)
                    if d.get("error"):
                        raise ModelError(f"{p.name}: {str(d['error'])[:300]}")
                    if u := d.get("usage"):
                        out.input_tokens, out.output_tokens = u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0
                    for ch in d.get("choices", []):
                        delta = ch.get("delta") or {}
                        if text := delta.get("content"):
                            out.content += text
                            if on_delta:
                                await on_delta(text)
                        for tc in delta.get("tool_calls") or []:
                            cur = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            cur["id"] = tc.get("id") or cur["id"]
                            fn = tc.get("function") or {}
                            cur["name"] += fn.get("name") or ""
                            cur["arguments"] += fn.get("arguments") or ""
                        out.finish_reason = ch.get("finish_reason") or out.finish_reason
    except httpx.TimeoutException as e:
        raise ModelError(_t("{} timed out", p.name)) from e
    except (httpx.HTTPError, json.JSONDecodeError) as e:
        raise ModelError(_t("{} connection error: {}", p.name, type(e).__name__)) from e
    out.tool_calls = [{**c, "id": c["id"] or f"call_{i}"} for i, c in sorted(calls.items())]
    if not out.content and not out.tool_calls:
        raise ModelError(_t("{} returned an empty answer", p.name))
    if not out.output_tokens:
        out.estimated_tokens = True
        out.input_tokens = len(json.dumps(body["messages"], ensure_ascii=False)) // 4
        out.output_tokens = max(1, len(out.content) // 4)
    return out


# Sağlayıcıya göre değişen parametreler: 400 yanıtı adını verirse uyarlanır ve model için hatırlanır
_quirks: dict[tuple, set[str]] = {}


def _adapt(body: dict, quirks: set[str]) -> dict:
    b = dict(body)
    if "max_tokens" in quirks:  # yeni OpenAI modelleri
        b["max_completion_tokens"] = b.pop("max_tokens")
    for k in quirks & {"temperature", "stream_options"}:
        b.pop(k, None)
    return b


async def _complete(p: Provider, body: dict, on_delta: Callable[[str], Awaitable[None]] | None) -> LLMResult:
    quirks = _quirks.setdefault((p.id, body["model"]), set())
    for _ in range(4):
        try:
            return await _stream(p, _adapt(body, quirks), on_delta)
        except ModelError as e:
            named = {k for k in ("max_tokens", "temperature", "stream_options") if k in str(e)} - quirks
            if "HTTP 400" not in str(e) or not named:
                raise
            quirks |= named
    raise ModelError(_t("{} rejected the request parameters", p.name), False)


async def _cost(org_id, project_id, r: LLMResult, provider: Provider) -> float:
    async with db.tenant(org_id, project_id) as conn:
        pricing = await conn.fetchval("SELECT pricing_config FROM model_catalog WHERE provider_id = $1 AND model_name = $2", provider.id, r.model) or {}
    d = provider.config.get("internal_cost_per_1k", settings().default_cost_per_1k)
    return round((r.input_tokens * pricing.get("input_per_1k", d) + r.output_tokens * pricing.get("output_per_1k", d)) / 1000, 6)


async def chat(org_id, project_id, model: dict, messages: list[dict], tools: list[dict] | None = None,
               on_delta: Callable[[str], Awaitable[None]] | None = None, on_reset: Callable[[], Awaitable[None]] | None = None) -> LLMResult:
    """Birincil modeli dener; hata, zaman aşımı veya açık devrede fallback modele geçer."""
    candidates = [(model["provider_id"], model["model_id"])]
    if fb := model.get("fallback"):
        candidates.append((fb.get("provider_id") or model["provider_id"], fb.get("model_id") or model["model_id"]))
    attempts: list[dict] = []
    for i, (provider_id, name) in enumerate(candidates):
        started, emitted = time.monotonic(), False

        async def delta(text: str) -> None:
            nonlocal emitted
            emitted = True
            if on_delta:
                await on_delta(text)
        try:
            if await is_open(provider_id):
                raise ModelError(_t("circuit breaker open"), False)
            p = await load_provider(org_id, project_id, provider_id)
            body = {"model": name, "messages": messages, "temperature": model.get("temperature", 0.2),
                    "max_tokens": model.get("max_output_tokens", 2048), "stream": True, "stream_options": {"include_usage": True}}
            if tools:
                body["tools"] = tools
            async with asyncio.timeout(settings().llm_timeout_seconds):
                r = await _complete(p, body, delta)
            await cache.delete(f"cb:fail:{provider_id}")
            r.latency_ms = round((time.monotonic() - started) * 1000)
            r.cost = await _cost(org_id, project_id, r, p)
            r.attempts = attempts
            r.fallback_from = candidates[0][1] if i else None
            return r
        except (ModelError, TimeoutError, AppError) as e:
            message = _t("timed out") if isinstance(e, TimeoutError) else str(e)
            attempts.append({"model": name, "provider_id": str(provider_id), "error": message[:300],
                             "latency_ms": round((time.monotonic() - started) * 1000)})
            log.warning("model attempt failed: %s: %s", name, message)
            if isinstance(e, TimeoutError) or getattr(e, "transient", False):
                await _failed(provider_id)
            if emitted and on_reset:
                await on_reset()
    raise AppError("MODEL_UNAVAILABLE", _t("The model could not answer: ") + "; ".join(f"{a['model']}: {a['error']}" for a in attempts), 503, {"attempts": attempts})


async def check_health(org_id, project_id, provider_id) -> dict:
    started = time.monotonic()
    result: dict = {"status": "down", "models": [], "error": None}
    try:
        p = await load_provider(org_id, project_id, provider_id)
        async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
            r = await c.get(f"{p.base_url}/models", headers=p.headers)
        if r.status_code == 200:
            result.update(status="healthy", models=[m["id"] for m in r.json().get("data", [])][:200])
        else:
            result["error"] = f"HTTP {r.status_code}"
    except Exception as e:
        result["error"] = str(e) or type(e).__name__
    if result["status"] == "healthy" and await is_open(provider_id):
        result["status"] = "degraded"
    result["latency_ms"] = round((time.monotonic() - started) * 1000)
    result["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    async with db.tenant(org_id, project_id) as conn:
        await conn.execute("UPDATE model_providers SET health = $2 WHERE id = $1", provider_id, result)
    return result


async def embed(org_id, project_id, config: dict, texts: list[str]) -> tuple[str, list[list[float]]]:
    """(embedding_model, vektörler). config boşsa yerleşik embedding kullanılır."""
    if not config.get("embedding_provider_id"):
        return BUILTIN_EMBEDDING, await asyncio.to_thread(lambda: [hash_embed(t) for t in texts])
    p = await load_provider(org_id, project_id, config["embedding_provider_id"])
    model, out = config["embedding_model"], []
    async with httpx.AsyncClient(timeout=60, trust_env=False) as c:
        for i in range(0, len(texts), 64):
            r = await c.post(f"{p.base_url}/embeddings", headers=p.headers, json={"model": model, "input": texts[i:i + 64]})
            if r.status_code != 200:
                raise ModelError(_t("embedding error: HTTP {}", r.status_code))
            out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    if any(len(v) > DIM for v in out):
        raise ModelError(_t("The embedding is larger than {} dimensions; a new size needs a migration.", DIM), False)
    return model, [v + [0.0] * (DIM - len(v)) for v in out]


def vector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6g}" for x in v) + "]"
