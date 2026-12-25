"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Strip, StripLegend } from "@/components/charts";
import { Empty, Load, PageHead, Pager, Panel, Status } from "@/components/ui";
import { qs, useApi } from "@/lib/api";
import { useApp, useFormat } from "@/lib/app";

export default function Traces() {
  const { t, project } = useApp(), f = useFormat(), router = useRouter(), [q, setQ] = useState(""), [status, setStatus] = useState(""), [agent, setAgent] = useState(""), [page, setPage] = useState(1);
  const r = useApi(project ? `/traces${qs({ project_id: project.id, q, status, agent_id: agent, page, page_size: 25 })}` : null, { refreshInterval: 6000 }), ag = useApi(project ? `/agents?project_id=${project.id}&page_size=100` : null);
  return (
    <div className="page"><PageHead title={t("Trace'ler", "Traces")} desc={t("Her çalışmanın adım adım kaydı: model çağrıları, tool'lar, aramalar ve onaylar. Kişisel veriler maskelenir.", "A step-by-step record of every run: model calls, tools, lookups and approvals. Personal data is masked.")} />
      <div className="row wrap"><input className="input inline" style={{ flex: "1 1 240px", maxWidth: 360 }} type="search" aria-label={t("Ara", "Search")} placeholder={t("Mesaj, agent veya trace kimliği", "Message, agent or trace ID")} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        <select className="select inline" aria-label="Agent" value={agent} onChange={(e) => { setAgent(e.target.value); setPage(1); }}><option value="">{t("Bütün agent'lar", "All agents")}</option>{ag.data?.items.map((a: any) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
        <select className="select inline" aria-label={t("Durum", "Status")} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}><option value="">{t("Bütün durumlar", "All statuses")}</option>{[["completed", t("Tamamlandı", "Completed")], ["waiting", t("Bekliyor", "Waiting")], ["failed", t("Başarısız", "Failed")], ["timed_out", t("Zaman aşımı", "Timed out")], ["cancelled", t("İptal edildi", "Cancelled")]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select><span className="grow" /><StripLegend /></div>
      <Panel flush><Load of={r}>{r.data?.items.length ? <div className="scroll"><table className="table"><thead><tr><th>{t("Zaman", "Time")}</th><th>{t("Girdi", "Input")}</th><th>{t("Durum", "Status")}</th><th style={{ width: "24%" }}>{t("Zaman nereye gitti", "Where time went")}</th><th className="num">{t("Süre", "Duration")}</th><th className="num">Token</th><th className="num">{t("Maliyet", "Cost")}</th></tr></thead><tbody>{r.data.items.map((x: any) => <tr key={x.run_id} className="link" onClick={() => router.push(`/traces/${x.trace_id}`)}><td className="muted" style={{ whiteSpace: "nowrap" }}>{f.date(x.created_at)}</td><td style={{ maxWidth: 320, minWidth: 190 }}><Link className="truncate" style={{ display: "block", fontWeight: 560 }} href={`/traces/${x.trace_id}`}>{x.input}</Link><span className="faint small">{x.agent}{x.evaluation ? t(", test", ", test") : ""}</span></td><td><Status value={x.status} /></td><td style={{ minWidth: 130 }}><Strip segs={x.strip?.filter((s: any) => s.k !== "queue")} waiting={x.status === "waiting"} /></td><td className="num">{f.ms(x.active_ms)}</td><td className="num">{f.num(x.tokens)}</td><td className="num">{f.usd(x.cost_usd)}</td></tr>)}</tbody></table></div> : <Empty title={t("Eşleşen çalışma yok", "No matching runs")} />}</Load><Pager data={r.data} page={page} set={setPage} /></Panel></div>
  );
}
