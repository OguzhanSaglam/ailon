"use client";
import { ClockCountdown } from "@phosphor-icons/react";
import Link from "next/link";
import { useState } from "react";
import { Modal, Status, useAct } from "@/components/ui";
import { api, refresh } from "@/lib/api";
import { useApp, useFormat } from "@/lib/app";

const show = (v: unknown) => (typeof v === "object" && v !== null ? JSON.stringify(v) : String(v ?? ""));
/** Onay kaydı: kim ne istiyor, hangi parametrelerle, etkisi ne. */
export function Decision({ a, compact }: { a: any; compact?: boolean }) {
  const { t, can } = useApp(), f = useFormat(), { busy, act } = useAct(), [reject, setReject] = useState(false), [comment, setComment] = useState("");
  const x = a.requested_action, params: [string, unknown][] = Object.entries(x.input ?? (x.details && typeof x.details === "object" ? x.details : x.details ? { [t("ayrıntı", "details")]: x.details } : {}));
  const send = (decision: "approved" | "rejected") => api("POST", `/approvals/${a.id}/decision`, { decision, comment: comment || null }).then(() => refresh("/approvals", "/metrics", "/traces", "/conversations", "/workflow-runs"));
  return (
    <article className="decision">
      <div className="row between" style={{ alignItems: "flex-start" }}><div><div className="what">{x.title ?? (x.description ?? x.tool).replace(/\.$/, "")}</div><div className="muted small">{a.agent ?? a.workflow ?? x.workflow}, {f.ago(a.created_at)}</div></div>{a.status !== "pending" && <Status value={a.status} />}</div>
      {(params.length > 0 || x.tool) && <dl className="kv">{x.tool && <><dt>tool</dt><dd>{x.tool}</dd></>}{params.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd>{show(v)}</dd></div>)}</dl>}
      {a.impact && <p className="small"><span className="faint">{t("Etkisi: ", "Impact: ")}</span>{a.impact}</p>}
      {a.status !== "pending" && a.decided_at && <p className="small muted">{a.decided_by_name ?? t("Sistem", "System")}, {f.date(a.decided_at)}{a.decision_comment && `: “${a.decision_comment}”`}</p>}
      {a.status === "pending" && <div className="row wrap between"><div className="row">{can("approvals:decide") ? <><button className="btn approve small" disabled={busy} onClick={() => act(() => send("approved"), t("Onaylandı", "Approved"))}>{t("Onayla", "Approve")}</button><button className="btn small" disabled={busy} onClick={() => setReject(true)}>{t("Reddet", "Reject")}</button></> : <span className="muted small">{t("Karar için operatör yetkisi gerekir.", "Deciding requires operator permission.")}</span>}</div>
        {!compact && <span className="faint small row" style={{ gap: 5 }}><ClockCountdown size={15} aria-hidden />{t(`Son tarih ${f.date(a.expires_at)}`, `Expires ${f.date(a.expires_at)}`)}</span>}{a.trace_id && can("traces:read") && <Link className="btn quiet small" href={`/traces/${a.trace_id}`}>{t("İzi gör", "View trace")}</Link>}</div>}
      <Modal title={t("İşlemi reddet", "Reject action")} open={reject} close={() => setReject(false)} submitLabel={t("Reddet", "Reject")} danger submit={() => send("rejected").then(() => setReject(false))}><label className="field"><span>{t("Gerekçe", "Reason")}</span><textarea className="textarea" value={comment} onChange={(e) => setComment(e.target.value)} placeholder={t("Agent bu notu görür ve kullanıcıya iletir.", "The agent sees this note and tells the user.")} /></label></Modal>
    </article>
  );
}
