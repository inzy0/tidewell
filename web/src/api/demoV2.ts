// Demo stand-ins for pairing and Intelligence v2, used when no local vault answers.
// Pairing is simulated step by step and says so. The v2 run is a real run of the Python engine
// over the simulated sport watch, made at build time (scripts/build_demo_v2.py), so every number
// on the page came from the actual pipeline; only the source data is invented.
import type { PairMode, PairSession, PairStep, V2HistoryItem, V2Params, V2Run } from "./types";
import { DEMO_ADAPTERS, demo } from "./demo";

const STEPS: Record<PairMode, [string, string][]> = {
  simulated: [["discover", "Find the device"], ["pair", "Pair"], ["scopes", "Choose data types"], ["first_sync", "First sync"], ["verify", "Check readings arrived"]],
  ble: [["discover", "Scan for Bluetooth devices"], ["choose", "Pick your device"], ["pair", "Pair"], ["first_sync", "Listen for the first readings"], ["verify", "Check readings arrived"]],
  oauth: [["pair", "Create the link"], ["authorize", "Sign in at the provider"], ["first_sync", "First sync"], ["verify", "Check readings arrived"]],
  phone: [["pair", "Create the link"], ["phone", "Enter the code on your phone"], ["first_sync", "Wait for the phone's first upload"], ["verify", "Check readings arrived"]],
  file: [["pair", "Create the link"], ["upload", "Upload a file"], ["first_sync", "Read the file"], ["verify", "Check readings arrived"]],
};

const modeFor = (id: string): PairMode => id.startsWith("ble:") ? "ble" : id.startsWith("open_wearables:") ? "oauth"
  : id.startsWith("os:") ? "phone" : id.startsWith("file:") ? "file" : "simulated";

type Live = PairSession & { _waiting?: "choose" | "authorize" | "phone" | "upload"; _rows?: number; _range?: [string, string] };

class DemoPair {
  private s = new Map<string, Live>();

  start(adapter_id: string): PairSession {
    const a = DEMO_ADAPTERS.find((x) => x.adapter_id === adapter_id);
    const mode = modeFor(adapter_id);
    const ps: Live = {
      session_id: `demo-pair-${Date.now()}`, adapter_id, name: a?.display_name ?? adapter_id, mode, state: "running",
      created_at: new Date().toISOString(), steps: STEPS[mode].map(([key, label]) => ({ key, label, state: "pending", detail: null, at: null })),
      connection_id: null, candidates: null, code: null, authorization_url: null, result: null, error: null, params: {},
    };
    this.s.set(ps.session_id, ps);
    this.script(ps);
    return this.view(ps.session_id);
  }

  view(sid: string): PairSession {
    const ps = this.s.get(sid);
    if (!ps) throw new Error("no such pairing session");
    const { _waiting, _rows, _range, ...pub } = ps; // eslint-disable-line @typescript-eslint/no-unused-vars
    return structuredClone(pub);
  }

  select(sid: string, address: string) {
    const ps = this.s.get(sid)!;
    if (ps._waiting === "choose" && ps.candidates?.some((c) => c.address === address)) {
      const d = ps.candidates.find((c) => c.address === address)!;
      ps._waiting = undefined;
      this.step(ps, "choose", "done", `${d.name} · ${d.address}`);
      this.chain(ps, [["pair", 700, "Linked to your vault"], ["first_sync", 1400, "Heart rate and beat-to-beat timing received"]]);
    }
    return this.view(sid);
  }

  /** The page's "simulate" buttons: approval in the provider tab, the phone's first upload. */
  check(sid: string) {
    const ps = this.s.get(sid)!;
    if (ps._waiting === "authorize") { ps._waiting = undefined; this.step(ps, "authorize", "done", "Access approved (simulated)"); this.chain(ps, [["first_sync", 1200, "First pages of history fetched"]]); }
    if (ps._waiting === "phone") { ps._waiting = undefined; this.step(ps, "phone", "done", "Phone linked (simulated)"); this.chain(ps, [["first_sync", 1200, "30 days of history received"]]); }
    return this.view(sid);
  }

  upload(cid: string, text: string) {
    const ps = [...this.s.values()].find((p) => p.connection_id === cid);
    if (!ps || ps._waiting !== "upload") return;
    ps._waiting = undefined;
    const lines = text.split(/\r?\n/).filter((l) => l.trim()).slice(1);
    ps._rows = lines.length;
    const ts = lines.map((l) => Date.parse(l.split(",")[0])).filter((n) => !Number.isNaN(n));
    if (ts.length) ps._range = [new Date(Math.min(...ts)).toISOString(), new Date(Math.max(...ts)).toISOString()];
    this.step(ps, "upload", "done", "File received");
    this.chain(ps, [["first_sync", 900, `${ps._rows} row(s) read`]]);
  }

  cancel(sid: string) {
    const ps = this.s.get(sid)!;
    if (ps.state === "running") { ps.state = "cancelled"; ps.error = "Stopped. Nothing else was changed."; ps.steps.forEach((s) => { if (s.state === "active") s.state = "skipped"; }); }
    return this.view(sid);
  }

  private step(ps: Live, key: string, state: PairStep["state"], detail?: string) {
    const s = ps.steps.find((x) => x.key === key);
    if (s) { s.state = state; s.at = new Date().toISOString(); if (detail) s.detail = detail; }
  }

