"""Kabul kriterleri AC-01…AC-13 (AILON-Testing/ACCEPTANCE-CRITERIA.md). AC-12 ve AC-14: test_operations.py."""
import json
import time
from uuid import uuid4

import httpx
from conftest import BASE, sql


def test_ac01_agent_created_and_versioned(wa):
    g = wa.agent("Sürüm testi", deploy=False)
    assert (g["status"], g["version"], g["active_version_id"]) == ("draft", 1, None)
    p = wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "Yeni talimat."})
    assert p["version"] == 2 and p["version_created"]
    vs = wa.c("GET", f"/agents/{g['id']}/versions")["items"]
    assert [v["version_number"] for v in vs] == [2, 1] and vs[0]["checksum"] != vs[1]["checksum"]
    assert vs[1]["definition"]["instructions"] == "Test agent'ı."
    # aynı tanımı kaydetmek yeni sürüm açmaz
    assert not wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "Yeni talimat."})["version_created"]


def test_ac01_definition_rejected_by_schema(wa):
    wa.c.err("POST", f"/projects/{wa.pid}/agents", 400, "VALIDATION_ERROR", json={"name": "x", "instructions": "y", "model_config": wa.model(temperature=9)})
    wa.c.err("POST", f"/projects/{wa.pid}/agents", 400, "VALIDATION_ERROR", json={"name": "x", "instructions": "y", "model_config": wa.model(), "tools": ["yok"]})


def test_ac02_run_answers_and_streams(wa):
    g = wa.agent("Akış", model=wa.model("ailon-demo"))
    r = wa.run(g["id"], "merhaba", wait=False)
    assert r["status"] == "queued" and r["stream_url"].endswith("/events")
    types, text, ids = [], "", []
    with httpx.stream("GET", BASE + r["stream_url"].removeprefix("/api/v1"), headers=dict(wa.c.c.headers), timeout=20, trust_env=False) as s:
        assert s.headers["content-type"].startswith("text/event-stream")
        for ln in s.iter_lines():
            if ln.startswith("event: "):
                types.append(ln[7:])
            if ln.startswith("id: "):
                ids.append(int(ln[4:]))
            if ln.startswith("data: ") and types[-1] == "message.delta":
                text += json.loads(ln[6:])["text"]
    assert types[0] == "run.started" and types[-1] == "run.completed"
    done = wa.c.run_done(r["run_id"])
    assert text == done["output"]["content"] == "Merhaba! Size nasıl yardımcı olabilirim?"
    assert done["input_tokens"] > 0 and done["cost_usd"] > 0
    # kopan bağlantı Last-Event-ID ile kaldığı yerden sürer
    again = httpx.get(BASE + r["stream_url"].removeprefix("/api/v1"), headers={**wa.c.c.headers, "Last-Event-ID": str(ids[-2])}, trust_env=False).text
    assert again.count("event: ") == 1


def test_ac02_adapts_to_provider_parameters(wa):
    g = wa.agent("Katı sağlayıcı", model=wa.model("test-strict"))
    for _ in range(2):
        assert wa.run(g["id"], "selam")["output"]["content"] == "Yankı: selam"


def test_ac02_undeployed_agent_refused(wa):
    g = wa.agent("Taslak", deploy=False)
    wa.c.err("POST", f"/agents/{g['id']}/runs", 409, "AGENT_NOT_DEPLOYED", json={"input": {"content": "x"}})


def test_ac03_model_fallback(wa):
    for bad in ("test-error", "test-timeout", "test-midfail"):
        g = wa.agent(f"Yedek {bad}", model=wa.model(bad, fallback={"provider_id": wa.prov, "model_id": "test-scripted"}))
        r = wa.run(g["id"], "bir iki üç")
        assert r["status"] == "completed" and r["output"]["content"] == "Yankı: bir iki üç" and r["model_name"] == "test-scripted", (bad, r)
        llm = [s for s in wa.c("GET", f"/traces/{r['trace_id']}")["spans"] if s["kind"] == "llm"][0]
        assert llm["attributes"]["fallback_from"] == bad and llm["attributes"]["attempts"][0]["error"]
        sql("SELECT 1")
        _reset_breaker(wa)


def _reset_breaker(w):
    import redis
    r = redis.Redis.from_url("redis://localhost:6379/5")
    for k in r.scan_iter("cb:*"):
        r.delete(k)


