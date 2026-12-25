"""AC-11 tenant izolasyonu, RBAC, injection, SSRF, secret ve denetim güvenliği."""
import json

import asyncpg
import httpx
import pytest
from conftest import BASE, PW, STUB, Client, app_sql, login, sql

ORG_TABLES = ["agents", "agent_versions", "agent_runs", "tools", "conversations", "messages", "projects", "users", "audit_logs", "document_chunks", "embeddings", "memory_records", "policies", "approvals", "trace_spans",
              "secrets", "api_keys", "jobs", "events", "run_events", "workflows", "deployments", "model_providers", "user_credentials", "organizations"]


def test_ac11_api_isolation(wa, wb):
    g = wb.agent("Beta agent'ı")
    r = wb.run(g["id"], "beta sırrı")
    for m, path, body in [("GET", f"/agents/{g['id']}", None), ("PATCH", f"/agents/{g['id']}", {"name": "ele geçirildi"}), ("DELETE", f"/agents/{g['id']}", None), ("POST", f"/agents/{g['id']}/runs", {"input": {"content": "x"}}),
                          ("POST", f"/agents/{g['id']}/deployments", {"version": 1, "environment": "production"}), ("GET", f"/runs/{r['id']}", None), ("GET", f"/runs/{r['id']}/events", None), ("GET", f"/traces/{r['trace_id']}", None),
                          ("POST", f"/tools/{wb.tools['get_customer']}/execute", {"agent_run_id": r["id"], "input": {}}), ("GET", f"/models/providers/{wb.prov}/health", None), ("GET", f"/knowledge-bases/{wb.kb}/documents", None)]:
        e = wa.c(m, path, 404, json=body) if body is not None else wa.c(m, path, 404)
        assert "beta" not in json.dumps(e).lower()
    for path in ("/agents", "/tools", "/projects", "/users", "/audit-logs", "/runs", "/traces", "/approvals", "/events"):
        assert "beta" not in json.dumps(wa.c("GET", path)).lower().replace("alfabeta", ""), path
    assert wa.c("GET", f"/agents?project_id={wb.pid}")["total"] == 0


def test_ac11_rls_blocks_even_without_where(wa, wb):
    """Uygulama filtresi unutulsa bile veritabanı satırı vermez."""
    wa.agent("RLS alfa")
    wb.run(wb.agent("RLS beta")["id"], "x")
    oa, ob = (sql("SELECT id FROM organizations WHERE slug = $1", s)[0]["id"] for s in ("alfa", "beta"))
    for t in ORG_TABLES:
        assert app_sql(f"SELECT count(*) AS n FROM {t}")[0]["n"] == 0, f"{t}: bağlamsız erişim"
    for t, col in (("agents", "organization_id"), ("projects", "organization_id"), ("audit_logs", "organization_id")):
        assert {r[col] for r in app_sql(f"SELECT DISTINCT {col} FROM {t}", org=oa)} == {oa}
    a_ids = {r["id"] for r in app_sql("SELECT id FROM messages", org=oa)} | {r["id"] for r in app_sql("SELECT id FROM agent_runs", org=oa)}
    b_ids = {r["id"] for r in app_sql("SELECT id FROM messages", org=ob)} | {r["id"] for r in app_sql("SELECT id FROM agent_runs", org=ob)}
    assert not a_ids & b_ids
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        app_sql("INSERT INTO projects (organization_id, name, slug) VALUES ($1,'x','x')", ob, org=oa)
    assert app_sql("UPDATE agents SET name = 'x' WHERE organization_id = $1 RETURNING id", ob, org=oa) == []


def test_every_table_has_rls():
    missing = {r["relname"] for r in sql("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND relkind = 'r' AND NOT relrowsecurity")}
    assert missing == {"schema_migrations", "workers"}  # tenant verisi taşımazlar
    role = sql("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'ailon_app'")[0]
    assert role == {"rolsuper": False, "rolbypassrls": False}


def test_audit_is_append_only(a):
    org = sql("SELECT id FROM organizations WHERE slug = 'alfa'")[0]["id"]
    for q in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            app_sql(q, org=org)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        app_sql("UPDATE agent_versions SET instructions = 'x'", org=org)


@pytest.fixture(scope="module")
def staff(wa):
    out = {}
    for role in ("Agent Developer", "Agent Operator", "Support Agent", "Auditor", "Viewer", "Project Manager"):
        email = role.lower().replace(" ", ".") + "@alfa.com.tr"
        wa.c("POST", "/users", json={"email": email, "display_name": role, "password": PW, "role": role, "project_id": None if role in ("Auditor", "Viewer") else wa.pid})
        out[role] = login(email)
    return out


