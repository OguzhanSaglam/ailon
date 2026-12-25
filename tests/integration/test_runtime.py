"""Kritik otomasyon senaryoları: worker çökmesi, idempotency, workflow devamı, webhook, tool hataları."""
import hashlib
import hmac
import json
import signal
import time
from concurrent.futures import ThreadPoolExecutor

from conftest import BASE, STUB, spawn_worker, sql

from integration.test_acceptance import CALL, approval_agent, restarts, until


def channel(w, agent_id):
    return w.c("POST", "/channels", json={"project_id": w.pid, "agent_id": agent_id, "channel_type": "rest_api", "name": "R"})["id"]


def send(w, ch, text, conv, mid=None, expect=202):
    return w.c("POST", f"/channels/{ch}/messages", expect, json={"channel": "rest_api", "external_user_id": "u", "external_conversation_id": conv, "external_message_id": mid, "message": {"text": text}})


def test_worker_killed_mid_run_resumes(wa, stack, stub):
    """Worker SIGKILL ile ölür; başka worker kaldığı yerden devam eder, tamamlanan adım tekrar çalışmaz."""
    d = {"name": "yavas_api", "description": "d", "tool_type": "api", "permissions": [], "input_schema": {"type": "object"}, "execution": {"timeout_seconds": 8, "retry_count": 0, "idempotent": True}, "connection": {"url": f"http://localhost:{STUB}/api/slow"}}
    wa.c("POST", "/tools", json={"project_id": wa.pid, "definition": d})
    g = wa.agent("Çökme", tools=["get_server_status", "yavas_api"])
    r = wa.run(g["id"], '[[call get_server_status {"hostname":"srv-app-01"}]] [[call yavas_api {}]]', wait=False)
    until(lambda: any(e["tool"] == "yavas_api" and e["status"] == "running" for e in wa.c("GET", f"/runs/{r['run_id']}")["tool_executions"]))
    stack["worker"].send_signal(signal.SIGKILL)
    stack["worker"].wait()
    assert wa.c("GET", f"/runs/{r['run_id']}")["status"] == "running"
    stack["worker"] = spawn_worker("worker2")
    done = wa.c.run_done(r["run_id"], "completed", "failed", timeout=40)
    assert done["status"] == "completed"
    assert sorted(e["tool"] for e in done["tool_executions"]) == ["get_server_status", "yavas_api"]
    assert sql("SELECT attempts FROM jobs WHERE ref_id = $1::text::uuid", r["run_id"])[0]["attempts"] == 2


def test_waiting_approval_survives_restart(wa, stack):
    g, before = approval_agent(wa, "Yeniden başlatma"), restarts()
    r = wa.run(g["id"], CALL)
    assert r["status"] == "waiting"
    stack["worker"].send_signal(signal.SIGTERM)
    stack["worker"].wait(25)
    wa.c("POST", f"/approvals/{wa.approvals(r['id'])[0]['id']}/decision", json={"decision": "approved"})
    stack["worker"] = spawn_worker("worker3")
    assert wa.c.run_done(r["id"], "completed", "failed")["status"] == "completed" and restarts() == before + 1


def test_side_effect_not_repeated_when_outcome_unknown(wa):
    """Worker onaylı işlemin tam ortasında ölürse sonucu bilinmeyen işlem kendiliğinden tekrarlanmaz."""
    g, before = approval_agent(wa, "Belirsiz"), restarts()
    r = wa.run(g["id"], CALL)
    ap = wa.approvals(r["id"])[0]
    sql("UPDATE tool_executions SET status = 'running' WHERE id = $1::text::uuid", ap["tool_execution_id"])
    wa.c("POST", f"/approvals/{ap['id']}/decision", json={"decision": "approved"})
    done = wa.c.run_done(r["id"], "completed", "failed")
    assert "could not be verified" in done["output"]["content"] and restarts() == before


def test_duplicate_webhook_creates_one_run(wa):
    g = wa.agent("Tekrar")
    ch = channel(wa, g["id"])
    with ThreadPoolExecutor(8) as ex:
        rs = list(ex.map(lambda _: send(wa, ch, "selam", "k1", "m-1"), range(8)))
    assert sum(not r["duplicate"] for r in rs) == 1
    cid = rs[0]["conversation_id"]
    wa.c.run_done(next(r["run_id"] for r in rs if not r["duplicate"]))
    assert [m["sender_type"] for m in wa.c("GET", f"/conversations/{cid}/messages")["items"]] == ["user", "agent"]


