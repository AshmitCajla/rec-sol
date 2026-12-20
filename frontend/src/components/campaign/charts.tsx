"use client";

/**
 * Small, dependency-free charts for the campaign dashboard. The app renders in dark mode, so marks use the dark
 * steps of the reference palette (validated against a dark surface). Every chart has a hover tooltip and a table
 * view, text stays in text colours, and empty/small samples say so instead of drawing misleading shapes.
 */
import { useState } from "react";

export const SERIES = { blue: "#338ced", orange: "#e76624", aqua: "#00a888", neutral: "#6b7280" };
// Sequential (one hue, light -> dark on a dark surface means dim -> bright).
const SEQ = ["#1c3a5e", "#1f4f84", "#2463a9", "#2d78cb", "#338ced"];

function Empty({ text }: { text: string }) {
  return <p className="py-8 text-center text-sm text-muted-foreground">{text}</p>;
}

function TableToggle({ open, onClick }: { open: boolean; onClick: () => void }) {
  return (
    <button onClick={onClick} className="text-xs text-muted-foreground hover:text-foreground underline-offset-2 hover:underline">
      {open ? "Show chart" : "Show table"}
    </button>
  );
}

export function ChartCard({ title, subtitle, children, table, note }: {
  title: string; subtitle?: string; children: React.ReactNode; table?: React.ReactNode; note?: string;
}) {
  const [showTable, setShowTable] = useState(false);
  return (
    <section className="rounded-xl border bg-card p-5 flex flex-col">
      <header className="flex items-start justify-between gap-3 mb-4">
        <div>
          <h3 className="font-medium text-sm">{title}</h3>
          {subtitle && <p className="text-xs text-muted-foreground mt-0.5">{subtitle}</p>}
        </div>
        {table && <TableToggle open={showTable} onClick={() => setShowTable(!showTable)} />}
      </header>
      <div className="flex-1">{showTable && table ? table : children}</div>
      {note && <p className="mt-3 text-xs text-amber-400/90">{note}</p>}
    </section>
  );
}

