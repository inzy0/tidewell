# Tidewell · Tier 1 all-device ingestion and local vault

The privacy-first front half of a two-tier health research platform. Tier 1 pairs any
wearable through one of three bridges, keeps PII in an encrypted vault on the user's own
hardware, normalizes every record to one canonical schema (keeping the raw payload too),
deduplicates across sources, and sends Tier 2 only `subject_uid`-tagged, consented,
PII-checked packets.

```
tier1/                 Python service (FastAPI, SQLite)
  adapters/base.py     DeviceAdapter contract: connect / check_permissions / sync / normalize / revoke
  adapters/            os_aggregator (HealthKit, Health Connect) · open_wearables (vendor clouds)
                       ble_gatt (HR, SpO2, BP, CGM) · file_import (CSV/JSON/FIT/TCX) · mock (demo)
  vault.py crypto.py   accounts, AES-256-GCM PII vault, subject_uid, password + passkey-PRF unlock
  consent.py           per-metric collect/share
  sync_engine.py       cursors, incremental + backfill, backoff, revocation detection
  dedup.py             deterministic cross-source dedup
  egress.py            anonymization boundary, PII guard, offline outbound queue
  api.py static/       local HTTP API; serves web/dist at /, the plain onboarding UI at /classic
web/                   Tidewell interface (React, three.js): cinematic landing + vault app
schema/                sqlite.sql (used) · postgres.sql (JSONB variant)
mobile/src/            TypeScript DeviceAdapter contract, OS payload types, offline push queue
scripts/               demo_pipeline.py · mock_tier2.py · vendor_sync.py
vendor/                Open Wearables + its iOS/Android/React Native SDKs (MIT), pinned in vendor.lock.json
docs/architecture.md   Mermaid diagram, boundary rules, schema, dedup, revocation
```

## Run it

Everyday use: double-click `scripts\start-vault.cmd`, or run
`powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1` once so the vault starts, with no
window, each time you sign in to Windows (`-Remove` turns that off). Then open
https://inzy0.github.io/tidewell/. The page connects by itself once the vault answers. The log is in
`%USERPROFILE%\.tier1-vault\vault.log`.

Setting up from scratch:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python scripts\vendor_sync.py --clone     # only if vendor/ is missing
.venv\Scripts\python -m pytest                          # 69 tests
.venv\Scripts\python scripts\demo_pipeline.py           # mock data through every stage, writes out\demo\
.venv\Scripts\python scripts\build_demo_v2.py          # regenerates web\public\demo\v2.json for the offline site
cd web; npm install; npm run build; cd ..                # builds the Tidewell interface into web\dist
.venv\Scripts\python -m tier1                           # UI at http://127.0.0.1:8780
```

The default port is 8780 (`TIER1_PORT` to change it); 8765 is taken by GlidePad on this machine.

Environment (all optional):

| Variable | Purpose |
|---|---|
| `TIER1_DATA_DIR` | vault location (default `~/.tier1-vault`) |
| `OW_BASE_URL`, `OW_API_KEY` | self-hosted Open Wearables, enables the vendor-cloud bridge |
| `OW_WEBHOOK_SECRET` | `whsec_…` secret of the Open Wearables outgoing webhook endpoint |
| `TIER2_URL`, `TIER2_HMAC_SECRET` | research backend; unset = packets wait in the queue (offline mode) |
| `TIER1_EGRESS_RAW` | `never` (default) or `scrubbed` |
| `TIER1_DEMO` | show the mock devices in the picker (default on) |
| `TIER1_BACKFILL_DAYS` | history wanted on first connection (default 30, clamped per provider) |
| `TIER1_LAN` | `1` also listens on the home network, so a phone on the same Wi-Fi can pair (default off) |
| `TIER1_PUBLIC_URL` | an https address in front of the vault (a tunnel or a server), used in the phone QR code |
| `TIER1_ALLOWED_ORIGINS` | sites allowed to call the vault from a browser (default `https://inzy0.github.io`) |

These can also go in a `.env` file next to `README.md`. git ignores that file, and real environment
variables win over it.

## The Tidewell interface (web/)

A desktop-first site built with React 19, three.js 0.187, React Three Fiber and pmndrs postprocessing.
Every device is modelled in code from primitives, so the site ships no model files.

- **Landing:** a sunset sea under an HDRI sky. Three.js `Water` gives the planar reflection, with
  procedural normals. The sun drives god rays, with drifting particles. Scroll moves one camera past
  the watch, ring, strap, phone, glucose patch and oximeter. Each one draws itself in as pencil lines
  and then dissolves into real materials (brushed aluminium, knit band, titanium, ceramic), with
  live canvas screens such as the watch's ECG trace.
