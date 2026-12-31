/**
 * Phone-side offline queue: OS-store reads are batched, persisted, and pushed to Tier 1
 * with retry and full-jitter backoff. Nothing is dropped while the phone is offline.
 * Storage is injected (AsyncStorage, MMKV, SQLite…), so this file has no native dependency.
 */
import type { HCPermissionReport, OSPayload } from "./osPayloads";

export interface KV {
  get(key: string): Promise<string | null>;
  set(key: string, value: string): Promise<void>;
}

interface Batch { id: string; connectionId: string; items: OSPayload[]; attempts: number; nextAt: number; }

const KEY = "tier1.pushQueue.v1";
const BASE_MS = 15_000;
const CAP_MS = 6 * 3600_000;
const MAX_ITEMS = 500;

export class PushQueue {
  constructor(private kv: KV, private baseUrl: string, private getToken: () => Promise<string | null>,
              private fetchImpl: typeof fetch = fetch, private now: () => number = Date.now) {}

  private async load(): Promise<Batch[]> { return JSON.parse((await this.kv.get(KEY)) ?? "[]"); }
  private async save(q: Batch[]) { await this.kv.set(KEY, JSON.stringify(q)); }

  async enqueue(connectionId: string, items: OSPayload[]) {
    const q = await this.load();
    for (let i = 0; i < items.length; i += MAX_ITEMS) {
      q.push({ id: `${this.now()}-${Math.random().toString(36).slice(2)}`, connectionId,
               items: items.slice(i, i + MAX_ITEMS), attempts: 0, nextAt: 0 });
    }
    await this.save(q);
  }

  /** Call on app start, on connectivity change and from the background task. */
  async flush(): Promise<{ sent: number; pending: number; locked: boolean }> {
    const token = await this.getToken();
    const q = await this.load();
    if (!token) return { sent: 0, pending: q.length, locked: true }; // vault locked: keep everything
    let sent = 0;
    const keep: Batch[] = [];
    for (const b of q) {
      if (b.nextAt > this.now()) { keep.push(b); continue; }
      try {
        const r = await this.fetchImpl(`${this.baseUrl}/api/ingest/${b.connectionId}`, {
          method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
          body: JSON.stringify({ items: b.items }) });
        if (r.ok) { sent++; continue; }
        if (r.status === 401) { keep.push(b); continue; } // locked again: retry after sign-in, no penalty
        if (r.status >= 400 && r.status < 500 && r.status !== 408 && r.status !== 429) continue; // permanent: drop
        keep.push(this.backoff(b, Number(r.headers.get("Retry-After")) || undefined));
      } catch {
        keep.push(this.backoff(b)); // offline / network error
      }
    }
    await this.save(keep);
    return { sent, pending: keep.length, locked: false };
  }

  private backoff(b: Batch, retryAfterS?: number): Batch {
    const attempts = b.attempts + 1;
    const ceiling = Math.min(CAP_MS, BASE_MS * 2 ** (attempts - 1));
    const delay = retryAfterS ? retryAfterS * 1000 : Math.random() * ceiling;
    return { ...b, attempts, nextAt: this.now() + Math.max(1000, delay) };
  }

  async reportHealthConnectPermissions(connectionId: string, report: HCPermissionReport) {
    const token = await this.getToken();
    if (!token) return;
    await this.fetchImpl(`${this.baseUrl}/api/connections/${connectionId}/health-connect-permissions`, {
      method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify(report) });
  }
}