export function DataTable({ head, rows }: { head: string[]; rows: Array<Array<string | number | null>> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead><tr>{head.map((h) => <th key={h} className="text-left font-medium text-muted-foreground py-1.5 pr-3 border-b">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i} className="border-b border-border/40">{r.map((c, j) => <td key={j} className="py-1.5 pr-3 tabular-nums">{c ?? "—"}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

/** Horizontal bars, one series (magnitude). Value labels sit at the bar end in text colour. */
export function HBars({ data, max, format = (v) => String(v), color = SERIES.blue, emptyText = "No data yet." }: {
  data: Array<{ label: string; value: number | null; hint?: string }>; max?: number;
  format?: (v: number) => string; color?: string; emptyText?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const values = data.map((d) => d.value ?? 0);
  const top = max ?? Math.max(1, ...values);
  if (!data.length || values.every((v) => v === 0) && data.every((d) => d.value === null)) return <Empty text={emptyText} />;
  return (
    <ul className="space-y-2.5" role="list">
      {data.map((d, i) => {
        const pct = d.value ? Math.max(1.5, (d.value / top) * 100) : 0;
        return (
          <li key={d.label} className="relative" onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
            <div className="flex items-baseline justify-between text-xs mb-1">
              <span className="text-foreground/90">{d.label}</span>
              <span className="tabular-nums text-muted-foreground">{d.value === null ? "not assessed" : format(d.value)}</span>
            </div>
            <div className="h-2.5 rounded bg-muted/60" aria-hidden>
              <div className="h-2.5 rounded transition-[width] duration-500" style={{ width: `${pct}%`, background: color, opacity: hover === null || hover === i ? 1 : 0.55 }} />
            </div>
            {hover === i && d.hint && (
              <div role="tooltip" className="absolute right-0 -top-8 z-10 rounded-md border bg-popover px-2 py-1 text-xs shadow-lg">{d.hint}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Conversion funnel: each stage as a bar relative to the first, with the step conversion. */
export function Funnel({ steps }: { steps: Array<{ key: string; label: string; count: number }> }) {
  const first = steps[0]?.count || 0;
  if (!first) return <Empty text="No candidates yet. Import a candidate list to start." />;
  return (
    <ol className="space-y-2">
      {steps.map((s, i) => {
        const prev = i ? steps[i - 1].count : s.count;
        const conv = i && prev ? Math.round((s.count / prev) * 100) : null;
        return (
          <li key={s.key} className="grid grid-cols-[150px_1fr_80px] items-center gap-3 text-xs" title={`${s.label}: ${s.count}${conv !== null ? ` (${conv}% of previous step)` : ""}`}>
            <span className="text-foreground/90 truncate">{s.label}</span>
            <div className="h-5 rounded bg-muted/50" aria-hidden>
              <div className="h-5 rounded" style={{ width: `${s.count ? Math.max(1.5, (s.count / first) * 100) : 0}%`, background: SEQ[Math.min(SEQ.length - 1, SEQ.length - 1 - Math.floor(i / 2))] }} />
            </div>
            <span className="tabular-nums text-right"><span className="font-medium">{s.count}</span>{conv !== null && <span className="text-muted-foreground"> · {conv}%</span>}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** Vertical histogram (score distribution). */
export function Histogram({ bins }: { bins: Array<{ label: string; count: number }> }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...bins.map((b) => b.count));
  const total = bins.reduce((a, b) => a + b.count, 0);
  if (!total) return <Empty text="No evaluated interviews yet." />;
  return (
    <div className="flex items-end gap-2 h-40 pt-4" role="img" aria-label={bins.map((b) => `${b.label}: ${b.count}`).join(", ")}>
      {bins.map((b, i) => (
        <div key={b.label} className="flex-1 flex flex-col items-center gap-1 h-full justify-end relative"
          onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
          {hover === i && <div role="tooltip" className="absolute -top-2 z-10 rounded-md border bg-popover px-2 py-1 text-xs shadow-lg whitespace-nowrap">{b.count} candidate{b.count === 1 ? "" : "s"} scored {b.label}</div>}
          <span className="text-xs tabular-nums text-muted-foreground">{b.count}</span>
          <div className="w-full max-w-14 rounded-t" style={{ height: `${(b.count / max) * 100}%`, minHeight: b.count ? 4 : 0, background: SERIES.blue, opacity: hover === null || hover === i ? 1 : 0.55 }} />
          <span className="text-[11px] text-muted-foreground whitespace-nowrap">{b.label}</span>
        </div>
      ))}
    </div>
  );
}

/** Per competency: how many scored 2 or below / 3 / 4 or above (diverging: orange, neutral grey, blue). */
export function GapBars({ rows }: { rows: Array<{ label: string; gap: number; adequate: number; strong: number; not_assessed: number }> }) {
  const any = rows.some((r) => r.gap + r.adequate + r.strong > 0);
  if (!any) return <Empty text="No competency has been assessed yet." />;
  const parts: Array<[keyof typeof rows[number], string, string]> = [["gap", "Scored 1-2", SERIES.orange], ["adequate", "Scored 3", SERIES.neutral], ["strong", "Scored 4-5", SERIES.blue]];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
        {parts.map(([, label, color]) => <span key={label} className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: color }} />{label}</span>)}
      </div>
      {rows.map((r) => {
        const total = r.gap + r.adequate + r.strong;
        return (
          <div key={r.label} className="text-xs">
            <div className="flex justify-between mb-1"><span>{r.label}</span><span className="text-muted-foreground tabular-nums">{total} assessed{r.not_assessed ? ` · ${r.not_assessed} not` : ""}</span></div>
            <div className="flex h-3 gap-[2px] rounded overflow-hidden bg-muted/50">
              {total > 0 && parts.map(([k, label, color]) => {
                const v = r[k] as number;
                return v ? <div key={label} title={`${r.label}: ${v} ${label.toLowerCase()}`} style={{ width: `${(v / total) * 100}%`, background: color }} /> : null;
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Daily started / completed counts: two lines on one axis, crosshair tooltip, end labels. */
export function DailyLines({ points }: { points: Array<{ date: string; started: number; completed: number }> }) {
  const [hover, setHover] = useState<number | null>(null);
  if (!points.length) return <Empty text="No interviews started yet." />;
  if (points.length === 1) {
    const p = points[0];
    return <p className="py-6 text-sm text-center text-muted-foreground">{p.date}: {p.started} started, {p.completed} completed. More days are needed for a trend.</p>;
  }
  const W = 560, H = 160, L = 28, R = 74, T = 10, B = 22;
  const max = Math.max(1, ...points.flatMap((p) => [p.started, p.completed]));
  const x = (i: number) => L + (i / (points.length - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - v / max) * (H - T - B);
  const path = (k: "started" | "completed") => points.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p[k])}`).join(" ");
  const last = points[points.length - 1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img"
      aria-label={`Interviews per day, ${points[0].date} to ${last.date}`}
      onMouseLeave={() => setHover(null)}
      onMouseMove={(e) => {
        const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
        const px = ((e.clientX - r.left) / r.width) * W;
        setHover(Math.max(0, Math.min(points.length - 1, Math.round(((px - L) / (W - L - R)) * (points.length - 1)))));
      }}>
      {[0, 0.5, 1].map((f) => (
        <g key={f}><line x1={L} x2={W - R} y1={y(max * f)} y2={y(max * f)} stroke="currentColor" className="text-border" strokeWidth={1} />
          <text x={L - 6} y={y(max * f) + 3} textAnchor="end" className="fill-muted-foreground text-[10px]">{Math.round(max * f)}</text></g>
      ))}
      <path d={path("started")} fill="none" stroke={SERIES.blue} strokeWidth={2} strokeLinejoin="round" />
      <path d={path("completed")} fill="none" stroke={SERIES.orange} strokeWidth={2} strokeLinejoin="round" />
      <text x={x(points.length - 1) + 6} y={y(last.started) + 3} className="fill-foreground text-[11px]">Started</text>
      <text x={x(points.length - 1) + 6} y={y(last.completed) + (Math.abs(y(last.completed) - y(last.started)) < 12 ? 15 : 3)} className="fill-foreground text-[11px]">Completed</text>
      <text x={L} y={H - 4} className="fill-muted-foreground text-[10px]">{points[0].date}</text>
      <text x={W - R} y={H - 4} textAnchor="end" className="fill-muted-foreground text-[10px]">{last.date}</text>
      {hover !== null && (
        <g>
          <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="currentColor" className="text-muted-foreground" strokeDasharray="3 3" />
          {(["started", "completed"] as const).map((k) => (
            <circle key={k} cx={x(hover)} cy={y(points[hover][k])} r={4} fill={k === "started" ? SERIES.blue : SERIES.orange} stroke="#0a0a0a" strokeWidth={2} />
          ))}
          <g transform={`translate(${Math.min(x(hover) + 8, W - 150)},${T + 4})`}>
            <rect width={140} height={46} rx={6} className="fill-popover stroke-border" />
            <text x={8} y={15} className="fill-foreground text-[11px] font-medium">{points[hover].date}</text>
            <text x={8} y={29} className="fill-foreground text-[11px]">Started: {points[hover].started}</text>
            <text x={8} y={41} className="fill-foreground text-[11px]">Completed: {points[hover].completed}</text>
          </g>
        </g>
      )}
    </svg>
  );
}

/** Candidate x competency score grid (sequential blue; the number is printed in every cell). */
export function ScoreGrid({ competencies, rows }: { competencies: Array<{ key: string; label: string }>; rows: Array<{ id: string; name: string; score: number | null; scores: Record<string, number | null> }> }) {
  if (!rows.length) return <Empty text="Candidates appear here once they have been evaluated." />;
  return (
    <div className="overflow-x-auto">
      <table className="text-xs border-separate border-spacing-[2px]">
        <thead>
          <tr>
            <th className="text-left font-medium text-muted-foreground pr-3">Candidate</th>
            <th className="font-medium text-muted-foreground px-2">Overall</th>
            {competencies.map((c) => <th key={c.key} className="font-medium text-muted-foreground px-2 max-w-24 truncate" title={c.label}>{c.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="pr-3 whitespace-nowrap"><a href={`#cand-${r.id}`} className="hover:underline">{r.name}</a></td>
              <td className="px-2 text-center font-medium tabular-nums">{r.score?.toFixed(1) ?? "—"}</td>
              {competencies.map((c) => {
                const v = r.scores[c.key];
                return (
                  <td key={c.key} title={`${r.name} · ${c.label}: ${v ?? "not assessed"}`}
                    className="h-7 w-14 text-center rounded tabular-nums"
                    style={{ background: v ? SEQ[v - 1] : "transparent", border: v ? "none" : "1px dashed var(--border)", color: v && v >= 3 ? "#fff" : undefined }}>
                    {v ?? "—"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-[11px] text-muted-foreground">Darker = lower, brighter = higher (1-5). Dashed = not assessed (missing evidence, not a low score).</p>
    </div>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: React.ReactNode; hint?: string; tone?: "warn" | "muted" }) {
  return (
    <div className="rounded-xl border bg-card px-4 py-3" title={hint}>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={`mt-1 text-2xl font-semibold tabular-nums ${tone === "warn" ? "text-amber-400" : tone === "muted" ? "text-muted-foreground" : ""}`}>{value}</p>
      {hint && <p className="text-[11px] text-muted-foreground mt-0.5 line-clamp-2">{hint}</p>}
    </div>
  );
}
