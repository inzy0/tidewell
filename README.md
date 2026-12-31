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

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python scripts\vendor_sync.py --clone     # only if vendor/ is missing
.venv\Scripts\python -m pytest                          # 48 tests
.venv\Scripts\python scripts\demo_pipeline.py           # mock data through every stage, writes out\demo\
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
  and draws the next one in. Pages cover the 30-day overview, devices, sharing choices, sync, what
  leaves the vault, and asking your data.
- **Lens and grade:** N8AO ambient occlusion, hover outlines, bloom, depth of field, AgX tone
  mapping, a custom lift/gamma/gain grade with split toning, chromatic aberration, vignette and grain.
  The Rendering menu switches between Cinematic, Balanced and Light. Reduced-motion settings are
  respected.
- **Photo mode** (Devices page): re-renders the chosen device with `three-gpu-pathtracer` on WebGPU.
  It loads only when opened.
- **Offline:** with no vault running, the site falls back to a demo vault, so it can be shown anywhere.

```powershell
cd web
npm install
npm run dev        # http://127.0.0.1:5173, talks to Tier 1 on 127.0.0.1:8780 if it is running
npm run build      # web\dist, served by Tier 1 at /
```

Credits: sky is [Qwantani Sunset (Pure Sky)](https://polyhaven.com/a/qwantani_sunset_puresky) by Greg Zaal
and Jarod Guest, CC0. Cloud sync is through [Open Wearables](https://github.com/the-momentum/open-wearables), MIT.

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
retry/dead-letter, and the HTTP API.

Not verified on this machine: a live Open Wearables stack (needs Docker), real
HealthKit / Health Connect devices (the phone app is specified as types plus a push
queue, not a built app), real BLE hardware (the listener code is written against bleak
but the PC's Bluetooth radio was off), and a WebAuthn browser ceremony (passkey unlock
takes the PRF output; the ceremony itself is the client's job).
