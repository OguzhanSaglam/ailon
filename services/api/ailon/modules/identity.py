"""Oturum, SSO, kullanıcı, rol, API anahtarı, secret."""
import base64
import hashlib
import re
import secrets as pysecrets
from datetime import datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import EmailStr, Field

from ..core import cache, db
from ..core.auth import ALL_PERMISSIONS, COOKIE, Auth, Principal, load_user, oidc_config, user_from_claims, verify_oidc_token
from ..core.config import settings
from ..core.errors import AppError, conflict, denied, invalid, not_found
from ..core.i18n import t as _t
from ..core.security import encrypt, hash_password, issue_token, new_api_key, read_token, verify_password
from .common import Body

router = APIRouter(tags=["Identity"])


class Login(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)
    organization: str | None = None


def _session(response: Response, org_id, user_id) -> str:
    token = issue_token(str(user_id), "session", org=str(org_id))
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=settings().public_url.startswith("https"), max_age=settings().token_ttl_minutes * 60, path="/")
    return token


@router.post("/auth/login", summary="Sign in with email and password")
async def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "-"
    for key in (f"login:{ip}", f"login:{body.email.lower()}"):
        ok, _, reset = await cache.rate_limit(key, settings().login_rate_limit_per_minute)
        if not ok:
            raise AppError("RATE_LIMIT_EXCEEDED", _t("Too many attempts. Try again in a little while."), 429, headers={"Retry-After": str(reset)})
    async with db.system() as conn:
        found = [r for r in await conn.fetch("SELECT * FROM fn_auth_by_email($1)", body.email) if not body.organization or r["org_slug"] == body.organization]
    good = [r for r in found if verify_password(body.password, r["password_hash"])]
    if not found:
        verify_password(body.password, None)
    if len(good) > 1:
        raise invalid(_t("This email belongs to more than one organization; enter the organization's short name too."), organizations=[r["org_slug"] for r in good])
    if not good:
        raise AppError("AUTHENTICATION_FAILED", _t("Email or password is incorrect."), 401)
    u = good[0]
    p = await load_user(u["organization_id"], u["user_id"])
    p.request_id, p.ip = request.state.request_id, ip if ip != "-" else None
    async with p.tx() as conn:
        await conn.execute("UPDATE users SET last_login_at = NOW() WHERE id = $1", p.id)
        await p.audit(conn, "auth.login", "user", p.id)
    return {"access_token": _session(response, u["organization_id"], u["user_id"]), "token_type": "bearer", "expires_in": settings().token_ttl_minutes * 60}


@router.post("/auth/logout", status_code=204)
async def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/options")
async def options():
    return {"sso": bool(settings().oidc_issuer), "local": True}


@router.get("/auth/sso", summary="Start an SSO session (OIDC authorization code + PKCE)")
async def sso_start():
    cfg = await oidc_config()
    verifier, nonce, state = pysecrets.token_urlsafe(48), pysecrets.token_urlsafe(16), pysecrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = urlencode({"client_id": settings().oidc_client_id, "response_type": "code", "scope": "openid email profile", "redirect_uri": f"{settings().public_url}/api/v1/auth/sso/callback",
                   "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"})
    r = RedirectResponse(f"{cfg['authorization_endpoint']}?{q}")
    r.set_cookie("ailon_sso", issue_token("sso", "sso", ttl=timedelta(minutes=10), v=verifier, n=nonce, s=state), httponly=True, samesite="lax",
                 secure=settings().public_url.startswith("https"), max_age=600, path="/api/v1/auth/sso")
    return r


@router.get("/auth/sso/callback", include_in_schema=False)
async def sso_callback(request: Request, code: str = "", state: str = ""):
    flow = read_token(request.cookies.get("ailon_sso", ""), "sso")
    if not code or not pysecrets.compare_digest(state, flow["s"]):
        raise AppError("AUTHENTICATION_FAILED", _t("The SSO session does not match."), 401)
    cfg = await oidc_config()
    data = {"grant_type": "authorization_code", "code": code, "client_id": settings().oidc_client_id, "code_verifier": flow["v"],
            "redirect_uri": f"{settings().public_url}/api/v1/auth/sso/callback"}
    if settings().oidc_client_secret:
        data["client_secret"] = settings().oidc_client_secret
    async with httpx.AsyncClient(timeout=10) as c:
        t = await c.post(cfg["token_endpoint"], data=data)
    if t.status_code != 200:
        raise AppError("AUTHENTICATION_FAILED", _t("The SSO provider did not accept the code."), 401)
    org_id, user_id = await user_from_claims(await verify_oidc_token(t.json()["id_token"], audience=settings().oidc_client_id, nonce=flow["n"]))
    r = RedirectResponse(settings().public_url, status_code=303)
    _session(r, org_id, user_id)
    r.delete_cookie("ailon_sso", path="/api/v1/auth/sso")
    async with db.tenant(org_id) as conn:
        await conn.execute("UPDATE users SET last_login_at = NOW() WHERE id = $1", user_id)
        await (await load_user(org_id, user_id)).audit(conn, "auth.sso_login", "user", user_id)
    return r


