import { useEffect, useRef, useState } from "react";
import QRCode from "qrcode";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { AdapterInfo, Bridge, Metric, PairMode, PairSession } from "../../api/types";
import { useAsync } from "../../ui/useAsync";
import { BRIDGE_COPY, METRIC_LABEL } from "../../ui/metrics";
import { Icon } from "../../ui/icons";
import { setStage, useStage } from "../../three/store";
import { KINDS } from "./Devices";

const BRIDGES: Bridge[] = ["direct_device", "cloud_oauth", "os_aggregator"];
const MODE_LABEL: Record<PairMode, string> = {
  ble: "Bluetooth pairing", oauth: "Sign in at the provider", phone: "Scan a QR code", file: "File upload", simulated: "Simulated",
};
const modeOf = (a: AdapterInfo): PairMode => a.adapter_id.startsWith("mock:") ? "simulated" : a.adapter_id.startsWith("ble:") ? "ble"
  : a.adapter_id.startsWith("open_wearables:") ? "oauth" : a.adapter_id.startsWith("os:") ? "phone" : "file";

function Signal({ rssi }: { rssi: number | null }) {
  const bars = rssi == null ? 0 : rssi > -55 ? 4 : rssi > -67 ? 3 : rssi > -78 ? 2 : 1;
  return (
    <span className="signal" role="img" aria-label={rssi == null ? "Signal unknown" : `Signal ${bars} of 4, ${rssi} dBm`}>
      {[1, 2, 3, 4].map((b) => <i key={b} className={b <= bars ? "on" : ""} style={{ height: 3 + b * 3 }} />)}
    </span>
  );
}

function Timeline({ ps }: { ps: PairSession }) {
  return (
    <ol className="timeline-steps">
      {ps.steps.map((s) => (
        <li key={s.key} className={s.state}>
          <span className="dot" aria-hidden="true">{s.state === "done" ? <Icon.check /> : s.state === "failed" ? <Icon.cross /> : null}</span>
          <div>
            <b>{s.label}</b>
            <span className="sr-only">: {s.state}</span>
            {s.detail && <p>{s.detail}</p>}
          </div>
          {s.at && s.state !== "pending" && <time dateTime={s.at}>{new Date(s.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time>}
        </li>
      ))}
    </ol>
  );
}

function QR({ text }: { text: string }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let on = true;
    QRCode.toString(text, { type: "svg", margin: 1, errorCorrectionLevel: "M", color: { dark: "#121314", light: "#FFFFFF" } })
      .then((v) => { if (on) setSvg(v); }).catch(() => { if (on) setSvg(""); });
    return () => { on = false; };
  }, [text]);
  return <div className="qr" role="img" aria-label="QR code that links your phone to this vault" dangerouslySetInnerHTML={{ __html: svg }} />;
}

