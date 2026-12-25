"use client";
import { useState } from "react";
import { Decision } from "@/components/decision";
import { Empty, Load, PageHead, Pager, Panel, Tabs } from "@/components/ui";
import { useApi } from "@/lib/api";
import { useApp } from "@/lib/app";

export default function Approvals() {
  const { t, project } = useApp(), [tab, setTab] = useState<"pending" | "all">("pending"), [page, setPage] = useState(1);
  const r = useApi(project ? `/approvals?project_id=${project.id}&page=${page}&page_size=20${tab === "pending" ? "&status=pending" : ""}` : null, { refreshInterval: 5000 });
  return (
    <div className="page"><PageHead title={t("Onaylar", "Approvals")} desc={t("Agent'lar kritik bir işlemi siz onaylamadan çalıştıramaz. Onaydan sonra parametre değişirse onay geçersiz olur.", "Agents cannot run a critical action until a person approves it. If its parameters change afterwards, the approval is void.")} />
      <Tabs value={tab} set={(v) => { setTab(v); setPage(1); }} options={[["pending", t("Bekleyen", "Pending")], ["all", t("Geçmiş", "History")]]} />
      <div style={{ maxWidth: 860 }}><Panel flush><Load of={r}>{r.data?.items.length ? r.data.items.map((a: any) => <Decision key={a.id} a={a} />) : <Empty title={t("Bekleyen onay yok", "Nothing is waiting")}>{t("Yeni bir istek geldiğinde burada ve bildirimlerde görünür.", "New requests appear here and in notifications.")}</Empty>}</Load><Pager data={r.data} page={page} set={setPage} /></Panel></div></div>
  );
}