  private chain(ps: Live, seq: [string, number, string][], then?: () => void) {
    let t = 0;
    for (const [key, ms, detail] of seq) {
      setTimeout(() => { if (ps.state === "running") this.step(ps, key, "active"); }, t);
      t += ms;
      setTimeout(() => { if (ps.state === "running") this.step(ps, key, "done", detail); }, t);
    }
    setTimeout(() => { if (ps.state !== "running") return; (then ?? (() => this.finish(ps)))(); }, t + 50);
  }

  private finish(ps: Live) {
    this.step(ps, "verify", "active");
    setTimeout(() => {
      if (ps.state !== "running") return;
      const a = DEMO_ADAPTERS.find((x) => x.adapter_id === ps.adapter_id);
      if (ps.mode === "file" && !ps._rows) {
        ps.state = "failed"; ps.error = "The file was read, but no readings were recognised. Use a header such as timestamp,heart_rate_bpm.";
        this.step(ps, "verify", "failed"); return;
      }
      const metrics = (a?.metrics ?? ["heart_rate"]).slice(0, 5);
      const each = ps.mode === "file" ? [ps._rows ?? 0] : metrics.map((m, i) => (m === "heart_rate" ? 2880 : 30) + i * 3);
      const total = each.reduce((x, y) => x + y, 0);
      ps.result = { readings: total, metrics: (ps.mode === "file" ? metrics.slice(0, 1) : metrics).map((m, i) => ({ metric: m, label: m.replace(/_/g, " "), n: each[i] ?? 0 })),
        first_at: ps._range?.[0] ?? new Date(Date.now() - 30 * 864e5).toISOString(), last_at: ps._range?.[1] ?? new Date().toISOString() };
      this.step(ps, "verify", "done", `${total.toLocaleString()} readings (simulated)`);
      ps.state = "success";
      if (a) demo.connections.push(demo.conn(ps.connection_id!, a.adapter_id, a.bridge, a.provider, "active", ["inbox"]));
    }, 700);
  }

  private script(ps: Live) {
    const link = () => { ps.connection_id = `demo-${Date.now()}`; };
    switch (ps.mode) {
      case "simulated":
        this.chain(ps, [["discover", 800, `Found ${ps.name} (simulated)`], ["pair", 700, "Linked to your vault"], ["scopes", 600, "Data types granted"], ["first_sync", 1200, "First readings stored"]]);
        link(); break;
      case "ble":
        this.step(ps, "discover", "active");
        setTimeout(() => {
          if (ps.state !== "running") return;
          ps.candidates = [
            { address: "3F:9A:1C:0D:5E:2B", name: "Chest strap (simulated)", rssi: -48, profiles: ["heart_rate"] },
            { address: "71:C2:AA:90:13:6E", name: "Arm band (simulated)", rssi: -71, profiles: ["heart_rate"] },
          ];
          this.step(ps, "discover", "done", "2 matching device(s), 5 other(s) ignored (simulated)");
          this.step(ps, "choose", "active");
          ps._waiting = "choose"; link();
        }, 2200);
        break;
      case "oauth":
        this.chain(ps, [["pair", 700, "Linked to your vault"]], () => {
          this.step(ps, "authorize", "active", `In your own vault this opens the ${ps.name} sign-in in a new tab.`);
          ps._waiting = "authorize";
        });
        link(); break;
      case "phone":
        this.chain(ps, [["pair", 700, "Linked to your vault"]], () => {
          ps.code = String(Math.floor(100000 + Math.random() * 899999));
          this.step(ps, "phone", "active", "Open the Tidewell phone bridge and enter the code with this vault's address");
          ps._waiting = "phone";
        });
        link(); break;
      case "file":
        this.chain(ps, [["pair", 600, "Linked to your vault"]], () => { this.step(ps, "upload", "active", "Choose a FIT, TCX, CSV or JSON export"); ps._waiting = "upload"; });
        link(); break;
    }
  }
}

let cached: Promise<V2Run> | null = null;
const history: V2HistoryItem[] = [];

class DemoV2 {
  latest(): Promise<V2Run> {
    cached ||= fetch(`${import.meta.env.BASE_URL}demo/v2.json`).then((r) => {
      if (!r.ok) throw new Error("The demo analysis isn't available.");
      return r.json();
    }).then((run: V2Run) => ({ ...run, demo: true }));
    return cached.then((r) => structuredClone(r));
  }
  async run(pull: boolean): Promise<V2Run> {
    await new Promise((res) => setTimeout(res, pull ? 1400 : 700));
    const r = await this.latest();
    const now = new Date().toISOString();
    const out = { ...r, trigger: pull ? "pull and run" : "run", finished_at: now, reused: false,
      stages: r.stages.map((s) => s.name === "pull" ? { ...s, status: pull ? "ok" as const : "skipped" as const, summary: pull ? "demo: nothing new to pull" : s.summary } : s) };
    history.unshift({ run_id: `demo-${Date.now()}`, created_at: now, trigger: out.trigger, stages_ok: out.stages.filter((s) => s.status === "ok").length,
      stages: out.stages.length, insights: out.insights?.length ?? 0, readiness: out.performance?.readiness?.score ?? null, relationships: out.relationships?.kept ?? 0 });
    return out;
  }
  async params(): Promise<V2Params> {
    const r = await this.latest();
    return { params: r.params, defaults: r.params, info: r.param_info };
  }
  async history(): Promise<V2HistoryItem[]> { return history.slice(0, 20); }
}

export const demoPair = new DemoPair();
export const demoV2 = new DemoV2();