function Action({ ps, onChange }: { ps: PairSession; onChange: (p: PairSession) => void }) {
  const active = ps.steps.find((s) => s.state === "active")?.key;
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const [fileErr, setFileErr] = useState<string | null>(null);
  const run = async (fn: () => Promise<PairSession>) => { setBusy(true); try { onChange(await fn()); } finally { setBusy(false); } };

  if (ps.state !== "running") return null;
  if (ps.mode === "ble" && active === "choose" && ps.candidates) {
    return (
      <div className="pair-action">
        <h3>Devices offering this service</h3>
        <ul className="candidates">
          {ps.candidates.map((c) => (
            <li key={c.address}>
              <Signal rssi={c.rssi} />
              <div><b>{c.name || "Unnamed device"}</b><span>{c.address}{c.rssi != null ? ` · ${c.rssi} dBm` : ""}</span></div>
              <button className="btn small" disabled={busy} onClick={() => run(() => api.pairSelect(ps.session_id, c.address))}>Pair</button>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  if (ps.mode === "oauth" && active === "authorize") {
    return (
      <div className="pair-action">
        {ps.authorization_url
          ? <a className="btn" href={ps.authorization_url} target="_blank" rel="noopener noreferrer">Open the {ps.name} sign-in</a>
          : <p className="sub">{ps.steps.find((s) => s.key === "authorize")?.detail}</p>}
        <p className="sub" style={{ marginTop: "0.6rem" }}>This page checks every few seconds and moves on as soon as the first readings arrive.</p>
        {api.demoMode && <button className="btn quiet small" style={{ marginTop: "0.8rem" }} onClick={() => run(() => api.pairCheck(ps.session_id))}>Simulate approval</button>}
      </div>
    );
  }
  if (ps.mode === "phone" && active === "phone" && ps.code) {
    return (
      <div className="pair-action phone-pair">
        {ps.qr_url ? (
          <>
            <QR text={ps.qr_url} />
            <p className="sub">Point your phone's camera at the code and open the link. It opens Tidewell on the phone, linked to this vault. The code works once.</p>
            <details className="manual">
              <summary>Camera not working? Type it in instead</summary>
              <p className="sub">On the phone, open <b>{ps.vault_url}/#/phone</b> and enter:</p>
              <div className="code" aria-label={`Pairing code ${ps.code.split("").join(" ")}`}>{ps.code.split("").map((d, i) => <span key={i}>{d}</span>)}</div>
            </details>
          </>
        ) : (
          <>
            <h3>Your phone can't reach this vault yet</h3>
            <p className="sub">The vault only listens on this computer. Restart it in one of these ways, then pair again:</p>
            <dl className="kv one">
              <div><dt>Same Wi-Fi as this computer</dt><dd><code>set TIER1_LAN=1</code> then <code>python -m tier1</code>. Windows may ask to allow it on private networks.</dd></div>
              <div><dt>From anywhere</dt><dd>Put an https address in front of the vault (a tunnel or a server) and set <code>TIER1_PUBLIC_URL</code> to it.</dd></div>
            </dl>
          </>
        )}
      </div>
    );
  }
  if (ps.mode === "phone" && active === "first_sync") {
    const ups = ps.uploads ?? [];
    return (
      <div className="pair-action">
        <h3>Linked to {ps.phone ?? "your phone"}</h3>
        <p className="sub">On the phone, send your Apple Health export or a file. This page moves on as soon as readings are stored.</p>
        {ups.length > 0 && (
          <ul className="uploads">
            {ups.map((u) => (
              <li key={u.job_id} className={u.state}>
                <b>{u.filename}</b>
                <span>{u.state === "running" ? `Reading, ${u.read.toLocaleString()} records so far` : u.state === "done" ? `${(u.stored ?? 0).toLocaleString()} new readings` : u.error}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  if (ps.mode === "file" && active === "upload" && ps.connection_id) {
    return (
      <div className="pair-action">
        <label className="drop">
          <input ref={file} type="file" accept=".fit,.tcx,.csv,.json" onChange={async (e) => {
            const f = e.target.files?.[0];
            if (!f) return;
            setFileErr(null); setBusy(true);
            try { await api.uploadFile(ps.connection_id!, f); onChange(await api.pairCheck(ps.session_id)); }
            catch (err) { setFileErr(err instanceof Error ? err.message : "The file couldn't be read."); }
            finally { setBusy(false); }
          }} />
          <b>{busy ? "Reading the file" : "Choose a file"}</b>
          <span>FIT, TCX, CSV or JSON. A CSV needs a timestamp column with a time zone and columns such as heart_rate_bpm.</span>
        </label>
        {fileErr && <p className="error">{fileErr}</p>}
      </div>
    );
  }
  return null;
}

export default function Connect() {
  const { device } = useStage();
  const bridges = useAsync(() => api.bridges());
  const [ps, setPs] = useState<PairSession | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [gate, setGate] = useState<{ a: AdapterInfo; kept: Metric[]; keep: Metric[] } | null>(null);
  const pick = KINDS.find((k) => k.kind === device) ?? KINDS[0];

  // poll the session while it runs
  useEffect(() => {
    if (!ps || ps.state !== "running") return;
    const t = setTimeout(async () => { try { setPs(await api.pairView(ps.session_id)); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } }, 600);
    return () => clearTimeout(t);
  }, [ps]);

  async function start(a: AdapterInfo, skipGate = false) {
    setErr(null);
    try {
      // the vault keeps nothing it wasn't told to keep: ask first, rather than pairing into an empty result
      if (!skipGate) {
        const c = await api.consent();
        const kept = a.metrics.filter((m) => c.metrics[m]?.collect);
        if (kept.length < a.metrics.length) { setGate({ a, kept, keep: a.metrics.filter((m) => !kept.includes(m)) }); return; }
      }
      setGate(null);
      setPs(await api.pairStart(a.adapter_id));
    } catch (e) { setErr(e instanceof Error ? e.message : "Couldn't start pairing."); }
  }

  async function keepAndPair() {
    if (!gate) return;
    try {
      for (const m of gate.keep) await api.setConsent(m, true, false);
      await start(gate.a, true);
    } catch (e) { setErr(e instanceof Error ? e.message : "Couldn't save what to keep."); }
  }

  const all = bridges.data ? Object.values(bridges.data).flat() : [];
  const startId = (id: string) => { const a = all.find((x) => x.adapter_id === id); if (a) start(a); else setErr("That way in isn't on this vault."); };
  const ways = BRIDGES.map((b) => ({ b, list: (bridges.data?.[b] ?? []).filter((a) => pick.match(a) || a.provider === "file" || a.demo) }));

  return (
    <>
      <header className="page-head enter">
        <h1>Connect a device</h1>
        <p>Pick what you wear, then how it reaches your vault. Each step shows as it happens, and it only says connected once readings are stored.</p>
      </header>

      {!ps && gate && (
        <section className="panel enter" aria-labelledby="keep">
          <h2 id="keep">Choose what your vault keeps from {gate.a.display_name}</h2>
          <p className="sub">{gate.kept.length ? "Some of this device's readings aren't kept yet." : "Your vault starts out keeping nothing."} Tick the readings to store here. They stay on this computer; sharing with research is a separate choice under Sharing.</p>
          <div className="keep-list">
            {gate.a.metrics.map((m) => (
              <label key={m} className="check">
                <input type="checkbox" disabled={gate.kept.includes(m)} checked={gate.kept.includes(m) || gate.keep.includes(m)}
                  onChange={(e) => setGate({ ...gate, keep: e.target.checked ? [...gate.keep, m] : gate.keep.filter((x) => x !== m) })} />
                {METRIC_LABEL[m] ?? m}
              </label>
            ))}
          </div>
          {err && <p className="error">{err}</p>}
          <div className="row" style={{ marginTop: "1.1rem" }}>
            <button className="btn" disabled={gate.keep.length + gate.kept.length === 0} onClick={keepAndPair}>{gate.keep.length ? "Keep these and pair" : "Pair"}</button>
            <button className="btn quiet" onClick={() => setGate(null)}>Back</button>
          </div>
        </section>
      )}

      {!ps && !gate && (
        <>
          <div className="device-picker enter" role="group" aria-label="What do you wear?">
            {KINDS.map((k) => <button key={k.kind} aria-pressed={device === k.kind} onClick={() => setStage({ device: k.kind })}>{k.label}</button>)}
          </div>
          {err && <p className="error">{err}</p>}
          <section className="panel enter" aria-labelledby="ways">
            <h2 id="ways">Ways to connect {pick.label.toLowerCase().replace(/^a |^an |^just /, "")}</h2>
            {bridges.error && <p className="error">Couldn't list devices: {bridges.error}</p>}
            {ways.map(({ b, list }) => list.length > 0 && (
              <div key={b} className="way">
                <h3>{BRIDGE_COPY[b].name}</h3>
                <p className="sub">{BRIDGE_COPY[b].line}</p>
                <div className="adapter-list">
                  {list.map((a) => (
                    <button key={a.adapter_id} className="adapter" onClick={() => start(a)} disabled={!a.available}>
                      <b>{a.display_name}</b>
                      <span className="mode">{MODE_LABEL[modeOf(a)]}</span>
                      <span>{a.metrics.slice(0, 3).map((m) => METRIC_LABEL[m]).join(", ")}{a.metrics.length > 3 ? ` and ${a.metrics.length - 3} more` : ""}</span>
                      {a.ow_ready === false && a.fallbacks?.length ? <span className="fallback-note">Open Wearables is off here, so this connects by {a.fallbacks[0].name}</span> : null}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </section>
        </>
      )}

      {ps && (
        <section className={`panel enter pair ${ps.state}`} aria-live="polite" aria-labelledby="pairing">
          <div className="row spread">
            <div>
              <span className={`mode-pill ${ps.mode === "simulated" || api.demoMode ? "demo" : ""}`}>{MODE_LABEL[ps.mode]}{api.demoMode && ps.mode !== "simulated" ? " · simulated" : ""}</span>
              <h2 id="pairing" style={{ marginTop: "0.5rem" }}>
                {ps.state === "success" ? `${ps.name} is connected` : ps.state === "failed" ? `${ps.name} didn't connect` : ps.state === "cancelled" ? "Pairing stopped" : `Pairing ${ps.name}`}
              </h2>
            </div>
            {ps.state === "running" && <button className="btn quiet small" onClick={async () => setPs(await api.pairCancel(ps.session_id))}>Cancel</button>}
          </div>

          {ps.switched_from && (
            <div className="switched" role="note">
              <p><b>{ps.switched_from.name}</b> goes through Open Wearables, which isn't running on this vault{ps.switched_from.reason ? ` (${ps.switched_from.reason.replace(/^Open Wearables isn't running at /, "expected at ")})` : ""}. So this uses <b>{ps.name}</b> instead, which needs nothing else running.</p>
              {ps.switched_from.help && <p className="sub">{ps.switched_from.help}</p>}
              {ps.state === "running" && ps.switched_from.others.length > 0 && (
                <div className="row">
                  {ps.switched_from.others.map((o) => <button key={o.adapter_id} className="btn quiet small" onClick={async () => { await api.pairCancel(ps.session_id).catch(() => null); startId(o.adapter_id); }}>Use {o.name}</button>)}
                </div>
              )}
            </div>
          )}

          <div className="pair-grid">
            <Timeline ps={ps} />
            <div>
              <Action ps={ps} onChange={setPs} />
              {ps.state === "success" && ps.result && (
                <div className="pair-done">
                  <div className="big-check" aria-hidden="true"><Icon.check /></div>
                  <p className="count"><b>{ps.result.readings.toLocaleString()}</b> readings stored</p>
                  <p className="sub">From {new Date(ps.result.first_at).toLocaleDateString()} to {new Date(ps.result.last_at).toLocaleDateString()}</p>
                  <div className="streams" style={{ marginTop: "0.8rem" }}>
                    {ps.result.metrics.map((m) => <span key={m.metric} className="chip ok">{METRIC_LABEL[m.metric] ?? m.label}: {m.n.toLocaleString()}</span>)}
                  </div>
                  <div className="row" style={{ marginTop: "1.1rem" }}>
                    <Link className="btn" to="/app/intelligence">See how it connects</Link>
                    <button className="btn quiet" onClick={() => setPs(null)}>Connect another</button>
                  </div>
                </div>
              )}
              {(ps.state === "failed" || ps.state === "cancelled") && (
                <div className="pair-done">
                  {ps.error && <p className={ps.state === "failed" ? "error" : "sub"} style={{ marginTop: 0 }}>{ps.error}</p>}
                  {ps.fallbacks?.length ? <p className="sub">This device has other ways in that don't need Open Wearables.{ps.fallback_help ? " " + ps.fallback_help : ""}</p> : null}
                  <div className="row" style={{ marginTop: "1rem" }}>
                    {ps.fallbacks?.map((f, i) => <button key={f.adapter_id} className={i === 0 ? "btn" : "btn quiet"} onClick={() => startId(f.adapter_id)}>Use {f.name}</button>)}
                    <button className={ps.fallbacks?.length ? "btn quiet" : "btn"} onClick={() => startId(ps.adapter_id)}>Try again</button>
                    <button className="btn quiet" onClick={() => setPs(null)}>Choose another way</button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </section>
      )}
    </>
  );
}