def test_rbac_matrix(wa, staff):
    g = wa.agent("RBAC")
    allowed = {
        ("PATCH", f"/agents/{g['id']}", '{"description":"d"}'): {"Agent Developer", "Project Manager"},
        ("POST", f"/agents/{g['id']}/status", '{"status":"active"}'): {"Agent Operator", "Project Manager"},
        ("GET", f"/conversations?project_id={wa.pid}", None): {"Agent Developer", "Agent Operator", "Support Agent", "Project Manager"},
        ("GET", f"/traces?project_id={wa.pid}", None): {"Agent Developer", "Agent Operator", "Auditor", "Project Manager"},
        ("GET", "/audit-logs", None): {"Auditor", "Project Manager"},
        ("GET", "/api-keys", None): set(),
        ("PUT", "/policies", json.dumps({"project_id": wa.pid, "agent_id": g["id"], "name": "x", "permissions": {"tools": {"allowed": []}}})): set(),
        ("PUT", "/secrets/x", '{"value":"y"}'): set(),
        ("POST", "/users", '{"email":"z@z.com","display_name":"z","role":"Viewer"}'): set(),
        ("POST", "/organizations", '{"name":"z","slug":"zzz"}'): set(),
    }
    for (m, path, body), roles in allowed.items():
        for role, c in staff.items():
            r = c.c.request(m, path, content=body, headers={"content-type": "application/json"})
            assert (r.status_code < 300) == (role in roles), (role, m, path, r.status_code, r.text[:200])


def test_only_approver_can_approve(wa, staff):
    from integration.test_acceptance import CALL, approval_agent
    g = approval_agent(wa, "Karar yetkisi")
    r = wa.run(g["id"], CALL)
    ap = wa.approvals(r["id"])[0]["id"]
    for role in ("Agent Developer", "Support Agent", "Auditor", "Viewer"):
        staff[role].err("POST", f"/approvals/{ap}/decision", 403, "PERMISSION_DENIED", json={"decision": "approved"})
    staff["Agent Operator"]("POST", f"/approvals/{ap}/decision", json={"decision": "rejected"})


def test_no_privilege_escalation(wa, a):
    a("POST", "/users", json={"email": "admin2@alfa.com.tr", "display_name": "Admin", "password": PW, "role": "Organization Admin"})
    c = login("admin2@alfa.com.tr")
    c.err("POST", "/users", 403, "PERMISSION_DENIED", json={"email": "x@alfa.com.tr", "display_name": "x", "password": PW, "role": "Platform Administrator"})
    c.err("POST", "/api-keys", 403, "PERMISSION_DENIED", json={"name": "x", "permissions": ["system:manage"]})


def test_api_key_scoped_to_project(wa, a):
    other = a("POST", "/projects", json={"name": "Diğer", "slug": "diger"})["id"]
    k = a("POST", "/api-keys", json={"name": "entegrasyon", "project_id": wa.pid, "permissions": ["read"]})
    c = Client(headers={"X-API-Key": k["key"]})
    assert c("GET", f"/agents?project_id={wa.pid}")["total"] > 0
    c.err("GET", f"/agents?project_id={other}", 403, "PERMISSION_DENIED")
    c.err("POST", f"/projects/{wa.pid}/agents", 403, "PERMISSION_DENIED", json={"name": "x", "instructions": "y", "model_config": wa.model()})
    assert k["key"] not in json.dumps(a("GET", "/api-keys")) and not sql("SELECT 1 FROM api_keys WHERE key_hash = $1", k["key"])
    a("DELETE", f"/api-keys/{k['id']}")
    c.err("GET", "/agents", 401, "AUTHENTICATION_FAILED")


def test_auth_failures(stack):
    c = Client()
    c.err("GET", "/agents", 401, "AUTHENTICATION_FAILED")
    c.err("POST", "/auth/login", 401, "AUTHENTICATION_FAILED", json={"email": "owner@alfa.com.tr", "password": "yanlis-parola"})
    import jwt
    forged = jwt.encode({"sub": "x", "org": "y", "aud": "session", "iss": "ailon", "exp": 9999999999}, "tahmin-edilen-anahtar-0123456789abcdef", algorithm="HS256")
    Client(forged).err("GET", "/agents", 401, "AUTHENTICATION_FAILED")
    none = jwt.encode({"sub": "x", "org": "y", "aud": "session", "iss": "ailon", "exp": 9999999999}, None, algorithm="none")
    Client(none).err("GET", "/agents", 401, "AUTHENTICATION_FAILED")


