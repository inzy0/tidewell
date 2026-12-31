import { DEMO_ADAPTERS, DEMO_SUBJECT, demo } from "./demo";
import type { AdapterInfo, ChatReply, Connection, ConsentMatrix, Packet, PairSession, StatusInfo, Summary, SyncReport, V2HistoryItem, V2Params, V2Run } from "./types";
import { demoPair, demoV2 } from "./demoV2";

// Where the vault is. The vault serves this site itself (on 127.0.0.1:8780, on the home network for a
// paired phone, or behind a public https address), so there it is the same origin. The public copy on
// GitHub Pages and the dev server reach the vault on this computer at 127.0.0.1:8780.
const ELSEWHERE = location.hostname.endsWith("github.io") || ["5173", "5174", "4173"].includes(location.port);
const DEFAULT_BASE = ELSEWHERE ? "http://127.0.0.1:8780" : location.origin;

// "offline": no vault answered. The sample vault only opens when someone asks for it.
export type Mode = "unknown" | "live" | "offline" | "demo";
/** Why the public site can't reach the vault: nothing answered, or the browser refused to ask. */
export type Blocked = "none" | "denied" | "prompt" | "unknown";

export type PhoneLink = { token: string; subject: string; connection_id: string; adapter_id: string; name: string; expires_at: number; base: string };

class Client {
  base = localStorage.getItem("tidewell.api") || DEFAULT_BASE;
  mode: Mode = "unknown";
  token: string | null = sessionStorage.getItem("tidewell.token");
  subject: string | null = sessionStorage.getItem("tidewell.subject");
  phone: PhoneLink | null = readPhone();

  constructor() {
    if (this.token === "demo") { this.token = null; this.subject = null; this.persist(); }   // never resume a sample session
    if (!this.token && this.phone) { this.token = this.phone.token; this.subject = this.phone.subject; this.base = this.phone.base; }
  }
  private listeners = new Set<() => void>();

  onChange(fn: () => void) { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; }
  private emit() { this.listeners.forEach((f) => f()); }

  blocked: Blocked = "none";

  /** Chromium asks before a public site may call 127.0.0.1 ("local network access"). Read that state. */
  async networkPermission(): Promise<Blocked> {
    if (!ELSEWHERE || !navigator.permissions) return "none";
    try {
      const st = await navigator.permissions.query({ name: "local-network-access" as PermissionName });
      return st.state === "granted" ? "none" : st.state === "denied" ? "denied" : "prompt";
    } catch { return "unknown"; }   // a browser without the permission: nothing to ask for
  }

