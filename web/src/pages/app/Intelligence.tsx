import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { GraphEdge, RelPair, V2HistoryItem, V2Run } from "../../api/types";
import { BarChart, CiBar, LineChart, Scatter, ZBar } from "../../ui/Charts";
import { Graph } from "../../ui/Graph";
import { useApi } from "../../App";

const STAGE_LABEL: Record<string, string> = {
  pull: "Pull", monitor: "Monitor", physiology: "Physiology", performance: "Performance", relationships: "Relationships", insights: "Insights",
};
const STAGE_ORDER = ["pull", "monitor", "physiology", "performance", "relationships", "insights"];
const AUTO = [{ v: 0, t: "Off" }, { v: 1, t: "Every minute" }, { v: 5, t: "Every 5 minutes" }, { v: 15, t: "Every 15 minutes" }];
const ago = (iso: string | null) => {
  if (!iso) return "never";
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
};
const dpOf = (unit: string) => (unit === "steps" ? 0 : unit === "°C" || unit === "h" || unit === "mmol/L" ? 2 : 1);

function Pipeline({ run, busy }: { run: V2Run | null; busy: string | null }) {
  return (
    <ol className="pipeline" aria-label="Pipeline stages">
      {STAGE_ORDER.map((name) => {
        const s = run?.stages.find((x) => x.name === name);
        const state = busy ? (busy === "pull" || name !== "pull" ? "running" : s?.status ?? "pending") : s?.status ?? "pending";
        return (
          <li key={name} className={state}>
            <span className="dot" aria-hidden="true" />
            <b>{STAGE_LABEL[name]}</b>
            <span className="ms">{state === "running" ? "running" : s ? (s.status === "skipped" ? "skipped" : `${s.ms} ms`) : ""}</span>
            <p>{state === "running" ? "…" : s?.summary}</p>
          </li>
        );
      })}
    </ol>
  );
}

function Params({ run, onSaved }: { run: V2Run; onSaved: () => void }) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const groups = useMemo(() => {
    const g: Record<string, string[]> = {};
    Object.entries(run.param_info).forEach(([k, i]) => (g[i.stage] ||= []).push(k));
    return g;
  }, [run.param_info]);
  const dirty = Object.keys(draft).length > 0;
  async function save(reset = false) {
    setErr(null); setSaving(true);
    try {
      await api.v2SetParams(Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, Number(v)])), reset);
      setDraft({}); onSaved();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setSaving(false); }
  }
  return (
    <section className="panel enter" aria-labelledby="params">
      <div className="row spread">
        <div>
          <h2 id="params">Parameters</h2>
          <p className="sub">Every number the engine uses. Change one and the run repeats with it.</p>
        </div>
        <div className="row">
          <button className="btn quiet small" disabled={saving || api.demoMode} onClick={() => save(true)}>Reset to defaults</button>
          <button className="btn small" disabled={!dirty || saving || api.demoMode} onClick={() => save()}>{saving ? "Saving" : "Save and run"}</button>
        </div>
      </div>
      {api.demoMode && <p className="notice" style={{ marginTop: "0.8rem" }}>The demo shows a fixed run. Parameters can be changed in your own vault.</p>}
      {err && <p className="error">{err}</p>}
      <div className="param-groups">
        {STAGE_ORDER.filter((s) => groups[s]).map((stage) => (
          <fieldset key={stage}>
            <legend>{STAGE_LABEL[stage]}</legend>
            {groups[stage].map((k) => {
              const i = run.param_info[k];
              const v = draft[k] ?? String(run.params[k]);
              return (
                <label key={k} className="param">
                  <span>{i.label}</span>
                  <span className="in">
                    <input type="number" value={v} min={i.min} max={i.max} step={Number.isInteger(run.params[k]) ? 1 : 0.01}
                      disabled={api.demoMode} aria-describedby={`${k}-r`}
                      onChange={(e) => setDraft((d) => ({ ...d, [k]: e.target.value }))} />
                    {i.unit && <em>{i.unit}</em>}
                  </span>
                  <small id={`${k}-r`}>{i.min} to {i.max}</small>
                </label>
              );
            })}
          </fieldset>
        ))}
      </div>
      <details className="formulas">
        <summary>Formulas, with the current parameters</summary>
        <dl>{Object.entries(run.formulas).map(([k, f]) => <div key={k}><dt>{k}</dt><dd>{f}</dd></div>)}</dl>
      </details>
    </section>
  );
}