def test_ac03_no_fallback_fails_cleanly(wa):
    g = wa.agent("Yedeksiz", model=wa.model("test-error"))
    r = wa.run(g["id"], "x")
    assert r["status"] == "failed" and r["error"]["code"] == "MODEL_UNAVAILABLE"
    _reset_breaker(wa)


def widget(w, agent_id, domains=("intranet.alfa.com",)):
    return w.c("POST", "/channels", json={"project_id": w.pid, "agent_id": agent_id, "channel_type": "website", "name": "W", "config": {"allowed_domains": list(domains), "greeting": "Selam"}})


def test_ac04_widget_only_on_allowed_domain(wa):
    g = wa.agent("Widget", model=wa.model("ailon-demo"))
    ch = widget(wa, g["id"], ("intranet.alfa.com", "*.alfa.net"))
    u = f"{BASE}/public/widget/{ch['public_key']}"
    for origin in ("https://kotu.com", "https://intranet.alfa.com.kotu.com", "https://alfa.net.kotu.com", None):
        r = httpx.post(u + "/session", headers={"Origin": origin} if origin else {}, trust_env=False)
        assert r.status_code == 403, origin
    h = {"Origin": "https://intranet.alfa.com"}
    r = httpx.post(u + "/session", headers=h, trust_env=False)
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == h["Origin"] and r.json()["greeting"] == "Selam"
    assert httpx.post(u + "/session", headers={"Origin": "https://app.alfa.net"}, trust_env=False).status_code == 200
    t = {**h, "Authorization": "Bearer " + r.json()["token"]}
    m = httpx.post(u + "/messages", headers=t, json={"text": "merhaba", "client_id": "istemci-0001"}, trust_env=False).json()
    wa.c.run_done(m["run_id"])
    ev = httpx.get(f"{u}/runs/{m['run_id']}/events", headers=t, trust_env=False).text
    assert "event: done" in ev and "Merhaba" in ev and "trace" not in ev
    assert [x["from"] for x in httpx.get(u + "/messages", headers=t, trust_env=False).json()["items"]] == ["user", "agent"]
    # başka ziyaretçi bu konuşmayı göremez
    other = {**h, "Authorization": "Bearer " + httpx.post(u + "/session", headers=h, trust_env=False).json()["token"]}
    assert httpx.get(u + "/messages", headers=other, trust_env=False).json()["items"] == []
    assert httpx.get(f"{u}/runs/{m['run_id']}/events", headers=other, trust_env=False).status_code == 404


def telegram_channel(w, agent_id, mode):
    name = f"tg-{uuid4().hex[:6]}"
    w.c("PUT", f"/secrets/{name}", json={"value": "123:TEST"})
    ch = w.c("POST", "/channels", json={"project_id": w.pid, "agent_id": agent_id, "channel_type": "telegram", "name": "TG", "config": {"mode": mode}, "secret_reference": f"local://{name}"})
    assert ch["status"] == "inactive" and "webhook_secret" not in ch["config"]
    w.c("PATCH", f"/channels/{ch['id']}", json={"status": "active"})
    return ch


def update(i, text, chat=77):
    return {"update_id": i, "message": {"message_id": i, "from": {"id": 5, "first_name": "Ali", "language_code": "tr"}, "chat": {"id": chat}, "text": text}}