def test_idempotency_key(wa):
    g = wa.agent("Anahtar")
    a, b = (wa.run(g["id"], "x", wait=False, headers={"Idempotency-Key": "ayni"}) for _ in range(2))
    assert a["run_id"] == b["run_id"] and b["duplicate"]


def test_same_conversation_runs_in_order(wa):
    g = wa.agent("Sıra")
    ch = channel(wa, g["id"])
    rs = [send(wa, ch, f"mesaj {i}", "sirali") for i in range(6)]
    for r in rs:
        wa.c.run_done(r["run_id"])
    ms = wa.c("GET", f"/conversations/{rs[0]['conversation_id']}/messages")["items"]
    assert [m["content"]["text"] for m in ms if m["sender_type"] == "agent"] == [f"Yankı: mesaj {i}" for i in range(6)]
    spans = sql("SELECT started_at, completed_at FROM agent_runs WHERE conversation_id = $1::text::uuid ORDER BY started_at", rs[0]["conversation_id"])
    assert all(x["completed_at"] <= y["started_at"] for x, y in zip(spans, spans[1:], strict=False))


def test_running_conversation_keeps_its_version(wa):
    """Onay beklerken yeni sürüm yayınlanır: eski run kendi sürümüyle biter, yeni mesaj yeni sürüme gider."""
    g = approval_agent(wa, "Sürüm geçişi")
    ch = channel(wa, g["id"])
    first = send(wa, ch, CALL, "v")
    wa.c.run_done(first["run_id"], "waiting")
    wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "v2"})
    wa.deploy(g["id"], 2)
    second = wa.c.run_done(send(wa, ch, "devam", "v")["run_id"])
    wa.c("POST", f"/approvals/{wa.approvals(first['run_id'])[0]['id']}/decision", json={"decision": "approved"})
    done = wa.c.run_done(first["run_id"], "completed", "failed")
    v = {x["id"]: x["version_number"] for x in wa.c("GET", f"/agents/{g['id']}/versions")["items"]}
    assert (done["status"], v[done["agent_version_id"]], v[second["agent_version_id"]]) == ("completed", 1, 2)


def test_tool_failures_retry_then_report(wa, stub):
    d = {"name": "kararsiz", "description": "d", "tool_type": "api", "permissions": [], "input_schema": {"type": "object"}, "execution": {"timeout_seconds": 2, "retry_count": 2, "idempotent": True}, "connection": {"url": f"http://localhost:{STUB}/api/x"}}
    wa.c("POST", "/tools", json={"project_id": wa.pid, "definition": d})
    g = wa.agent("Kararsız", tools=["kararsiz"])
    stub.post("/set", json={"fail_api": 2})
    assert wa.run(g["id"], "[[call kararsiz {}]]")["tool_executions"][0]["status"] == "completed"
    assert len(stub.get("/state").json()["api"]) == 3
    stub.post("/set", json={"fail_api": 99, "api": []})
    r = wa.run(g["id"], "[[call kararsiz {}]]")
    assert r["status"] == "completed" and r["tool_executions"][0]["error"]["code"] == "TOOL_EXECUTION_FAILED"
    wa.run(g["id"], "[[call kararsiz {}]] tekrar")
    n = len(stub.get("/state").json()["api"])
    r = wa.run(g["id"], "[[call kararsiz {}]] yine")  # devre açık: servis artık çağrılmaz
    assert len(stub.get("/state").json()["api"]) == n and "has been paused" in r["output"]["content"]


def test_execution_timeout_and_tool_limit(wa):
    g = wa.agent("Süre", model=wa.model("test-timeout"), limits={"max_execution_seconds": 1, "max_tool_calls": 3})
    r = wa.run(g["id"], "x")
    assert (r["status"], r["error"]["code"]) == ("timed_out", "EXECUTION_TIMEOUT")
    g = wa.agent("Limit", tools=["get_server_status"], limits={"max_execution_seconds": 20, "max_tool_calls": 2})
    r = wa.run(g["id"], " ".join(f'[[call get_server_status {{"hostname":"srv-app-0{i}"}}]]' for i in (1, 2, 3)))
    assert r["status"] == "completed" and len(r["tool_executions"]) == 2


