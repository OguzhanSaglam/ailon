"use client";
import { Bell, Books, Brain, Broadcast, Buildings, ChartLineUp, ChatsCircle, CheckCircle, FlowArrow, GearSix, HandPalm, HardDrives, List, MagnifyingGlass, Path, Robot, Scroll, ShieldCheck, SignOut, SquaresFour, UsersThree, WarningCircle, Wrench } from "@phosphor-icons/react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, refresh, useApi } from "@/lib/api";
import { Prefs, roleName, useApp, useFormat } from "@/lib/app";

export function Mark() {
  return <svg viewBox="0 0 32 32" aria-hidden><path d="M4 28 13.6 5h3.6l4 9.6" fill="none" stroke="currentColor" strokeWidth="4" strokeLinejoin="round" /><path d="M23.6 20.2 27 28" stroke="var(--human)" strokeWidth="4" /><path d="M11 21h8.4" stroke="var(--accent)" strokeWidth="4" /></svg>;
}

type Item = [href: string, tr: string, en: string, icon: typeof Robot, perm?: string, badge?: "approvals" | "alerts" | "human"];
const NAV: Item[][] = [
  [["/", "Genel bakış", "Overview", SquaresFour], ["/approvals", "Onaylar", "Approvals", HandPalm, undefined, "approvals"], ["/conversations", "Konuşmalar", "Conversations", ChatsCircle, "conversations:read", "human"]],
  [["/agents", "Agent'lar", "Agents", Robot], ["/workflows", "Workflow'lar", "Workflows", FlowArrow], ["/channels", "Kanallar", "Channels", Broadcast], ["/knowledge", "Bilgi ve hafıza", "Knowledge and memory", Books], ["/tools", "Tool'lar", "Tools", Wrench], ["/evaluations", "Değerlendirme", "Evaluations", CheckCircle]],
  [["/traces", "Trace'ler", "Traces", Path, "traces:read"], ["/observability", "Metrikler", "Metrics", ChartLineUp], ["/alerts", "Alarmlar", "Alerts", WarningCircle, undefined, "alerts"], ["/models", "Modeller", "Models", Brain], ["/infrastructure", "Altyapı", "Infrastructure", HardDrives]],
  [["/projects", "Projeler", "Projects", Buildings], ["/users", "Kullanıcılar ve roller", "Users and roles", UsersThree, "users:manage"], ["/governance", "Politikalar", "Policies", ShieldCheck], ["/audit", "Denetim kaydı", "Audit log", Scroll, "audit:read"], ["/settings", "Ayarlar", "Settings", GearSix]],
];

