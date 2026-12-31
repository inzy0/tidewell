// A single-series trend: 2px line, 10% wash, hairline baseline, ringed end dot, crosshair tooltip.
import { useId, useState } from "react";
import type { DayPoint, Metric } from "../api/types";
import { fmtValue } from "./metrics";

const W = 300, H = 72, PAD = 6;

export function Spark({ days, metric, unit, color = "#E9A23B" }: { days: DayPoint[]; metric: Metric; unit: string; color?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  if (days.length < 2) return <p className="small muted" style={{ marginTop: "0.6rem" }}>Not enough days yet to draw a trend.</p>;
  const vals = days.map((d) => d.value);
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const x = (i: number) => PAD + (i / (days.length - 1)) * (W - PAD * 2);
  const y = (v: number) => H - PAD - ((v - lo) / span) * (H - PAD * 2 - 6);
  const line = days.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d.value).toFixed(1)}`).join("");
  const area = `${line}L${x(days.length - 1)},${H}L${x(0)},${H}Z`;
  const last = days.length - 1, h = hover ?? null;
  const pick = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const fx = ((e.clientX - r.left) / r.width) * W;
    setHover(Math.max(0, Math.min(last, Math.round(((fx - PAD) / (W - PAD * 2)) * last))));
  };
  return (
    <div className="spark">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-labelledby={id}
        onPointerMove={pick} onPointerLeave={() => setHover(null)}>
        <title id={id}>{`${days.length}-day trend, from ${fmtValue(metric, days[0].value)} to ${fmtValue(metric, days[last].value)} ${unit}`}</title>
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} stroke="rgba(234,242,239,0.12)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        <path d={area} fill={color} opacity={0.1} />
        <path d={line} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
        {h !== null && <line x1={x(h)} x2={x(h)} y1={0} y2={H} stroke="rgba(234,242,239,0.35)" strokeWidth={1} vectorEffect="non-scaling-stroke" />}
      </svg>
      {/* dots live in HTML so they stay round when the svg stretches */}
      {[h ?? last].map((i) => (
        <span key="dot" aria-hidden="true" style={{
          position: "absolute", left: `${(x(i) / W) * 100}%`, top: `${(y(days[i].value) / H) * 72}px`, width: 10, height: 10, marginLeft: -5, marginTop: -5,
          borderRadius: "50%", background: color, boxShadow: "0 0 0 2px #0B171E",
        }} />
      ))}
      {h !== null && (
        <span className="tip" style={{ left: `${(x(h) / W) * 100}%` }}>
          {new Date(days[h].date + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}: {fmtValue(metric, days[h].value)} {unit}
        </span>
      )}
    </div>
  );
}
