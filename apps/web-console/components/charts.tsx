"use client";
import { useEffect, useRef, useState } from "react";
import { useApp, useFormat } from "@/lib/app";

export type Seg = { k: string; d: number; s: string };
/** Çalışma şeridi: bir run'ın zamanını nerede geçirdiği. İnsan beklemesi süreyle ölçeklenmez, taranmış blok olarak görünür. */
export function Strip({ segs, waiting, title }: { segs?: Seg[] | null; waiting?: boolean; title?: string }) {
  const { t } = useApp(), f = useFormat();
  const names: Record<string, string> = { llm: t("Model", "Model"), tool: "Tool", memory: t("Hafıza", "Memory"), rag: t("Bilgi", "Knowledge"), queue: t("Kuyruk", "Queue") };
  if (!segs?.length) return <div className="strip" aria-hidden />;
  const label = title ?? segs.map((s) => `${names[s.k] ?? s.k} ${f.ms(s.d)}`).join(", ");
  return <div className="strip" role="img" aria-label={label} title={label}>{segs.map((s, i) => <i key={i} className={s.s === "error" ? "k-err" : `k-${s.k}`} style={{ flexGrow: Math.max(s.d, 4), flexBasis: 0 }} />)}{waiting && <i className="k-human" style={{ width: 34 }} />}</div>;
}
export function StripLegend() {
  const { t } = useApp();
  return <div className="legend">{[["k-llm", t("Model", "Model")], ["k-tool", "Tool"], ["k-rag", t("Bilgi ve hafıza", "Knowledge and memory")], ["k-human", t("İnsan bekliyor", "Waiting for a person")], ["k-err", t("Hata", "Error")]].map(([c, l]) => <span key={c}><i className={c} />{l}</span>)}</div>;
}

const nice = (m: number, whole: boolean) => { if (whole && m <= 4) return 4; const p = 10 ** Math.floor(Math.log10(m)); return [1, 1.2, 1.6, 2, 3, 4, 5, 6, 8, 10].map((x) => x * p).find((x) => x >= m)!; };
export type Series = { key: string; label: string; color: string };
/** Yığılmış sütun grafiği; her sütun klavyeyle de gezilebilir, tablo görünümü ayrıca vardır. */
export function Columns({ data, series, format, height = 210, range }: { data: any[]; series: Series[]; format?: (n: number) => string; height?: number; range: string }) {
  const { t, lang } = useApp(), box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(720), [hover, setHover] = useState<number | null>(null), [table, setTable] = useState(false);
  useEffect(() => { const o = new ResizeObserver(([e]) => setW(e.contentRect.width)); if (box.current) o.observe(box.current); return () => o.disconnect(); }, []);
  const fmt = format ?? ((n: number) => n.toLocaleString(lang)), L = 40, B = 24, H = height - B, top = 8;
  const max = nice(Math.max(...data.map((d) => series.reduce((a, s) => a + Number(d[s.key]), 0)), format ? 1e-6 : 1), !format), step = (w - L) / data.length, bw = Math.min(26, Math.max(3, step - 4));
  const label = (d: string) => new Date(d).toLocaleString(lang === "tr" ? "tr-TR" : "en-GB", range === "24h" ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short" }), every = Math.max(1, Math.ceil(data.length / Math.max(3, Math.floor((w - L) / 74)))), y = (v: number) => top + (H - top) * (1 - v / max);
  return (
    <div className="stack tight">
      <div className="row between wrap"><div className="legend">{series.length > 1 && series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}</div><button type="button" className="btn quiet small" onClick={() => setTable(!table)}>{table ? t("Grafiği göster", "Show chart") : t("Tabloyu göster", "Show table")}</button></div>
      {table ? <div className="scroll" style={{ maxHeight: height + 20 }}><table className="table"><thead><tr><th>{t("Zaman", "Time")}</th>{series.map((s) => <th key={s.key} className="num">{s.label}</th>)}</tr></thead><tbody>{data.map((d) => <tr key={d.t}><td>{label(d.t)}</td>{series.map((s) => <td key={s.key} className="num">{fmt(Number(d[s.key]))}</td>)}</tr>)}</tbody></table></div>
        : <div className="chart" ref={box} onMouseLeave={() => setHover(null)}>
          <svg height={height} viewBox={`0 0 ${w} ${height}`} role="img" aria-label={series.map((s) => s.label).join(", ")}>
            {[0, .5, 1].map((g) => <g key={g}><line className="grid" x1={L} x2={w} y1={y(max * g)} y2={y(max * g)} /><text x={L - 8} y={y(max * g) + 4} textAnchor="end">{fmt(max * g)}</text></g>)}
            {data.map((d, i) => { let base = 0; const x = L + i * step + (step - bw) / 2; return (
              <g key={d.t}><rect className="hit" x={L + i * step} y={top} width={step} height={H - top} onMouseEnter={() => setHover(i)} />
                {series.map((s, j) => { const v = Number(d[s.key]); if (!v) return null; const y1 = y(base + v), h = y(base) - y1; base += v; const isTop = series.slice(j + 1).every((z) => !Number(d[z.key])), r = isTop ? Math.min(3, bw / 2, h) : 0, hh = Math.max(1.5, h - (j && h > 4 ? 2 : 0));
                  return <path key={s.key} pointerEvents="none" fill={s.color} d={`M${x},${y1 + hh}V${y1 + r}q0,${-r} ${r},${-r}H${x + bw - r}q${r},0 ${r},${r}V${y1 + hh}Z`} />; })}
                {i % every === 0 && <text x={x + bw / 2} y={height - 6} textAnchor="middle">{label(d.t)}</text>}</g>); })}
          </svg>
          {hover !== null && <div className="tip" style={{ left: Math.min(w - 80, Math.max(L + 70, L + (hover + .5) * step)), top: Math.max(56, y(series.reduce((a, s) => a + Number(data[hover][s.key]), 0)) - 6) }}><b>{label(data[hover].t)}</b>{series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}: {fmt(Number(data[hover][s.key]))}</span>)}</div>}
        </div>}
    </div>
  );
}

export function Bars({ items, color = "var(--s-model)", format }: { items: { label: string; value: number; note?: string }[]; color?: string; format?: (n: number) => string }) {
  const { lang } = useApp(), max = Math.max(...items.map((i) => i.value), 1);
  return <ul className="bars">{items.map((i) => <li key={i.label}><div className="row between"><span className="truncate">{i.label}</span><span className="row" style={{ gap: 12 }}>{i.note && <span className="faint small">{i.note}</span>}<b style={{ fontWeight: 600 }}>{format ? format(i.value) : i.value.toLocaleString(lang)}</b></span></div><div className="track"><i style={{ width: `${Math.max(1, (i.value / max) * 100)}%`, background: color }} /></div></li>)}</ul>;
}