- **App:** a studio with a mirror floor (`MeshReflectorMaterial`), a volumetric key light, PCSS soft
  shadows and a pedestal. Each page is a camera shot. Changing page sketches the device out, cuts
  and draws the next one in. Pages cover connecting a device, the 30-day overview, Intelligence v2, devices, sharing choices, sync, what
  leaves the vault, and asking your data.
- **Lens and grade:** N8AO ambient occlusion, hover outlines, bloom, depth of field, AgX tone
  mapping, a custom lift/gamma/gain grade with split toning, chromatic aberration, vignette and grain.
  The Rendering menu switches between Cinematic, Balanced and Light. Reduced-motion settings are
  respected.
- **Photo mode** (Devices page): re-renders the chosen device with `three-gpu-pathtracer` on WebGPU.
  It loads only when opened.
- **Your vault, from the public site:** https://inzy0.github.io/tidewell/ talks to the vault running on your
  computer at 127.0.0.1:8780. The vault allows only that site. It also answers the browser's
  local-network check, so Chromium may ask once to let the site reach devices on your network. With no
  vault running, the site says how to start one. Health data never passes through GitHub.

```powershell
cd web
npm install
npm run dev        # http://127.0.0.1:5173, talks to Tier 1 on 127.0.0.1:8780 if it is running
npm run build      # web\dist, served by Tier 1 at /
```