def test_cancel(wa):
    g = approval_agent(wa, "İptal")
    r = wa.run(g["id"], CALL)
    wa.c("POST", f"/runs/{r['id']}/cancel")
    assert wa.approvals(r["id"])[0]["status"] == "expired"
    wa.c.err("POST", f"/approvals/{wa.approvals(r['id'])[0]['id']}/decision", 409, "CONFLICT", json={"decision": "approved"})
    time.sleep(0.5)
    assert wa.c("GET", f"/runs/{r['id']}")["status"] == "cancelled"


def test_approval_expiry_resumes_run(wa):
    g, before = approval_agent(wa, "Süre dolumu"), restarts()
    r = wa.run(g["id"], CALL)
    sql("UPDATE approvals SET expires_at = NOW() - interval '1 second' WHERE agent_run_id = $1::text::uuid", r["id"])
    assert "expired" in wa.c.run_done(r["id"], "completed", "failed", timeout=15)["output"]["content"] and restarts() == before


def test_human_handoff_silences_agent(wa):
    g = wa.agent("Devir")
    ch = channel(wa, g["id"])
    cid = send(wa, ch, "bir", "h")["conversation_id"]
    wa.c("POST", f"/conversations/{cid}/handoff", json={"reason": "karmaşık"})
    r = send(wa, ch, "iki", "h")
    assert r["run_id"] is None and r["handled_by"] == "human"
    wa.c("POST", f"/conversations/{cid}/messages", json={"message": {"text": "Ben Murat"}, "sender": "human"})
    wa.c("PATCH", f"/conversations/{cid}", json={"status": "open", "tags": ["vip"], "priority": "high"})
    assert send(wa, ch, "üç", "h")["run_id"]
    assert wa.c("GET", f"/conversations?project_id={wa.pid}&q=Murat")["total"] == 1


def test_canary_splits_traffic(wa):
    g = wa.agent("Kanarya")
    wa.c("PATCH", f"/agents/{g['id']}", json={"instructions": "v2"})
    wa.deploy(g["id"], 2, deployment_strategy="canary", canary_percent=50)
    ch = channel(wa, g["id"])
    v = {x["id"]: x["version_number"] for x in wa.c("GET", f"/agents/{g['id']}/versions")["items"]}
    rs = [wa.c("GET", f"/runs/{send(wa, ch, 'x', f'kan-{i}')['run_id']}") for i in range(40)]
    n2 = sum(v[r["agent_version_id"]] == 2 for r in rs)
    assert 8 <= n2 <= 32


def test_delegate_to_agent(wa):
    d = {"name": "delegate_to_agent", "description": "Görev devreder", "permissions": [], "input_schema": {"type": "object", "properties": {"agent": {"type": "string"}, "task": {"type": "string"}}, "required": ["agent", "task"]},
         "execution": {"timeout_seconds": 60, "retry_count": 0}, "connection": {"allowed_agents": ["Uzman"]}}
    wa.c("POST", "/tools", json={"project_id": wa.pid, "definition": d})
    wa.agent("Uzman")
    wa.agent("Yasaklı")
    s = wa.agent("Yönetici", tools=["delegate_to_agent"], agent_type="multi_agent")
    r = wa.run(s["id"], '[[call delegate_to_agent {"agent":"Uzman","task":"özetle"}]]', wait=False)
    done = wa.c.run_done(r["run_id"], "completed", "failed")
    assert "Yankı: özetle" in done["output"]["content"]
    assert len(sql("SELECT id FROM agent_runs WHERE parent_run_id = $1::text::uuid", r["run_id"])) == 1
    r = wa.run(s["id"], '[[call delegate_to_agent {"agent":"Yasaklı","task":"x"}]]', wait=False)
    assert "cannot be delegated" in wa.c.run_done(r["run_id"], "completed")["output"]["content"]


def test_mcp_tool(wa):
    found = wa.c("POST", "/tools/mcp/discover", json={"project_id": wa.pid, "url": f"http://localhost:{STUB}/mcp"})["tools"]
    assert found[0]["name"] == "topla"
    d = {"name": "topla", "description": "d", "tool_type": "mcp", "permissions": [], "input_schema": found[0]["input_schema"], "execution": {"timeout_seconds": 5, "retry_count": 0}, "connection": {"url": f"http://localhost:{STUB}/mcp"}}
    wa.c("POST", "/tools", json={"project_id": wa.pid, "definition": d})
    g = wa.agent("MCP", tools=["topla"])
    assert wa.run(g["id"], '[[call topla {"a":2,"b":3}]]')["tool_executions"][0]["output"] == {"toplam": 5}


