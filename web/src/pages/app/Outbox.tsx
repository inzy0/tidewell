import { useState } from "react";
import { api } from "../../api/client";
import { useAsync } from "../../ui/useAsync";

export default function Outbox() {
  const pkt = useAsync(() => api.preview());
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send() {
    setBusy(true); setMsg(null);
    try {
      const p = await api.packageOutbox();
      const f = await api.flush();
      setMsg(f.note ?? `${p.packets.length} packet${p.packets.length === 1 ? "" : "s"} prepared. ${f.sent ?? 0} sent${f.retry_later ? `, ${f.retry_later} will retry` : ""}.`);
      pkt.reload();
    } catch (e) { setMsg(e instanceof Error ? e.message : "Couldn't send."); } finally { setBusy(false); }
  }

  return (
    <>
      <header className="page-head enter">
        <h1>What leaves your vault</h1>
        <p>This is the exact packet research would receive next. It is checked for names, emails, phone numbers and serials before it can be sent.</p>
      </header>

      <section className="panel enter">
        <div className="keep-send">
          <div>
            <h3>Stays here</h3>
            <ul><li>Your name, email and phone</li><li>Device serial numbers and account sign-ins</li><li>Raw files you imported</li><li>Readings you chose not to share</li></ul>
          </div>
          <div>
            <h3>Can be shared</h3>
            <ul><li>Readings you allow, in standard units</li><li>Time, with your local time offset</li><li>Device type and model, not its serial</li><li>A random subject number</li></ul>
          </div>
        </div>
      </section>

      <section className="panel enter" aria-labelledby="next">
        <div className="row spread">
          <div>
            <h2 id="next">Next packet</h2>
            <p className="sub">{pkt.data ? `${pkt.data.events.length} readings, ${pkt.data.retractions.length} retractions, ${pkt.data.consent_withdrawals.length} withdrawals` : "Preparing preview"}</p>
          </div>
          <button className="btn" onClick={send} disabled={busy || !pkt.data?.events.length}>{busy ? "Sending" : "Send to research"}</button>
        </div>
        {msg && <p className="notice" role="status" style={{ marginTop: "0.9rem" }}>{msg}</p>}
        {pkt.error && <p className="error">{pkt.error}</p>}
        {pkt.data && <pre className="packet" style={{ marginTop: "0.9rem" }} tabIndex={0} aria-label="Packet contents">{JSON.stringify({ ...pkt.data, events: pkt.data.events.slice(0, 4) }, null, 2)}{pkt.data.events.length > 4 ? `\n… and ${pkt.data.events.length - 4} more readings` : ""}</pre>}
      </section>
    </>
  );
}
