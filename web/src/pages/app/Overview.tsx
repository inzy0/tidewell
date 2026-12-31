import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { Metric } from "../../api/types";
import { useAsync } from "../../ui/useAsync";
import { Spark } from "../../ui/Spark";
import { METRIC_LABEL, UNIT_LABEL, fmtValue } from "../../ui/metrics";

const ORDER: Metric[] = ["resting_hr", "hrv_rmssd", "sleep", "steps", "spo2", "respiratory_rate", "heart_rate", "glucose", "bp_systolic", "body_temperature", "active_energy"];

export default function Overview() {
  const sum = useAsync(() => api.summary());
  const st = useAsync(() => api.status());
  const [table, setTable] = useState(false);
  const metrics = ORDER.filter((m) => sum.data?.[m]?.days.length);
  const dup = st.data ? Object.entries(st.data.events) : [];
  const kept = dup.reduce((a, [, v]) => a + (v?.active ?? 0), 0), aside = dup.reduce((a, [, v]) => a + (v?.superseded ?? 0), 0);

  return (
    <>
      <header className="page-head enter">
        <h1>Your last 30 days</h1>
        <p>Daily values from every connected device, after duplicates are set aside.</p>
      </header>

      <section className="panel enter" aria-labelledby="trends">
        <div className="row spread">
          <h2 id="trends">Trends</h2>
          {metrics.length > 0 && <button className="toggle-table" onClick={() => setTable((t) => !t)}>{table ? "Show as charts" : "Show as table"}</button>}
        </div>
        {sum.loading && !sum.data && <p className="sub">Reading your vault.</p>}
        {sum.error && <p className="error">Couldn't read your summary: {sum.error}</p>}
        {sum.data && metrics.length === 0 && (
          <div className="notice" style={{ marginTop: "0.9rem" }}>No readings yet. <Link to="/app/devices">Connect a device</Link> and run a sync to see your trends here.</div>
        )}
        {!table ? (
          <div className="metrics" style={{ marginTop: "0.9rem" }}>
            {metrics.map((m) => {
              const s = sum.data![m]!, unit = UNIT_LABEL[s.unit] ?? s.unit;
              const ch = s.avg_7d != null && s.avg_prev_7d ? ((s.avg_7d - s.avg_prev_7d) / s.avg_prev_7d) * 100 : null;
              return (
                <article className="metric" key={m}>
                  <h3>{METRIC_LABEL[m]}</h3>
                  <p className="big">{fmtValue(m, s.avg_7d)}{unit && <small>{unit}</small>}</p>
                  <p className="delta">
                    7-day {s.latest_day?.agg === "sum" ? "daily total" : "average"}
                    {ch != null && `, ${Math.abs(ch) < 1 ? "steady" : `${ch > 0 ? "up" : "down"} ${Math.abs(ch).toFixed(0)}%`} on the week before`}
                  </p>
                  <Spark days={s.days} metric={m} unit={unit} />
                </article>
              );
            })}
          </div>
        ) : (
          <div style={{ overflowX: "auto", marginTop: "0.9rem" }}>
            <table className="data">
              <thead><tr><th scope="col">Reading</th><th scope="col">Latest day</th><th scope="col">7-day</th><th scope="col">Previous 7-day</th><th scope="col">Days</th></tr></thead>
              <tbody>
                {metrics.map((m) => { const s = sum.data![m]!; const u = UNIT_LABEL[s.unit] ?? s.unit; return (
                  <tr key={m}><th scope="row">{METRIC_LABEL[m]}</th><td>{fmtValue(m, s.latest_day?.value)} {u}</td><td>{fmtValue(m, s.avg_7d)} {u}</td><td>{fmtValue(m, s.avg_prev_7d)} {u}</td><td>{s.days.length}</td></tr>
                ); })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {st.data && (
        <section className="panel enter" aria-labelledby="dups">
          <h2 id="dups">Duplicates set aside</h2>
          <p className="sub">When two devices recorded the same moment, the more direct reading is kept. Copies stay in the vault, unused.</p>
          <div className="dedup">
            <div><b>{kept.toLocaleString()}</b><span className="small muted">readings in use</span></div>
            <div><b>{aside.toLocaleString()}</b><span className="small muted">copies set aside</span></div>
            <div><b>{(st.data.outbox.sent?.packets ?? 0).toLocaleString()}</b><span className="small muted">packets shared</span></div>
          </div>
        </section>
      )}
    </>
  );
}