def test_manual_tool_execution_goes_through_policy(wa):
    g = approval_agent(wa, "Manuel")
    r = wa.run(g["id"], "x")
    body = {"agent_run_id": r["id"], "input": {"hostname": "srv-app-02", "service": "network"}, "idempotency_key": "tek"}
    e = wa.c("POST", f"/tools/{wa.tools['restart_service']}/execute", 202, json=body)["error"]
    assert e["code"] == "APPROVAL_REQUIRED" and e["details"]["approval_id"]
    before = restarts()
    wa.c("POST", f"/approvals/{e['details']['approval_id']}/decision", json={"decision": "approved"})
    for _ in range(2):
        assert wa.c("POST", f"/tools/{wa.tools['restart_service']}/execute", json=body)["status"] == "completed"
    assert restarts() == before + 1
    wa.c.err("POST", f"/tools/{wa.tools['get_customer']}/execute", 403, "PERMISSION_DENIED", json={"agent_run_id": r["id"], "input": {"customer_id": "CUS-1001"}})


# --- Workflow ------------------------------------------------------------------
def wf(w, nodes, edges, name="W", publish=True):
    i = w.c("POST", "/workflows", json={"project_id": w.pid, "definition": {"name": name, "version": 1, "nodes": nodes, "edges": edges}})["id"]
    if publish:
        w.c("POST", f"/workflows/{i}/publish")
    return i


def wf_run(w, i, inp=None, *states, **kw):
    r = w.c("POST", f"/workflows/{i}/runs", json={"input": inp or {}, **kw})
    return w.c.until(f"/workflow-runs/{r['run_id']}", lambda x: x["status"] in (states or ("completed", "failed", "waiting")))


def st(r):
    return {n["node_id"]: n["status"] for n in r["nodes"]}


def test_workflow_demo_with_approval_and_restart(wa, stack):
    from ailon.seed import WORKFLOW
    sql("UPDATE demo_resources SET data = jsonb_set(jsonb_set(data, '{services,network}', '\"down\"'), '{reachable}', 'false') WHERE key = 'srv-app-03'")
    wa.policy(None, list(wa.tools), ["monitoring:read", "infrastructure:write", "knowledge:read", "customer:read", "orders:read"])
    try:
        i = wf(wa, WORKFLOW["nodes"], WORKFLOW["edges"], "Olay")
        r = wf_run(wa, i, {"hostname": "srv-app-03"}, "waiting", "failed")
        assert st(r) == {"giris": "completed", "durum": "completed", "erisilebilir": "completed", "onay": "waiting", "hata": "skipped"}, r["error"]
        started = next(n["started_at"] for n in r["nodes"] if n["node_id"] == "durum")
        stack["worker"].send_signal(signal.SIGTERM)
        stack["worker"].wait(25)
        stack["worker"] = spawn_worker("worker4")
        wa.c("POST", f"/approvals/{r['approvals'][0]['id']}/decision", json={"decision": "approved"})
        # restart_service kendi onayını da ister (approval_required tool)
        r = wa.c.until(f"/workflow-runs/{r['id']}", lambda x: len(x["approvals"]) == 2)
        wa.c("POST", f"/approvals/{next(a['id'] for a in r['approvals'] if a['status'] == 'pending')}/decision", json={"decision": "approved"})
        r = wa.c.until(f"/workflow-runs/{r['id']}", lambda x: x["status"] in ("completed", "failed"))
        assert r["status"] == "completed", r["error"]
        assert r["output"]["value"] == {"sunucu": "srv-app-03", "ilk_durum": False, "onay": "approved", "son_durum": True}
        assert next(n["started_at"] for n in r["nodes"] if n["node_id"] == "durum") == started  # baştan çalışmadı
        r = wf_run(wa, i, {"hostname": "yok-boyle"}, "completed", "failed")
        assert r["status"] == "completed" and st(r)["durum"] == "failed" and st(r)["hata"] == "completed"
        t = wa.c("GET", f"/traces/{r['trace_id']}")
        assert t["workflow"]["name"] == "Olay" and any(s["name"] == "workflow.run" for s in t["spans"])
    finally:
        for p in wa.c("GET", f"/policies?project_id={wa.pid}")["items"]:
            if not p["agent_id"]:
                wa.c("DELETE", f"/policies/{p['id']}")


