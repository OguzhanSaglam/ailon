"""Dışarı giden HTTP çağrıları için egress ve SSRF koruması (tool, webhook, MCP).

Host DNS'ten bir kez çözülür, her adres kontrol edilir ve bağlantı kontrol edilen IP'ye kurulur;
böylece DNS rebinding ile kontrol atlatılamaz. Yönlendirme izlenmez.
"""
import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import settings
from .errors import AppError
from .i18n import t as _t


def _internal_hosts() -> set[str]:
    return {h.strip().lower() for h in settings().internal_tool_hosts.split(",") if h.strip()}


async def check(url: str, allow_external: bool) -> tuple[list[str], str]:
    """İzinliyse (kontrol edilmiş adresler, host) döner."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username:
        raise AppError("EGRESS_DENIED", _t("Only http/https addresses without embedded credentials can be reached."), 403)
    host = u.hostname.lower()
    port = u.port or (443 if u.scheme == "https" else 80)
    internal = host in _internal_hosts() or f"{host}:{port}" in _internal_hosts()
    if not internal and not allow_external:
        raise AppError("EGRESS_DENIED", _t("External network access is off: {}", host), 403, {"host": host})
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise AppError("TOOL_EXECUTION_FAILED", _t("Host could not be resolved: {}", host), 502) from e
    ips = [i[4][0] for i in infos]
    if not internal:
        for ip in ips:
            if not ipaddress.ip_address(ip.split("%")[0]).is_global:
                raise AppError("EGRESS_DENIED", _t("{} resolves to an internal address and is not on the allowed host list.", host), 403)
    return list(dict.fromkeys(ips)), host


async def request(method: str, url: str, *, allow_external: bool, timeout: float = 10, headers: dict | None = None,
                  max_bytes: int = 1_000_000, **kw) -> httpx.Response:
    ips, host = await check(url, allow_external)
    for i, ip in enumerate(ips):
        try:
            return await _send(method, url, ip, host, timeout, headers, max_bytes, kw)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if i == len(ips) - 1:  # IPv6 adresi olup dinlemeyen sunucular için sıradaki adres denenir
                raise
    raise AssertionError


async def _send(method: str, url: str, ip: str, host: str, timeout: float, headers: dict | None, max_bytes: int, kw: dict) -> httpx.Response:
    u = urlsplit(url)
    addr = f"[{ip}]" if ":" in ip else ip
    pinned = urlunsplit((u.scheme, addr + (f":{u.port}" if u.port else ""), u.path or "/", u.query, ""))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as c:
        req = c.build_request(method, pinned, headers={**(headers or {}), "Host": u.netloc}, **kw)
        req.extensions["sni_hostname"] = host
        r = await c.send(req, stream=True)
        try:
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise AppError("TOOL_EXECUTION_FAILED", _t("The response exceeded the size limit."), 502)
        finally:
            await r.aclose()
    return httpx.Response(r.status_code, headers={k: v for k, v in r.headers.items() if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}, content=body)
