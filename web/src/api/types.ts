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
  /** open_wearables:* only: whether Open Wearables answered just now, and the ways in to use when it didn't */
  ow_ready?: boolean; unavailable_reason?: string | null; fallbacks?: { adapter_id: string; name: string }[]; fallback_help?: string | null;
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

// ---------------------------------------------------------------- pairing
export type PairMode = "simulated" | "ble" | "oauth" | "phone" | "file";
export type StepState = "pending" | "active" | "done" | "failed" | "skipped";
export interface PairStep { key: string; label: string; state: StepState; detail: string | null; at: string | null }
export interface BleCandidate { address: string; name: string | null; rssi: number | null; profiles: string[] }
export interface PairSession {
  session_id: string; adapter_id: string; name: string; mode: PairMode;
  state: "running" | "success" | "failed" | "cancelled"; created_at: string; steps: PairStep[];
  connection_id: string | null; candidates: BleCandidate[] | null; code: string | null; authorization_url: string | null;
  result: { readings: number; metrics: { metric: Metric; label: string; n: number }[]; first_at: string; last_at: string } | null;
  error: string | null; params: Record<string, unknown>;
  /** phone mode: where the QR points (null once claimed, or when the phone can't reach the vault) */
  qr_url?: string | null; vault_url?: string | null; phone?: string | null;
  /** set when Open Wearables was off and pairing switched to a way in that works here */
  switched_from?: { adapter_id: string; name: string; reason: string | null; help: string | null; others: { adapter_id: string; name: string }[] } | null;
  /** an Open Wearables pairing that failed: other ways in for the same device */
  fallbacks?: { adapter_id: string; name: string }[]; fallback_help?: string | null;
  uploads?: { job_id: string; state: "running" | "done" | "failed"; filename: string; kind: string | null; read: number; stored: number | null; error: string | null }[];
}

// ---------------------------------------------------------------- intelligence v2
export interface ParamInfo { label: string; unit: string; min: number; max: number; stage: string }
export interface V2Params { params: Record<string, number>; defaults: Record<string, number>; info: Record<string, ParamInfo> }
export interface V2Stage { name: string; status: "ok" | "failed" | "skipped"; ms: number; summary: string }
export interface Point { date: string; value: number }
export interface PhysEntry {
  key: string; metric: string; label: string; unit: string; latest: Point; days: number; series: Point[];
  baseline: { mean: number; sd: number; n: number } | null; z: number | null;
  trend: { per_week: number; ci: [number, number]; n: number; p: number; direction: "up" | "down" | "flat" } | null;
}
export interface MonConn { connection_id: string; adapter_id: string; name: string; status: string; readings: number; last_reading_at: string | null; freshness_hours: number | null; stream_health: string[]; state: "ok" | "warn" | "bad" }
export interface MonMetric { metric: string; label: string; active: number; superseded: number; flagged: number; sources: number; days_with_data: number | null; coverage: number | null; last_reading_at: string | null; freshness_hours: number | null; state: "ok" | "warn" }
export interface RelPair { a: string; b: string; lag: 0 | 1; a_label: string; b_label: string; rho: number; p: number; q: number; n: number; ci: [number, number]; kept: boolean; strength: string; points: [number, number][] }
export interface ReadinessComp { key: string; label: string; weight: number; z: number | null; signed_clipped_z?: number; contribution: number | null }
export interface GraphNode { id: string; kind: "source" | "metric" | "derived"; label: string; value: number | null; unit: string; state: string; z?: number | null }
export interface GraphEdge { from: string; to: string; kind: "feeds" | "formula" | "correlation"; label: string; weight?: number; lag?: number; rho?: number; q?: number; n?: number }
export interface Insight { level: "info" | "watch" | "alert"; stage: string; refs: string[]; text: string }
export interface V2Run {
  version: 2; run_id: string; trigger: string; started_at: string; finished_at: string; fingerprint: string; reused?: boolean; demo?: boolean;
  params: Record<string, number>; param_info: Record<string, ParamInfo>; formulas: Record<string, string>; stages: V2Stage[];
  monitoring: { connections: MonConn[]; metrics: MonMetric[] } | null;
  physiology: Record<string, PhysEntry> | null;
  performance: {
    workouts: number; estimated_intensity: number;
    load: { series: Point[]; today: number; acute_mean: number; chronic_mean: number; history_days: number } | null;
    acwr: { value: number | null; band: [number, number]; state: string | null; note: string | null } | null;
    fitness: { value: number; series: number[] } | null; fatigue: { value: number; series: number[] } | null; form: { value: number } | null;
    readiness: { score: number | null; band?: string; components: ReadinessComp[]; series?: Point[]; note?: string } | null;
  } | null;
  relationships: { tested: number; kept: number; pairs: RelPair[]; series: string[]; too_short: string[] } | null;
  graph: { nodes: GraphNode[]; edges: GraphEdge[] };
  insights: Insight[] | null; disclaimer: string;
}
export interface V2HistoryItem { run_id: string; created_at: string; trigger: string; stages_ok: number; stages: number; insights: number; readiness: number | null; relationships: number }
