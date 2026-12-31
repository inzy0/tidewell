export type Metric =
  | "heart_rate" | "resting_hr" | "hrv_rmssd" | "hrv_sdnn" | "spo2" | "glucose"
  | "bp_systolic" | "bp_diastolic" | "respiratory_rate" | "body_temperature" | "body_mass"
  | "steps" | "active_energy" | "distance" | "sleep" | "workout";

export type Bridge = "os_aggregator" | "cloud_oauth" | "direct_device";

export interface AdapterInfo {
  adapter_id: string;
  bridge: Bridge;
  provider: string;
  display_name: string;
  metrics: Metric[];
  auth: string;
  push_based: boolean;
  max_history_days: number | null;
  available: boolean;
  demo: boolean;
}

export interface StreamState {
  stream: string;
  state: string;
  health: "unknown" | "ok" | "no_activity" | "suspected_revoked" | "revoked";
  high_water_utc: string | null;
  backfill_from_utc: string | null;
  backfill_done_utc: string | null;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  last_nonempty_at: string | null;
}

export interface Connection {
  connection_id: string;
  adapter_id: string;
  bridge: Bridge;
  provider: string;
  status: "pending" | "active" | "partial" | "revoked" | "suspected_revoked" | "error" | "disconnected";
  granted_scopes: Metric[];
  connected_at: string;
  last_error: string | null;
  streams: StreamState[];
}

export interface ConsentMatrix {
  state: "zero" | "partial" | "full";
  metrics: Record<Metric, { collect: boolean; share: boolean }>;
}

export interface DayPoint { date: string; value: number; min: number; max: number; n: number; agg: "sum" | "mean"; }
export interface MetricSummary {
  unit: string;
  days: DayPoint[];
  latest_day: DayPoint | null;
  avg_7d: number | null;
  avg_prev_7d: number | null;
}
export type Summary = Partial<Record<Metric, MetricSummary>>;

export interface StatusInfo {
  subject_uid: string;
  consent_state: string;
  events: Partial<Record<Metric, { active: number; superseded: number }>>;
  outbox: Record<string, { packets: number; events: number }>;
}

export interface PacketEvent {
  event_id: string;
  metric: Metric;
  kind: string;
  start_utc: string;
  end_utc: string;
  tz_offset: string;
  local_date: string;
  value: number | null;
  unit: string;
  source: { bridge: Bridge; provider: string; device_model: string | null; device_type: string | null; app: string | null; device_id: string | null };
  quality: { confidence: number; method: string; flags: string[] };
  raw_sha256: string;
}

export interface Packet {
  schema: string;
  packet_id: string;
  subject_uid: string;
  created_at: string;
  events: PacketEvent[];
  retractions: string[];
  consent_withdrawals: string[];
}

export interface ChatReply { answer: string; source: "vault" | "local_llm" | "demo"; note?: string }

export interface SyncReport {
  connection_id: string;
  adapter_id: string;
  status: string;
  message: string | null;
  streams: { stream: string; mode: string; fetched: number; stored: number; health: string; reason: string; error: string | null }[];
}
