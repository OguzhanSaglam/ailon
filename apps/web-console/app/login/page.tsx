"use client";
import { useEffect, useState } from "react";
import { Strip, type Seg } from "@/components/charts";
import { Mark } from "@/components/shell";
import { Field, Note } from "@/components/ui";
import { api, ApiError, get } from "@/lib/api";
import { Prefs, useApp } from "@/lib/app";

const S = (x: string): Seg[] => x.split(" ").map((p) => ({ k: ({ m: "llm", t: "tool", b: "rag" } as any)[p[0]], d: Number(p.slice(1)), s: "ok" }));
const ART: [Seg[], boolean, number][] = [[S("m300 b90 m260 t60 m420"), true, 82], [S("m420 b120 m640"), false, 61], [S("b80 m380 t210 m300 t90 m260"), false, 94], [S("m260 t140 m520"), true, 70], [S("m700"), false, 38], [S("b110 m340 t70 m480"), false, 77], [S("m280 t320 m300 t120 m360"), true, 100]];

function Form() {
  const { t, lang, setLang } = useApp();
  const [v, setV] = useState({ email: "", password: "", organization: "" }), [err, setErr] = useState<ApiError | null>(null), [busy, setBusy] = useState(false), [sso, setSso] = useState(false);
  useEffect(() => { get("/auth/options").then((o) => setSso(o.sso)).catch(() => {}); }, []);
  const orgs: string[] | undefined = err?.details?.organizations;
  return (
    <main className="login">
      <div className="form">
        <div className="brand" style={{ padding: 0 }}><Mark />AILON</div>
        <div className="stack tight"><h1>{t("Oturum aç", "Sign in")}</h1><p className="muted">{t("Kurum hesabınızla devam edin.", "Continue with your organization account.")}</p></div>
        <form className="stack" onSubmit={async (e) => { e.preventDefault(); setBusy(true); setErr(null); try { await api("POST", "/auth/login", { ...v, organization: v.organization || null }); window.location.href = "/"; } catch (x) { setErr(x as ApiError); setBusy(false); } }}>
          {sso && <a className="btn primary" href="/api/v1/auth/sso">{t("Kurumsal hesapla giriş (SSO)", "Sign in with SSO")}</a>}
          <Field label={t("E-posta", "Email")}><input className="input" type="email" autoComplete="username" required value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} /></Field>
          <Field label={t("Parola", "Password")}><input className="input" type="password" autoComplete="current-password" required value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} /></Field>
          {orgs && <Field label={t("Kurum", "Organization")}><select className="select" value={v.organization} onChange={(e) => setV({ ...v, organization: e.target.value })}><option value="">{t("Seçin", "Choose")}</option>{orgs.map((o) => <option key={o}>{o}</option>)}</select></Field>}
          {err && <Note tone="bad">{err.message}</Note>}
          <button className={`btn ${sso ? "" : "primary"}`} style={{ minHeight: 44 }} disabled={busy}>{busy ? t("Açılıyor", "Signing in") : t("Oturum aç", "Sign in")}</button>
        </form>
        <button className="btn quiet small" style={{ justifySelf: "start" }} onClick={() => setLang(lang === "tr" ? "en" : "tr")}>{lang === "tr" ? "English" : "Türkçe"}</button>
      </div>
      <div className="art"><p className="lede">{t("Agent'larınız kendi altyapınızda çalışsın, kritik kararı insan versin.", "Run agents on your own infrastructure. Keep people in charge of critical decisions.")}</p>
        <div className="strips" aria-hidden>{ART.map(([s, w, p], i) => <div key={i} style={{ width: `${p}%` }}><Strip segs={s} waiting={w} title=" " /></div>)}</div></div>
    </main>
  );
}
export default function Page() { return <Prefs session={false}><Form /></Prefs>; }
