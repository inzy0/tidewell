// Small single-series charts for Intelligence v2. One axis each, 2px lines, an end dot,
// a crosshair or per-mark tooltip, values in text tokens (never the series colour).
import { useMemo, useRef, useState } from "react";
import type { Point } from "../api/types";

const INK = "#121314", WASH = "rgba(18,19,20,0.08)", GRID = "rgba(18,19,20,0.1)", MUTED = "#6C6E70";

function useHover(n: number, w: number) {
  const [i, setI] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  const onMove = (e: React.PointerEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * w;
    setI(Math.max(0, Math.min(n - 1, Math.round((x / w) * (n - 1)))));
  };
  return { i, ref, onMove, onLeave: () => setI(null) };
}

const fmtDate = (d: string) => new Date(d + "T12:00:00").toLocaleDateString([], { day: "numeric", month: "short" });

/** A line with a soft wash, an optional reference band, crosshair tooltip. */
export function LineChart({ data, unit, dp = 1, band, height = 120, label }: {
  data: Point[]; unit: string; dp?: number; band?: [number, number]; height?: number; label: string;
}) {
  const W = 600, H = height, P = 6;
  const { i, ref, onMove, onLeave } = useHover(data.length, W);
  const [lo, hi] = useMemo(() => {
    const v = data.map((d) => d.value).concat(band ?? []);
    const a = Math.min(...v), b = Math.max(...v), pad = (b - a) * 0.12 || 1;
    return [a - pad, b + pad];
  }, [data, band]);
  if (data.length < 2) return <p className="sub">Not enough days yet.</p>;
  const x = (k: number) => (k / (data.length - 1)) * W;
  const y = (v: number) => P + (1 - (v - lo) / (hi - lo)) * (H - 2 * P);
  const path = data.map((d, k) => `${k ? "L" : "M"}${x(k).toFixed(1)},${y(d.value).toFixed(1)}`).join("");
  const last = data[data.length - 1];
  return (
    <div className="chart" role="img" aria-label={`${label}: ${data.length} days, latest ${last.value.toFixed(dp)} ${unit}`}>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" onPointerMove={onMove} onPointerLeave={onLeave}>
        {band && <rect x={0} width={W} y={y(band[1])} height={Math.max(0, y(band[0]) - y(band[1]))} fill={WASH} />}
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} stroke={GRID} vectorEffect="non-scaling-stroke" />
        <path d={`${path}L${W},${H}L0,${H}Z`} fill={WASH} />
        <path d={path} fill="none" stroke={INK} strokeWidth={2} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
        {i !== null && <line x1={x(i)} x2={x(i)} y1={0} y2={H} stroke="rgba(18,19,20,0.35)" vectorEffect="non-scaling-stroke" />}
      </svg>
      <span className="end-dot" style={{ left: "100%", top: `${(y(last.value) / H) * 100}%` }} />
      {i !== null && (
        <span className="tip" style={{ left: `${(x(i) / W) * 100}%` }}>
          {fmtDate(data[i].date)}: <b>{data[i].value.toFixed(dp)}</b> {unit}
        </span>
      )}
      <div className="axis"><span>{fmtDate(data[0].date)}</span><span>{fmtDate(last.date)}</span></div>
    </div>
  );
}

/** Daily bars, 4px rounded tops anchored to the baseline, 2px gaps, per-bar tooltip. */
export function BarChart({ data, unit, label, height = 120 }: { data: Point[]; unit: string; label: string; height?: number }) {
  const W = 600, H = height;
  const { i, ref, onMove, onLeave } = useHover(data.length, W);
  if (!data.length) return <p className="sub">No days yet.</p>;
  const max = Math.max(...data.map((d) => d.value), 1);
  const bw = W / data.length;
  return (
    <div className="chart" role="img" aria-label={`${label}: ${data.length} days`}>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" onPointerMove={onMove} onPointerLeave={onLeave}>
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} stroke={GRID} vectorEffect="non-scaling-stroke" />
        {data.map((d, k) => {
          const h = (d.value / max) * (H - 6);
          return d.value > 0 ? <rect key={d.date} x={k * bw + 1} width={Math.max(1, bw - 2)} y={H - h} height={h} rx={Math.min(4, bw / 3)}
            fill={INK} opacity={i === null || i === k ? 1 : 0.35} /> : null;
        })}
      </svg>
      {i !== null && (
        <span className="tip" style={{ left: `${((i + 0.5) * bw / W) * 100}%` }}>
          {fmtDate(data[i].date)}: <b>{data[i].value.toFixed(0)}</b> {unit}
        </span>
      )}
      <div className="axis"><span>{fmtDate(data[0].date)}</span><span>{fmtDate(data[data.length - 1].date)}</span></div>
    </div>
  );
}

