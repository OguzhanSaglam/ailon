"use client";
import { ArrowRight, Check } from "@phosphor-icons/react";
import Link from "next/link";
import { useState } from "react";
import { Decision } from "@/components/decision";
import { Bars, Columns, Strip, StripLegend } from "@/components/charts";
import { Empty, Load, Panel, Seg, Status } from "@/components/ui";
import { useApi } from "@/lib/api";
import { useApp, useFormat } from "@/lib/app";

const CHANNEL: Record<string, [string, string]> = { website: ["Web widget", "Web widget"], telegram: ["Telegram", "Telegram"], rest_api: ["API ve konsol", "API and console"] };

function Setup({ pid }: { pid: string }) {
  const { t, can } = useApp();
  const { data: prov } = useApi(`/models/providers?project_id=${pid}`), { data: kb } = useApi(`/knowledge-bases?project_id=${pid}`), { data: ag } = useApi(`/agents?project_id=${pid}`), { data: ch } = useApi(`/channels?project_id=${pid}`);
  const live = ag?.items.some((a: any) => a.active_version), steps: [boolean, string, string, string, string, boolean?][] = [
    [prov?.items.length > 0, t("Modelinizi bağlayın", "Connect your model"), t("vLLM, Ollama, llama.cpp veya OpenAI uyumlu bir servis. AILON kendi modelini getirmez.", "vLLM, Ollama, llama.cpp or any OpenAI-compatible service. AILON does not ship a model."), "/models", t("Model bağla", "Connect model")],
    [kb?.items.some((k: any) => k.documents > 0), t("Dokümanlarınızı yükleyin", "Upload your documents"), t("Agent yanıtlarını bu kaynaklara dayandırır. İsteğe bağlı.", "The agent grounds its answers in these sources. Optional."), "/knowledge", t("Doküman yükle", "Upload documents")],
    [ag?.items.length > 0, t("İlk agent'ınızı oluşturun", "Create your first agent"), t("Bir şablondan başlayın, talimatını kurumunuza göre düzenleyin.", "Start from a template and adapt the instructions."), "/agents", t("Agent oluştur", "Create agent")],
    [!!live, t("Test edip yayınlayın", "Test and publish"), t("Stüdyodaki deneme alanında konuşun, sonra production'a alın.", "Talk to it in the studio, then deploy to production."), ag?.items[0] ? `/agents/${ag.items[0].id}` : "/agents", t("Stüdyoyu aç", "Open studio")],
    [ch?.items.some((c: any) => !c.config.console), t("Bir kanala bağlayın", "Connect a channel"), t("Web sitenize widget ekleyin, Telegram botu veya API bağlayın.", "Add the website widget, a Telegram bot or an API client."), "/channels", t("Kanal ekle", "Add channel")],
  ], next = steps.findIndex(([d], i) => !d && i !== 1);
  if (!can("agents:write")) return <Panel><Empty title={t("Bu projede henüz çalışma yok", "No runs in this project yet")}>{t("Bir agent yayınlandığında çalışmalar burada görünür.", "Runs appear here once an agent is live.")}</Empty></Panel>;
  return <Panel title={t("Kurulum", "Setup")} flush><ol className="steps">{steps.map(([done, h, d, href, cta], i) => <li key={h} className={done ? "done" : ""}><span className="n">{done ? <Check size={15} weight="bold" aria-label={t("Tamamlandı", "Done")} /> : i + 1}</span><div><h3>{h}</h3>{!done && <p className="muted small" style={{ marginTop: 2 }}>{d}</p>}</div>{!done && <Link className={`btn small ${i === next ? "primary" : ""}`} href={href}>{cta}</Link>}</li>)}</ol></Panel>;
}

