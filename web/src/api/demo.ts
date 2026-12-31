// A deterministic, in-browser stand-in for a Tier 1 vault, used when no local server answers.
// Same shapes as the real API, so every page renders identically in both modes.
import type {
  AdapterInfo, ChatReply, Connection, ConsentMatrix, Metric, Packet, PacketEvent, StatusInfo, Summary, SyncReport,
} from "./types";
import { METRIC_LABEL } from "../ui/metrics";

const ALL: Metric[] = ["heart_rate", "resting_hr", "hrv_rmssd", "hrv_sdnn", "spo2", "glucose", "bp_systolic",
  "bp_diastolic", "respiratory_rate", "body_temperature", "body_mass", "steps", "active_energy", "distance", "sleep", "workout"];

function rnd(seed: string) {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i++) h = Math.imul(h ^ seed.charCodeAt(i), 16777619);
  return ((h >>> 0) % 100000) / 100000;
}

const SUBJECT = "4c1e9a7b-2f63-4d8e-9b05-7a3c1d6e2f90";
const ADAPTERS: AdapterInfo[] = [
  { adapter_id: "os:healthkit", bridge: "os_aggregator", provider: "apple_healthkit", display_name: "Apple Health", metrics: ["heart_rate", "resting_hr", "hrv_sdnn", "spo2", "steps", "sleep", "workout"], auth: "os_permission", push_based: true, max_history_days: null, available: true, demo: false },
  { adapter_id: "os:health_connect", bridge: "os_aggregator", provider: "google_health_connect", display_name: "Health Connect", metrics: ["heart_rate", "resting_hr", "hrv_rmssd", "spo2", "steps", "sleep", "workout"], auth: "os_permission", push_based: true, max_history_days: 30, available: true, demo: false },
  { adapter_id: "open_wearables:garmin", bridge: "cloud_oauth", provider: "garmin", display_name: "Garmin", metrics: ["heart_rate", "resting_hr", "hrv_rmssd", "spo2", "steps", "sleep", "workout"], auth: "oauth", push_based: false, max_history_days: null, available: true, demo: false },
  { adapter_id: "open_wearables:oura", bridge: "cloud_oauth", provider: "oura", display_name: "Oura", metrics: ["heart_rate", "resting_hr", "hrv_rmssd", "sleep", "body_temperature"], auth: "oauth", push_based: false, max_history_days: null, available: true, demo: false },
  { adapter_id: "open_wearables:whoop", bridge: "cloud_oauth", provider: "whoop", display_name: "WHOOP", metrics: ["heart_rate", "resting_hr", "hrv_rmssd", "sleep", "workout"], auth: "oauth", push_based: false, max_history_days: null, available: true, demo: false },
  { adapter_id: "open_wearables:polar", bridge: "cloud_oauth", provider: "polar", display_name: "Polar", metrics: ["heart_rate", "sleep", "workout", "steps"], auth: "oauth", push_based: false, max_history_days: null, available: true, demo: false },
  { adapter_id: "ble:heart_rate", bridge: "direct_device", provider: "ble_heart_rate", display_name: "Chest strap (Bluetooth)", metrics: ["heart_rate", "hrv_rmssd"], auth: "ble", push_based: true, max_history_days: null, available: true, demo: false },
  { adapter_id: "ble:pulse_oximeter", bridge: "direct_device", provider: "ble_pulse_oximeter", display_name: "Pulse oximeter (Bluetooth)", metrics: ["spo2", "heart_rate"], auth: "ble", push_based: true, max_history_days: null, available: true, demo: false },
  { adapter_id: "ble:blood_pressure", bridge: "direct_device", provider: "ble_blood_pressure", display_name: "Blood-pressure cuff (Bluetooth)", metrics: ["bp_systolic", "bp_diastolic", "heart_rate"], auth: "ble", push_based: true, max_history_days: null, available: true, demo: false },
  { adapter_id: "ble:cgm", bridge: "direct_device", provider: "ble_cgm", display_name: "Glucose sensor (Bluetooth)", metrics: ["glucose"], auth: "ble", push_based: true, max_history_days: null, available: true, demo: false },
  { adapter_id: "file:import", bridge: "direct_device", provider: "file", display_name: "File import", metrics: ALL, auth: "file", push_based: true, max_history_days: null, available: true, demo: false },
];

