"""Kimlik doğrulama ve RBAC."""
import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID

import httpx
import jwt
from fastapi import Depends, Request

from . import db, i18n
from .audit import audit
from .config import settings
from .errors import AppError, denied, not_found
from .i18n import t as _t
from .security import hash_api_key, read_token

ALL_PERMISSIONS = ["read", "system:manage", "users:manage", "projects:create", "agents:write", "agents:deploy", "tools:write",
                   "tools:execute", "approvals:decide", "conversations:read", "conversations:handoff", "traces:read", "audit:read",
                   "policies:write"]
COOKIE = "ailon_session"


@dataclass
class Principal:
    org_id: UUID
    kind: str  # user | api_key
    id: UUID
    name: str
    email: str = ""
    org_wide: set[str] = field(default_factory=set)
    by_project: dict[UUID, set[str]] = field(default_factory=dict)
    roles: list[str] = field(default_factory=list)
    request_id: str = ""
    ip: str | None = None

    def can(self, perm: str, project_id: UUID | None = None) -> bool:
        if perm in self.org_wide:
            return True
        if project_id is None:
            return False
        return perm in self.by_project.get(UUID(str(project_id)), set())

    def require(self, perm: str, project_id: UUID | None = None) -> None:
        if not self.can(perm, project_id):
            raise denied(required=perm)

    def visible_projects(self, perm: str = "read") -> list[UUID] | None:
        """None: kurumdaki bütün projeler."""
        return None if perm in self.org_wide else [p for p, s in self.by_project.items() if perm in s]

    @property
    def user_id(self) -> UUID | None:
        return self.id if self.kind == "user" else None

    @asynccontextmanager
    async def tx(self, project_id: UUID | None = None):
        async with db.tenant(self.org_id, project_id) as conn:
            yield conn

    async def audit(self, conn, action: str, resource_type: str, resource_id=None, project_id=None, result="success", /, **metadata) -> None:
        await audit(conn, org_id=self.org_id, project_id=project_id, action=action, resource_type=resource_type, resource_id=resource_id,
                    result=result, actor_type="user" if self.kind == "user" else "service", actor_id=self.id,
                    request_id=self.request_id, ip=self.ip, metadata=metadata)


async def load_user(org_id: UUID, user_id: UUID) -> Principal:
    async with db.tenant(org_id) as conn:
        u = await conn.fetchrow("SELECT id, email, display_name FROM users WHERE id = $1 AND status = 'active'", user_id)
        if not u:
            raise AppError("AUTHENTICATION_FAILED", _t("This user is not active."), 401)
        roles = await conn.fetch("SELECT r.name, r.permissions, ur.project_id FROM user_roles ur JOIN roles r ON r.id = ur.role_id "
                                 "WHERE ur.user_id = $1", user_id)
    p = Principal(org_id=org_id, kind="user", id=user_id, name=u["display_name"] or u["email"], email=u["email"])
    for r in roles:
        p.roles.append(r["name"])
        target = p.org_wide if r["project_id"] is None else p.by_project.setdefault(r["project_id"], set())
        target.update(r["permissions"])
    p.roles = sorted(set(p.roles))
    return p


# --- OIDC ------------------------------------------------------------------
_oidc: dict = {}
_jwks: dict = {}


async def oidc_config() -> dict:
    if not settings().oidc_issuer:
        raise AppError("AUTHENTICATION_FAILED", _t("SSO is not configured."), 401)
    if not _oidc or _oidc["_at"] < time.time() - 3600:
        base = (settings().oidc_internal_issuer or settings().oidc_issuer).rstrip("/")
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{base}/.well-known/openid-configuration")
            r.raise_for_status()
        _oidc.clear()
        _oidc.update(r.json(), _at=time.time())
    return _oidc


async def verify_oidc_token(token: str, audience: str | None = None, nonce: str | None = None) -> dict:
    cfg = await oidc_config()
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in _jwks:
            client = jwt.PyJWKClient(cfg["jwks_uri"])
            keys = await asyncio.to_thread(client.get_signing_keys)
            _jwks.clear()
            _jwks.update({k.key_id: k.key for k in keys})
        if kid not in _jwks:
            raise jwt.InvalidKeyError(_t("unknown key"))
        claims = jwt.decode(token, _jwks[kid], algorithms=["RS256", "ES256"], issuer=settings().oidc_issuer, audience=audience,
                            options={"verify_aud": audience is not None})
    except (jwt.PyJWTError, httpx.HTTPError) as e:
        raise AppError("AUTHENTICATION_FAILED", _t("The SSO token could not be verified."), 401) from e
    # aud taşımayan Keycloak access token'larında yetkili istemci azp ile gelir
    if audience is None and settings().oidc_client_id not in (claims.get("azp"), *(
            claims.get("aud") if isinstance(claims.get("aud"), list) else [claims.get("aud")])):
        raise AppError("AUTHENTICATION_FAILED", _t("This token was not issued for this application."), 401)
    if nonce is not None and claims.get("nonce") != nonce:
        raise AppError("AUTHENTICATION_FAILED", _t("The SSO session does not match."), 401)
    return claims


