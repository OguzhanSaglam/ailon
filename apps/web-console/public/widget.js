/* AILON website widget. Kullanım: <script src="https://ailon.kurum.com/widget.js" data-key="wk_..." async></script> */
(() => {
  "use strict";
  const me = document.currentScript, key = me && me.dataset.key;
  if (!key || document.getElementById("ailon-widget")) return;
  const base = new URL(me.src).origin + "/api/v1/public/widget/" + encodeURIComponent(key), store = "ailon.w." + key.slice(-8);
  const tr = (me.dataset.lang || document.documentElement.lang || "tr").toLowerCase().startsWith("tr"), T = (a, b) => (tr ? a : b);
  const mem = { get() { try { return JSON.parse(sessionStorage.getItem(store) || "null"); } catch { return null; } }, set(v) { try { sessionStorage.setItem(store, JSON.stringify(v)); } catch { /* depolama kapalı olabilir */ } } };
  let s = mem.get(), open = false, busy = false, timer = 0, shown = new Set(), stick = true;
  const host = document.createElement("div"); host.id = "ailon-widget";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `<style>
    :host{all:initial;--c:#1f6f5c;--on:#fff;position:fixed;right:20px;bottom:20px;z-index:2147483000;font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#14231f}
    *{box-sizing:border-box}button{font:inherit;cursor:pointer}[hidden]{display:none!important}
    .fab{width:58px;height:58px;border-radius:50%;border:0;background:var(--c);color:var(--on);box-shadow:0 8px 28px rgb(20 40 34/.28);display:grid;place-items:center;margin-left:auto}
    .box{width:376px;height:min(600px,calc(100dvh - 110px));margin-bottom:14px;background:#fff;border-radius:14px;box-shadow:0 18px 60px rgb(20 40 34/.28);display:grid;grid-template-rows:auto 1fr auto;overflow:hidden}
    header{background:var(--c);color:var(--on);padding:16px 18px;display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:16px}header button{background:none;border:0;color:inherit;width:36px;height:36px;font-size:22px;line-height:1;border-radius:6px}
    .log{overflow-y:auto;padding:18px;display:flex;flex-direction:column;gap:10px;background:#f3f7f4}.m{max-width:84%;padding:9px 13px;border-radius:4px 13px 13px 13px;background:#fff;border:1px solid #d3ded7;white-space:pre-wrap;overflow-wrap:anywhere}.m.user{align-self:flex-end;background:var(--c);color:var(--on);border-color:transparent;border-radius:13px 4px 13px 13px}.m.human{border-left:3px solid var(--c)}.m.err{color:#ad3a25;border-color:#e6b6aa}
    .who{font-size:12.5px;color:#65786d}.dots{display:flex;gap:4px;padding:6px 2px}.dots i{width:7px;height:7px;border-radius:50%;background:#8aa096;animation:b 1.1s infinite}.dots i:nth-child(2){animation-delay:.18s}.dots i:nth-child(3){animation-delay:.36s}@keyframes b{0%,70%,100%{opacity:.3}35%{opacity:1}}
    form{display:flex;gap:8px;padding:12px;border-top:1px solid #d3ded7}textarea{flex:1;resize:none;border:1px solid #aebfb5;border-radius:8px;padding:10px 12px;font:inherit;font-size:16px;color:inherit;background:#fff;height:46px;max-height:120px}form button{border:0;border-radius:8px;background:var(--c);color:var(--on);padding:0 16px;font-weight:600}form button:disabled{opacity:.5}
    :focus-visible{outline:2px solid var(--c);outline-offset:2px}.fab:focus-visible{outline-color:#14231f}
    @media(max-width:480px){:host{right:0;bottom:0}.box{position:fixed;inset:0;width:auto;height:100dvh;margin:0;border-radius:0}.fab{margin:0 16px 16px auto}}
    @media(prefers-reduced-motion:reduce){*{animation:none!important}}</style>
    <section class="box" role="dialog" aria-label="${T("Destek sohbeti", "Support chat")}" hidden><header><span class="title"></span><button type="button" class="x" aria-label="${T("Kapat", "Close")}">×</button></header><div class="log" role="log" aria-live="polite"></div>
    <form><textarea rows="1" maxlength="4000" aria-label="${T("Mesajınız", "Your message")}" placeholder="${T("Mesajınızı yazın", "Write your message")}"></textarea><button>${T("Gönder", "Send")}</button></form></section>
    <button type="button" class="fab" aria-expanded="false" aria-label="${T("Sohbeti aç", "Open chat")}"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H11l-4.5 3.6V16H4z"/></svg></button>`;
  const $ = (q) => root.querySelector(q), log = $(".log"), box = $(".box"), fab = $(".fab"), ta = $("textarea");
  log.addEventListener("scroll", () => { stick = log.scrollHeight - log.scrollTop - log.clientHeight < 60; });
  const down = () => { if (stick) log.scrollTop = log.scrollHeight; };
  const bubble = (from, text, id) => { if (id) { if (shown.has(id)) return null; shown.add(id); } const d = document.createElement("div"); d.className = "m " + from; d.textContent = text; log.append(d); down(); return d; };
  const call = async (path, opt = {}) => { const r = await fetch(base + path, { ...opt, headers: { ...(opt.body ? { "Content-Type": "application/json" } : {}), ...(s ? { Authorization: "Bearer " + s.token } : {}) } }); if (!r.ok) { const e = new Error(); e.status = r.status; throw e; } return r; };
  const paint = () => { if (!s) return; $(".title").textContent = s.title; if (s.color) host.style.setProperty("--c", s.color); };
  const session = async () => { s = await (await call("/session", { method: "POST" })).json(); mem.set(s); };
  /** Sunucudaki geçmişi gösterir; temsilci yanıtı ve onay sonucu da buradan gelir. */
  const sync = async () => { try { const { items } = await (await call("/messages")).json(); if (busy) return; const fresh = items.filter((m) => !shown.has(m.id)); if (fresh.length) log.querySelectorAll("[data-tmp]").forEach((e) => e.remove()); fresh.forEach((m) => bubble(m.from, m.text, m.id)); } catch (e) { if (e.status === 401) { s = null; mem.set(null); } } };
  const poll = () => { clearTimeout(timer); if (open && !document.hidden) timer = setTimeout(async () => { if (!busy) await sync(); poll(); }, 4000); };
  document.addEventListener("visibilitychange", poll);
  const toggle = async (v) => {
    open = v; box.hidden = !v; fab.hidden = v && matchMedia("(max-width:480px)").matches; fab.setAttribute("aria-expanded", v);
    if (!v) { clearTimeout(timer); fab.focus(); return; }
    ta.focus();
    try { if (!s) await session(); paint(); if (s.greeting && !log.children.length) bubble("agent", s.greeting); await sync(); if (!s) { await session(); paint(); } poll(); } catch { bubble("err", T("Sohbete şu an bağlanılamıyor. Biraz sonra yeniden deneyin.", "Chat is unavailable right now. Please try again shortly.")); }
  };
  const send = async () => {
    const text = ta.value.trim(); if (!text || busy || !s) return;
    busy = true; stick = true; ta.value = ""; $("form button").disabled = true;
    const mine = bubble("user", text); mine.dataset.tmp = "1";
    const dots = document.createElement("div"); dots.className = "dots"; dots.innerHTML = "<i></i><i></i><i></i>"; log.append(dots); down();
    const id = crypto.randomUUID ? crypto.randomUUID() : Date.now() + "-" + Math.random().toString(36).slice(2); let out = null;
    try {
      const post = () => call("/messages", { method: "POST", body: JSON.stringify({ text, client_id: id, page_url: location.origin + location.pathname, locale: navigator.language }) });
      let r; try { r = await post(); } catch (e) { if (e.status !== 401) throw e; await session(); r = await post(); }
      const { run_id } = await r.json();
      if (run_id) {
        const reader = (await call(`/runs/${run_id}/events`)).body.pipeThrough(new TextDecoderStream()).getReader(); let buf = "";
        read: for (;;) { const { value, done } = await reader.read(); if (done) break; buf += value; let i; while ((i = buf.indexOf("\n\n")) >= 0) { const ls = buf.slice(0, i).split("\n"); buf = buf.slice(i + 2); const ev = (ls.find((l) => l.startsWith("event: ")) || "").slice(7), data = (ls.find((l) => l.startsWith("data: ")) || "").slice(6);
          if (ev === "message.delta") { if (!out) { dots.hidden = true; out = bubble("agent", ""); out.dataset.tmp = "1"; } out.textContent += JSON.parse(data).text; down(); } else if (ev === "message.reset" || ev === "working") { if (ev === "message.reset" && out) out.textContent = ""; dots.hidden = false; log.append(dots); down(); if (ev === "working" && out) out = null; } else if (ev === "done" || ev === "waiting") break read; } }
      }
    } catch { bubble("err", T("Mesaj gönderilemedi. Bağlantınızı kontrol edip yeniden deneyin.", "Message not sent. Check your connection and try again.")).dataset.tmp = "1"; ta.value = text; }
    dots.remove(); busy = false; $("form button").disabled = false; ta.focus(); setTimeout(sync, 400); poll();
  };
  fab.addEventListener("click", () => toggle(!open)); $(".x").addEventListener("click", () => toggle(false));
  $("form").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  root.addEventListener("keydown", (e) => { if (e.key === "Escape" && open) toggle(false); });
  const mount = () => document.body.append(host); document.body ? mount() : addEventListener("DOMContentLoaded", mount);
})();