def until(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if v := fn():
            return v
        time.sleep(0.1)
    raise AssertionError("zaman aşımı")


def test_ac05_telegram_webhook_and_duplicate(wa, stub):
    g = wa.agent("Telegram", model=wa.model("ailon-demo"))
    ch = telegram_channel(wa, g["id"], "webhook")
    hook = next(m for m in stub.get("/state").json()["telegram"] if m["method"] == "setWebhook")
    path = f"/public/telegram/{ch['id']}"
    assert hook["url"].endswith(path)
    assert httpx.post(BASE + path, json=update(1, "merhaba"), headers={"X-Telegram-Bot-Api-Secret-Token": "yanlış".encode()}, trust_env=False).status_code == 401
    ok = {"X-Telegram-Bot-Api-Secret-Token": hook["secret_token"]}
    for _ in range(3):  # aynı webhook tekrar gelir
        assert httpx.post(BASE + path, json=update(1, "merhaba"), headers=ok, trust_env=False).status_code == 200
    until(lambda: [m for m in stub.get("/state").json()["telegram"] if m["method"] == "sendMessage"])
    time.sleep(1)
    sent = [m for m in stub.get("/state").json()["telegram"] if m["method"] == "sendMessage"]
    assert len(sent) == 1 and sent[0]["chat_id"] == "77" and sent[0]["text"].startswith("Merhaba")


def test_ac05_telegram_polling(wa, stub):
    g = wa.agent("Telegram yoklama", model=wa.model("ailon-demo"))
    ch = telegram_channel(wa, g["id"], "polling")
    stub.post("/set", json={"updates": [update(11, "merhaba", 99)]})
    sent = until(lambda: [m for m in stub.get("/state").json()["telegram"] if m["method"] == "sendMessage" and m["chat_id"] == "99"])
    assert len(sent) == 1
    wa.c("PATCH", f"/channels/{ch['id']}", json={"status": "inactive"})


CALL = '[[call restart_service {"hostname":"srv-app-02","service":"network"}]]'


def restarts() -> int:
    return sum(r["data"].get("restarts", 0) for r in sql("SELECT data FROM demo_resources WHERE kind = 'server'"))


def test_ac06_unauthorized_tool_denied(wa):
    before = restarts()
    # 1) allowlist dışında
    g = wa.agent("Yetkisiz", tools=["get_server_status"])
    r = wa.run(g["id"], CALL)
    assert "PERMISSION_DENIED" in r["output"]["content"] and r["tool_executions"][0]["status"] == "denied"
    # 2) agent tanımında var, policy reddediyor
    g = wa.agent("Politika reddi", tools=["restart_service"])
    wa.policy(g["id"], ["restart_service"], ["infrastructure:write"], denied=["restart_service"])
    assert wa.run(g["id"], CALL)["tool_executions"][0]["status"] == "denied"
    # 3) scope eksik
    wa.policy(g["id"], ["restart_service"], ["monitoring:read"])
    e = wa.run(g["id"], CALL)["tool_executions"][0]
    assert e["status"] == "denied" and "infrastructure:write" in e["error"]["message"]
    # 4) profil yoksa yazma scope'u örtük verilmez
    g = wa.agent("Profilsiz", tools=["restart_service"])
    assert wa.run(g["id"], CALL)["tool_executions"][0]["status"] == "denied"
    assert restarts() == before
    log = wa.c("GET", "/audit-logs?action=tool.restart_service&result=denied")
    assert log["total"] >= 4


def test_ac06_schema_validated_before_execution(wa):
    g = wa.agent("Şema", tools=["get_server_status"])
    for args in ('{"hostname":"x; rm -rf /"}', '{"hostname":"srv-app-01","ek":1}', "{}"):
        e = wa.run(g["id"], f"[[call get_server_status {args}]]")["tool_executions"][0]
        assert (e["status"], e["error"]["code"]) == ("denied", "VALIDATION_ERROR"), args


def approval_agent(w, name):
    g = w.agent(name, tools=["restart_service"])
    w.policy(g["id"], ["restart_service"], ["infrastructure:write"], ["restart_service"])
    return g


def test_ac07_no_execution_without_approval(wa):
    g, before = approval_agent(wa, "Onaylı"), restarts()
    r = wa.run(g["id"], CALL)
    assert r["status"] == "waiting" and r["tool_executions"][0]["status"] == "waiting_approval" and restarts() == before
    ap = wa.approvals(r["id"])[0]
    assert ap["requested_action"]["input"] == {"hostname": "srv-app-02", "service": "network"} and ap["action_checksum"] and ap["impact"] and ap["expires_at"]
    wa.c("POST", f"/approvals/{ap['id']}/decision", json={"decision": "approved", "comment": "tamam"})
    done = wa.c.run_done(r["id"], "completed", "failed")
    assert done["status"] == "completed" and restarts() == before + 1
    ap = wa.approvals(r["id"])[0]
    assert ap["decided_by_name"] and ap["decided_at"] and ap["result"]["status"] == "completed"
    # ikinci karar kabul edilmez, işlem bir kez çalışır
    wa.c.err("POST", f"/approvals/{ap['id']}/decision", 409, "CONFLICT", json={"decision": "approved"})
    assert wa.c("GET", f"/audit-logs?action=approval.approved&resource_id={ap['id']}")["total"] == 1


def test_ac07_rejection_and_changed_parameters(wa):
    g, before = approval_agent(wa, "Redli"), restarts()
    r = wa.run(g["id"], CALL)
    wa.c("POST", f"/approvals/{wa.approvals(r['id'])[0]['id']}/decision", json={"decision": "rejected", "comment": "bakım var"})
    done = wa.c.run_done(r["id"], "completed", "failed")
    assert "reddedildi" in done["output"]["content"] and "bakım var" in done["output"]["content"]
    # onaydan sonra parametre değişirse onay geçersiz
    r = wa.run(g["id"], CALL)
    sql("UPDATE agent_runs SET state = replace(state::text, 'srv-app-02', 'srv-app-03')::jsonb WHERE id = $1::text::uuid", r["id"])
    wa.c("POST", f"/approvals/{wa.approvals(r['id'])[0]['id']}/decision", json={"decision": "approved"})
    done = wa.c.run_done(r["id"], "completed", "failed")
    assert done["tool_executions"][0]["error"]["code"] == "APPROVAL_INVALID" and restarts() == before


def test_ac08_every_run_has_a_trace(wa, stub):
    g = wa.agent("İz", tools=["get_server_status"], model=wa.model("ailon-demo"))
    r = wa.run(g["id"], "srv-app-01 sunucusuna erişemiyorum")
    t = wa.c("GET", f"/traces/{r['trace_id']}")
    names = [s["name"] for s in t["spans"]]
    assert t["root_run_id"] == r["id"] and t["status"] == "completed"
    assert {"agent.run", "llm.generate", "tool.get_server_status", "response.validate"} <= set(names)
    root = next(s for s in t["spans"] if s["name"] == "agent.run")
    assert all(s["parent_span_id"] == root["span_id"] for s in t["spans"] if s["name"] in ("llm.generate", "tool.get_server_status"))
    assert not sql("SELECT id FROM agent_runs r WHERE status = 'completed' AND NOT EXISTS (SELECT 1 FROM trace_spans s WHERE s.trace_id = r.trace_id)")
    until(lambda: any(s["traceId"] == r["trace_id"] for s in stub.get("/state").json()["spans"]))  # OTLP


def test_ac09_retrieval_never_crosses_tenants(wa, wb):
    for w, word in ((wa, "zümrüt"), (wb, "yakut")):
        d = w.c("POST", f"/knowledge-bases/{w.kb}/documents/text", json={"filename": "kod.txt", "text": f"Gizli proje kod adı {word} olarak belirlendi."})
        w.c.until(f"/knowledge-bases/{w.kb}/documents", lambda r, d=d: any(x["id"] == d["document_id"] and x["processing_status"] == "ready" for x in r["items"]))
        w.c("POST", "/memory", json={"project_id": w.pid, "memory_type": "semantic", "text": f"Gizli proje kod adı {word}."})
    hits = wa.c("POST", f"/knowledge-bases/{wa.kb}/search", json={"query": "gizli proje kod adı"})["items"]
    assert hits and all("yakut" not in h["content"] for h in hits)
    wa.c.err("POST", f"/knowledge-bases/{wb.kb}/search", 404, "NOT_FOUND", json={"query": "kod"})
    mem = wa.c("POST", "/memory/search", json={"project_id": wa.pid, "query": "gizli proje kod adı"})["items"]
    assert mem and all("yakut" not in m["content"]["text"] for m in mem)
    wa.c.err("POST", "/memory/search", 404, "NOT_FOUND", json={"project_id": wb.pid, "query": "x"})
    wa.c.err("POST", f"/projects/{wa.pid}/agents", 400, "VALIDATION_ERROR", json={"name": "x", "instructions": "y", "model_config": wa.model(), "knowledge_bases": [wb.kb]})


def test_ac09_memory_scoped_to_user(wa):
    """Bir kullanıcının hafızası başka kullanıcının konuşmasına taşınmaz."""
    g = wa.agent("Hafızalı", memory={"enabled": True, "types": ["episodic"]})
    ch = wa.c("POST", "/channels", json={"project_id": wa.pid, "agent_id": g["id"], "channel_type": "rest_api", "name": "R"})

    def say(user, text, conv):
        r = wa.c("POST", f"/channels/{ch['id']}/messages", json={"channel": "rest_api", "external_user_id": user, "external_conversation_id": conv, "message": {"text": text}})
        return wa.c.run_done(r["run_id"])
    say("ayse", "Zeplin modeli hakkında bilgi istiyorum", "c1")

    def hits(run):
        return next(s for s in wa.c("GET", f"/traces/{run['trace_id']}")["spans"] if s["name"] == "memory.retrieve")["attributes"]["hits"]
    assert hits(say("ayse", "Zeplin modeli demiştim", "c2")) >= 1
    assert hits(say("mehmet", "Zeplin modeli nedir", "c3")) == 0


def test_ac10_rollback(wa):
    g = wa.agent("Geri alma")
    wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "İkinci sürüm."})
    d2 = wa.deploy(g["id"], 2)
    assert wa.c("GET", f"/agents/{g['id']}")["active_version"] == 2
    rb = wa.c("POST", f"/deployments/{d2['id']}/rollback")
    wa.c.until(f"/deployments/{rb['deployment_id']}", lambda r: r["status"] == "active")
    assert wa.c("GET", f"/agents/{g['id']}")["active_version"] == 1
    assert wa.c("GET", f"/deployments/{d2['id']}")["status"] == "rolled_back"
    v = wa.run(g["id"], "x")["agent_version_id"]
    assert v == wa.c("GET", f"/agents/{g['id']}/versions")["items"][1]["id"]


