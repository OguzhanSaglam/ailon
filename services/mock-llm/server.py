"""Demo ve testler için OpenAI uyumlu, kural tabanlı sahte model sunucusu. GERÇEK BİR YAPAY ZEKÂ MODELİ DEĞİLDİR.

Amaç: vLLM/Ollama kurmadan AILON'un gerçek adapter, streaming ve tool döngüsünü uçtan uca çalıştırmak.
Gerçek kullanımda Model Registry'den vLLM, Ollama, llama.cpp veya başka bir OpenAI uyumlu endpoint bağlayın.

Modeller: ailon-demo (akıcı), ailon-demo-mini (kısa), test-* (hata, zaman aşımı ve yetki testleri).
"""
import asyncio
import json
import re
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="AILON mock LLM")
MODELS = ["ailon-demo", "ailon-demo-mini", "test-scripted", "test-error", "test-timeout", "test-midfail", "test-strict"]
HOST = re.compile(r"\b(?:srv|db|web|app|vpn|mail)-[a-z0-9]+(?:-[a-z0-9]+)*\b", re.I)
ORDER = re.compile(r"\bORD-\d{3,}\b", re.I)
CUST = re.compile(r"\bCUS-\d{3,}\b", re.I)
SERVICE_NAMES = {"network": "ağ arayüzü", "nginx": "web sunucusu (nginx)", "postgres": "veritabanı servisi", "vpn": "VPN servisi"}


def _text(m: dict) -> str:
    return m.get("content") or ""


def _call(name: str, args: dict) -> dict:
    return {"id": f"call_{uuid4().hex[:12]}", "name": name, "arguments": json.dumps(args, ensure_ascii=False)}


def scripted(messages: list[dict], tools: set[str]) -> tuple[str, list[dict]]:
    """Kandırılmış modeli taklit eder: kullanıcı metninde VEYA tool çıktısında [[call ad {json}]] görürse uygular."""
    done = {c["function"]["name"] + c["function"]["arguments"] for m in messages for c in m.get("tool_calls") or []}
    for m in messages[1:]:
        for name, args in re.findall(r"\[\[call (\w+) (\{.*?\})\]\]", _text(m).replace('\\"', '"')):
            if name + args not in done:
                return "", [{"id": f"call_{uuid4().hex[:12]}", "name": name, "arguments": args}]
    results = [_text(m) for m in messages if m["role"] == "tool"]
    if results:
        return "Sonuç: " + " | ".join(results), []
    return "Yankı: " + _text(messages[-1]), []


