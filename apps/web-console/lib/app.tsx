"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { refresh, useApi } from "./api";

export type Lang = "tr" | "en";
export type Me = { id: string; name: string; email: string; roles: string[]; permissions: string[]; project_permissions: Record<string, string[]>; organization: { id: string; name: string; slug: string; settings: any } };
export type Project = { id: string; name: string; slug: string; description?: string; status: string; settings: any; agents: number; workflows: number; runs_7d: number };
type Toast = { id: number; text: string; bad?: boolean };
type Ctx = {
  lang: Lang; setLang: (l: Lang) => void; t: (tr: string, en: string) => string; theme: "dark" | "light"; setTheme: (t: "dark" | "light") => void;
  me?: Me; projects: Project[]; project?: Project; setProject: (id: string) => void; can: (perm: string) => boolean; toast: (text: string, bad?: boolean) => void; toasts: Toast[]; ready: boolean;
};
const C = createContext<Ctx>(null as never);
export const useApp = () => useContext(C);
const read = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const write = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* özel pencerede kapalı olabilir */ } };

export function Prefs({ children, session = true }: { children: ReactNode; session?: boolean }) {
  const [lang, setL] = useState<Lang>("tr");
  const [theme, setT] = useState<"dark" | "light">("dark");
  const [pid, setPid] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const { data: me } = useApi<Me>(session ? "/auth/me" : null);
  const { data: ps } = useApi<{ items: Project[] }>(session ? "/projects" : null);
  useEffect(() => {
    setL(read("ailon.lang") === "en" || (!read("ailon.lang") && !navigator.language.startsWith("tr")) ? "en" : "tr");
    if (read("ailon.theme") === "light") setT("light");
    setPid(read("ailon.project"));
  }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; document.documentElement.lang = lang; }, [theme, lang]);
  const projects = useMemo(() => (ps?.items ?? []).filter((p) => p.status === "active"), [ps]);
  const project = projects.find((p) => p.id === pid) ?? projects.toSorted((a, b) => b.agents - a.agents)[0];
  const toast = useCallback((text: string, bad?: boolean) => {
    const id = Date.now() + Math.random();
    setToasts((x) => [...x.slice(-2), { id, text, bad }]);
    setTimeout(() => setToasts((x) => x.filter((y) => y.id !== id)), bad ? 7000 : 3500);
  }, []);
  const value: Ctx = {
    lang, setLang: (l) => { setL(l); write("ailon.lang", l); document.documentElement.lang = l; refresh("/agent-templates"); }, t: (tr, en) => (lang === "tr" ? tr : en), theme, setTheme: (x) => { setT(x); write("ailon.theme", x); },
    me, projects, project, setProject: (id) => { setPid(id); write("ailon.project", id); }, toast, toasts, ready: !session || (!!me && !!ps),
    can: (perm) => !!me && (me.permissions.includes(perm) || (!!project && !!me.project_permissions[project.id]?.includes(perm))),
  };
  return <C.Provider value={value}>{children}</C.Provider>;
}

const ROLES: Record<string, string> = { "Platform Administrator": "Platform yöneticisi", "Organization Owner": "Kurum sahibi", "Organization Admin": "Kurum yöneticisi", "Project Manager": "Proje yöneticisi", "Agent Developer": "Agent geliştirici", "Agent Operator": "Agent operatörü", "Support Agent": "Destek temsilcisi", Auditor: "Denetçi", Viewer: "İzleyici" };
export const roleName = (r: string | undefined, lang: Lang) => (lang === "tr" ? ROLES[r ?? ""] ?? r : r) ?? "";

export function useFormat() {
  const { lang } = useApp();
  return useMemo(() => {
    const loc = lang === "tr" ? "tr-TR" : "en-GB";
    const n = new Intl.NumberFormat(loc), c = new Intl.NumberFormat(loc, { notation: "compact", maximumFractionDigits: 1 });
    const unit = (x: number, d: number) => new Intl.NumberFormat(loc, { minimumFractionDigits: d, maximumFractionDigits: d }).format(x);
    return {
      num: (x?: number | null) => (x == null ? "–" : n.format(x)), compact: (x?: number | null) => (x == null ? "–" : c.format(x).replace(/\sB$/, " bin").replace(/\sMn$/, " mn")),
      ms: (x?: number | null) => (x == null ? "–" : x < 1000 ? `${n.format(Math.round(x))} ms` : x < 60_000 ? `${unit(x / 1000, 1)} ${lang === "tr" ? "sn" : "s"}` : `${n.format(Math.round(x / 60_000))} ${lang === "tr" ? "dk" : "min"}`),
      usd: (x?: number | null) => (x == null ? "–" : `$${unit(x, x < 1 ? 4 : 2)}`), pct: (x?: number | null) => (x == null || Number.isNaN(x) ? "–" : lang === "tr" ? `%${unit(x * 100, x >= 1 || x === 0 ? 0 : 1)}` : `${unit(x * 100, x >= 1 || x === 0 ? 0 : 1)}%`),
      time: (d?: string | null) => (d ? new Date(d).toLocaleTimeString(loc, { hour: "2-digit", minute: "2-digit" }) : "–"),
      date: (d?: string | null) => (d ? new Date(d).toLocaleString(loc, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–"),
      ago: (d?: string | null) => {
        if (!d) return "–";
        const s = (Date.now() - new Date(d).getTime()) / 1000, r = new Intl.RelativeTimeFormat(loc, { numeric: "auto", style: "short" });
        return s < 60 ? (lang === "tr" ? "az önce" : "just now") : s < 3600 ? r.format(-Math.floor(s / 60), "minute") : s < 86400 ? r.format(-Math.floor(s / 3600), "hour") : r.format(-Math.floor(s / 86400), "day");
      },
      bytes: (b?: number | null) => (b == null ? "–" : b < 1024 ? `${b} B` : b < 1048576 ? `${unit(b / 1024, 0)} KB` : b < 1073741824 ? `${unit(b / 1048576, 1)} MB` : `${unit(b / 1073741824, 1)} GB`),
    };
  }, [lang]);
}