function Palette({ open, close }: { open: boolean; close: () => void }) {
  const { t, lang, project, setProject, projects } = useApp(), router = useRouter();
  const ref = useRef<HTMLDialogElement>(null), [q, setQ] = useState(""), [i, setI] = useState(0);
  const { data: agents } = useApi(open && project ? `/agents?project_id=${project.id}&page_size=100` : null), { data: flows } = useApi(open && project ? `/workflows?project_id=${project.id}` : null);
  useEffect(() => { const d = ref.current; if (open && !d?.open) { d?.showModal(); setQ(""); setI(0); } if (!open && d?.open) d.close(); }, [open]);
  const all: [string, string, typeof Robot, () => void][] = [
    ...(agents?.items ?? []).map((a: any) => [a.name, "Agent", Robot, () => router.push(`/agents/${a.id}`)] as any),
    ...(flows?.items ?? []).map((w: any) => [w.name, "Workflow", FlowArrow, () => router.push(`/workflows/${w.id}`)] as any),
    ...NAV.flat().map(([h, tr, en, I]) => [lang === "tr" ? tr : en, t("Sayfa", "Page"), I, () => router.push(h)] as any),
    ...projects.filter((p) => p.id !== project?.id).map((p) => [p.name, t("Projeye geç", "Switch project"), Buildings, () => setProject(p.id)] as any),
  ];
  const fold = (s: string) => s.toLocaleLowerCase("tr"), hits = all.filter(([n]) => fold(n).includes(fold(q))).slice(0, 12);
  const go = (n: number) => { hits[n]?.[3](); close(); };
  return (
    <dialog ref={ref} onClose={close} onClick={(e) => e.target === ref.current && close()} style={{ marginTop: "12vh" }} aria-label={t("Ara", "Search")}>
      {open && <div><input autoFocus className="input" style={{ border: 0, minHeight: 56, padding: "0 20px", fontSize: 16, outline: 0, background: "none" }} placeholder={t("Agent, workflow veya sayfa ara", "Search agents, workflows or pages")} value={q}
        onChange={(e) => { setQ(e.target.value); setI(0); }} onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); setI(Math.min(i + 1, hits.length - 1)); } if (e.key === "ArrowUp") { e.preventDefault(); setI(Math.max(i - 1, 0)); } if (e.key === "Enter") { e.preventDefault(); go(i); } }} />
        <div style={{ borderTop: "1px solid var(--line)", padding: 8, maxHeight: "50vh", overflow: "auto" }}>{hits.map(([n, k, I], x) => <button key={n + k} type="button" onClick={() => go(x)} onMouseEnter={() => setI(x)} className="row" style={{ width: "100%", border: 0, padding: "9px 12px", borderRadius: 5, background: x === i ? "var(--raised)" : "none", textAlign: "left" }}><I size={18} aria-hidden /><span className="grow truncate">{n}</span><span className="faint small">{k}</span></button>)}{!hits.length && <p className="muted" style={{ padding: 14 }}>{t("Eşleşme yok.", "No matches.")}</p>}</div></div>}
    </dialog>
  );
}