async def user_from_claims(claims: dict) -> tuple[UUID, UUID]:
    """(org_id, user_id). İlk girişte doğrulanmış e-posta ile davetli kullanıcıya bağlanır."""
    subject = f"{claims['iss']}|{claims['sub']}"
    async with db.system() as conn:
        found = await conn.fetchrow("SELECT * FROM fn_auth_by_subject($1)", subject)
        if found:
            return found["organization_id"], found["user_id"]
        email = claims.get("email")
        if not email or not claims.get("email_verified"):
            raise AppError("AUTHENTICATION_FAILED", _t("The SSO account has no verified email address."), 401)
        matches = await conn.fetch("SELECT * FROM fn_auth_by_email($1)", email)
        orgs = {o["slug"]: o["id"] for o in await conn.fetch("SELECT * FROM fn_list_organizations()")}
    if len(matches) == 1:
        async with db.tenant(matches[0]["organization_id"]) as conn:
            linked = await conn.fetchval("UPDATE users SET external_subject = $2 WHERE id = $1 AND external_subject IS NULL RETURNING id",
                                         matches[0]["user_id"], subject)
        if linked:
            return matches[0]["organization_id"], linked
    slug = settings().oidc_auto_provision_org
    if not matches and slug and slug in orgs:
        async with db.tenant(orgs[slug]) as conn:
            uid = await conn.fetchval("INSERT INTO users (organization_id, external_subject, email, display_name) VALUES ($1,$2,$3,$4) RETURNING id",
                                      orgs[slug], subject, email.lower(), claims.get("name"))
            await conn.execute("INSERT INTO user_roles (user_id, role_id) SELECT $1, id FROM roles WHERE name = 'Viewer' AND organization_id IS NULL", uid)
        return orgs[slug], uid
    raise AppError("AUTHENTICATION_FAILED", _t("There is no AILON user for this SSO account."), 401)


# --- FastAPI bağımlılıkları ------------------------------------------------
async def authenticate(token: str | None, api_key: str | None) -> Principal:
    if api_key:
        async with db.system() as conn:
            k = await conn.fetchrow("SELECT * FROM fn_auth_api_key($1)", hash_api_key(api_key))
        if not k:
            raise AppError("AUTHENTICATION_FAILED", _t("The API key is not valid."), 401)
        perms = set(k["permissions"])
        p = Principal(org_id=k["organization_id"], kind="api_key", id=k["id"], name=k["name"], roles=["API"])
        if k["project_id"]:
            p.by_project[k["project_id"]] = perms
        else:
            p.org_wide = perms
        return p
    if not token:
        raise AppError("AUTHENTICATION_FAILED", _t("Authentication is required."), 401)
    try:
        issuer = jwt.decode(token, options={"verify_signature": False}).get("iss")
    except jwt.PyJWTError as e:
        raise AppError("AUTHENTICATION_FAILED", _t("The token could not be read."), 401) from e
    if issuer != "ailon" and settings().oidc_issuer:
        org_id, user_id = await user_from_claims(await verify_oidc_token(token))
        return await load_user(org_id, user_id)
    claims = read_token(token, "session")
    return await load_user(UUID(claims["org"]), UUID(claims["sub"]))


async def current(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else None
    api_key = request.headers.get("x-api-key")
    if not token and not api_key and (cookie := request.cookies.get(COOKIE)):
        # Çerezle gelen değiştirici isteklerde özel başlık zorunlu (CSRF)
        if request.method not in ("GET", "HEAD") and request.headers.get("x-ailon-client") != "console":
            raise denied(_t("Cookie sessions require the X-AILON-Client header."))
        token = cookie
    p = await authenticate(token, api_key)
    if not i18n.from_header(request.headers.get("accept-language")):
        await i18n.use_org(p.org_id)
    p.request_id = request.state.request_id
    p.ip = request.client.host if request.client else None
    request.state.principal = p
    return p


Auth = Depends(current)


async def project_of(conn, p: Principal, project_id: UUID, perm: str = "read") -> dict:
    """Projeyi tenant içinde bulur ve yetkiyi doğrular. Başka tenant'ın projesi görünmez: 404."""
    r = await conn.fetchrow("SELECT * FROM projects WHERE id = $1", project_id)
    if not r:
        raise not_found("Project")
    p.require(perm, project_id)
    return dict(r)


async def owned(conn, p: Principal, table: str, id_: UUID, perm: str, what: str, code: str = "NOT_FOUND") -> dict:
    """project_id taşıyan bir kaydı getirir ve projedeki yetkiyi doğrular."""
    r = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1", id_)
    if not r:
        raise not_found(what, code)
    p.require(perm, r["project_id"])
    return dict(r)


def scope_sql(p: Principal, args: list, project_id: UUID | None, perm: str = "read", col: str = "project_id") -> str:
    """Liste sorguları için proje filtresi; args listesine parametre ekler."""
    if project_id:
        p.require(perm, project_id)
        args.append(project_id)
        return f"{col} = ${len(args)}"
    visible = p.visible_projects(perm)
    if visible is None:
        return "TRUE"
    args.append(visible)
    return f"{col} = ANY(${len(args)}::uuid[])"