const now = () => new Date();
const iso = (d: Date) => d.toISOString();
const day = (offset: number) => { const d = now(); d.setDate(d.getDate() - offset); return d.toISOString().slice(0, 10); };

function series(metric: Metric, base: number, amp: number, round = 1, sum = false): Summary[Metric] {
  const days = Array.from({ length: 30 }, (_, i) => {
    const off = 29 - i;
    const wobble = Math.sin(i / 4.2) * amp * 0.5 + (rnd(metric + off) - 0.5) * amp;
    const v = Math.round((base + wobble) * round) / round;
    return { date: day(off), value: v, min: v - amp * 0.6, max: v + amp * 0.6, n: sum ? 96 : 288, agg: (sum ? "sum" : "mean") as "sum" | "mean" };
  });
  const vals = days.map((d) => d.value);
  const avg = (a: number[]) => Math.round((a.reduce((s, x) => s + x, 0) / a.length) * 100) / 100;
  return { unit: "", days, latest_day: days[29], avg_7d: avg(vals.slice(-7)), avg_prev_7d: avg(vals.slice(-14, -7)) };
}

class DemoVault {
  consent: ConsentMatrix = {
    state: "partial",
    metrics: Object.fromEntries(ALL.map((m) => [m, { collect: true, share: !["steps", "body_mass", "glucose"].includes(m) }])) as ConsentMatrix["metrics"],
  };
  connections: Connection[] = [
    this.conn("demo-watch", "open_wearables:garmin", "cloud_oauth", "garmin", "active", ["timeseries", "sleep", "workouts"]),
    this.conn("demo-ring", "open_wearables:oura", "cloud_oauth", "oura", "active", ["timeseries", "sleep"]),
    this.conn("demo-strap", "ble:heart_rate", "direct_device", "ble_heart_rate", "active", ["inbox"]),
    this.conn("demo-phone", "os:healthkit", "os_aggregator", "apple_healthkit", "suspected_revoked", ["inbox"]),
  ];

  conn(id: string, adapter: string, bridge: Connection["bridge"], provider: string, status: Connection["status"], streams: string[]): Connection {
    const back = new Date(now().getTime() - 30 * 864e5).toISOString();
    return {
      connection_id: id, adapter_id: adapter, bridge, provider, status, granted_scopes: [], connected_at: back, last_error: null,
      streams: streams.map((s) => ({
        stream: s, state: "idle",
        health: status === "suspected_revoked" ? "suspected_revoked" : "ok",
        high_water_utc: iso(now()), backfill_from_utc: back, backfill_done_utc: back, attempts: 0, next_attempt_at: null,
        last_error: null, last_nonempty_at: status === "suspected_revoked" ? new Date(now().getTime() - 3 * 864e5).toISOString() : iso(now()),
      })),
    };
  }

  summary(): Summary {
    return {
      heart_rate: { ...series("heart_rate", 68, 6)!, unit: "/min" },
      resting_hr: { ...series("resting_hr", 56, 3)!, unit: "/min" },
      hrv_rmssd: { ...series("hrv_rmssd", 48, 12)!, unit: "ms" },
      spo2: { ...series("spo2", 97.2, 1, 10)!, unit: "%" },
      steps: { ...series("steps", 8400, 3600, 1, true)!, unit: "{steps}" },
      sleep: { ...series("sleep", 7.1 * 3600, 2400, 1, true)!, unit: "s" },
      respiratory_rate: { ...series("respiratory_rate", 14.5, 1.4, 10)!, unit: "/min" },
    };
  }

  status(): StatusInfo {
    return {
      subject_uid: SUBJECT, consent_state: this.consent.state,
      events: { heart_rate: { active: 17280, superseded: 8640 }, resting_hr: { active: 30, superseded: 58 },
        hrv_rmssd: { active: 1440, superseded: 0 }, spo2: { active: 2160, superseded: 410 }, steps: { active: 2880, superseded: 2880 },
        sleep: { active: 30, superseded: 60 }, respiratory_rate: { active: 1080, superseded: 0 } },
      outbox: { sent: { packets: 41, events: 19832 }, queued: { packets: 2, events: 604 } },
    };
  }

