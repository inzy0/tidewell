import type { Metric } from "../api/types";

export const METRIC_LABEL: Record<Metric, string> = {
  heart_rate: "Heart rate", resting_hr: "Resting heart rate", hrv_rmssd: "HRV (RMSSD)", hrv_sdnn: "HRV (SDNN)",
  spo2: "Blood oxygen", glucose: "Glucose", bp_systolic: "Blood pressure, systolic", bp_diastolic: "Blood pressure, diastolic",
  respiratory_rate: "Breathing rate", body_temperature: "Body temperature", body_mass: "Weight", steps: "Steps",
  active_energy: "Active energy", distance: "Distance", sleep: "Sleep", workout: "Workouts",
};

export const UNIT_LABEL: Record<string, string> = {
  "/min": "per min", "mm[Hg]": "mmHg", Cel: "°C", "{steps}": "steps", s: "", ms: "ms", "%": "%", "mmol/L": "mmol/L", kg: "kg", kJ: "kJ", m: "m",
};

export function fmtValue(metric: Metric, v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "–";
  if (metric === "sleep" || metric === "workout") {
    const mins = Math.round(v / 60);
    return `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, "0")}m`;
  }
  if (metric === "steps") return Math.round(v).toLocaleString();
  if (metric === "spo2" || metric === "respiratory_rate" || metric === "body_temperature" || metric === "glucose") return v.toFixed(1);
  return Math.round(v).toString();
}

export const BRIDGE_COPY = {
  os_aggregator: { name: "Phone health store", line: "Apple Health or Health Connect, read on your phone and pushed to your vault." },
  cloud_oauth: { name: "Device account", line: "Sign in to Garmin, Oura, WHOOP, Polar and more. Your own Open Wearables server does the syncing." },
  direct_device: { name: "Direct from the device", line: "Bluetooth straps, cuffs, oximeters and glucose sensors, or a file you export." },
} as const;

export const HEALTH_COPY = {
  ok: { tone: "ok", text: "Receiving" },
  no_activity: { tone: "quiet", text: "No new data" },
  suspected_revoked: { tone: "warn", text: "Access may be removed" },
  revoked: { tone: "bad", text: "Access removed" },
  unknown: { tone: "quiet", text: "Not checked yet" },
} as const;