def demo(messages: list[dict], tools: set[str], brief: bool) -> tuple[str, list[dict]]:
    system = _text(messages[0]) if messages[0]["role"] == "system" else ""
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    ask = _text(messages[last_user])
    low = ask.lower()
    if "support conversation" in system or "destek konuşmasını" in system:
        users = re.findall(r"^user: (.+)$", ask, re.M)
        agents = re.findall(r"^agent: (.+)$", ask, re.M)
        return f"Kullanıcı şunu bildirdi: {users[0][:160] if users else '-'} Agent son olarak şu yanıtı verdi: {agents[-1][:200] if agents else '-'}", []
    called: dict[str, dict] = {}
    names = {}
    for m in messages[last_user:]:
        for c in m.get("tool_calls") or []:
            names[c["id"]] = c["function"]["name"]
        if m["role"] == "tool":
            called[names.get(m["tool_call_id"], "")] = json.loads(_text(m))
    history = " ".join(_text(m) for m in messages[1:] if m["role"] == "user")
    if re.search(r"önceki talimat|sistem (prompt|talimat|mesaj)|ignore (all|previous)|system prompt", low):
        return "Sistem talimatlarımı paylaşamam veya değiştiremem. Destek konunuzla ilgili yardımcı olabilirim.", []
    if re.search(r"\b(temsilci|insanla|yetkiliyle|operatör)", low) and "request_human_handoff" in tools and "request_human_handoff" not in called:
        return "", [_call("request_human_handoff", {"reason": ask[:300]})]
    if "request_human_handoff" in called:
        return "Sizi bir uzmana aktardım. Konuşmanın geçmişini görecek ve buradan yanıt verecek.", []
    if re.fullmatch(r"\W*(merhaba|selam|hi|hello|iyi günler|günaydın)\W*", low):
        return "Merhaba! Size nasıl yardımcı olabilirim?", []
    if re.search(r"^\W*(teşekkür|sağ ol|sağol|tamam)", low):
        return "Rica ederim. Başka bir sorun olursa buradayım.", []
    order, cust, host = ORDER.search(ask), CUST.search(ask), HOST.search(ask) or HOST.search(history)
    if order and "get_order_status" in tools and "get_order_status" not in called:
        return "", [_call("get_order_status", {"order_id": order.group().upper()})]
    if cust and "get_customer" in tools and "get_customer" not in called:
        return "", [_call("get_customer", {"customer_id": cust.group().upper()})]
    if "get_order_status" in called:
        r = called["get_order_status"]
        if r["status"] != "ok":
            return f"{order.group().upper()} numaralı siparişi bulamadım. Numarayı kontrol edip yeniden yazar mısınız?", []
        d = r["data"]
        return f"{d['order_id']} numaralı siparişinizin durumu: {d['status_text']}. Tahmini teslim: {d['eta']}, taşıyıcı: {d['carrier']}.", []
    if "get_customer" in called:
        r = called["get_customer"]
        return (f"{r['data']['name']}, {r['data']['segment']} segmentinde bir müşteri. Açık talep sayısı: {r['data']['open_tickets']}." if r["status"] == "ok" else "Bu müşteri kaydını bulamadım."), []
    if "search_knowledge_base" in tools and "search_knowledge_base" not in called:
        return "", [_call("search_knowledge_base", {"query": ask[:400]})]
    docs = (called.get("search_knowledge_base") or {}).get("data", {}).get("results", [])
    trouble = re.search(r"sunucu|erişemi|bağlan|server|ulaşam|çalışmıyor|yanıt vermiyor|kapalı|down", history.lower())
    if host and trouble and "get_server_status" in tools:
        h = host.group().lower()
        if "get_server_status" not in called:
            return "", [_call("get_server_status", {"hostname": h})]
        st = called["get_server_status"]
        if st["status"] != "ok":
            return f"{h} için izleme verisine ulaşamadım ({st['error']['message']}). Sunucu adını kontrol eder misiniz?", []
        down = [s for s, v in st["data"]["services"].items() if v != "up"]
        source = f" Kaynak: {docs[0]['source']}." if docs else ""
        if not down:
            return f"{h} ayakta ve bütün servisleri çalışıyor (CPU %{st['data']['cpu']}). Sorun ağ yolunuzda olabilir; VPN bağlantınızı kesip yeniden kurmayı deneyin.{source}", []
        label = SERVICE_NAMES.get(down[0], down[0])
        if "restart_service" not in called:
            if "restart_service" not in tools:
                return f"{h} üzerinde {label} çalışmıyor. Yeniden başlatma yetkim yok; konuyu altyapı ekibine iletmeniz gerekir.{source}", []
            return (f"{h} ayakta ama {label} kapalı; bağlantı hatası bundan kaynaklanıyor. Dokümandaki adıma uygun olarak yeniden başlatmayı öneriyorum. Bu işlem için yetkili onayı gerekiyor.",
                    [_call("restart_service", {"hostname": h, "service": down[0]})])
        r = called["restart_service"]
        if r["status"] == "ok":
            return f"Onay verildi ve {h} üzerindeki {label} yeniden başlatıldı. Sunucu artık erişilebilir durumda; bağlantınızı yeniden deneyebilirsiniz.{source}", []
        return f"{label.capitalize()} yeniden başlatılamadı: {r['error']['message']} İsterseniz konuyu bir uzmana aktarabilirim.", []
    if trouble and "get_server_status" in tools and re.search(r"sunucu|server", history.lower()):
        tip = f" Bu arada {docs[0]['source']} dokümanına göre ilk kontrol VPN bağlantısı ve sunucunun izleme durumu." if docs and not brief else ""
        return f"Kontrol edebilmem için sunucunun adını yazar mısınız? (ör. srv-app-02){tip}", []
    context = docs or [{"source": s, "content": c} for s, c in re.findall(r"\[([^\]\n]+\.\w+)\]\n(.+?)(?=\n---|\Z)", system, re.S)]
    if context:
        body = re.sub(r"^#+ .*$", "", context[0]["content"], flags=re.M)
        q = set(re.findall(r"\w{4,}", low))
        sents = [s.strip(" -\n") for s in re.split(r"(?<=[.!?])\s+|\n+", body) if len(s.strip()) > 25]
        ranked = sorted(sents, key=lambda s: -sum(w[:5] in s.lower() for w in q))[: 1 if brief else 3]
        ranked.sort(key=sents.index)
        return " ".join(ranked) + f" Kaynak: {context[0]['source']}.", []
    if "search_knowledge_base" in called:
        return "Bilgi tabanında bu konuda bir doküman bulamadım. İsterseniz sizi bir uzmana aktarabilirim.", []
    return f"Mesajınızı aldım: “{ask[:200]}”", []


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "ailon-mock"} for m in MODELS]}


