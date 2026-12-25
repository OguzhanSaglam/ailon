"use client";
import { Plus } from "@phosphor-icons/react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef } from "react";
import { Empty, Load, PageHead, Panel, Status, useAct } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { useApp, useFormat } from "@/lib/app";

export default function Workflows() {
  const { t, project, can } = useApp(), f = useFormat(), router = useRouter(), { act } = useAct(), file = useRef<HTMLInputElement>(null), r = useApi(project ? `/workflows?project_id=${project.id}` : null, { refreshInterval: 10000 });
  const add = (definition: any) => act(async () => { const w = await api("POST", "/workflows", { project_id: project!.id, definition }); router.push(`/workflows/${w.id}`); });
  const blank = () => add({ name: t("Yeni workflow", "New workflow"), version: 1, nodes: [{ id: "giris", type: "input", position: { x: 0, y: 120 } }, { id: "sonuc", type: "output", position: { x: 420, y: 120 } }], edges: [{ from: "giris", to: "sonuc" }] });
  return (
    <div className="page"><PageHead title={t("Workflow'lar", "Workflows")} desc={t("Agent, tool, koşul ve onay adımlarını bir akışta birleştirin. Bekleyen akış, sunucu yeniden başlasa da kaldığı yerden sürer.", "Combine agents, tools, conditions and approvals. A waiting flow continues where it left off, even after a restart.")} actions={can("agents:write") && <><input ref={file} type="file" accept="application/json" hidden onChange={async (e) => { const x = e.target.files?.[0]; e.target.value = ""; if (x) add(JSON.parse(await x.text())); }} /><button className="btn" onClick={() => file.current?.click()}>{t("İçe aktar", "Import")}</button><button className="btn primary" onClick={blank}><Plus size={16} weight="bold" aria-hidden />{t("Workflow oluştur", "Create workflow")}</button></>} />
      <Panel flush><Load of={r}>{r.data?.items.length ? <div className="scroll"><table className="table"><thead><tr><th>Workflow</th><th>{t("Durum", "Status")}</th><th>{t("Sürüm", "Version")}</th><th className="num">{t("Adım", "Steps")}</th><th className="num">{t("Tetikleyici", "Triggers")}</th><th className="num">{t("7 gün", "7 days")}</th><th className="num">{t("Bekleyen", "Waiting")}</th><th>{t("Son çalışma", "Last run")}</th></tr></thead><tbody>{r.data.items.map((w: any) => <tr key={w.id} className="link" onClick={() => router.push(`/workflows/${w.id}`)}><td style={{ minWidth: 220 }}><Link href={`/workflows/${w.id}`} style={{ fontWeight: 600 }}>{w.name}</Link><div className="faint small">{w.description}</div></td><td><Status value={w.status} /></td><td>{w.published_version ? `v${w.published_version}` : "–"}{w.version !== w.published_version && <span className="faint small"> {t(`(yeni v${w.version})`, `(v${w.version} unpublished)`)}</span>}</td><td className="num">{w.nodes}</td><td className="num">{w.triggers}</td><td className="num">{f.num(w.runs_7d)}</td><td className="num">{f.num(w.waiting)}</td><td className="muted">{f.ago(w.last_run_at)}</td></tr>)}</tbody></table></div> : <Empty title={t("Henüz workflow yok", "No workflows yet")} action={can("agents:write") && <button className="btn primary" onClick={blank}>{t("Workflow oluştur", "Create workflow")}</button>}>{t("Tek bir agent yetmediğinde adımları burada bağlayın.", "When one agent is not enough, connect the steps here.")}</Empty>}</Load></Panel></div>
  );
}