export default function Intelligence() {
  useApi();
  const [run, setRun] = useState<V2Run | null>(null);
  const [busy, setBusy] = useState<string | null>("load");
  const [err, setErr] = useState<string | null>(null);
  const [auto, setAuto] = useState<number>(() => Number(localStorage.getItem("tidewell.v2auto") ?? 0));
  const [pullFirst, setPullFirst] = useState(true);
  const [highlight, setHighlight] = useState<string[]>([]);
  const [pair, setPair] = useState<RelPair | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [hist, setHist] = useState<V2HistoryItem[]>([]);

  const load = async (how: "latest" | "run" | "pull") => {
    setBusy(how === "pull" ? "pull" : how); setErr(null);
    try {
      const r = how === "latest" ? await api.v2Latest() : await api.v2Run(how === "pull");
      setRun(r);
      setHist(await api.v2History());
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(null); }
  };
  useEffect(() => { load("latest"); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    localStorage.setItem("tidewell.v2auto", String(auto));
    if (!auto) return;
    const t = setInterval(() => load(pullFirst ? "pull" : "run"), auto * 60000);
    return () => clearInterval(t);
  }, [auto, pullFirst]); // eslint-disable-line react-hooks/exhaustive-deps

  const phys = run?.physiology ? Object.values(run.physiology) : [];
  const perf = run?.performance;
  const rel = run?.relationships;
  const pairs = (rel?.pairs ?? []).filter((p) => showAll || p.kept);
  const pickEdge = (e: GraphEdge) => {
    const key = (id: string) => (id === "d:load" ? "load" : id.slice(2));
    const p = rel?.pairs.find((x) => x.lag === e.lag && ((x.a === key(e.from) && x.b === key(e.to)) || (x.lag === 0 && x.a === key(e.to) && x.b === key(e.from))));
    if (p) setPair(p);
  };
  const pairId = pair ? `${pair.a === "load" ? "d:load" : `m:${pair.a}`}|${pair.b === "load" ? "d:load" : `m:${pair.b}`}|${pair.lag}` : null;
  const noData = run && !phys.length && !perf?.load;

  return (
    <>
      <header className="page-head enter">
        <h1>Intelligence v2</h1>
        <p>Every reading in your vault, checked, compared with your own baseline, turned into load and readiness, and tested against every other reading. Each number shows the formula and parameters behind it.</p>
      </header>

      <section className="panel enter" aria-labelledby="run">
        <div className="row spread">
          <div>
            <h2 id="run">Pipeline</h2>
            <p className="sub">
              {run ? <>Last run {ago(run.finished_at)}, {run.trigger}{run.reused ? ", nothing had changed since" : ""}. {run.demo && "Demo: the real engine run on a simulated sport watch."}</> : "Not run yet."}
            </p>
          </div>
          <div className="row">
            <label className="check"><input type="checkbox" checked={pullFirst} onChange={(e) => setPullFirst(e.target.checked)} /> Sync devices first</label>
            <label className="quality-like">
              <span className="sr-only">Run automatically</span>
              <select value={auto} onChange={(e) => setAuto(Number(e.target.value))} aria-label="Run automatically">
                {AUTO.map((a) => <option key={a.v} value={a.v}>{a.v ? `Auto: ${a.t.toLowerCase()}` : "Auto-run off"}</option>)}
              </select>
            </label>
            <button className="btn small" disabled={!!busy} onClick={() => load(pullFirst ? "pull" : "run")}>{busy && busy !== "load" ? "Running" : "Run now"}</button>
          </div>
        </div>
        <Pipeline run={run} busy={busy === "load" ? null : busy} />
        {err && <p className="error">{err}</p>}
      </section>

      {noData && (
        <p className="notice enter">There's nothing to analyse yet. <Link to="/app/connect">Connect a device</Link>; the engine needs about two weeks of daily readings for baselines and relationships.</p>
      )}

      {run && !noData && (
        <>
          <div className="tiles enter">
            <article className={`tile ${perf?.readiness?.band && perf.readiness.band !== "usual" ? "watch" : ""}`}>
              <h3>Readiness</h3>
              <b>{perf?.readiness?.score ?? "–"}<small>{perf?.readiness?.score != null ? " / 100" : ""}</small></b>
              <p>{perf?.readiness?.score != null ? `${perf.readiness.band} for you` : perf?.readiness?.note}</p>
              <ul className="comps">
                {perf?.readiness?.components.map((c) => (
                  <li key={c.key}><span>{c.label}</span><span>{c.z != null ? `${c.z > 0 ? "+" : ""}${c.z.toFixed(1)} SD` : "no baseline"}</span>
                    <span className="contrib" style={{ ["--w" as string]: `${Math.min(100, Math.abs(c.contribution ?? 0) * 2)}%` }} data-neg={(c.contribution ?? 0) < 0 || undefined} /></li>
                ))}
              </ul>
            </article>
            <article className={`tile ${perf?.acwr?.state && perf.acwr.state !== "in range" ? "watch" : ""}`}>
              <h3>Load ratio</h3>
              <b>{perf?.acwr?.value ?? "–"}</b>
              <p>{perf?.acwr ? (perf.acwr.value != null ? `${perf.acwr.state}; your range ${perf.acwr.band[0]} to ${perf.acwr.band[1]}` : perf.acwr.note) : "no workouts yet"}</p>
              {perf?.acwr?.value != null && (
                <span className="gauge" role="img" aria-label={`Load ratio ${perf.acwr.value}, range ${perf.acwr.band.join(" to ")}`}>
                  <i className="band" style={{ left: `${(perf.acwr.band[0] / 2.5) * 100}%`, width: `${((perf.acwr.band[1] - perf.acwr.band[0]) / 2.5) * 100}%` }} />
                  <i className="pt" style={{ left: `${Math.min(100, (perf.acwr.value / 2.5) * 100)}%` }} />
                </span>
              )}
            </article>
            <article className="tile">
              <h3>Form</h3>
              <b>{perf?.form?.value ?? "–"}</b>
              <p>{perf?.fitness ? `fitness ${perf.fitness.value}, fatigue ${perf.fatigue?.value}` : "no workouts yet"}</p>
            </article>
            <article className="tile">
              <h3>Relationships</h3>
              <b>{rel?.kept ?? 0}<small> of {rel?.tested ?? 0}</small></b>
              <p>pairs passed a false discovery rate of {run.params.fdr_q}</p>
            </article>
          </div>

          <section className="panel enter" aria-labelledby="insights">
            <h2 id="insights">What stands out</h2>
            <ul className="insights">
              {(run.insights ?? []).map((i, k) => (
                <li key={k} className={i.level} onPointerEnter={() => setHighlight(i.refs)} onPointerLeave={() => setHighlight([])}
                  onFocus={() => setHighlight(i.refs)} onBlur={() => setHighlight([])} tabIndex={0}>
                  <span className="lvl">{i.level === "watch" ? "Worth a look" : i.level === "alert" ? "Alert" : "Note"}</span>
                  <p>{i.text}</p>
                </li>
              ))}
            </ul>
            <p className="sub" style={{ marginTop: "0.8rem" }}>{run.disclaimer}</p>
          </section>

          <section className="panel enter" aria-labelledby="graph">
            <h2 id="graph">How it all connects</h2>
            <p className="sub">Hover a box to trace it. Click a black line to see the days behind a relationship.</p>
            <Graph nodes={run.graph.nodes} edges={run.graph.edges} highlight={highlight} onPick={pickEdge} picked={pairId} />
          </section>

          <section className="panel enter" aria-labelledby="rel">
            <div className="row spread">
              <div>
                <h2 id="rel">Relationships</h2>
                <p className="sub">Spearman rank correlation for every pair of daily series, on the same day and the next day. {rel?.tested ?? 0} tests; kept when the false discovery rate is at most {run.params.fdr_q}, so about {Math.round(run.params.fdr_q * 100)}% of kept pairs could still be chance.</p>
              </div>
              <button className="toggle-table" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show kept only" : `Show all ${rel?.tested ?? 0}`}</button>
            </div>
            <div className="rel-grid">
              <table className="data rel">
                <thead><tr><th>When A is higher</th><th>B</th><th>When</th><th>ρ and 95% CI</th><th>Days</th><th>q</th></tr></thead>
                <tbody>
                  {pairs.slice(0, showAll ? 200 : 40).map((p) => (
                    <tr key={`${p.a}${p.b}${p.lag}`} className={`${p.kept ? "" : "faint"} ${pair === p ? "sel" : ""}`} onClick={() => setPair(p)} tabIndex={0}
                      onKeyDown={(e) => { if (e.key === "Enter") setPair(p); }}>
                      <td>{p.a_label}</td><td>{p.b_label}</td><td className="nowrap">{p.lag ? "next day" : "same day"}</td>
                      <td className="nowrap"><CiBar rho={p.rho} ci={p.ci} /> <span className="num">{p.rho > 0 ? "+" : ""}{p.rho.toFixed(2)}</span></td>
                      <td className="num">{p.n}</td><td className="num">{p.q < 0.001 ? "<0.001" : p.q.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="rel-detail">
                {pair ? (
                  <>
                    <h3>{pair.a_label} {pair.lag ? "→ next day's" : "and"} {pair.b_label.toLowerCase()}</h3>
                    <p className="sub">ρ {pair.rho > 0 ? "+" : ""}{pair.rho.toFixed(2)} (95% CI {pair.ci[0].toFixed(2)} to {pair.ci[1].toFixed(2)}), {pair.n} days, p {pair.p < 0.001 ? "<0.001" : pair.p.toFixed(3)}, q {pair.q < 0.001 ? "<0.001" : pair.q.toFixed(3)}. {pair.kept ? "Passed the check." : "Did not pass the check."}</p>
                    <Scatter points={pair.points} xLabel={pair.a_label} yLabel={`${pair.b_label}${pair.lag ? ", next day" : ""}`} />
                  </>
                ) : <p className="sub">Pick a row or a line in the graph to see each day as a point.</p>}
              </div>
            </div>
          </section>

          <section className="panel enter" aria-labelledby="phys">
            <h2 id="phys">Physiology against your baseline</h2>
            <p className="sub">{run.formulas.z}. Trend: {run.formulas.trend}.</p>
            <table className="data phys">
              <thead><tr><th>Reading</th><th>Latest</th><th>Baseline</th><th>z</th><th>Trend a week</th><th>Last {run.params.window_days} days</th></tr></thead>
              <tbody>
                {phys.map((e) => (
                  <tr key={e.key}>
                    <td>{e.label}<small>{e.days} days</small></td>
                    <td className="num">{e.latest.value} {e.unit}<small>{e.latest.date}</small></td>
                    <td className="num">{e.baseline ? `${e.baseline.mean} ± ${e.baseline.sd}` : "–"}</td>
                    <td><ZBar z={e.z} alert={run.params.z_alert} /> <span className="num">{e.z != null ? e.z.toFixed(1) : ""}</span></td>
                    <td className="num">{e.trend ? <>{e.trend.direction === "flat" ? "no clear change" : `${e.trend.per_week > 0 ? "+" : ""}${e.trend.per_week} ${e.unit}`}<small>CI {e.trend.ci[0]} to {e.trend.ci[1]}</small></> : "–"}</td>
                    <td className="spark-cell"><LineChart data={e.series} unit={e.unit} dp={dpOf(e.unit)} label={e.label} height={44}
                      band={e.baseline ? [e.baseline.mean - e.baseline.sd, e.baseline.mean + e.baseline.sd] : undefined} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          {perf?.load && (
            <section className="panel enter" aria-labelledby="perf">
              <h2 id="perf">Performance</h2>
              <p className="sub">{perf.workouts} workouts{perf.estimated_intensity ? `, ${perf.estimated_intensity} without heart rate (intensity assumed at half of heart-rate reserve)` : ""}. {run.formulas.trimp}.</p>
              <div className="two">
                <div><h3>Daily training load</h3><BarChart data={perf.load.series} unit="TRIMP" label="Daily training load" /></div>
                {perf.readiness?.series && perf.readiness.series.length > 1 && (
                  <div><h3>Readiness</h3><LineChart data={perf.readiness.series} unit="/ 100" dp={0} label="Readiness" band={[40, 60]} /></div>
                )}
              </div>
              <dl className="kv">
                <div><dt>Acute load ({run.params.acute_days} days)</dt><dd>{perf.load.acute_mean} a day</dd></div>
                <div><dt>Chronic load ({run.params.chronic_days} days)</dt><dd>{perf.load.chronic_mean} a day</dd></div>
                <div><dt>Fitness, τ {run.params.fitness_tau} days</dt><dd>{perf.fitness?.value}</dd></div>
                <div><dt>Fatigue, τ {run.params.fatigue_tau} days</dt><dd>{perf.fatigue?.value}</dd></div>
              </dl>
            </section>
          )}

          <section className="panel enter" aria-labelledby="mon">
            <h2 id="mon">Monitoring</h2>
            <p className="sub">Each source and data type, checked on every run. A source is stale after {run.params.freshness_warn_hours} h without a reading; coverage is the share of the last {run.params.window_days} days with data.</p>
            <table className="data">
              <thead><tr><th>Source</th><th>State</th><th>Readings</th><th>Last reading</th></tr></thead>
              <tbody>
                {run.monitoring?.connections.map((c) => (
                  <tr key={c.connection_id}><td>{c.name}</td><td><span className={`chip ${c.state === "ok" ? "ok" : c.state}`}>{c.state === "ok" ? "Healthy" : c.state === "bad" ? "Broken" : "Needs a look"}</span></td>
                    <td className="num">{c.readings.toLocaleString()}</td><td>{ago(c.last_reading_at)}</td></tr>
                ))}
              </tbody>
            </table>
            <table className="data" style={{ marginTop: "1rem" }}>
              <thead><tr><th>Data type</th><th>Coverage</th><th>Sources</th><th>Kept</th><th>Set aside</th><th>Flagged</th><th>Last</th></tr></thead>
              <tbody>
                {run.monitoring?.metrics.map((m) => (
                  <tr key={m.metric}><td>{m.label}</td>
                    <td>{m.coverage != null ? <span className="cov"><i style={{ width: `${Math.min(100, m.coverage * 100)}%` }} /></span> : null} <span className="num">{m.coverage != null ? `${Math.round(m.coverage * 100)}%` : "sessions"}</span></td>
                    <td className="num">{m.sources}</td><td className="num">{m.active.toLocaleString()}</td><td className="num">{m.superseded.toLocaleString()}</td>
                    <td className="num">{m.flagged}</td><td>{ago(m.last_reading_at)}</td></tr>
                ))}
              </tbody>
            </table>
          </section>

          <Params run={run} onSaved={() => load("run")} />

          {hist.length > 0 && (
            <section className="panel enter" aria-labelledby="hist">
              <h2 id="hist">Recent runs</h2>
              <table className="data">
                <thead><tr><th>When</th><th>Trigger</th><th>Stages</th><th>Readiness</th><th>Relationships</th><th>Statements</th></tr></thead>
                <tbody>{hist.map((h) => (
                  <tr key={h.run_id}><td>{ago(h.created_at)}</td><td>{h.trigger}</td><td className="num">{h.stages_ok}/{h.stages}</td>
                    <td className="num">{h.readiness ?? "–"}</td><td className="num">{h.relationships}</td><td className="num">{h.insights}</td></tr>
                ))}</tbody>
              </table>
            </section>
          )}
        </>
      )}
    </>
  );
}
