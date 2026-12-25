"""Mesaj dili: istek başlığı > kurum ayarı > sunucu varsayılanı."""
import uuid

import httpx
from conftest import API, make_org


def test_language_follows_request_then_organization(wa):
    from conftest import World
    base = f"http://localhost:{API}/api/v1"
    bad = lambda h: httpx.post(f"{base}/auth/login", json={"email": "x@y.com", "password": "yanlisparola"}, headers=h, trust_env=False).json()["error"]["message"]  # noqa: E731
    assert bad({}) == "Email or password is incorrect." and bad({"Accept-Language": "tr-TR"}) == "E-posta veya parola hatalı."
    c = make_org(f"dil{uuid.uuid4().hex[:6]}")
    missing = lambda **h: c("GET", f"/agents/{uuid.uuid4()}", 404, headers=h)["error"]["message"]  # noqa: E731
    assert missing() == "Agent not found."
    assert c("PATCH", "/organizations/current", json={"language": "tr"})["settings"]["language"] == "tr"
    c("PATCH", "/organizations/current", 400, json={"language": "de"})
    assert missing() == "Agent bulunamadı." and missing(**{"Accept-Language": "en"}) == "Agent not found."

    w = World(c, "dil")  # kurum dili Türkçe: alarmlar, tool açıklamaları ve worker metinleri
    assert "Agent hata oranı yüksek" in {a["name"] for a in c("GET", f"/alerts?project_id={w.pid}")["rules"]}
    t = {x["id"]: x for x in c("GET", "/agent-templates")["items"]}["it-support"]
    assert t["definition"]["instructions"].startswith("Sen kurum içi")
    en = {x["id"]: x for x in c("GET", "/agent-templates", headers={"Accept-Language": "en"})["items"]}["it-support"]
    assert en["definition"]["instructions"].startswith("You are an internal IT")
    g = w.agent("Dil", tools=["get_customer"], limits={"max_execution_seconds": 60, "max_tool_calls": 1})
    r = w.run(g["id"], "[[call yok_tool {}]]")
    assert "tanımlı değil" in r["output"]["content"] or "izinli değil" in r["output"]["content"], r
    c("PATCH", "/organizations/current", json={"language": "en"})  # beklemeden: sonraki iş yeni dilde
    assert "There is no tool named" in w.run(g["id"], "[[call yok_tool {}]]")["output"]["content"]


def test_english_organization_gets_english_texts(wa):
    assert "High agent error rate" in {a["name"] for a in wa.c("GET", f"/alerts?project_id={wa.pid}")["rules"]}
    g = wa.agent("Lang", tools=["get_customer"])
    r = wa.run(g["id"], "[[call no_tool {}]]")
    assert "no tool named" in r["output"]["content"] or "not allowed" in r["output"]["content"], r
