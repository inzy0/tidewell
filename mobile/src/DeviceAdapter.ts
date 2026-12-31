/**
 * The DeviceAdapter contract, TypeScript side (phone app). Mirrors tier1/adapters/base.py
 * one-to-one so a connector can live on either side of the HTTP boundary.
 *
 *   connect(ctx, params)            -> ConnectResult      pairing / OAuth / OS permission sheet
 *   checkPermissions(ctx)           -> PermissionReport   what the provider/OS allows now
 *   sync(ctx, stream, cursor, win)  -> SyncPage           one page of raw provider payloads
 *   normalize(item, ctx)            -> CanonicalRecord[]  raw -> canonical
 *   revoke(ctx)                     -> void
 */

export type Bridge = "os_aggregator" | "cloud_oauth" | "direct_device";
export type RecordKind = "sample" | "interval" | "daily_total" | "session";
export type Method = "measured" | "derived" | "provider_computed" | "user_entered";
export type Metric =
  | "heart_rate" | "resting_hr" | "hrv_rmssd" | "hrv_sdnn" | "spo2" | "glucose"
  | "bp_systolic" | "bp_diastolic" | "respiratory_rate" | "body_temperature" | "body_mass"
  | "steps" | "active_energy" | "distance" | "sleep" | "workout";

/** Canonical unit per metric (UCUM). Must match tier1/units.py. */
export const CANONICAL_UNIT: Record<Metric, string> = {
  heart_rate: "/min", resting_hr: "/min", hrv_rmssd: "ms", hrv_sdnn: "ms", spo2: "%", glucose: "mmol/L",
  bp_systolic: "mm[Hg]", bp_diastolic: "mm[Hg]", respiratory_rate: "/min", body_temperature: "Cel",
  body_mass: "kg", steps: "{steps}", active_energy: "kJ", distance: "m", sleep: "s", workout: "s",
};

export interface Source {
  bridge: Bridge;
  provider: string;
  device_model?: string | null;
  device_type?: string | null;
  app?: string | null;
  device_id?: string | null; // pseudonymized before it leaves Tier 1
}

export interface Quality {
  confidence: number; // 0..1
  method: Method;
  sampling_rate_hz?: number | null;
  sampling_interval_s?: number | null;
  flags: string[];
}

/** The `normalized` column, schema_version 1.0. */
export interface CanonicalRecord {
  schema_version: "1.0";
  metric: Metric;
  kind: RecordKind;
  start_utc: string; // ISO-8601, UTC, ms, "Z"
  end_utc: string;
  tz_offset: string; // "+05:30"
  local_date: string; // YYYY-MM-DD in tz_offset
  value: number | null;
  unit: string; // CANONICAL_UNIT[metric]
  components: Record<string, unknown>;
  source: Source;
  quality: Quality;
}

export interface Capabilities {
  metrics: Metric[];
  auth: "oauth" | "os_permission" | "ble" | "file" | "none";
  pushBased: boolean;
  supportsBackfill: boolean;
  maxHistoryDays?: number | null;
}

export interface AdapterContext {
  connectionId: string;
  secrets: Record<string, unknown>;
  permissionMeta: Record<string, unknown>;
  allowedMetrics: Set<Metric>; // consent.collect ∩ provider grant
  now: Date;
}

export interface ConnectResult {
  status: "active" | "pending";
  secrets?: Record<string, unknown>;
  grantedScopes?: Metric[];
  permissionMeta?: Record<string, unknown>;
  authorizationUrl?: string;
  message?: string;
}

export interface PermissionReport {
  granted: Metric[];
  denied: Metric[];
  unknown: Metric[]; // e.g. HealthKit never discloses read denial
  providerStatus?: "active" | "revoked" | "expired" | "not_connected";
}

export interface SyncWindow { start: Date; end: Date; }
export interface RawItem { stream: string; payload: Record<string, unknown>; }
export interface SyncPage { items: RawItem[]; nextCursor: string | null; hasMore: boolean; }

export class TransientError extends Error { constructor(msg: string, public retryAfterS?: number) { super(msg); } }
export class AuthRevokedError extends Error {}

export interface DeviceAdapter {
  readonly adapterId: string;
  readonly bridge: Bridge;
  readonly provider: string;
  readonly displayName: string;
  readonly capabilities: Capabilities;
  connect(ctx: AdapterContext, params: Record<string, unknown>): Promise<ConnectResult>;
  checkPermissions(ctx: AdapterContext): Promise<PermissionReport>;
  streams(metrics: Set<Metric>): string[];
  sync(ctx: AdapterContext, stream: string, cursor: string | null, window: SyncWindow): Promise<SyncPage>;
  /** Phone-side adapters may leave this to Tier 1 (push raw payloads; Tier 1 normalizes). */
  normalize?(item: RawItem, ctx: AdapterContext): CanonicalRecord[];
  revoke(ctx: AdapterContext): Promise<void>;
}
