import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, type UploadJob } from "../api/client";
import { Icon } from "../ui/icons";
import { canPrompt, deviceName, installed, isAndroid, isIOS, onInstallChange, promptInstall } from "../ui/install";

/** Tidewell on a phone: opened from the QR code the computer shows, then kept on the home screen. */
export default function Phone() {
  useSyncExternalStore((f) => api.onChange(f), () => `${api.mode}|${api.token}|${api.phone?.token ?? ""}`);
  const [params] = useSearchParams();
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const tried = useRef(false);
  const t = params.get("t");

  useEffect(() => { document.title = "Tidewell on your phone"; api.probe(); }, []);

  // the QR carries a one-time token: claim it at once, then drop it from the address bar
  useEffect(() => {
    if (!t || tried.current) return;
    tried.current = true;
    setBusy(true);
    api.claimPhone({ token: t }, deviceName())
      .catch((e) => setErr(e instanceof Error ? e.message : "This code didn't work. Show a new one on the computer."))
      .finally(() => { setBusy(false); nav("/phone", { replace: true }); });
  }, [t, nav]);

  const link = api.phone;
  return (
    <div className="phone">
      <header className="phone-head">
        <span className="brand"><Icon.mark /> Tidewell</span>
        {link && <span className="pill">Linked</span>}
      </header>
      {busy && <section className="card"><h1>Linking this phone</h1><p className="sub">Checking the code with your vault.</p><span className="bar busy"><i /></span></section>}
      {!busy && !link && <Claim err={err} setErr={setErr} />}
      {!busy && link && (
        <>
          <section className="card">
            <h1>This phone is linked to your vault</h1>
            <p className="sub">{link.name}. The link lasts until {new Date(link.expires_at * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}; after that, scan a new code on the computer.</p>
          </section>
          <Send cid={link.connection_id} />
          <Install />
          <section className="card row-card">
            <Link className="btn quiet" to="/app">Open your vault</Link>
            <button className="btn quiet" onClick={() => { api.signOut(); }}>Unlink this phone</button>
          </section>
        </>
      )}
      <p className="phone-foot">Readings go from this phone to the vault on your computer. Nothing is sent anywhere else.</p>
    </div>
  );
}

function Claim({ err, setErr }: { err: string | null; setErr: (e: string | null) => void }) {
  const [code, setCode] = useState("");
  const [addr, setAddr] = useState(api.base);
  const [busy, setBusy] = useState(false);
  const elsewhere = api.base.includes("127.0.0.1") || api.base.includes("localhost");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      api.base = addr.replace(/\/+$/, "").replace(/\/#.*$/, "");
      await api.claimPhone({ code: code.replace(/\D/g, "") }, deviceName());
    } catch (e2) {
      setErr(e2 instanceof Error && !/Failed to fetch|NetworkError|Load failed/i.test(e2.message) ? e2.message
        : "The vault didn't answer. Check that this phone is on the same Wi-Fi as the computer, and the address is right.");
    } finally { setBusy(false); }
  };
  return (
    <section className="card">
      <h1>Link this phone</h1>
      <p className="sub">On the computer, open Connect, choose Apple Health or Health Connect, and scan the code with this phone's camera. Or type the 6 digits shown beside it.</p>
      <form onSubmit={submit} className="claim">
        <label htmlFor="code">Pairing code</label>
        <input id="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,7}" maxLength={7} placeholder="000000"
          value={code} onChange={(e) => setCode(e.target.value)} />
        {(elsewhere || addr !== api.base) && (
          <>
            <label htmlFor="addr">Vault address, shown on the computer</label>
            <input id="addr" inputMode="url" autoCapitalize="off" autoCorrect="off" value={addr} onChange={(e) => setAddr(e.target.value)} />
          </>
        )}
        {err && <p className="error" role="alert">{err}</p>}
        <button className="btn" disabled={busy || code.replace(/\D/g, "").length !== 6}>{busy ? "Linking" : "Link this phone"}</button>
      </form>
    </section>
  );
}

function readSummary(st: NonNullable<UploadJob["stats"]>) {
  const parts = [`${st.records.toLocaleString()} records read`];
  if (st.older) parts.push(`${st.older.toLocaleString()} older than the range you chose`);
  if (st.unsupported) parts.push(`${st.unsupported.toLocaleString()} of kinds the vault doesn't keep`);
  if (st.bad) parts.push(`${st.bad.toLocaleString()} unreadable`);
  return parts.join(", ") + ". Sleep stages are joined into one record per night.";
}

