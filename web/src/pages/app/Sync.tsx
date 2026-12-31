import { useState } from "react";
import { api } from "../../api/client";
import type { SyncReport } from "../../api/types";
import { useAsync } from "../../ui/useAsync";
import { HEALTH_COPY } from "../../ui/metrics";

const when = (iso: string | null) => iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "never";

export default function Sync() {
  const conns = useAsync(() => api.connections());
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<SyncReport[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const live = (conns.data ?? []).filter((c) => c.status !== "disconnected");
  const stored = report?.reduce((a, r) => a + r.streams.reduce((b, s) => b + s.stored, 0), 0) ?? 0;

  async function run() {
    setBusy(true); setError(null);
    try { setReport(await api.sync()); conns.reload(); } catch (e) { setError(e instanceof Error ? e.message : "Sync failed."); } finally { setBusy(false); }
  }

  return (
    <>
      <header className="page-head enter">
        <h1>Sync</h1>
        <p>Each source picks up where it left off, with two hours of overlap so nothing falls between runs. Sources that fail wait and retry on their own.</p>
      </header>

      <section className="panel enter">
        <div className="row spread">
          <div>
            <h2>{busy ? "Syncing" : report ? `${stored.toLocaleString()} new readings stored` : "Ready to sync"}</h2>
            <p className="sub">{report ? "Duplicates of readings already in the vault are not counted." : `${live.length} source${live.length === 1 ? "" : "s"} connected.`}</p>
          </div>
          <button className="btn teal" onClick={run} disabled={busy || live.length === 0}>{busy ? "Syncing" : "Sync now"}</button>
        </div>
        {error && <p className="error">{error}</p>}
      </section>

      <section className="panel enter" aria-labelledby="sources">
        <h2 id="sources">Sources</h2>
        {live.length === 0 && <p className="sub">Connect a device first.</p>}
        <ul className="timeline" style={{ marginTop: "0.9rem" }}>
          {live.flatMap((c) => c.streams.map((s) => {
            const rep = report?.find((r) => r.connection_id === c.connection_id)?.streams.find((x) => x.stream === s.stream);
            const pct = rep ? Math.min(100, rep.fetched ? 100 : 8) : s.health === "ok" ? 100 : 30;
            const h = HEALTH_COPY[s.health];
            return (
              <li key={c.connection_id + s.stream}>
                <span className={`dot ${s.health === "ok" ? "" : "idle"}`} aria-hidden="true" />
                <div>
                  <div className="row spread"><b>{c.provider.replace(/_/g, " ")}, {s.stream}</b><span className={`status ${h.tone}`}>{h.text}</span></div>
                  <div className="bar" style={{ marginTop: "0.4rem" }}><i style={{ width: `${pct}%`, background: h.tone === "warn" ? "var(--warn)" : h.tone === "bad" ? "var(--bad)" : undefined }} /></div>
                  <p className="small muted" style={{ marginTop: "0.3rem" }}>
                    {rep ? `${rep.fetched} fetched, ${rep.stored} stored. ${rep.reason}` : `Last data ${when(s.last_nonempty_at)}`}
                    {s.last_error ? `. ${s.last_error}` : ""}
                  </p>
                </div>
                <span />
              </li>
            );
          }))}
        </ul>
        {live.some((c) => c.status === "suspected_revoked") && (
          <p className="notice warn" style={{ marginTop: "1rem" }}>
            A source that used to send data daily has gone quiet while your other devices still report. Its permission may have been switched off in the phone's settings. Open the health app on that phone and check Tidewell's access.
          </p>
        )}
      </section>
    </>
  );
}