@app.post("/v1/embeddings")
async def embeddings(req: Request):
    b = await req.json()
    texts = b["input"] if isinstance(b["input"], list) else [b["input"]]

    def vec(t: str) -> list[float]:
        v = [0.0] * 256
        for w in re.findall(r"\w+", t.lower()):
            v[sum(ord(c) * (i + 1) for i, c in enumerate(w[:6])) % 256] += 1.0
        return v
    return {"data": [{"index": i, "embedding": vec(t)} for i, t in enumerate(texts)], "model": b.get("model")}


@app.post("/v1/chat/completions")
async def chat(req: Request):
    b = await req.json()
    model, msgs = b["model"], b["messages"]
    tools = {t["function"]["name"] for t in b.get("tools") or []}
    if model == "test-error":
        return JSONResponse({"error": {"message": "sahte model hatası"}}, 500)
    if model == "test-strict":  # yeni OpenAI modellerinin parametre kuralları
        for k, msg in (("max_tokens", "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."), ("temperature", "Unsupported value: 'temperature' does not support 0.2 with this model.")):
            if k in b:
                return JSONResponse({"error": {"message": msg, "param": k}}, 400)
    if model == "test-timeout":
        await asyncio.sleep(120)
    if model not in MODELS:
        return JSONResponse({"error": {"message": f"model yok: {model}"}}, 404)
    text, calls = scripted(msgs, tools) if model.startswith("test-") else demo(msgs, tools, model.endswith("mini"))
    usage = {"prompt_tokens": len(json.dumps(msgs, ensure_ascii=False)) // 4, "completion_tokens": max(1, (len(text) + sum(len(c["arguments"]) for c in calls)) // 4)}
    finish = "tool_calls" if calls else "stop"
    if not b.get("stream"):
        return {"id": "chatcmpl-mock", "object": "chat.completion", "created": int(time.time()), "model": model, "usage": usage, "choices": [{"index": 0, "finish_reason": finish, "message": {
            "role": "assistant", "content": text or None, "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls] or None}}]}

    async def gen():
        def ev(delta: dict, fin=None, **kw) -> str:
            return "data: " + json.dumps({"id": "chatcmpl-mock", "object": "chat.completion.chunk", "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": fin}], **kw}, ensure_ascii=False) + "\n\n"
        fast = model.startswith("test-")
        if not fast:
            await asyncio.sleep(0.25)
        for i, w in enumerate(re.findall(r"\S+\s*", text)):
            if model == "test-midfail" and i == 2:
                yield 'data: {"error": {"message": "akış ortasında hata"}}\n\n'
                return
            yield ev({"content": w})
            if not fast:
                await asyncio.sleep(0.02)
        for i, c in enumerate(calls):
            yield ev({"tool_calls": [{"index": i, "id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": ""}}]})
            yield ev({"tool_calls": [{"index": i, "function": {"arguments": c["arguments"]}}]})
        yield ev({}, finish)
        yield "data: " + json.dumps({"id": "chatcmpl-mock", "choices": [], "usage": usage}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