const DAYS = [[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last year"], [0, "Everything"]] as const;

function Send({ cid }: { cid: string }) {
  const [days, setDays] = useState<number>(90);
  const [sent, setSent] = useState<{ name: string; pct: number } | null>(null);
  const [job, setJob] = useState<UploadJob | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const ios = isIOS(), android = isAndroid();

  useEffect(() => {
    if (!job || job.state !== "running") return;
    const t = setTimeout(async () => { try { setJob(await api.phoneJob(job.job_id)); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } }, 900);
    return () => clearTimeout(t);
  }, [job]);

  async function send(f: File | undefined) {
    if (!f) return;
    setErr(null); setJob(null); setSent({ name: f.name, pct: 0 });
    try {
      const j = await api.phoneUpload(cid, f, days || null, (a, b) => setSent({ name: f.name, pct: b ? Math.round((a / b) * 100) : 0 }));
      setJob(j);
    } catch (e) { setErr(e instanceof Error ? e.message : "The upload stopped."); }
    finally { setSent(null); }
  }

  return (
    <section className="card">
      <h2>Send your health data</h2>
      {ios && (
        <ol className="how">
          <li>Open the <b>Health</b> app and tap your picture, top right.</li>
          <li>Tap <b>Export All Health Data</b>, then <b>Export</b>. It can take a few minutes.</li>
          <li>Choose <b>Save to Files</b>, then come back here and pick <b>export.zip</b>.</li>
        </ol>
      )}
      {android && (
        <p className="sub">Health Connect can't be read by a website. Send a FIT, TCX, CSV or JSON export from your watch's app, or a heart-rate strap's file.</p>
      )}
      {!ios && !android && <p className="sub">Send an Apple Health export (export.zip), or a FIT, TCX, CSV or JSON file.</p>}
      <div className="field-row">
        <label htmlFor="days">How far back</label>
        <select id="days" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAYS.map(([d, l]) => <option key={d} value={d}>{l}</option>)}
        </select>
      </div>
      <label className="drop">
        <input type="file" accept={ios ? ".zip,.xml,application/zip" : ".zip,.xml,.fit,.tcx,.csv,.json"} disabled={!!sent || job?.state === "running"}
          onChange={(e) => { send(e.target.files?.[0]); e.target.value = ""; }} />
        <b>{ios ? "Choose export.zip" : "Choose a file"}</b>
        <span>{ios ? "From Files, where you saved the export" : "Apple Health export, FIT, TCX, CSV or JSON"}</span>
      </label>
      {sent && <div className="progress"><span>Sending {sent.name}</span><span className="bar"><i style={{ width: `${sent.pct}%` }} /></span><span className="num">{sent.pct}%</span></div>}
      {job && (
        <div className={`job ${job.state}`} aria-live="polite">
          {job.state === "running" && <><b>Reading {job.filename}</b><span>{job.read.toLocaleString()} records so far</span><span className="bar busy"><i /></span></>}
          {job.state === "done" && <><span className="ok-dot" aria-hidden="true"><Icon.check /></span><b>{(job.stored ?? 0).toLocaleString()} new readings stored</b>
            <span>{job.stats ? readSummary(job.stats) : "The file was read."}{job.stored === 0 ? " Nothing new: these were already in your vault." : ""}</span></>}
          {job.state === "failed" && <><b>That didn't work</b><span>{job.error}</span></>}
        </div>
      )}
      {err && <p className="error" role="alert">{err}</p>}
    </section>
  );
}

function Install() {
  const [, force] = useState(0);
  useEffect(() => onInstallChange(() => force((n) => n + 1)), []);
  if (installed()) return null;
  const ios = isIOS();
  return (
    <section className="card">
      <h2>Keep Tidewell on your home screen</h2>
      {canPrompt() ? (
        <>
          <p className="sub">It opens like an app, straight to this page.</p>
          <button className="btn" onClick={() => promptInstall()}>Install Tidewell</button>
        </>
      ) : ios ? (
        <ol className="how">
          <li>Tap <b>Share</b> at the bottom of Safari.</li>
          <li>Tap <b>Add to Home Screen</b>, then <b>Add</b>.</li>
        </ol>
      ) : (
        <p className="sub">Open your browser's menu and choose <b>Add to Home screen</b> or <b>Install app</b>.</p>
      )}
    </section>
  );
}
