"use client";
import { ArrowClockwise, HandPalm, PaperPlaneRight, Wrench } from "@phosphor-icons/react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Decision } from "@/components/decision";
import { api, get, refresh, streamRun } from "@/lib/api";
import { useApp } from "@/lib/app";

type M = { who: "user" | "agent"; text: string; tools?: { name: string; status?: string }[]; trace?: string; state?: "stream" | "waiting" | "done" | "failed"; approval?: any };
/** Stüdyo denemesi: kaydedilmiş sürümü gerçek runtime üzerinde çalıştırır. */
export function Playground({ agentId, version, dirty }: { agentId: string; version: number; dirty: boolean }) {
  const { t, can } = useApp();
  const [msgs, setMsgs] = useState<M[]>([]), [text, setText] = useState(""), [busy, setBusy] = useState(false), conv = useRef<string | null>(null), end = useRef<HTMLDivElement>(null), stop = useRef<AbortController | null>(null);
  useEffect(() => { end.current?.parentElement?.scrollTo({ top: 1e9, behavior: "smooth" }); }, [msgs]);
  useEffect(() => () => stop.current?.abort(), []);
  const last = (fn: (m: M) => M) => setMsgs((x) => [...x.slice(0, -1), fn(x[x.length - 1])]);
  const reset = () => { stop.current?.abort(); conv.current = null; setMsgs([]); setBusy(false); };
  const send = async () => {
    const q = text.trim(); if (!q || busy) return;
    setText(""); setBusy(true); setMsgs((x) => [...x, { who: "user", text: q }, { who: "agent", text: "", tools: [], state: "stream" }]);
    try {
      conv.current ??= (await api("POST", "/conversations", { agent_id: agentId })).id;
      const r = await api("POST", `/agents/${agentId}/runs`, { input: { content: q }, conversation_id: conv.current, version, metadata: { channel: "rest_api" } });
      last((m) => ({ ...m, trace: r.trace_id })); stop.current = new AbortController();
      await streamRun(r.run_id, async ({ event, data }) => {
        if (event === "message.delta") last((m) => ({ ...m, text: m.text + data.text }));
        if (event === "message.reset") last((m) => ({ ...m, text: "" }));
        if (event === "tool.started") last((m) => ({ ...m, tools: [...m.tools!, { name: data.tool }] }));
        if (event === "tool.completed") last((m) => ({ ...m, approval: undefined, state: "stream", text: m.state === "waiting" && m.text ? m.text + "\n\n" : m.text, tools: m.tools!.map((x, i) => (i === m.tools!.length - 1 ? { ...x, status: data.status } : x)) }));
        if (event === "approval.requested") { const a = (await get(`/approvals?status=pending&page_size=100`)).items.find((x: any) => x.id === data.approval_id); last((m) => ({ ...m, state: "waiting", approval: a })); }
        if (event === "run.completed") last((m) => ({ ...m, state: "done", approval: undefined, text: m.tools?.some((x) => x.status) ? m.text : data.output.content }));
        if (["run.failed", "run.timed_out", "run.cancelled"].includes(event)) last((m) => ({ ...m, state: "failed", approval: undefined, text: m.text || data.error?.message || t("Çalışma iptal edildi.", "Run cancelled.") }));
      }, stop.current.signal);
      refresh("/runs", "/metrics");
    } catch (e) { last((m) => ({ ...m, state: "failed", text: (e as Error).message })); } finally { setBusy(false); }
  };
  return (
    <section className="panel playground" aria-label={t("Deneme alanı", "Playground")}>
      <header style={{ padding: "12px 18px", borderBottom: "1px solid var(--line)" }}><div><h2>{t("Deneme alanı", "Playground")}</h2><span className="faint small">{dirty ? t(`v${version} deneniyor; kaydedilmemiş değişiklikler dahil değil`, `Testing v${version}, unsaved changes not included`) : t(`v${version} deneniyor`, `Testing v${version}`)}</span></div><button className="btn quiet icon small" aria-label={t("Baştan başla", "Start over")} onClick={reset}><ArrowClockwise size={17} /></button></header>
      <div className="msgs" aria-live="polite">
        {!msgs.length && <p className="muted" style={{ margin: "auto", textAlign: "center", maxWidth: "30ch" }}>{t("Gerçek bir kullanıcının soracağı bir şey yazın. Tool çağrıları ve onaylar burada da aynı kurallarla çalışır.", "Ask what a real user would ask. Tool calls and approvals follow the same rules here.")}</p>}
        {msgs.map((m, i) => <div key={i} className={`msg ${m.who}`}>
          {!!m.tools?.length && <div className="row wrap" style={{ gap: 6 }}>{m.tools.map((x, j) => <span key={j} className="tag" style={x.status && x.status !== "completed" ? { color: "var(--bad)" } : undefined}>{m.approval && j === m.tools!.length - 1 ? <HandPalm size={13} color="var(--human)" weight="fill" aria-hidden /> : <Wrench size={13} aria-hidden />}{x.name}</span>)}</div>}
          {(m.text || m.state !== "stream") && m.text && <div className="bubble" style={m.state === "failed" ? { borderColor: "var(--bad)" } : undefined}>{m.text}</div>}
          {m.state === "stream" && !m.text && <div className="typing" aria-label={t("Yanıt hazırlanıyor", "Working")}><i /><i /><i /></div>}
          {m.approval && <div className="panel"><Decision a={m.approval} compact /></div>}
          {m.trace && m.state !== "stream" && can("traces:read") && <div className="meta"><Link href={`/traces/${m.trace}`}>{t("İzi gör", "View trace")}</Link></div>}
        </div>)}<div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}><textarea className="textarea" rows={1} style={{ resize: "none" }} aria-label={t("Mesaj", "Message")} placeholder={t("Mesaj yazın", "Write a message")} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} /><button className="btn primary icon" style={{ minHeight: 42, width: 42 }} aria-label={t("Gönder", "Send")} disabled={busy || !text.trim()}><PaperPlaneRight size={18} weight="fill" /></button></form>
    </section>
  );
}