def test_workflow_parallel_agents_llm_memory_webhook(wa, stub):
    g1, g2 = wa.agent("Paralel 1"), wa.agent("Paralel 2")
    i = wf(wa, [{"id": "in", "type": "input"}, {"id": "par", "type": "parallel"}, {"id": "a1", "type": "agent", "agent_id": g1["id"], "config": {"prompt": "bir {{input.x}}"}}, {"id": "a2", "type": "agent", "agent_id": g2["id"], "config": {"prompt": "iki {{input.x}}"}},
                {"id": "m", "type": "memory", "config": {"operation": "write", "text": "özet {{a1.output.text}}"}}, {"id": "l", "type": "llm", "config": {"prompt": "{{a1.output.text}} + {{a2.output.text}}", "model_id": "test-scripted", "provider_id": wa.prov}},
                {"id": "h", "type": "webhook", "config": {"url": f"http://localhost:{STUB}/hook", "body": {"t": "{{l.output.text}}"}}}, {"id": "out", "type": "output", "config": {"value": "{{l.output.text}}"}}],
           [{"from": "in", "to": "par"}, {"from": "par", "to": "a1"}, {"from": "par", "to": "a2"}, {"from": "a1", "to": "m"}, {"from": "a1", "to": "l"}, {"from": "a2", "to": "l"}, {"from": "l", "to": "h"}, {"from": "h", "to": "out"}])
    r = wf_run(wa, i, {"x": "5"}, "completed", "failed")
    assert r["status"] == "completed", r["error"]
    assert r["output"] == {"value": "Yankı: Yankı: bir 5 + Yankı: iki 5"}
    assert json.loads(stub.get("/state").json()["hooks"][0]["body"]) == {"t": r["output"]["value"]}


def test_workflow_retry_step_mode_and_validation(wa, stub):
    stub.post("/set", json={"fail_hooks": 2})
    n = [{"id": "in", "type": "input"}, {"id": "h", "type": "webhook", "config": {"url": f"http://localhost:{STUB}/hook"}, "retry": {"max_attempts": 2, "backoff_seconds": 0}}, {"id": "c", "type": "condition", "config": {"expression": "h.output.status == 200 and input.n > 3"}},
         {"id": "o", "type": "output", "config": {"value": "büyük"}}, {"id": "o2", "type": "output", "config": {"value": "küçük"}}]
    e = [{"from": "in", "to": "h"}, {"from": "h", "to": "c"}, {"from": "c", "to": "o", "condition": "true"}, {"from": "c", "to": "o2", "condition": "false"}]
    i = wf(wa, n, e)
    assert wf_run(wa, i, {"n": 5}, "completed", "failed")["output"] == {"value": "büyük"}
    r = wf_run(wa, i, {"n": 1}, "waiting", step_mode=True)
    seen = [set(st(r))]
    while r["status"] != "completed":
        wa.c("POST", f"/workflow-runs/{r['id']}/step")
        k = len(r["nodes"])
        r = wa.c.until(f"/workflow-runs/{r['id']}", lambda x, k=k: x["status"] == "completed" or (x["status"] == "waiting" and len(x["nodes"]) > k))
        seen.append(set(st(r)))
    assert seen[0] == {"in"} and seen[1] == {"in", "h"} and r["output"] == {"value": "küçük"}
    for bad_n, bad_e in ((n, e + [{"from": "o", "to": "in"}]), (n, [{"from": "in", "to": "yok"}]), (n[1:], []), (n + [{"id": "z", "type": "condition", "config": {"expression": "__import__('os').system('x')"}}], e + [{"from": "in", "to": "z"}])):
        r = wa.c.c.post("/workflows", json={"project_id": wa.pid, "definition": {"name": "x", "version": 1, "nodes": bad_n, "edges": bad_e}})
        if r.status_code == 201:  # söz dizimi geçerli ama yasak ifade: çalışırken reddedilir
            run = wf_run(wa, r.json()["id"], {}, "failed", "completed", version=1)
            assert run["status"] == "failed" and "not allowed in a condition" in run["error"]["message"]
        else:
            assert r.status_code == 400


