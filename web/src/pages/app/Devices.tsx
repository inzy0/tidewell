import { useState } from "react";
import { api } from "../../api/client";
import type { AdapterInfo, Bridge, Connection } from "../../api/types";
import { useAsync } from "../../ui/useAsync";
import { BRIDGE_COPY, HEALTH_COPY, METRIC_LABEL } from "../../ui/metrics";
import { Icon } from "../../ui/icons";
import { setStage, useStage } from "../../three/store";
import type { DeviceKind } from "../../three/devices/Devices";
import PhotoMode from "../PhotoMode";

export const KINDS: { kind: DeviceKind; label: string; match: (a: AdapterInfo) => boolean }[] = [
  { kind: "watch", label: "A watch", match: (a) => /garmin|polar|suunto|coros|apple|health_connect|samsung|fitbit|google/.test(a.provider) },
  { kind: "ring", label: "A ring", match: (a) => /oura|ultrahuman|ring/.test(a.provider) },
  { kind: "strap", label: "A chest or arm strap", match: (a) => /ble_heart_rate|whoop|polar/.test(a.provider) },
  { kind: "phone", label: "Just my phone", match: (a) => a.bridge === "os_aggregator" },
  { kind: "patch", label: "A glucose sensor", match: (a) => a.metrics.includes("glucose") && a.provider !== "file" },
  { kind: "oximeter", label: "An oximeter or cuff", match: (a) => /pulse_oximeter|blood_pressure/.test(a.provider) },
];
const BRIDGES: Bridge[] = ["os_aggregator", "cloud_oauth", "direct_device"];
const STATUS: Record<Connection["status"], { text: string; tone: string }> = {
  active: { text: "Receiving", tone: "ok" }, partial: { text: "Some data types off", tone: "warn" }, pending: { text: "Waiting for sign-in", tone: "" },
  suspected_revoked: { text: "Access may have been removed", tone: "warn" }, revoked: { text: "Access removed", tone: "bad" },
  error: { text: "Needs attention", tone: "bad" }, disconnected: { text: "Disconnected", tone: "" },
};

export default function Devices() {
  const { device } = useStage();
  const bridges = useAsync(() => api.bridges());
  const conns = useAsync(() => api.connections());
  const [note, setNote] = useState<string | null>(null);
  const [photo, setPhoto] = useState(false);
  const pick = KINDS.find((k) => k.kind === device) ?? KINDS[0];
  const live = (conns.data ?? []).filter((c) => c.status !== "disconnected");
  const has = new Set(live.map((c) => c.adapter_id));

  async function connect(a: AdapterInfo) {
    setNote(null);
    try {
      const r = await api.connect(a.adapter_id);
      if (r.authorization_url) { window.open(r.authorization_url, "_blank", "noopener"); setNote(`Finish signing in to ${a.display_name} in the new tab, then run a sync.`); }
      else setNote(r.message ?? `${a.display_name} connected.`);
      conns.reload();
    } catch (e) { setNote(e instanceof Error ? e.message : "Couldn't connect."); }
  }

  return (
    <>
      <header className="page-head enter">
        <h1>What do you wear?</h1>
        <p>Pick a device to see how it reaches your vault. Click one on the stage to look closer.</p>
      </header>

      <div className="device-picker enter" role="group" aria-label="Device type">
        {KINDS.map((k) => (
          <button key={k.kind} aria-pressed={device === k.kind} onClick={() => setStage({ device: k.kind })}>{k.label}</button>
        ))}
        <button onClick={() => setPhoto(true)} style={{ display: "inline-flex", gap: "0.4rem", alignItems: "center" }}>
          <span style={{ width: 18, display: "inline-flex" }}><Icon.camera /></span>Photo mode
        </button>
      </div>

      {note && <p className="notice enter" role="status">{note}</p>}

      <section className="panel enter" aria-labelledby="ways-in">
        <h2 id="ways-in">Ways to connect {pick.label.toLowerCase().replace(/^a |^an |^just /, "")}</h2>
        {bridges.error && <p className="error">Couldn't list devices: {bridges.error}</p>}
        <div className="bridges">
          {BRIDGES.map((b) => {
            const list = (bridges.data?.[b] ?? []).filter((a) => pick.match(a) || a.provider === "file");
            if (!list.length) return null;
            return (
              <div key={b} style={{ marginTop: "0.9rem" }}>
                <h3 style={{ font: "600 var(--step-0) var(--display)" }}>{BRIDGE_COPY[b].name}</h3>
                <p className="sub">{BRIDGE_COPY[b].line}</p>
                <div className="adapter-list">
                  {list.map((a) => (
                    <button key={a.adapter_id} className={`adapter ${has.has(a.adapter_id) ? "on" : ""}`} onClick={() => connect(a)}
                      disabled={!a.available} title={a.available ? undefined : "Not available on this computer"}>
                      <b>{a.display_name}</b>
                      <span>{a.demo ? "Simulated, for trying Tidewell out" : has.has(a.adapter_id) ? "Connected. Click to add another." : a.metrics.slice(0, 3).map((m) => METRIC_LABEL[m]).join(", ") + (a.metrics.length > 3 ? ` and ${a.metrics.length - 3} more` : "")}</span>
                    </button>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="panel enter" aria-labelledby="connected">
        <h2 id="connected">Connected</h2>
        {live.length === 0 && <p className="sub">Nothing connected yet. Choose a device above.</p>}
        {live.map((c) => (
          <div className="conn" key={c.connection_id}>
            <div>
              <b>{(bridges.data && Object.values(bridges.data).flat().find((a) => a.adapter_id === c.adapter_id)?.display_name) ?? c.provider}</b>
              <p className={`status ${STATUS[c.status].tone}`}>{STATUS[c.status].text}</p>
            </div>
            <button className="btn quiet small" onClick={async () => { await api.disconnect(c.connection_id, false); conns.reload(); }}>Disconnect</button>
            <div className="streams">
              {c.streams.map((s) => <span key={s.stream} className={`chip ${HEALTH_COPY[s.health].tone}`}>{s.stream}: {HEALTH_COPY[s.health].text}</span>)}
            </div>
          </div>
        ))}
      </section>

      {photo && <PhotoMode kind={device} name={pick.label.replace(/^A |^An |^Just my /, "").replace(/^./, (c) => c.toUpperCase())} onClose={() => setPhoto(false)} />}
    </>
  );
}