/** Scatter of a tested pair, ≥8px markers with a 2px surface ring, per-point tooltip. */
export function Scatter({ points, xLabel, yLabel }: { points: [number, number][]; xLabel: string; yLabel: string }) {
  const W = 420, H = 280, P = 44, B = 40;
  const [hi, setHi] = useState<number | null>(null);
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const sx = (v: number) => P + 8 + ((v - x0) / (x1 - x0 || 1)) * (W - P - 16);
  const sy = (v: number) => 22 + (1 - (v - y0) / (y1 - y0 || 1)) * (H - B - 30);
  const f = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2));
  return (
    <figure className="scatter">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${yLabel} against ${xLabel}, ${points.length} days`}>
        <line x1={P} x2={W} y1={H - B} y2={H - B} stroke={GRID} />
        <line x1={P} x2={P} y1={16} y2={H - B} stroke={GRID} />
        {points.map((p, k) => (
          <circle key={k} cx={sx(p[0])} cy={sy(p[1])} r={hi === k ? 6 : 4.5} fill={INK} stroke="#FFFFFF" strokeWidth={2}
            onPointerEnter={() => setHi(k)} onPointerLeave={() => setHi(null)}>
            <title>{`${xLabel} ${f(p[0])}, ${yLabel} ${f(p[1])}`}</title>
          </circle>
        ))}
        <text x={(P + W) / 2} y={H - 4} textAnchor="middle" fontSize="11" fill={MUTED}>{xLabel} →</text>
        <text x={0} y={10} fontSize="11" fill={MUTED}>↑ {yLabel}</text>
        <text x={sx(x0)} y={H - B + 14} textAnchor="start" fontSize="10" fill={MUTED}>{f(x0)}</text>
        <text x={sx(x1)} y={H - B + 14} textAnchor="end" fontSize="10" fill={MUTED}>{f(x1)}</text>
        <text x={P - 6} y={sy(y0) + 3} textAnchor="end" fontSize="10" fill={MUTED}>{f(y0)}</text>
        <text x={P - 6} y={sy(y1) + 3} textAnchor="end" fontSize="10" fill={MUTED}>{f(y1)}</text>
      </svg>
      {hi !== null && <figcaption className="sub">{xLabel} {f(points[hi][0])} · {yLabel} {f(points[hi][1])}</figcaption>}
    </figure>
  );
}

/** A z-score on a −3…+3 track with the alert band marked. */
export function ZBar({ z, alert }: { z: number | null; alert: number }) {
  if (z == null) return <span className="sub">no baseline</span>;
  const pos = (v: number) => `${((Math.max(-3, Math.min(3, v)) + 3) / 6) * 100}%`;
  return (
    <span className="zbar" role="img" aria-label={`z ${z.toFixed(1)}`}>
      <i className="band" style={{ left: pos(-alert), right: `calc(100% - ${pos(alert)})` }} />
      <i className="mid" />
      <i className={`mark ${Math.abs(z) >= alert ? "out" : ""}`} style={{ left: pos(z) }} />
    </span>
  );
}

/** ρ with its 95% CI on a −1…+1 track. */
export function CiBar({ rho, ci }: { rho: number; ci: [number, number] }) {
  const pos = (v: number) => ((v + 1) / 2) * 100;
  return (
    <span className="cibar" role="img" aria-label={`rho ${rho.toFixed(2)}, 95% CI ${ci[0].toFixed(2)} to ${ci[1].toFixed(2)}`}>
      <i className="mid" />
      <i className="ci" style={{ left: `${pos(ci[0])}%`, width: `${pos(ci[1]) - pos(ci[0])}%` }} />
      <i className="pt" style={{ left: `${pos(rho)}%` }} />
    </span>
  );
}
