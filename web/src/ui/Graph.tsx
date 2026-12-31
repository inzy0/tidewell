// The interconnection graph: sources -> metrics -> derived values, with formula links and the
// relationships that passed the false-discovery check. Hover a node to trace it; click a
// relationship to open its scatter plot.
import { useMemo, useState } from "react";
import type { GraphEdge, GraphNode } from "../api/types";

const COL = { source: 120, metric: 470, derived: 840 } as const;
const NW = 190, NH = 40, GAP = 14;

function fmt(n: GraphNode) {
  if (n.value == null) return "–";
  const v = Math.abs(n.value) >= 100 ? Math.round(n.value).toLocaleString() : String(Math.round(n.value * 10) / 10);
  return `${v}${n.unit ? ` ${n.unit}` : ""}`;
}

export function Graph({ nodes, edges, highlight, onPick, picked }: {
  nodes: GraphNode[]; edges: GraphEdge[]; highlight: string[]; picked: string | null;
  onPick: (e: GraphEdge) => void;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const pos = useMemo(() => {
    const cols: Record<string, GraphNode[]> = { source: [], metric: [], derived: [] };
    nodes.forEach((n) => cols[n.kind].push(n));
    const H = Math.max(...Object.values(cols).map((c) => c.length)) * (NH + GAP) + 40;
    const p: Record<string, { x: number; y: number }> = {};
    for (const [k, list] of Object.entries(cols)) {
      const top = (H - list.length * (NH + GAP)) / 2;
      list.forEach((n, i) => { p[n.id] = { x: COL[k as keyof typeof COL], y: top + i * (NH + GAP) + NH / 2 }; });
    }
    return { p, H };
  }, [nodes]);

  const focus = hover ? new Set([hover, ...edges.filter((e) => e.from === hover || e.to === hover).flatMap((e) => [e.from, e.to])])
    : highlight.length ? new Set(highlight) : null;
  const edgeOn = (e: GraphEdge) => !focus || (hover ? e.from === hover || e.to === hover : focus.has(e.from) && focus.has(e.to));
  const eid = (e: GraphEdge) => `${e.from}|${e.to}|${e.lag ?? ""}`;

  const path = (e: GraphEdge) => {
    const a = pos.p[e.from], b = pos.p[e.to];
    if (!a || !b) return "";
    if (e.kind === "correlation" && Math.abs(a.x - b.x) < 5) {
      // same column: an arc out to the right of the metric column
      const x = a.x + NW / 2, bulge = 40 + Math.abs(b.y - a.y) * 0.35;
      return `M${x},${a.y} C${x + bulge},${a.y} ${x + bulge},${b.y} ${x},${b.y}`;
    }
    const ax = a.x + (b.x > a.x ? NW / 2 : -NW / 2), bx = b.x + (b.x > a.x ? -NW / 2 : NW / 2);
    const mx = (ax + bx) / 2;
    return `M${ax},${a.y} C${mx},${a.y} ${mx},${b.y} ${bx},${b.y}`;
  };

  return (
    <div className="graph">
      <svg viewBox={`0 0 960 ${pos.H}`} role="group" aria-label="How your sources, readings and derived values connect">
        <defs>
          <marker id="arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L8,4 L0,8 z" fill="#8C8E90" />
          </marker>
        </defs>
        {["Sources", "Readings", "Derived"].map((t, i) => (
          <text key={t} x={[COL.source, COL.metric, COL.derived][i]} y={14} textAnchor="middle" className="col-label">{t}</text>
        ))}
        {edges.map((e) => {
          const on = edgeOn(e);
          const isPicked = picked === eid(e);
          if (e.kind === "correlation") {
            const w = 1.2 + Math.abs(e.rho ?? 0) * 3.2;
            return (
              <g key={eid(e)} className={`edge corr ${on ? "" : "dim"} ${isPicked ? "picked" : ""}`} onClick={() => onPick(e)}>
                <path d={path(e)} className="hit" />
                <path d={path(e)} strokeWidth={w} strokeDasharray={(e.rho ?? 0) < 0 ? "6 4" : undefined} />
                <title>{`${e.label}, ${e.n} days, q ${e.q?.toFixed(3)}. Click for the scatter plot.`}</title>
              </g>
            );
          }
          return (
            <path key={eid(e)} d={path(e)} className={`edge ${e.kind} ${on ? "" : "dim"}`}
              markerEnd={e.kind === "formula" ? "url(#arr)" : undefined}
              strokeWidth={e.kind === "feeds" ? Math.min(4, 1 + Math.log10((e.weight ?? 1) + 1) * 0.8) : 1.4}>
              <title>{e.label}</title>
            </path>
          );
        })}
        {nodes.map((n) => {
          const p = pos.p[n.id];
          const dim = focus && !focus.has(n.id);
          return (
            <g key={n.id} className={`node ${n.kind} ${n.state} ${dim ? "dim" : ""}`} transform={`translate(${p.x - NW / 2},${p.y - NH / 2})`}
              onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)} tabIndex={0}
              onFocus={() => setHover(n.id)} onBlur={() => setHover(null)}
              aria-label={`${n.label}: ${fmt(n)}${n.state !== "ok" ? ", needs a look" : ""}`}>
              <rect width={NW} height={NH} rx={NH / 2} />
              {n.state !== "ok" && <circle cx={16} cy={NH / 2} r={4} className="flag" />}
              <text x={n.state !== "ok" ? 28 : 16} y={NH / 2 + 4} className="lab">{n.label.length > 19 ? n.label.slice(0, 18) + "…" : n.label}</text>
              <text x={NW - 14} y={NH / 2 + 4} textAnchor="end" className="val">{fmt(n)}</text>
            </g>
          );
        })}
      </svg>
      <div className="legend" aria-hidden="true">
        <span><i className="lg feeds" />feeds readings</span>
        <span><i className="lg formula" />used in a formula</span>
        <span><i className="lg pos" />rises together</span>
        <span><i className="lg neg" />moves opposite</span>
        <span><i className="lg flag" />needs a look</span>
      </div>
    </div>
  );
}