@router.get("/auth/me")
async def me(p: Principal = Auth):
    async with p.tx() as conn:
        org = await conn.fetchrow("SELECT id, name, slug, settings FROM organizations")
    return {"id": p.id, "name": p.name, "email": p.email, "kind": p.kind, "roles": p.roles, "organization": dict(org), "permissions": sorted(p.org_wide),
            "project_permissions": {str(k): sorted(v) for k, v in p.by_project.items()}}


class PasswordChange(Body):
    current: str
    new: str = Field(min_length=12, max_length=200)


@router.post("/auth/password", status_code=204)
async def change_password(body: PasswordChange, p: Principal = Auth):
    async with p.tx() as conn:
        old = await conn.fetchval("SELECT password_hash FROM user_credentials WHERE user_id = $1", p.id)
        if not verify_password(body.current, old):
            raise AppError("AUTHENTICATION_FAILED", _t("The current password is incorrect."), 401)
        await conn.execute("UPDATE user_credentials SET password_hash = $2, updated_at = NOW() WHERE user_id = $1", p.id, hash_password(body.new))
        await p.audit(conn, "auth.password_changed", "user", p.id)


# --- Kullanıcılar ve roller -------------------------------------------------
class UserCreate(Body):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=12, max_length=200)
    role: str
    project_id: UUID | None = None


class UserPatch(Body):
    display_name: str | None = None
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class RoleGrant(Body):
    role: str
    project_id: UUID | None = None


async def _role(conn, p: Principal, name: str, project_id: UUID | None) -> UUID:
    r = await conn.fetchrow("SELECT * FROM roles WHERE name = $1 ORDER BY organization_id NULLS LAST LIMIT 1", name)
    if not r:
        raise not_found("Role")
    # Kimse kendisinde olmayan yetkiyi dağıtamaz
    extra = [x for x in r["permissions"] if not p.can(x, project_id)]
    if extra:
        raise denied(_t("You cannot grant a permission you do not have."), missing=extra)
    if project_id and not await conn.fetchval("SELECT 1 FROM projects WHERE id = $1", project_id):
        raise not_found("Project")
    return r["id"]


@router.get("/users")
async def users(p: Principal = Auth):
    async with p.tx() as conn:
        rs = await conn.fetch("""SELECT u.id, u.email, u.display_name, u.status, u.last_login_at, u.created_at, u.external_subject IS NOT NULL AS sso,
                                 coalesce(jsonb_agg(jsonb_build_object('role', r.name, 'project_id', ur.project_id, 'project', pr.name)) FILTER (WHERE r.id IS NOT NULL), '[]') AS roles
                                 FROM users u LEFT JOIN user_roles ur ON ur.user_id = u.id LEFT JOIN roles r ON r.id = ur.role_id LEFT JOIN projects pr ON pr.id = ur.project_id
                                 GROUP BY u.id ORDER BY u.created_at""")
    return {"items": db.rows(rs), "total": len(rs)}


@router.post("/users", status_code=201)
async def create_user(body: UserCreate, p: Principal = Auth):
    p.require("users:manage")
    async with p.tx() as conn:
        role = await _role(conn, p, body.role, body.project_id)
        if await conn.fetchval("SELECT 1 FROM users WHERE lower(email) = lower($1)", body.email):
            raise conflict(_t("This email is already registered in the organization."))
        uid = await conn.fetchval("INSERT INTO users (organization_id, email, display_name) VALUES ($1, lower($2), $3) RETURNING id", p.org_id, body.email, body.display_name)
        if body.password:
            await conn.execute("INSERT INTO user_credentials (user_id, password_hash) VALUES ($1,$2)", uid, hash_password(body.password))
        await conn.execute("INSERT INTO user_roles (user_id, role_id, project_id) VALUES ($1,$2,$3)", uid, role, body.project_id)
        await p.audit(conn, "user.created", "user", uid, role=body.role, project=str(body.project_id or ""))
    return {"id": uid, "email": body.email, "display_name": body.display_name}


@router.patch("/users/{user_id}")
async def patch_user(user_id: UUID, body: UserPatch, p: Principal = Auth):
    p.require("users:manage")
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    if user_id == p.id and values.get("status") == "disabled":
        raise invalid(_t("You cannot disable your own account."))
    async with p.tx() as conn:
        if not await conn.fetchval("SELECT 1 FROM users WHERE id = $1", user_id):
            raise not_found("User")
        await db.patch(conn, "users", user_id, values)
        await p.audit(conn, "user.updated", "user", user_id, **values)
    return {"id": user_id, **values}


@router.post("/users/{user_id}/roles", status_code=201)
async def grant_role(user_id: UUID, body: RoleGrant, p: Principal = Auth):
    p.require("users:manage")
    async with p.tx() as conn:
        role = await _role(conn, p, body.role, body.project_id)
        if not await conn.fetchval("SELECT 1 FROM users WHERE id = $1", user_id):
            raise not_found("User")
        await conn.execute("INSERT INTO user_roles (user_id, role_id, project_id) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING", user_id, role, body.project_id)
        await p.audit(conn, "user.role_granted", "user", user_id, role=body.role, project=str(body.project_id or ""))
    return {"ok": True}