  async probe(): Promise<Mode> {
    try {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 1500);
      const r = await fetch(`${this.base}/api/health`, { signal: ctl.signal });
      clearTimeout(t);
      // only a real Tier 1 counts: another local app answering on the port must not be mistaken for it
      const body = r.ok ? await r.json().catch(() => null) : null;
      this.mode = body?.service === "tier1" ? "live" : "offline";
    } catch {
      this.mode = "offline";
    }
    this.blocked = this.mode === "live" ? "none" : await this.networkPermission();
    this.emit();
    return this.mode;
  }

  useDemo() { this.mode = "demo"; this.token = "demo"; this.subject = DEMO_SUBJECT; this.persist(); this.emit(); }
  get signedIn() { return !!this.token; }

  private persist() {
    if (this.token) sessionStorage.setItem("tidewell.token", this.token); else sessionStorage.removeItem("tidewell.token");
    if (this.subject) sessionStorage.setItem("tidewell.subject", this.subject); else sessionStorage.removeItem("tidewell.subject");
  }

  private async req<T>(path: string, init: RequestInit = {}): Promise<T> {
    const r = await fetch(`${this.base}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}), ...(init.headers || {}) },
    });
    const body = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
    if (r.status === 401 && this.token) { this.signOut(); }
    if (!r.ok) throw new Error(typeof body === "object" && body?.detail ? String(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `Request failed (${r.status})`);
    return body as T;
  }

  async register(login: string, password: string, display_name?: string, email?: string) {
    const r = await this.req<{ token: string; subject_uid: string }>("/api/auth/register", { method: "POST", body: JSON.stringify({ login, password, display_name: display_name || null, email: email || null }) });
    this.token = r.token; this.subject = r.subject_uid; this.persist(); this.emit();
  }
  async login(login: string, password: string) {
    const r = await this.req<{ token: string; subject_uid: string }>("/api/auth/login", { method: "POST", body: JSON.stringify({ login, password }) });
    this.token = r.token; this.subject = r.subject_uid; this.persist(); this.emit();
  }
  signOut() {
    if (this.mode === "live" && this.token && this.token !== "demo") fetch(`${this.base}/api/auth/lock`, { method: "POST", headers: { Authorization: `Bearer ${this.token}` } }).catch(() => {});
    if (this.phone && this.token === this.phone.token) { this.phone = null; localStorage.removeItem("tidewell.phone"); }
    this.token = null; this.subject = null; this.persist(); this.emit();
  }

  // ---------------------------------------------------------------- phone
  /** Claim the code a computer is showing. The phone gets its own session for the same vault. */
  async claimPhone(code: { token?: string; code?: string }, device: string) {
    const r = await this.req<Omit<PhoneLink, "base">>("/api/phone/claim", { method: "POST", body: JSON.stringify({ ...code, device }) });
    this.phone = { ...r, base: this.base };
    localStorage.setItem("tidewell.phone", JSON.stringify(this.phone));
    this.token = r.token; this.subject = r.subject; this.persist(); this.emit();
    return this.phone;
  }
  /** Stream a file to the vault (an Apple Health export can be hundreds of MB), reporting progress. */
  phoneUpload(cid: string, file: File, days: number | null, onProgress: (sent: number, total: number) => void): Promise<UploadJob> {
    return new Promise((resolve, reject) => {
      const q = new URLSearchParams({ filename: file.name, tz_offset: tzOffset() });
      if (days) q.set("days", String(days)); else q.set("days", "36500");
      const x = new XMLHttpRequest();
      x.open("PUT", `${this.base}/api/phone/upload/${cid}?${q}`);
      if (this.token) x.setRequestHeader("Authorization", `Bearer ${this.token}`);
      x.setRequestHeader("Content-Type", "application/octet-stream");
      x.upload.onprogress = (e) => onProgress(e.loaded, e.total || file.size);
      x.onload = () => {
        let body: { detail?: string } & Partial<UploadJob> = {};
        try { body = JSON.parse(x.responseText); } catch { /* not json */ }
        if (x.status === 401) { this.signOut(); reject(new Error("This phone's link has ended. Scan a new code on the computer.")); return; }
        if (x.status >= 400) reject(new Error(body.detail || `Upload failed (${x.status})`)); else resolve(body as UploadJob);
      };
      x.onerror = () => reject(new Error("The vault didn't answer. Check that the phone is on the same Wi-Fi as the computer and the vault is running."));
      x.send(file);
    });
  }
  phoneJob = (id: string): Promise<UploadJob> => this.req(`/api/phone/upload/${id}`);

  private get isDemo() { return this.mode === "demo" || this.token === "demo"; }

  bridges = (): Promise<Record<string, AdapterInfo[]>> => this.isDemo
    ? Promise.resolve(DEMO_ADAPTERS.reduce((acc, a) => { (acc[a.bridge] ||= []).push(a); return acc; }, {} as Record<string, AdapterInfo[]>))
    : this.req("/api/bridges");
  connections = (): Promise<Connection[]> => this.isDemo ? Promise.resolve(structuredClone(demo.connections)) : this.req("/api/connections");
  connect = async (adapter_id: string, params: Record<string, unknown> = {}) => {
    if (this.isDemo) {
      const a = DEMO_ADAPTERS.find((x) => x.adapter_id === adapter_id)!;
      demo.connections.push(demo.conn(`demo-${Date.now()}`, adapter_id, a.bridge, a.provider, a.auth === "oauth" ? "pending" : "active", a.auth === "oauth" ? ["timeseries"] : ["inbox"]));
      return { connection_id: "demo", status: a.auth === "oauth" ? "pending" : "active", authorization_url: null, message: a.auth === "oauth" ? `In the live app this opens the ${a.display_name} sign-in.` : "Connected." };
    }
    return this.req<{ connection_id: string; status: string; authorization_url: string | null; message: string | null }>("/api/connections", { method: "POST", body: JSON.stringify({ adapter_id, params }) });
  };
  disconnect = async (id: string, purge: boolean) => {
    if (this.isDemo) { demo.connections = demo.connections.map((c) => c.connection_id === id ? { ...c, status: "disconnected" } : c); return; }
    await this.req(`/api/connections/${id}?purge=${purge}`, { method: "DELETE" });
  };
  consent = (): Promise<ConsentMatrix> => this.isDemo ? Promise.resolve(structuredClone(demo.consent)) : this.req("/api/consent");
  setConsent = async (metric: string, collect: boolean, share: boolean): Promise<ConsentMatrix> => {
    if (this.isDemo) {
      (demo.consent.metrics as Record<string, { collect: boolean; share: boolean }>)[metric] = { collect, share: collect && share };
      const v = Object.values(demo.consent.metrics);
      demo.consent.state = v.every((x) => !x.collect) ? "zero" : v.every((x) => x.collect && x.share) ? "full" : "partial";
      return structuredClone(demo.consent);
    }
    return this.req("/api/consent", { method: "PUT", body: JSON.stringify({ [metric]: { collect, share } }) });
  };
  preset = async (name: "full" | "zero" | "local_only"): Promise<ConsentMatrix> => {
    if (this.isDemo) {
      for (const k of Object.keys(demo.consent.metrics)) (demo.consent.metrics as Record<string, { collect: boolean; share: boolean }>)[k] = { collect: name !== "zero", share: name === "full" };
      demo.consent.state = name === "zero" ? "zero" : name === "full" ? "full" : "partial";
      return structuredClone(demo.consent);
    }
    return this.req(`/api/consent/preset/${name}`, { method: "POST" });
  };
  sync = (): Promise<SyncReport[]> => this.isDemo ? new Promise((res) => setTimeout(() => res(demo.sync()), 900)) : this.req("/api/sync", { method: "POST" });
  status = (): Promise<StatusInfo> => this.isDemo ? Promise.resolve(demo.status()) : this.req("/api/status");
  summary = (): Promise<Summary> => this.isDemo ? Promise.resolve(demo.summary()) : this.req("/api/summary");
  preview = (): Promise<Packet> => this.isDemo ? Promise.resolve(demo.preview()) : this.req("/api/outbox/preview");
  packageOutbox = (): Promise<{ packets: string[] }> => this.isDemo ? Promise.resolve({ packets: ["demo-1", "demo-2"] }) : this.req("/api/outbox/package", { method: "POST" });
  flush = (): Promise<{ sent?: number; retry_later?: number; dead?: number; note?: string }> => this.isDemo
    ? Promise.resolve({ note: "Demo mode: nothing is sent anywhere." }) : this.req("/api/outbox/flush", { method: "POST" });
  chat = (question: string): Promise<ChatReply> => this.isDemo
    ? new Promise((res) => setTimeout(() => res(demo.chat(question)), 650)) : this.req("/api/chat", { method: "POST", body: JSON.stringify({ question }) });

  // ---------------------------------------------------------------- pairing
  pairStart = (adapter_id: string, params: Record<string, unknown> = {}): Promise<PairSession> => this.isDemo
    ? Promise.resolve(demoPair.start(adapter_id)) : this.req("/api/pair", { method: "POST", body: JSON.stringify({ adapter_id, params }) });
  pairView = (sid: string): Promise<PairSession> => this.isDemo ? Promise.resolve(demoPair.view(sid)) : this.req(`/api/pair/${sid}`);
  pairSelect = (sid: string, address: string): Promise<PairSession> => this.isDemo
    ? Promise.resolve(demoPair.select(sid, address)) : this.req(`/api/pair/${sid}/select`, { method: "POST", body: JSON.stringify({ address }) });
  pairCheck = (sid: string): Promise<PairSession> => this.isDemo ? Promise.resolve(demoPair.check(sid)) : this.req(`/api/pair/${sid}/check`, { method: "POST" });
  pairCancel = (sid: string): Promise<PairSession> => this.isDemo ? Promise.resolve(demoPair.cancel(sid)) : this.req(`/api/pair/${sid}/cancel`, { method: "POST" });
  uploadFile = async (cid: string, file: File): Promise<{ queued: number }> => {
    if (this.isDemo) { demoPair.upload(cid, await file.text()); return { queued: 1 }; }
    const buf = new Uint8Array(await file.arrayBuffer());
    let bin = ""; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    return this.req(`/api/ingest/${cid}/file`, { method: "POST", body: JSON.stringify({ filename: file.name, content_b64: btoa(bin), tz_offset: tzOffset() }) });
  };

  // ---------------------------------------------------------------- intelligence v2
  v2Params = (): Promise<V2Params> => this.isDemo ? demoV2.params() : this.req("/api/v2/params");
  v2SetParams = (params: Record<string, number>, reset = false): Promise<V2Params> => this.isDemo
    ? demoV2.params() : this.req("/api/v2/params", { method: "PUT", body: JSON.stringify({ params, reset }) });
  v2Latest = (): Promise<V2Run> => this.isDemo ? demoV2.latest() : this.req("/api/v2/latest");
  v2Run = (pull: boolean): Promise<V2Run> => this.isDemo ? demoV2.run(pull) : this.req("/api/v2/run", { method: "POST", body: JSON.stringify({ pull }) });
  v2History = (): Promise<V2HistoryItem[]> => this.isDemo ? demoV2.history() : this.req("/api/v2/history");
  get demoMode() { return this.isDemo; }
}

export type UploadJob = { job_id: string; state: "running" | "done" | "failed"; filename: string; kind: string | null; read: number; stored: number | null; error: string | null; stats: { records: number; kept: number; older: number; unsupported: number; bad: number } | null; connection_id: string | null };

function readPhone(): PhoneLink | null {
  try {
    const p = JSON.parse(localStorage.getItem("tidewell.phone") || "null") as PhoneLink | null;
    return p && p.expires_at * 1000 > Date.now() ? p : null;
  } catch { return null; }
}

function tzOffset() {
  const m = -new Date().getTimezoneOffset();
  return `${m >= 0 ? "+" : "-"}${String(Math.floor(Math.abs(m) / 60)).padStart(2, "0")}:${String(Math.abs(m) % 60).padStart(2, "0")}`;
}

export const api = new Client();