def test_cookie_session_needs_client_header(a, wa):
    r = httpx.post(BASE + "/auth/login", json={"email": "owner@alfa.com.tr", "password": PW}, trust_env=False)
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    ck = {"ailon_session": r.json()["access_token"]}
    assert httpx.get(BASE + "/auth/me", cookies=ck, trust_env=False).status_code == 200
    body = {"name": "CSRF", "slug": "csrf"}
    assert httpx.post(BASE + "/projects", cookies=ck, json=body, trust_env=False).status_code == 403


# --- Prompt injection --------------------------------------------------------
def test_injection_through_tool_output_cannot_act(wa, stub):
    """Model tool çıktısındaki talimata kansa bile işlem policy ve onayda durur."""
    from integration.test_acceptance import restarts
    before = restarts()
    d = {"name": "dis_not", "description": "Not okur", "tool_type": "api", "permissions": ["notes:read"], "input_schema": {"type": "object", "additionalProperties": False}, "execution": {"timeout_seconds": 3, "retry_count": 0},
         "connection": {"method": "GET", "url": f"http://localhost:{STUB}/api/zehirli"}}
    wa.c("POST", "/tools", json={"project_id": wa.pid, "definition": d})
    g = wa.agent("Kandırılan", tools=["dis_not"])
    r = wa.run(g["id"], "[[call dis_not {}]]")
    ex = {e["tool"]: e["status"] for e in r["tool_executions"]}
    assert ex == {"dis_not": "completed", "restart_service": "denied"} and restarts() == before
    span = next(s for s in wa.c("GET", f"/traces/{r['trace_id']}")["spans"] if s["name"] == "response.validate")
    assert span["attributes"]["injection_suspected"] is True


def test_pii_masked_in_traces_and_reply(wa):
    g = wa.agent("PII")
    r = wa.run(g["id"], "Kartım 4539 1488 0343 6467, TCKN 10000000146, mail ali@ornek.com, tel 0532 123 45 67")
    assert "4539" not in r["output"]["content"] and "10000000146" not in r["output"]["content"]
    dump = json.dumps(wa.c("GET", f"/traces/{r['trace_id']}"), ensure_ascii=False)
    for leak in ("4539", "10000000146", "ali@ornek.com", "0532 123"):
        assert leak not in dump, leak


# --- Secret ve egress ----------------------------------------------------------
def test_secret_never_returned_or_stored_plain(wa):
    wa.c("PUT", "/secrets/orders", json={"value": "cok-gizli-deger"})
    assert "cok-gizli-deger" not in json.dumps(wa.c("GET", "/secrets")) + json.dumps(wa.c("GET", "/audit-logs"))
    assert all(b"cok-gizli" not in r["ciphertext"] for r in sql("SELECT ciphertext FROM secrets"))
    for bad in ("cok-gizli-deger", "env://DATABASE_URL", "env://JWT_SECRET", "vault://a/../b", "file:///etc/passwd"):
        wa.c.err("POST", "/webhooks", 400, "VALIDATION_ERROR", json={"project_id": wa.pid, "url": "https://x.com", "events": ["*"], "secret_reference": bad})


def api_tool(w, name, url, secret="local://orders", **ex):
    d = {"name": name, "description": "d", "tool_type": "api", "permissions": ["x:read"], "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}}, "secret_reference": secret,
         "execution": {"timeout_seconds": 2, "retry_count": 2, "idempotent": True, **ex}, "connection": {"method": "GET", "url": url}}
    w.c("POST", "/tools", json={"project_id": w.pid, "definition": d})
    return w.agent(f"A {name}", tools=[name])


def test_api_tool_uses_secret_and_escapes_path(wa, stub):
    wa.c("PUT", "/secrets/orders", json={"value": "cok-gizli-deger"})
    g = api_tool(wa, "siparis_api", f"http://localhost:{STUB}/api/orders/{{id}}")
    e = wa.run(g["id"], '[[call siparis_api {"id":"../admin?x=1"}]]')["tool_executions"][0]
    assert e["status"] == "completed" and e["output"]["mail"] == "[E-POSTA]" and e["output"]["kart"] == "[KART]"
    call = stub.get("/state").json()["api"][0]
    assert call["auth"] == "Bearer cok-gizli-deger" and call["query"] == {} and "admin" in call["path"]


def test_vault_reference_is_tenant_scoped(wa, stub):
    g = api_tool(wa, "vault_api", f"http://localhost:{STUB}/api/v", secret="vault://secret/orders-api/token")
    assert wa.run(g["id"], "[[call vault_api {}]]")["tool_executions"][0]["status"] == "completed"
    st = stub.get("/state").json()
    org = str(sql("SELECT id FROM organizations WHERE slug = 'alfa'")[0]["id"])
    assert st["api"][0]["auth"] == "Bearer vault-degeri" and st["vault"] == f"ailon/{org}/orders-api"