@router.delete("/users/{user_id}/roles", status_code=204)
async def revoke_role(user_id: UUID, role: str, project_id: UUID | None = None, p: Principal = Auth):
    p.require("users:manage")
    if user_id == p.id:
        raise invalid(_t("You cannot remove your own role."))
    async with p.tx() as conn:
        n = await conn.fetchval("DELETE FROM user_roles USING roles r WHERE user_id = $1 AND role_id = r.id AND r.name = $2 AND project_id IS NOT DISTINCT FROM $3 RETURNING 1", user_id, role, project_id)
        if not n:
            raise not_found("Role assignment")
        await p.audit(conn, "user.role_revoked", "user", user_id, role=role)


@router.get("/roles")
async def roles(p: Principal = Auth):
    async with p.tx() as conn:
        return {"items": db.rows(await conn.fetch("SELECT id, name, scope, permissions, organization_id IS NULL AS system FROM roles ORDER BY organization_id NULLS FIRST, jsonb_array_length(permissions) DESC")),
                "permissions": ALL_PERMISSIONS}


# --- API anahtarları --------------------------------------------------------
class ApiKeyCreate(Body):
    name: str = Field(min_length=1, max_length=255)
    project_id: UUID | None = None
    permissions: list[str] = ["read"]
    expires_at: datetime | None = None


@router.get("/api-keys")
async def api_keys(p: Principal = Auth):
    p.require("users:manage")
    async with p.tx() as conn:
        return {"items": db.rows(await conn.fetch("SELECT id, name, key_prefix, project_id, permissions, expires_at, revoked_at, last_used_at, created_at FROM api_keys ORDER BY created_at DESC"))}


@router.post("/api-keys", status_code=201, summary="Create an API key; its value is shown only once")
async def create_api_key(body: ApiKeyCreate, p: Principal = Auth):
    p.require("users:manage")
    bad = [x for x in body.permissions if x not in ALL_PERMISSIONS or not p.can(x, body.project_id)]
    if bad:
        raise denied(_t("The permission is not valid, or you do not have it yourself."), permissions=bad)
    key, prefix, digest = new_api_key()
    async with p.tx() as conn:
        if body.project_id and not await conn.fetchval("SELECT 1 FROM projects WHERE id = $1", body.project_id):
            raise not_found("Project")
        kid = await conn.fetchval("INSERT INTO api_keys (organization_id, project_id, name, key_prefix, key_hash, permissions, created_by, expires_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id",
                                  p.org_id, body.project_id, body.name, prefix, digest, body.permissions, p.user_id, body.expires_at)
        await p.audit(conn, "api_key.created", "api_key", kid, name=body.name, permissions=body.permissions)
    return {"id": kid, "key": key, "key_prefix": prefix}


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_api_key(key_id: UUID, p: Principal = Auth):
    p.require("users:manage")
    async with p.tx() as conn:
        if not await conn.fetchval("UPDATE api_keys SET revoked_at = NOW() WHERE id = $1 AND revoked_at IS NULL RETURNING 1", key_id):
            raise not_found("API key")
        await p.audit(conn, "api_key.revoked", "api_key", key_id)


# --- Yerel secret kasası ----------------------------------------------------
class SecretPut(Body):
    value: str = Field(min_length=1, max_length=8000)


@router.get("/secrets", summary="Secret names (values are never returned)")
async def list_secrets(p: Principal = Auth):
    p.require("policies:write")
    async with p.tx() as conn:
        return {"items": [{**dict(r), "reference": f"local://{r['name']}"} for r in await conn.fetch("SELECT name, created_at, updated_at FROM secrets ORDER BY name")]}


@router.put("/secrets/{name}")
async def put_secret(name: str, body: SecretPut, p: Principal = Auth):
    p.require("policies:write")
    if not re.fullmatch(r"[\w.-]{1,200}", name):
        raise invalid(_t("A secret name can contain letters, digits, dots, hyphens and underscores."))
    async with p.tx() as conn:
        sid = await conn.fetchval("INSERT INTO secrets (organization_id, name, ciphertext, created_by) VALUES ($1,$2,$3,$4) ON CONFLICT (organization_id, name) DO UPDATE SET ciphertext = excluded.ciphertext, updated_at = NOW() RETURNING id",
                                  p.org_id, name, encrypt(body.value, f"{p.org_id}:{name}"), p.user_id)
        await p.audit(conn, "secret.written", "secret", sid, secret_name=name)
    return {"reference": f"local://{name}"}


@router.delete("/secrets/{name}", status_code=204)
async def delete_secret(name: str, p: Principal = Auth):
    p.require("policies:write")
    async with p.tx() as conn:
        if not await conn.fetchval("DELETE FROM secrets WHERE name = $1 RETURNING 1", name):
            raise not_found("Secret")
        await p.audit(conn, "secret.deleted", "secret", None, secret_name=name)