  preview(): Packet {
    const evs: PacketEvent[] = Array.from({ length: 6 }, (_, i) => {
      const t = new Date(now().getTime() - (6 - i) * 300_000);
      const m: Metric = i === 4 ? "spo2" : i === 5 ? "hrv_rmssd" : "heart_rate";
      return {
        event_id: (rnd("e" + i) * 1e16).toString(16).padStart(14, "0").slice(0, 14) + "a1f0c2d39e4b5a67".slice(i, i + 18),
        metric: m, kind: "sample", start_utc: t.toISOString(), end_utc: t.toISOString(), tz_offset: "+05:30",
        local_date: day(0), value: m === "spo2" ? 97 : m === "hrv_rmssd" ? 51.4 : 64 + i, unit: m === "spo2" ? "%" : m === "hrv_rmssd" ? "ms" : "/min",
        source: { bridge: i % 2 ? "cloud_oauth" : "direct_device", provider: i % 2 ? "open_wearables:oura" : "ble_heart_rate",
          device_model: i % 2 ? "Oura Gen4" : "Polar H10", device_type: i % 2 ? "ring" : "strap", app: null,
          device_id: i % 2 ? "8b31f0e27c4d9a15" : "3f9a1c0d5e2b7a44" },
        quality: { confidence: i % 2 ? 0.85 : 0.95, method: m === "hrv_rmssd" ? "derived" : "measured", flags: m === "hrv_rmssd" ? ["ultra_short_window"] : [] },
        raw_sha256: (rnd("r" + i) * 1e18).toString(16).padEnd(16, "7") + "c0ffee5eed2b1a0f9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b",
      };
    });
    return { schema: "tier1.packet/1", packet_id: "preview", subject_uid: SUBJECT, created_at: iso(now()), events: evs,
      retractions: ["5d2e81c94a7b3f06e1d0c9b8a7f6e5d4"], consent_withdrawals: [] };
  }

  chat(q: string): ChatReply {
    const s = this.summary();
    const ql = q.toLowerCase();
    const fmt = (m: Metric, v: number) => m === "sleep" ? `${Math.floor(v / 3600)} h ${String(Math.round((v % 3600) / 60)).padStart(2, "0")} min`
      : m === "steps" ? `${Math.round(v).toLocaleString()} steps` : `${v.toFixed(1)} ${m === "spo2" ? "%" : m === "hrv_rmssd" ? "ms" : "per min"}`;
    const pick: [Metric, string[]][] = [["resting_hr", ["resting"]], ["hrv_rmssd", ["hrv", "variability"]], ["spo2", ["oxygen", "spo2"]],
      ["sleep", ["sleep", "slept"]], ["steps", ["steps", "walk"]], ["respiratory_rate", ["breath"]], ["heart_rate", ["heart", "pulse", "bpm"]]];
    const m = pick.find(([, w]) => w.some((x) => ql.includes(x)))?.[0];
    if (ql.includes("device") || ql.includes("connected")) {
      return { source: "demo", answer: `4 connections: Garmin and Oura through their accounts, a chest strap over Bluetooth, and Apple Health, which has been silent for 3 days while it used to send data daily, so its access may have been removed. Check it on the Sync page.` };
    }
    if (!m) return { source: "demo", answer: `I describe the data in your vault. Ask about one type, for example your resting heart rate, sleep or HRV this week.` };
    const x = s[m]!;
    const word = x.latest_day!.agg === "sum" ? "total" : "average";
    const ch = x.avg_prev_7d ? ((x.avg_7d! - x.avg_prev_7d) / x.avg_prev_7d) * 100 : 0;
    return { source: "demo", answer: `Yesterday your ${word} ${METRIC_LABEL[m].toLowerCase()} was ${fmt(m, x.latest_day!.value)}. The 7-day ${word} is ${fmt(m, x.avg_7d!)}, ${Math.abs(ch) < 1 ? "about the same as" : `${Math.abs(ch).toFixed(0)}% ${ch > 0 ? "higher" : "lower"} than`} the week before. This describes your device data only; it is not medical advice.` };
  }

  sync(): SyncReport[] {
    return this.connections.map((c) => ({ connection_id: c.connection_id, adapter_id: c.adapter_id, status: c.status, message: null,
      streams: c.streams.map((s) => ({ stream: s.stream, mode: "incremental", fetched: c.status === "active" ? 24 + Math.round(rnd(s.stream) * 40) : 0,
        stored: c.status === "active" ? 24 : 0, health: s.health, reason: s.health === "ok" ? "data received" : "this data type stopped while others still arrive", error: null })) }));
  }
}

export const demo = new DemoVault();
export const DEMO_ADAPTERS = ADAPTERS;
export const DEMO_SUBJECT = SUBJECT;
