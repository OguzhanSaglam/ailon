"use client";
import { ArrowLeft, CaretLeft, CaretRight, CheckCircle, CircleDashed, HandPalm, Info, PauseCircle, Prohibit, SpinnerGap, WarningCircle, X, XCircle } from "@phosphor-icons/react";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "@/lib/api";
import { useApp } from "@/lib/app";

const STATUS: Record<string, [string, string, "good" | "bad" | "human" | "info" | "idle"]> = {
  completed: ["Tamamlandı", "Completed", "good"], active: ["Yayında", "Live", "good"], healthy: ["Sağlıklı", "Healthy", "good"], ready: ["Hazır", "Ready", "good"], approved: ["Onaylandı", "Approved", "good"], success: ["Başarılı", "Success", "good"], resolved: ["Çözüldü", "Resolved", "good"], delivered: ["İletildi", "Delivered", "good"], verified: ["Doğrulandı", "Verified", "good"],
  failed: ["Başarısız", "Failed", "bad"], timed_out: ["Zaman aşımı", "Timed out", "bad"], error: ["Hata", "Error", "bad"], denied: ["Reddedildi", "Denied", "bad"], rejected: ["Reddedildi", "Rejected", "bad"], down: ["Yanıt vermiyor", "Down", "bad"], failure: ["Başarısız", "Failure", "bad"], firing: ["Etkin", "Firing", "bad"],
  waiting: ["Bekliyor", "Waiting", "human"], pending: ["Karar bekliyor", "Awaiting decision", "human"], waiting_approval: ["Onay bekliyor", "Awaiting approval", "human"], waiting_human: ["Temsilcide", "With a person", "human"], degraded: ["Yavaşladı", "Degraded", "human"], paused: ["Duraklatıldı", "Paused", "human"], acknowledged: ["Görüldü", "Acknowledged", "human"],
  running: ["Çalışıyor", "Running", "info"], queued: ["Sırada", "Queued", "info"], deploying: ["Yayınlanıyor", "Deploying", "info"], testing: ["Testte", "Testing", "info"], open: ["Açık", "Open", "info"], parsing: ["Okunuyor", "Parsing", "info"], chunking: ["Bölünüyor", "Chunking", "info"], embedding: ["İndeksleniyor", "Indexing", "info"], connecting: ["Bağlanıyor", "Connecting", "info"],
  draft: ["Taslak", "Draft", "idle"], inactive: ["Kapalı", "Off", "idle"], disabled: ["Kapalı", "Off", "idle"], archived: ["Arşivde", "Archived", "idle"], cancelled: ["İptal edildi", "Cancelled", "idle"], expired: ["Süresi doldu", "Expired", "idle"], skipped: ["Atlandı", "Skipped", "idle"], rolled_back: ["Geri alındı", "Rolled back", "idle"], closed: ["Kapandı", "Closed", "idle"], unverified: ["Doğrulanmadı", "Unverified", "idle"],
};
const ICON = { good: CheckCircle, bad: XCircle, human: HandPalm, info: SpinnerGap, idle: CircleDashed };
/** Durum: renk + ikon + metin birlikte. */
export function Status({ value, label }: { value: string; label?: string }) {
  const { lang } = useApp();
  const [tr, en, tone] = STATUS[value] ?? [value, value, "idle"];
  const I = value === "paused" ? PauseCircle : value === "denied" || value === "rejected" ? Prohibit : ICON[tone];
  return <span className={`status ${tone}`}><I size={16} weight={tone === "idle" ? "regular" : "fill"} aria-hidden />{label ?? (lang === "tr" ? tr : en)}</span>;
}

export function PageHead({ title, desc, actions, back, status }: { title: ReactNode; desc?: ReactNode; actions?: ReactNode; back?: [string, string]; status?: ReactNode }) {
  return (
    <div>
      {back && <Link className="back" href={back[0]}><ArrowLeft size={14} aria-hidden />{back[1]}</Link>}
      <div className="head"><div><div className="row wrap" style={{ gap: 14 }}><h1>{title}</h1>{status}</div>{desc && <p>{desc}</p>}</div>{actions && <div className="actions">{actions}</div>}</div>
    </div>
  );
}

export function Panel({ title, action, children, flush, id, className = "" }: { className?: string; title?: ReactNode; action?: ReactNode; children: ReactNode; flush?: boolean; id?: string }) {
  return <section className={`panel ${className}`} id={id}>{(title || action) && <header><h2>{title}</h2>{action}</header>}<div className={flush ? "flush" : "body"}>{children}</div></section>;
}