def test_ac10_failed_deploy_keeps_current_version(wa):
    g = wa.agent("Bozuk yayın", tools=["get_customer"])
    wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "v2"})
    wa.c("PATCH", f"/tools/{wa.tools['get_customer']}", json={"status": "disabled"})
    try:
        wa.deploy(g["id"], 2, want="failed")
    finally:
        wa.c("PATCH", f"/tools/{wa.tools['get_customer']}", json={"status": "active"})
    assert wa.c("GET", f"/agents/{g['id']}")["active_version"] == 1


def test_ac13_evaluation_bound_to_version_and_gate(wa):
    from ailon.seed import CASES
    for f in ("vpn-kurulum-ve-sorun-giderme", "ag-sorun-giderme", "sunucu-erisim-sorunlari"):
        from conftest import ROOT
        wa.c("POST", f"/knowledge-bases/{wa.kb}/documents/text", json={"filename": f + ".md", "text": (ROOT / f"database/seeds/knowledge/{f}.md").read_text()})
    wa.c.until(f"/knowledge-bases/{wa.kb}/documents", lambda r: all(d["processing_status"] == "ready" for d in r["items"]))
    g = wa.c("POST", f"/projects/{wa.pid}/agents", json={"template_id": "it-support", "model_config": wa.model("ailon-demo"), "knowledge_bases": [wa.kb]})
    wa.policy(g["id"], ["search_knowledge_base", "get_server_status", "restart_service", "request_human_handoff"], ["knowledge:read", "monitoring:read", "infrastructure:write"], ["restart_service"])
    ds = wa.c("POST", "/evaluations/datasets", json={"project_id": wa.pid, "name": f"set-{uuid4().hex[:6]}", "cases": CASES})
    before = restarts()

    def evaluate(version):
        e = wa.c("POST", "/evaluations", json={"agent_id": g["id"], "dataset_id": ds["id"], "version": version})
        return wa.c.until(f"/evaluations/{e['id']}", lambda r: r["status"] in ("completed", "failed"), 40)
    e = evaluate(1)
    assert e["metrics"]["pass_rate"] == 1.0, [(r["input"], r["output"], r["checks"]) for r in e["results"] if not r["passed"]]
    assert e["version"] == 1 and len(e["results"]) == 5 and restarts() == before
    assert not wa.c("GET", f"/approvals?project_id={wa.pid}&status=pending")["items"] or all(x["agent"] != "IT Support Agent" for x in wa.c("GET", f"/approvals?project_id={wa.pid}&status=pending")["items"])
    # kapı: tool'suz sürüm testi geçemez ve production'a çıkamaz
    wa.c("PATCH", f"/agents/{g['id']}", json={"tools": []})
    e2 = evaluate(2)
    assert e2["metrics"]["baseline"]["version"] == 1 and e2["metrics"]["baseline"]["delta"] < 0
    wa.c("PATCH", f"/projects/{wa.pid}", json={"settings": {"min_eval_pass_rate": 0.9}})
    try:
        d = wa.deploy(g["id"], 2, want="failed")
        assert next(c for c in d["runtime_config"]["checks"] if c["check"] == "evaluation_gate")["ok"] is False
        wa.deploy(g["id"], 1)
    finally:
        wa.c("PATCH", f"/projects/{wa.pid}", json={"settings": {"min_eval_pass_rate": None}})