export default function Overview() {
  const { t, project, me, can } = useApp(), f = useFormat(), [range, setRange] = useState<"24h" | "7d" | "30d">("24h");
  const p = project?.id, live = { refreshInterval: 8000 };
  const m = useApi(p ? `/metrics/overview?project_id=${p}&range=${range}` : null, live), ap = useApi(p ? `/approvals?project_id=${p}&status=pending&page_size=5` : null, live);
  const tr = useApi(p && can("traces:read") ? `/traces?project_id=${p}&page_size=9` : null, live), al = useApi(p ? `/alerts?project_id=${p}&status=firing` : null, live), pr = useApi(p ? `/models/providers?project_id=${p}` : null, live);
  if (!project) return <div className="page"><Empty title={t("Erişebildiğiniz bir proje yok", "You have no projects")}>{t("Yöneticinizden bir projeye rol atamasını isteyin.", "Ask an administrator to give you a role in a project.")}</Empty></div>;
  const d = m.data, c = d?.current, n = d?.counts, ended = c ? c.completed + c.failed : 0, rate = ended ? c.completed / ended : null, pend = c && d.previous.completed + d.previous.failed, prevRate = pend ? d.previous.completed / pend : null;
  const down = pr.data?.items.filter((x: any) => x.health.status === "down").length ?? 0, hour = new Date().getHours(), hi = hour < 6 ? t("İyi geceler", "Good evening") : hour < 12 ? t("Günaydın", "Good morning") : hour < 18 ? t("İyi günler", "Good afternoon") : t("İyi akşamlar", "Good evening");
  const headline = !n ? "" : n.alerts ? t(`${n.alerts} alarm ilgi istiyor.`, `${n.alerts} ${n.alerts > 1 ? "alerts need" : "alert needs"} attention.`)
    : n.pending_approvals && can("approvals:decide") ? t(`${n.pending_approvals} işlem kararınızı bekliyor.`, `${n.pending_approvals} ${n.pending_approvals > 1 ? "actions are" : "action is"} waiting for you.`)
    : n.waiting_human && can("conversations:handoff") ? t(`${n.waiting_human} konuşma temsilci bekliyor.`, `${n.waiting_human} conversation${n.waiting_human > 1 ? "s" : ""} waiting for a person.`)
    : c.runs ? t("Her şey yolunda.", "Everything is running well.") : t("Kuruluma başlayalım.", "Let's get set up.");
  const empty = c && !c.runs && !d.previous.runs && range === "24h" && !n.workflows;
  const facts: [string, string, string?][] = c ? [[t("çalışma", "runs"), f.num(c.runs), d.previous.runs ? `${c.runs >= d.previous.runs ? "+" : "−"}${f.pct(Math.abs(c.runs / d.previous.runs - 1))}` : undefined], [t("başarı", "success"), f.pct(rate), prevRate && rate !== null ? t(`önceki ${f.pct(prevRate)}`, `was ${f.pct(prevRate)}`) : undefined], [t("ortanca yanıt", "median response"), f.ms(c.p50_ms)], [t("en yavaş %5", "slowest 5%"), f.ms(c.p95_ms)], ["token", f.compact(c.tokens)], [t("model maliyeti", "model cost"), f.usd(c.cost)]] : [];
  return (
    <div className="page" style={{ gap: 30 }}>
      <div className="head"><div className="stack tight"><p className="muted">{hi}, {me?.name.split(" ")[0]}</p><h1 className="lede">{headline || "\u00a0"}</h1></div><Seg label={t("Aralık", "Range")} value={range} set={setRange} options={[["24h", t("24 saat", "24 hours")], ["7d", t("7 gün", "7 days")], ["30d", t("30 gün", "30 days")]]} /></div>
      {empty ? <Setup pid={project.id} /> : <>
        <dl className="facts">{facts.map(([l, v, x]) => <div key={l}><dt>{l}</dt><dd>{v}{x && <span className="delta">{x}</span>}</dd></div>)}</dl>
        <div className="cols home">
          <div className="stack" style={{ gap: 20 }}>
            <Panel title={t("Çalışmalar", "Runs")}><Load of={m}>{d && <Columns range={range} data={d.series} series={[{ key: "completed", label: t("Tamamlandı", "Completed"), color: "var(--s-tool)" }, { key: "other", label: t("Bekliyor veya sürüyor", "Waiting or running"), color: "var(--s-human)" }, { key: "failed", label: t("Başarısız", "Failed"), color: "var(--s-fail)" }]} />}</Load></Panel>
            {can("traces:read") && <Panel title={t("Son çalışmalar", "Latest runs")} action={<Link className="btn quiet small" href="/traces">{t("Tümünü gör", "View all")}</Link>} flush>
              <div style={{ padding: "2px 20px 12px" }}><StripLegend /></div>
              <Load of={tr}><ul className="feed">{tr.data?.items.map((r: any) => <li key={r.run_id}><Link className="item" href={`/traces/${r.trace_id}`}><span className="faint small when">{f.time(r.created_at)}</span><span className="truncate"><span style={{ fontWeight: 560 }}>{r.input}</span><span className="faint small truncate" style={{ display: "block" }}>{r.agent}{r.evaluation ? t(", test", ", test") : ""}</span></span><Strip segs={r.strip?.filter((s: any) => s.k !== "queue")} waiting={r.status === "waiting"} /><span className="num small">{r.status === "failed" || r.status === "timed_out" ? <Status value="failed" label="" /> : f.ms(r.active_ms)}</span></Link></li>)}</ul></Load></Panel>}
          </div>
          <div className="stack" style={{ gap: 20 }}>
            <Panel className="first" title={t("Karar bekleyenler", "Awaiting a decision")} action={ap.data?.total > 5 && <Link className="btn quiet small" href="/approvals">{t(`${ap.data.total} onayın tümü`, `All ${ap.data.total}`)}</Link>} flush><Load of={ap} rows={2}>{ap.data?.items.length ? ap.data.items.map((a: any) => <Decision key={a.id} a={a} compact />) : <p className="muted" style={{ padding: "8px 20px 16px" }}>{t("Bekleyen onay yok.", "Nothing is waiting.")}</p>}</Load></Panel>
            <Panel title={t("Sağlık", "Health")} flush><ul>{al.data?.items.map((a: any) => <li key={a.id} className="decision" style={{ gap: 2 }}><Link href="/alerts" className="row between"><b style={{ fontWeight: 600 }}>{a.title}</b><ArrowRight size={15} aria-hidden /></Link><span className="muted small">{a.detail}, {f.ago(a.fired_at)}</span></li>)}{pr.data?.items.map((x: any) => <li key={x.id} className="row between" style={{ padding: "10px 20px" }}><span className="truncate">{x.name}</span><span className="row"><span className="faint small">{f.ms(x.health.latency_ms)}</span><Status value={x.health.status ?? "unverified"} /></span></li>)}{!down && !al.data?.items.length && <li className="muted small" style={{ padding: "4px 20px 12px" }}>{t("Etkin alarm yok.", "No active alerts.")}</li>}</ul></Panel>
            {d && d.agents.length > 0 && <Panel title={t("En çok çalışan agent'lar", "Busiest agents")}><Bars items={d.agents.map((a: any) => ({ label: a.name, value: a.runs, note: a.failed ? t(`${a.failed} hata`, `${a.failed} failed`) : f.ms(a.avg_ms) }))} /></Panel>}
            {d && d.channels.length > 0 && <Panel title={t("Kanallar", "Channels")}><Bars color="var(--s-know)" items={d.channels.map((x: any) => ({ label: CHANNEL[x.channel]?.[0] ?? x.channel, value: x.n }))} /></Panel>}
          </div>
        </div></>}
    </div>
  );
}