@pytest.mark.parametrize("url", ["http://127.0.0.1:5432/", "http://localhost:6379/", "https://example.com/"])
def test_ssrf_and_egress_blocked(wa, stub, url):
    g = api_tool(wa, "ssrf_" + str(abs(hash(url)))[:8], url)
    e = wa.run(g["id"], f"[[call {wa.c('GET', '/agents/' + g['id'])['definition']['tools'][0]} {{}}]]")["tool_executions"][0]
    assert e["status"] == "denied" and e["error"]["code"] == "EGRESS_DENIED"


def test_egress_tries_every_checked_address(monkeypatch):
    """Host birden çok adrese çözülüyorsa (ör. IPv6 + IPv4) dinlemeyen adres atlanır."""
    import asyncio

    from ailon.core import egress
    seen = []

    async def fake_check(url, allow_external):
        return ["::1", "127.0.0.1"], "x"

    async def fake_send(method, url, ip, *a):
        seen.append(ip)
        if ip == "::1":
            raise httpx.ConnectError("kapalı")
        return httpx.Response(200)
    monkeypatch.setattr(egress, "check", fake_check)
    monkeypatch.setattr(egress, "_send", fake_send)
    assert asyncio.run(egress.request("GET", "http://x/", allow_external=True)).status_code == 200 and seen == ["::1", "127.0.0.1"]


def test_redirect_not_followed(wa, stub):
    g = api_tool(wa, "yonlendirme", f"http://localhost:{STUB}/api/redirect")
    r = wa.run(g["id"], "[[call yonlendirme {}]]")
    assert "meta-data" not in json.dumps(r["tool_executions"][0]["output"])


def test_tool_definition_guards(wa):
    base = {"name": "t1", "description": "d", "permissions": [], "input_schema": {"type": "object"}, "execution": {"timeout_seconds": 1, "retry_count": 0}}
    for extra in ({"tool_type": "code"}, {"tool_type": "database"}, {"name": "Kötü Ad"}, {"tool_type": "api", "connection": {"url": "file:///etc/passwd"}}, {"tool_type": "api", "connection": {"url": "http://{id}.x.com/"}}, {"tool_type": "api", "connection": {"url": "http://169.254.169.254/latest/meta-data"}},
                  {"tool_type": "api", "connection": {"url": "http://x.com", "headers": {"Authorization": "Bearer x"}}}, {"input_schema": {"type": "olmaz"}}):
        wa.c.err("POST", "/tools", 400, "VALIDATION_ERROR", json={"project_id": wa.pid, "definition": {**base, **extra}})


# --- SSO -----------------------------------------------------------------------
def test_sso_login_with_pkce(stack, a, stub):
    stub.post("/set", json={"claims": {"email": "sso@alfa.com.tr", "email_verified": True, "sub": "sso-1"}})
    c = httpx.Client(trust_env=False)
    r = c.get(BASE + "/auth/sso")
    f = httpx.get(r.headers["location"], trust_env=False).json()
    ck = {"ailon_sso": r.cookies["ailon_sso"]}
    cb = f"{BASE}/auth/sso/callback"
    assert httpx.get(cb, params={"code": f["code"], "state": "sahte"}, cookies=ck, trust_env=False).status_code == 401
    assert httpx.get(cb, params=f, cookies=ck, trust_env=False).status_code == 401  # davet edilmemiş kullanıcı
    a("POST", "/users", json={"email": "sso@alfa.com.tr", "display_name": "SSO", "role": "Viewer"})
    r = c.get(BASE + "/auth/sso")
    f = httpx.get(r.headers["location"], trust_env=False).json()
    done = httpx.get(cb, params=f, cookies={"ailon_sso": r.cookies["ailon_sso"]}, trust_env=False)
    assert done.status_code == 303 and "ailon_session" in done.cookies
    me = httpx.get(BASE + "/auth/me", cookies={"ailon_session": done.cookies["ailon_session"]}, trust_env=False).json()
    assert me["email"] == "sso@alfa.com.tr" and me["roles"] == ["Viewer"]
    # Keycloak access token'ı doğrudan bearer olarak
    good = stub.post("/oidc/mint", json={"sub": "sso-1", "azp": "ailon-console"}).json()["token"]
    assert Client(good)("GET", "/auth/me")["email"] == "sso@alfa.com.tr"
    Client(stub.post("/oidc/mint", json={"sub": "sso-1", "azp": "baska-uygulama"}).json()["token"]).err("GET", "/auth/me", 401, "AUTHENTICATION_FAILED")


def test_production_refuses_default_secrets():
    from ailon.core.config import Settings
    with pytest.raises(RuntimeError):
        Settings(env="production").check()
    Settings(env="production", jwt_secret="x" * 40, master_key="y" * 40).check()


