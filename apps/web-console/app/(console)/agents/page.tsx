"use client";
import { Plus, Robot } from "@phosphor-icons/react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Empty, Field, Load, Modal, PageHead, Pager, Panel, Status, useAct } from "@/components/ui";
import { ModelSelect } from "@/components/model-select";
import { api, qs, refresh, useApi } from "@/lib/api";
import { useApp, useFormat } from "@/lib/app";

export default function Agents() {
  const { t, project, can } = useApp(), f = useFormat(), router = useRouter(), { act } = useAct(), file = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState(""), [page, setPage] = useState(1), [open, setOpen] = useState(false), [v, setV] = useState<any>({ template_id: "", name: "", instructions: "", model: null });
  const r = useApi(project ? `/agents${qs({ project_id: project.id, q, page, page_size: 25 })}` : null, { refreshInterval: 15000 }), tpl = useApi(open ? "/agent-templates" : null), pr = useApi(open && project ? `/models/providers?project_id=${project.id}` : null);
  const provs = (pr.data?.items ?? []).filter((p: any) => p.models.length), pick = (id: string) => { const x = tpl.data.items.find((z: any) => z.id === id); setV({ ...v, template_id: id, name: x?.definition.name ?? "", instructions: x?.definition.instructions ?? "" }); };
  const create = async () => { const m = v.model ?? { provider_id: provs[0].id, model_id: provs[0].models[0].model_name }; const a = await api("POST", `/projects/${project!.id}/agents`, { name: v.name, instructions: v.instructions, model_config: m, ...(v.template_id ? { template_id: v.template_id } : {}) }); refresh("/agents"); router.push(`/agents/${a.id}`); };
  return (
    <div className="page">
      <PageHead title={t("Agent'lar", "Agents")} actions={can("agents:write") && <><input ref={file} type="file" accept="application/json" hidden onChange={(e) => { const x = e.target.files?.[0]; e.target.value = ""; if (x) act(async () => { const a = await api("POST", `/projects/${project!.id}/agents/import`, JSON.parse(await x.text())); router.push(`/agents/${a.id}`); }, t("Agent içe aktarıldı", "Agent imported")); }} /><button className="btn" onClick={() => file.current?.click()}>{t("İçe aktar", "Import")}</button><button className="btn primary" onClick={() => setOpen(true)}><Plus size={16} weight="bold" aria-hidden />{t("Agent oluştur", "Create agent")}</button></>} />
      <input className="input" style={{ maxWidth: 340 }} type="search" placeholder={t("Ada veya açıklamaya göre ara", "Search by name or description")} aria-label={t("Ara", "Search")} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
      <Panel flush><Load of={r}>{r.data?.items.length ? <div className="scroll"><table className="table"><thead><tr><th>Agent</th><th>{t("Durum", "Status")}</th><th>{t("Model", "Model")}</th><th>{t("Sürüm", "Version")}</th><th className="num">{t("24 saat", "24 hours")}</th><th className="num">{t("Hata", "Failed")}</th><th>{t("Son çalışma", "Last run")}</th></tr></thead>
        <tbody>{r.data.items.map((a: any) => <tr key={a.id} className="link" onClick={() => router.push(`/agents/${a.id}`)}><td style={{ minWidth: 220 }}><Link href={`/agents/${a.id}`} style={{ fontWeight: 600 }}>{a.name}</Link><div className="faint small truncate" style={{ maxWidth: 340 }}>{a.description}</div></td><td><Status value={a.status} /></td><td className="muted">{a.model_id}</td><td>{a.active_version ? `v${a.active_version}` : "–"}{a.version !== a.active_version && <span className="faint small"> {t(`(yeni v${a.version})`, `(v${a.version} unpublished)`)}</span>}</td><td className="num">{f.num(a.runs_24h)}</td><td className="num" style={{ color: a.failed_24h ? "var(--bad)" : undefined }}>{f.num(a.failed_24h)}</td><td className="muted">{f.ago(a.last_run_at)}</td></tr>)}</tbody></table></div>
        : q ? <Empty title={t("Eşleşen agent yok", "No matching agents")} /> : <Empty title={t("Henüz agent yok", "No agents yet")} action={can("agents:write") && <button className="btn primary" onClick={() => setOpen(true)}>{t("Agent oluştur", "Create agent")}</button>}>{t("Bir şablon seçip kurumunuza göre düzenleyerek başlayın.", "Start from a template and adapt it to your organization.")}</Empty>}</Load><Pager data={r.data} page={page} set={setPage} /></Panel>
      <Modal title={t("Agent oluştur", "Create agent")} open={open} close={() => setOpen(false)} submit={create} submitLabel={t("Oluştur", "Create")} busy={!provs.length} wide>
        {pr.data && !provs.length && <p className="note human">{t("Önce bir model bağlamanız gerekiyor.", "Connect a model first.")}&nbsp;<Link href="/models" style={{ textDecoration: "underline" }}>{t("Modellere git", "Go to models")}</Link></p>}
        <div className="grid2" style={{ gap: 10 }}>{[{ id: "", title: t("Boş", "Blank"), summary: t("Talimatı kendiniz yazın.", "Write the instructions yourself.") }, ...(tpl.data?.items ?? [])].map((x: any) => <button key={x.id} type="button" aria-pressed={v.template_id === x.id} onClick={() => pick(x.id)} style={{ textAlign: "left", padding: "12px 14px", borderRadius: 6, background: v.template_id === x.id ? "var(--accent-soft)" : "none", border: `1px solid ${v.template_id === x.id ? "var(--accent)" : "var(--line-strong)"}` }}><span className="row"><Robot size={18} aria-hidden /><b style={{ fontWeight: 600 }}>{x.title}</b></span><span className="muted small" style={{ display: "block", marginTop: 4 }}>{x.summary}</span></button>)}</div>
        <div className="grid2"><Field label={t("Ad", "Name")}><input className="input" required value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label={t("Model", "Model")}><ModelSelect providers={provs} value={v.model ?? (provs[0] && { provider_id: provs[0].id, model_id: provs[0].models[0].model_name })} set={(m) => setV({ ...v, model: m })} /></Field></div>
        <Field label={t("Talimat", "Instructions")} hint={t("Kimin için çalıştığını, neyi nasıl yapacağını ve ne zaman devredeceğini yazın.", "Say who it serves, what it does and when it should hand off.")}><textarea className="textarea" rows={8} required value={v.instructions} onChange={(e) => setV({ ...v, instructions: e.target.value })} /></Field>
      </Modal>
    </div>
  );
}
