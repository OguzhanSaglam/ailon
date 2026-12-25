"""Policy Engine. Sıra SECURITY-ARCHITECTURE.md §3 ile aynıdır ve her tool çağrısında backend'de çalışır.

1 allowlist · 2 scope · 3 insan onayı · 4 JSON Schema · 5 egress · 6 rate limit
"""
from dataclasses import dataclass, field

from ..core.i18n import t as _t
from ..core.schemas import validate_input


@dataclass
class Decision:
    effect: str  # allow | deny | approval
    code: str = ""
    reason: str = ""
    checks: list[dict] = field(default_factory=list)


async def effective_policy(conn, project_id, agent_id) -> dict | None:
    """Agent'a özel profil; yoksa proje geneli profil."""
    r = await conn.fetchrow("SELECT definition FROM policies WHERE project_id = $1 AND status = 'active' AND (agent_id = $2 OR agent_id IS NULL) "
                            "ORDER BY agent_id NULLS LAST, updated_at DESC LIMIT 1", project_id, agent_id)
    return r["definition"].get("permissions", {}) if r else None


async def evaluate(conn, *, project_id, agent_id, allowlist: list[str], agent_policy: dict, tool: dict, args) -> Decision:
    d = Decision("allow")
    name, scopes = tool["name"], tool["permissions"]
    profile = await effective_policy(conn, project_id, agent_id)
    cfg = tool["execution_config"]

    def step(check: str, ok: bool, code: str, reason: str) -> bool:
        d.checks.append({"check": check, "ok": ok, **({} if ok else {"reason": reason})})
        if not ok:
            d.effect, d.code, d.reason = "deny", code, reason
        return ok

    # 1) allowlist: hem agent tanımı hem policy profili izin vermeli
    allowed = name in allowlist and tool["status"] == "active"
    if allowed and profile is not None:
        allowed = name in profile["tools"]["allowed"] and name not in profile["tools"].get("denied", [])
    if not step("allowlist", allowed, "PERMISSION_DENIED", _t("'{}' is not allowed for this agent.", name)):
        return d

    # 2) scope: profil yoksa yalnızca okuma scope'ları örtük verilir
    granted = set((profile or {}).get("data_access", {}).get("allowed_scopes", []))
    missing = [s for s in scopes if s not in granted and not (profile is None and s.endswith(":read"))]
    if not step("scope", not missing, "PERMISSION_DENIED", _t("Missing permission: {}", ', '.join(missing))):
        return d

    # 3) onay gereksinimi (karar en sonda uygulanır; geçersiz girdi için onay istenmez)
    listed = set((profile or {}).get("human_approval", [])) | set(agent_policy.get("human_approval_for", []))
    approval = tool["approval_required"] or name in listed or bool(listed & set(scopes))
    d.checks.append({"check": "human_approval", "ok": True, "required": approval})

    # 4) girdi şeması
    errs = validate_input(tool["input_schema"], args)
    if not step("input_schema", not errs, "VALIDATION_ERROR", "; ".join(f"{e['path']}: {e['message']}" for e in errs[:3])):
        return d

    # 5) egress: tool dış ağ istiyorsa policy de izin vermeli (host kontrolü çağrı anında ayrıca yapılır)
    external = bool((profile or {}).get("external_network", False)) and agent_policy.get("external_network", True) if profile is not None \
        else bool(agent_policy.get("external_network", False))
    if not step("egress", not cfg.get("network_egress_allowed") or external, "PERMISSION_DENIED", _t("The agent policy does not allow external network access.")):
        return d

    # 6) rate limit
    if limit := cfg.get("rate_limit_per_minute"):
        used = await conn.fetchval("SELECT count(*) FROM tool_executions WHERE tool_id = $1 AND created_at > NOW() - interval '1 minute' "
                                   "AND status NOT IN ('denied')", tool["id"])
        if not step("rate_limit", used < limit, "RATE_LIMIT_EXCEEDED", _t("The per-minute limit has been reached ({}).", limit)):
            return d

    if approval:
        d.effect, d.code, d.reason = "approval", "APPROVAL_REQUIRED", _t("The action requires human approval.")
    return d