def test_workflow_event_and_schedule_triggers(wa):
    i = wf(wa, [{"id": "in", "type": "input"}, {"id": "o", "type": "output", "config": {"value": "{{input.event.type}}"}}], [{"from": "in", "to": "o"}], "Tetik")
    t = wa.c("POST", f"/workflows/{i}/triggers", json={"kind": "event", "event_type": "knowledge.document.processed"})["id"]
    wa.c("POST", f"/knowledge-bases/{wa.kb}/documents/text", json={"filename": "tetik.txt", "text": "tetikleyici dokümanı"})
    r = until(lambda: [x for x in wa.c("GET", f"/workflow-runs?workflow_id={i}")["items"] if x["status"] == "completed"])
    assert r[0]["trigger"] == "event" and r[0]["output"] == {"value": "knowledge.document.processed"}
    wa.c("DELETE", f"/workflows/{i}/triggers/{t}")
    wa.c.err("POST", f"/workflows/{i}/triggers", 400, "VALIDATION_ERROR", json={"kind": "schedule", "cron": "her gün"})
    t = wa.c("POST", f"/workflows/{i}/triggers", json={"kind": "schedule", "cron": "0 3 * * *"})["id"]
    until(lambda: sql("SELECT 1 FROM workflow_triggers WHERE id = $1::text::uuid AND next_run_at > NOW()", t))
    sql("UPDATE workflow_triggers SET next_run_at = NOW() - interval '1 minute' WHERE id = $1::text::uuid", t)
    until(lambda: [x for x in wa.c("GET", f"/workflow-runs?workflow_id={i}")["items"] if x["trigger"] == "schedule"])
    wa.c("DELETE", f"/workflows/{i}/triggers/{t}")


# --- Webhook, alarm, doküman --------------------------------------------------------
def test_webhook_signed_and_retried(wa, stub):
    wa.c("PUT", "/secrets/hook", json={"value": "imza-anahtari"})
    h = wa.c("POST", "/webhooks", json={"project_id": wa.pid, "url": f"http://localhost:{STUB}/hook", "events": ["agent.run.completed"], "secret_reference": "local://hook"})["id"]
    stub.post("/set", json={"fail_hooks": 1})
    r = wa.run(wa.agent("Kanca")["id"], "x")
    got = until(lambda: [x for x in stub.get("/state").json()["hooks"] if r["id"] in x["body"]], 25)[0]
    ts, sig = (p.split("=")[1] for p in got["headers"]["x-ailon-signature"].split(","))
    assert hmac.compare_digest(sig, hmac.new(b"imza-anahtari", f"{ts}.{got['body']}".encode(), hashlib.sha256).hexdigest())
    ev = json.loads(got["body"])
    assert ev["type"] == "agent.run.completed" and ev["id"].startswith("evt_") and ev["data"]["status"] == "completed"
    d = wa.c.until(f"/webhooks/{h}/deliveries", lambda x: x["items"] and x["items"][-1]["status"] == "delivered")["items"][-1]
    assert d["attempts"] == 2
    wa.c("DELETE", f"/webhooks/{h}")


def test_alert_fires_and_resolves(b, wb):
    p = b("POST", "/models/providers", json={"project_id": wb.pid, "name": "kapalı", "provider_type": "vllm", "endpoint": "http://localhost:1", "models": [{"model_name": "x"}]})
    assert p["health"]["status"] == "down"
    al = b.until(f"/alerts?project_id={wb.pid}&status=firing", lambda x: x["items"], 25)["items"][0]
    assert al["metric"] == "model_down" and al["severity"] == "critical"
    b("DELETE", f"/models/providers/{p['id']}")
    b.until(f"/alerts?project_id={wb.pid}&status=firing", lambda x: not x["items"], 25)