export const Empty = ({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) => <div className="empty"><strong>{title}</strong>{children && <p>{children}</p>}{action}</div>;
export const Note = ({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "bad" | "human" }) => <div className={`note ${tone}`} role={tone === "bad" ? "alert" : undefined}>{tone === "info" ? <Info size={17} weight="fill" aria-hidden /> : <WarningCircle size={17} weight="fill" aria-hidden />}<div>{children}</div></div>;

export function Load({ of: r, children, rows = 4 }: { of: { data?: any; error?: ApiError }; children: ReactNode; rows?: number }) {
  if (r.error && !r.data) return <div className="body" style={{ padding: 20 }}><Note tone="bad">{r.error.message}</Note></div>;
  if (!r.data) return <div style={{ padding: 20, display: "grid", gap: 14 }} aria-busy="true">{Array.from({ length: rows }, (_, i) => <div key={i} className="skeleton" style={{ width: `${92 - i * 11}%` }} />)}</div>;
  return <>{children}</>;
}

export const Field = ({ label, hint, children }: { label: ReactNode; hint?: ReactNode; children: ReactNode }) => <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>;
export const Switch = ({ on, set, label, disabled }: { on: boolean; set: (v: boolean) => void; label: ReactNode; disabled?: boolean }) => <button type="button" className="switch" role="switch" aria-checked={on} disabled={disabled} onClick={() => set(!on)}><i /><span>{label}</span></button>;
export const Seg = <T extends string>({ value, set, options, label }: { value: T; set: (v: T) => void; options: [T, string][]; label: string }) => <div className="seg" role="group" aria-label={label}>{options.map(([v, l]) => <button key={v} type="button" aria-pressed={v === value} onClick={() => set(v)}>{l}</button>)}</div>;
export const Tabs = <T extends string>({ value, set, options }: { value: T; set: (v: T) => void; options: [T, ReactNode][] }) => <div className="tabs" role="tablist">{options.map(([v, l]) => <button key={v} role="tab" aria-selected={v === value} onClick={() => set(v)}>{l}</button>)}</div>;

export function Modal({ title, open, close, children, submit, submitLabel, wide, busy, danger }: { title: string; open: boolean; close: () => void; children: ReactNode; submit?: () => void | Promise<unknown>; submitLabel?: string; wide?: boolean; busy?: boolean; danger?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const { t } = useApp();
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => { const d = ref.current; if (!d) return; if (open && !d.open) { d.showModal(); setError(null); } if (!open && d.open) d.close(); }, [open]);
  const go = async (e: FormEvent) => {
    e.preventDefault();
    if (!submit) return;
    setWorking(true); setError(null);
    try { await submit(); } catch (x) { setError(x as ApiError); } finally { setWorking(false); }
  };
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} onClose={close} onClick={(e) => { if (e.target === ref.current) close(); }}>
      {open && <form onSubmit={go}>
        <header><h2 style={{ fontSize: 18 }}>{title}</h2><button type="button" className="btn quiet icon small" aria-label={t("Kapat", "Close")} onClick={close}><X size={17} /></button></header>
        <div className="body">{children}{error && <Note tone="bad">{error.message}{Array.isArray(error.details?.errors) && error.details.errors.length > 1 && <ul>{error.details.errors.slice(1, 5).map((x: any, i: number) => <li key={i}>{x.path ? `${x.path}: ` : ""}{x.message}</li>)}</ul>}</Note>}</div>
        <footer><button type="button" className="btn quiet" onClick={close}>{submit ? t("Vazgeç", "Cancel") : t("Kapat", "Close")}</button>{submit && <button className={`btn ${danger ? "danger" : "primary"}`} disabled={working || busy}>{working && <SpinnerGap size={16} aria-hidden />}{submitLabel}</button>}</footer>
      </form>}
    </dialog>
  );
}

/** İşlemi çalıştırır; sonucu bildirim olarak gösterir. */
export function useAct() {
  const { toast } = useApp();
  const [busy, setBusy] = useState(false);
  return { busy, act: async (fn: () => Promise<unknown>, done?: string) => { setBusy(true); try { await fn(); if (done) toast(done); return true; } catch (e) { toast((e as Error).message, true); return false; } finally { setBusy(false); } } };
}

export function Pager({ data, page, set }: { data?: { total: number; page_size: number }; page: number; set: (p: number) => void }) {
  const { t } = useApp();
  if (!data || data.total <= data.page_size) return null;
  const last = Math.ceil(data.total / data.page_size);
  return <div className="pager"><span>{t(`${data.total} kayıt, sayfa ${page} / ${last}`, `${data.total} records, page ${page} of ${last}`)}</span><button className="btn small icon" disabled={page <= 1} aria-label={t("Önceki", "Previous")} onClick={() => set(page - 1)}><CaretLeft size={15} /></button><button className="btn small icon" disabled={page >= last} aria-label={t("Sonraki", "Next")} onClick={() => set(page + 1)}><CaretRight size={15} /></button></div>;
}
export const Json = ({ value }: { value: unknown }) => <pre className="json">{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>;
export const Copy = ({ text }: { text: string }) => { const { t, toast } = useApp(); return <button type="button" className="btn small" onClick={() => navigator.clipboard.writeText(text).then(() => toast(t("Kopyalandı", "Copied")))}>{t("Kopyala", "Copy")}</button>; };