Credits: sky is [Qwantani Sunset (Pure Sky)](https://polyhaven.com/a/qwantani_sunset_puresky) by Greg Zaal
and Jarod Guest, CC0. Cloud sync is through [Open Wearables](https://github.com/the-momentum/open-wearables), MIT.

## Connecting a device (the Connect page)

Connect is the first page of the app. Pick what you wear, then a way for it to reach the vault.
Each way is a pairing session (`POST /api/pair`) that runs in the background. The page shows its
steps on a timeline as they happen.

| Mode | Steps |
|---|---|
| Bluetooth | scan, choose a device (signal strength shown, unrelated devices filtered out), pair, listen for the first readings, check |
| Device account | create the link, sign in at the provider, wait for approval, first sync, check |
| Phone health store | create the link, scan the QR code with the phone (or type its 6 digits), send data from the phone, check |
| File import | create the link, upload, read, check |
| Simulated | the demo devices, run through the same sync path |

A pairing is a success only when readings for that connection are actually stored in the vault.
Otherwise it fails with the reason, for example: Bluetooth is off, no matching device, timed out
waiting, or linked but no readings.

The vault starts out keeping nothing. If some of a device's data types aren't kept yet, the page
asks which to keep before pairing; it saves them as local only, not shared. The API refuses
`POST /api/pair` with 409 when none of a device's types are kept.

## Pairing a phone (QR code) and installing Tidewell on it

Choose Apple Health or Health Connect on the Connect page. The computer shows a QR code. The phone's
camera opens it, and the phone page links itself to the vault.

- **Linking:**
  - The QR carries a one-time token. The 6-digit code beside it can be typed in instead.
  - Only a code that an unlocked vault is showing right now works. Each code works once.
  - Wrong guesses are throttled after 10 a minute.
  - The phone gets its own session (12 hours). It never sees the passphrase.
- **Sending data:** a website can't read Apple Health or Health Connect directly, so the phone sends a file:
  - **iPhone:** Health → your picture → Export All Health Data → Save to Files, then pick `export.zip`
    on the phone page. `tier1/apple_export.py` reads it as a stream, so a multi-GB export is fine.
    - Sleep stages are joined into one record per night, per source.
    - Apple's `Cal` is read as kilocalories.
    - Each record gets a stable id, so sending the same export twice adds nothing.
    - You choose how far back: 30 days, 90 days, a year or everything.
  - **Android, or any phone:** a FIT, TCX, CSV or JSON file goes into File import.
- **Installing:** the phone page is an installable web app, with a manifest, icons and a service worker
  that never caches `/api`.
  - Android Chrome shows an Install button.
  - On iPhone it's Share → Add to Home Screen. iOS has no install prompt, and an App Store app can't
    come from a QR code.
- **Reaching the vault:** by default the vault listens only on this computer, so the phone can't reach it.
  - Same Wi-Fi: set `TIER1_LAN=1`.
  - From anywhere: put an https address in front of the vault and set `TIER1_PUBLIC_URL`.
  - With either on, a device other than this computer can claim a phone code and use the session it
    gets. It can never create or unlock a vault: `/api/auth/*` and the API docs return 403.

## Intelligence v2

`tier1/intelligence.py` runs a six-stage pipeline over the vault. Every stage is timed, and a
failed stage does not stop the rest:

1. **Pull:** sync every connection first (optional).
2. **Monitor:** for each source and data type: freshness, 60-day coverage, superseded and flagged
   readings, and state.
3. **Physiology:** daily series compared with your own baseline from the previous 28 days: z-score,
   flag at |z| ≥ 1.5, and a 14-day least-squares trend with a 95% CI.
4. **Performance:**
   - Banister TRIMP load per workout.
   - Acute:chronic load ratio (7/28 days).
   - Fitness and fatigue as exponentially weighted averages (τ 42/7 days); form = yesterday's fitness − fatigue.
   - Readiness 0–100 from weighted, clipped z-scores of HRV, resting HR and sleep, each part's contribution shown.
5. **Relationships:** every pair of daily series tested with Spearman's ρ, both on the same day and
   with one day's lag:
   - exact t-based p-values
   - Bonett–Wright 95% CIs
   - Benjamini–Hochberg false-discovery control at q 0.10, so about one in ten kept pairs could still be chance
6. **Insights:** plain-language statements that point back to the graph nodes they come from.

All of this is pure Python, with no numpy or scipy.

All 23 parameters can be read and changed (`GET/PUT /api/v2/params`), with bounds checked.
Changing one re-runs the pipeline, and the formulas are shown with the current values. The page
shows:
- the pipeline
- readiness, load ratio, form and relationship tiles
- an interconnection graph: sources → readings → derived values, correlation edges drawn by sign and strength
- each relationship's scatter
- physiology sparklines
- load and readiness charts
- monitoring tables
- the last 20 runs

A run is reused if nothing has changed since it was made, compared by a fingerprint of event
counts, connections, parameters and date.

Ask (`/api/chat`) answers readiness, load, form and "what affects …" questions from the latest
run. Each answer carries this disclaimer: the analysis describes device data only, it is not
medical advice, and a correlation is not a cause.

The demo device "sport watch with training" generates data with known couplings, so the tests can
check that the engine finds them:
- sleep → HRV
- load → next-day resting HR, up
- load → next-day HRV, down

## Turning on the vendor-cloud bridge (Open Wearables)

Open Wearables runs with Docker (Postgres, Redis, Celery):

```bash
cd vendor/open-wearables
make init                 # creates .env files and SECRET_KEY; set ADMIN_PASSWORD before first start
docker compose up -d      # portal http://localhost:3000, API http://localhost:8000/docs
```

Set `TELEMETRY_ENABLED=false` in its backend env if you do not want its daily anonymous
usage ping. In the portal, add each vendor's developer credentials and create an API
key. Then start Tier 1 with `OW_BASE_URL=http://localhost:8000` and `OW_API_KEY=…`. Tier 1
creates Open Wearables users with an empty body, so no name or email ever reaches it.

## Keeping upstream current without breaking

`scripts/vendor_sync.py --update` fetches each vendored repo's latest commit, runs the
contract check (every route, query parameter, header, enum value, response field and
unit the adapter depends on) and the full test suite, and keeps the new commit only if
both pass. Otherwise it rolls back to the pinned commit and prints exactly what changed
upstream. `--check` verifies the current state. To run it on a schedule, use
Windows Task Scheduler or cron with `--update`.

## What is verified and what is not

Verified here: every parser against byte-level or file-level fixtures (GATT SFLOAT, HR/RR,
PLX, BP, CGM, a generated FIT file with real CRCs, TCX, CSV), the vault, consent states,
order-independent dedup, backfill, backoff, revocation rules, the Open Wearables adapter
against a fake server built from its vendored schemas, the PII boundary, delivery
retry/dead-letter, the HTTP API, phone pairing by QR with an Apple Health export (also driven
end to end in emulated iPhone and Pixel browsers), every pairing mode (Bluetooth against simulated scan and
notify data), and the Intelligence statistics against t-tables and hand-computed values.

Not verified on this machine: a live Open Wearables stack (needs Docker), real
HealthKit / Health Connect devices (the phone app is specified as types plus a push
queue, not a built app), real BLE hardware (the listener code is written against bleak
but the PC's Bluetooth radio was off), and a WebAuthn browser ceremony (passkey unlock
takes the PRF output; the ceremony itself is the client's job).