def test_documents_pdf_docx_xlsx(wa):
    import io

    from docx import Document
    from openpyxl import Workbook
    d = Document()
    d.add_paragraph("Yazıcı kartuşu değişimi için destek ekibine haber verin.")
    f1 = io.BytesIO()
    d.save(f1)
    w = Workbook()
    w.active.append(["Şube", "Dahili"])
    w.active.append(["Kadıköy", "4415"])
    f2 = io.BytesIO()
    w.save(f2)
    pdf = _pdf("Toplanti odasi rezervasyonu portal uzerinden yapilir.")
    ids = [wa.c("POST", f"/knowledge-bases/{wa.kb}/documents", files={"file": (n, b)})["document_id"] for n, b in (("yazici.docx", f1.getvalue()), ("dahili.xlsx", f2.getvalue()), ("oda.pdf", pdf), ("bos.pdf", _pdf("")))]
    ds = {x["id"]: x for x in wa.c.until(f"/knowledge-bases/{wa.kb}/documents?page_size=100", lambda r: all(x["processing_status"] in ("ready", "failed") for x in r["items"]))["items"]}
    assert [ds[i]["processing_status"] for i in ids] == ["ready", "ready", "ready", "failed"] and "scanned" in ds[ids[3]]["error"]
    for q, name in (("kartuş nasıl değişir", "yazici.docx"), ("Kadıköy dahili numarası", "dahili.xlsx"), ("toplantı odası rezervasyon", "oda.pdf")):
        assert wa.c("POST", f"/knowledge-bases/{wa.kb}/search", json={"query": q})["items"][0]["source"] == name
    wa.c.err("POST", f"/knowledge-bases/{wa.kb}/documents", 400, "VALIDATION_ERROR", files={"file": ("a.exe", b"MZ")})


def _pdf(text: str) -> bytes:
    s = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(s), s), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj" % i + o + b"endobj\n"
    x = len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offs) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x


def test_embedding_provider(wa):
    kb = wa.c("POST", "/knowledge-bases", json={"project_id": wa.pid, "name": "Sağlayıcılı", "embedding_provider_id": wa.prov, "embedding_model": "mock-embed"})["id"]
    wa.c("POST", f"/knowledge-bases/{kb}/documents/text", json={"filename": "a.txt", "text": "kahve makinesi üçüncü katta"})
    wa.c.until(f"/knowledge-bases/{kb}/documents", lambda r: r["items"][0]["processing_status"] == "ready")
    assert wa.c("POST", f"/knowledge-bases/{kb}/search", json={"query": "kahve makinesi"})["items"]
    assert sql("SELECT DISTINCT embedding_model FROM embeddings e JOIN document_chunks c ON c.id = e.chunk_id WHERE c.knowledge_base_id = $1::text::uuid", kb)[0]["embedding_model"] == "mock-embed"


def test_export_import_clone(wa, wb):
    g = wa.agent("Taşınan", tools=["get_customer"], deploy=False)
    x = wa.c("GET", f"/agents/{g['id']}/export")
    n = wb.c("POST", f"/projects/{wb.pid}/agents/import", json=x)
    assert n["definition"]["model"]["provider_id"] == wb.prov and n["definition"]["tools"] == ["get_customer"]
    x["definition"]["instructions"] = "değişti"
    wb.c.err("POST", f"/projects/{wb.pid}/agents/import", 400, "VALIDATION_ERROR", json=x)
    assert wa.c("POST", f"/agents/{g['id']}/clone")["name"] == "Taşınan (copy)"


def test_websocket(wa):
    import asyncio

    import websockets
    g = wa.agent("WS", model=wa.model("ailon-demo"))

    async def go():
        async with websockets.connect(BASE.replace("http", "ws") + "/ws") as ws:
            await ws.send(json.dumps({"type": "auth", "token": wa.c.c.headers["authorization"][7:]}))
            assert json.loads(await ws.recv())["event"] == "ready"
            await ws.send(json.dumps({"type": "run", "agent_id": g["id"], "input": {"content": "merhaba"}}))
            seen = []
            while not seen or seen[-1] != "run.completed":
                seen.append(json.loads(await asyncio.wait_for(ws.recv(), 10))["event"])
            return seen
    assert {"accepted", "message.delta"} <= set(asyncio.run(go()))

    async def bad():
        async with websockets.connect(BASE.replace("http", "ws") + "/ws") as ws:
            await ws.send(json.dumps({"type": "auth", "token": "x"}))
            return json.loads(await ws.recv())["code"]
    assert asyncio.run(bad()) == "AUTHENTICATION_FAILED"


def test_overview_metrics(wa):
    m = wa.c("GET", f"/metrics/overview?project_id={wa.pid}")
    assert m["current"]["runs"] > 10 and sum(s["completed"] + s["failed"] + s["other"] for s in m["series"]) == m["current"]["runs"]
    assert m["tools"] and m["models"] and m["retrieval"]["lookups"] >= m["retrieval"]["hits"]
    i = wa.c("GET", "/infrastructure")
    assert any(w["alive"] for w in i["workers"]) and i["gpus"] == []