function Frame({ children }: { children: ReactNode }) {
  const { t, lang, me, project, projects, setProject, can, toasts, ready, setLang, setTheme, theme } = useApp(), f = useFormat();
  const path = usePathname(), router = useRouter();
  const [nav, setNav] = useState(false), [find, setFind] = useState(false), [user, setUser] = useState(false), [bell, setBell] = useState(false);
  const { data: m } = useApi(project ? `/metrics/overview?project_id=${project.id}&range=24h` : null, { refreshInterval: 10_000 });
  const { data: notes } = useApi(project ? `/notifications?project_id=${project.id}` : null, { refreshInterval: 15_000 });
  useEffect(() => { setNav(false); setUser(false); setBell(false); }, [path]);
  useEffect(() => { const k = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key === "k") { e.preventDefault(); setFind(true); } if (e.key === "Escape") { setBell(false); setUser(false); setNav(false); } }; addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, []);
  const counts = { approvals: m?.counts.pending_approvals, alerts: m?.counts.alerts, human: m?.counts.waiting_human } as Record<string, number>;
  const initials = me?.name.split(/\s+/).map((x) => x[0]).slice(0, 2).join("").toLocaleUpperCase("tr");
  return (
    <div className="shell">
      {nav && <button className="scrim" aria-label={t("Menüyü kapat", "Close menu")} onClick={() => setNav(false)} />}
      <aside className={`rail ${nav ? "open" : ""}`}>
        <Link href="/" className="brand"><Mark />AILON</Link>
        <nav className="nav" aria-label={t("Ana menü", "Main menu")}>{NAV.map((g, i) => <section key={i}>{g.filter(([, , , , p]) => !p || can(p)).map(([h, tr, en, I, , b]) => <Link key={h} href={h} aria-current={(h === "/" ? path === "/" : path.startsWith(h)) ? "page" : undefined}><I aria-hidden weight={path === h ? "fill" : "regular"} />{lang === "tr" ? tr : en}{b && counts[b] > 0 && <span className={`badge ${b === "alerts" ? "bad" : ""}`}>{counts[b]}</span>}</Link>)}</section>)}</nav>
        <footer style={{ position: "relative" }}>
          {user && <div className="menu" style={{ bottom: 62, left: 12, right: 12 }}><button onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? t("Açık temaya geç", "Use light theme") : t("Koyu temaya geç", "Use dark theme")}</button><button onClick={() => setLang(lang === "tr" ? "en" : "tr")}>{lang === "tr" ? "Switch to English" : "Türkçeye geç"}</button><button onClick={() => api("POST", "/auth/logout").finally(() => (window.location.href = "/login"))}><SignOut size={17} aria-hidden />{t("Oturumu kapat", "Sign out")}</button></div>}
          <button className="who" aria-expanded={user} onClick={() => setUser(!user)}><span className="avatar">{initials}</span><span className="grow"><span className="truncate" style={{ display: "block", fontWeight: 600 }}>{me?.name ?? "…"}</span><span className="faint small truncate" style={{ display: "block" }}>{roleName(me?.roles[0], lang)}</span></span></button>
        </footer>
      </aside>
      <div className="main">
        <header className="top">
          <button className="btn quiet icon burger" aria-label={t("Menü", "Menu")} onClick={() => setNav(true)}><List size={20} /></button>
          {projects.length > 0 && <select className="select inline" style={{ maxWidth: 220, fontWeight: 600 }} aria-label={t("Proje", "Project")} value={project?.id ?? ""} onChange={(e) => { setProject(e.target.value); if (/^\/(agents|workflows|traces)\/./.test(path)) router.push("/" + path.split("/")[1]); }}>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}
          <button className="btn search quiet" style={{ justifyContent: "flex-start", borderColor: "var(--line)", fontWeight: 450 }} onClick={() => setFind(true)}><MagnifyingGlass size={16} aria-hidden /><span className="grow" style={{ textAlign: "left" }}>{t("Ara", "Search")}</span><span className="faint small">Ctrl K</span></button>
          <span className="grow" />
          <button className="btn quiet icon burger" aria-label={t("Ara", "Search")} onClick={() => setFind(true)}><MagnifyingGlass size={19} /></button>
          <div style={{ position: "relative" }}><button className="btn quiet icon" aria-label={t(`Bildirimler, ${notes?.unread ?? 0} okunmamış`, `Notifications, ${notes?.unread ?? 0} unread`)} aria-expanded={bell} onClick={() => { setBell(!bell); if (!bell && notes?.unread && project) api("POST", `/notifications/read?project_id=${project.id}`).then(() => refresh("/notifications")); }}><Bell size={19} weight={notes?.unread ? "fill" : "regular"} color={notes?.unread ? "var(--human)" : undefined} /></button>
            {bell && <div className="menu" style={{ right: 0, top: 44, width: "min(360px, calc(100vw - 28px))", maxHeight: 440, overflow: "auto" }}>{notes?.items.length ? notes.items.map((n: any) => <Link key={n.id} href={n.type === "alert" ? "/alerts" : "/approvals"} style={{ alignItems: "flex-start" }}>{n.type === "alert" ? <WarningCircle size={18} color="var(--bad)" /> : <HandPalm size={18} color="var(--human)" />}<span className="grow"><span style={{ display: "block", fontWeight: 560 }}>{n.title}</span><span className="faint small">{f.ago(n.created_at)}</span></span></Link>) : <p className="muted" style={{ padding: 14 }}>{t("Bildirim yok.", "No notifications.")}</p>}</div>}</div>
        </header>
        {ready ? children : <div className="page" aria-busy="true"><div className="skeleton" style={{ height: 34, width: 280 }} /><div className="skeleton" style={{ height: 220 }} /></div>}
      </div>
      <Palette open={find} close={() => setFind(false)} />
      <div className="toasts" role="status" aria-live="polite">{toasts.map((x) => <div key={x.id} className={`toast ${x.bad ? "bad" : ""}`}>{x.text}</div>)}</div>
    </div>
  );
}
export const Console = ({ children }: { children: ReactNode }) => <Prefs><Frame>{children}</Frame></Prefs>;
