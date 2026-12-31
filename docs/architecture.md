# Tier 1 architecture

## System diagram

```mermaid
flowchart LR
  subgraph PHONE["User's phone"]
    HK["Apple HealthKit"]
    HC["Google Health Connect<br/>30-day window unless READ_HEALTH_DATA_HISTORY<br/>background needs READ_HEALTH_DATA_IN_BACKGROUND"]
    APP["Tier 1 phone app<br/>mobile/src: serializer + offline PushQueue"]
    OWSDK["Open Wearables mobile SDK<br/>(optional path)"]
    HK --> APP
    HC --> APP
    HK -.-> OWSDK
    HC -.-> OWSDK
  end

  subgraph VENDORS["Vendor clouds"]
    V["Garmin · Oura · WHOOP · Polar · Suunto<br/>Fitbit · Withings · Ultrahuman · Strava · Google Health"]
  end

  subgraph DEVICES["Devices without a cloud API"]
    BLE["BLE GATT<br/>HR 0x2A37 · PLX 0x2A5E/0x2A5F<br/>BP 0x2A35 · CGM 0x2AA7"]
    FILES["Files<br/>CSV · JSON · FIT · TCX"]
  end

  subgraph TIER1["Tier 1 (user-owned: laptop / home server / self-hosted)"]
    OW["Self-hosted Open Wearables (MIT)<br/>OAuth, vendor webhooks, backfill<br/>users created with NO PII"]
    subgraph SVC["tier1 service (127.0.0.1 only)"]
      B1["Bridge 1: OS aggregator adapters<br/>os:healthkit · os:health_connect"]
      B2["Bridge 2: cloud OAuth adapter<br/>open_wearables:&lt;provider&gt;"]
      B3["Bridge 3: direct adapters<br/>ble:&lt;profile&gt; · file:import"]
      INBOX[("raw_inbox<br/>push landing zone")]
      ENG["Sync engine<br/>cursors · incremental · backfill<br/>retry + full-jitter backoff<br/>silent-revocation detector"]
      NORM["normalize() → CanonicalRecord<br/>SI/UCUM units · UTC + offset<br/>confidence · sampling"]
      DEDUP["Deterministic dedup<br/>source rank · time match"]
      CONSENT["Per-metric consent<br/>collect / share"]
      subgraph VAULT["Encrypted local vault (SQLite or Postgres)"]
        PII[("accounts: PII as AES-256-GCM<br/>DEK wrapped by password/passkey key")]
        SUBJ[("subject_keys<br/>random, immutable subject_uid")]
        EVT[("biometric_events<br/>normalized + raw")]
        CUR[("sync_cursors · device_connections<br/>tokens encrypted")]
      end
    end
    BOUNDARY{{"Anonymization boundary<br/>assert_no_pii · share-consent filter<br/>pseudonymized device ids · raw stays"}}
    OUTQ[("outbound_queue<br/>offline-first, idempotent")]
  end

  T2["Tier 2 research backend<br/>(Evidara / Avidara)<br/>sees subject_uid only"]

  APP -- "HTTPS push /api/ingest" --> INBOX
  OWSDK -.-> OW
  V -- "OAuth + webhooks" --> OW
  OW -- "REST pull + signed webhooks" --> B2
  BLE -- "bleak listener" --> INBOX
  FILES -- "upload" --> INBOX
  INBOX --> B1
  INBOX --> B3
  B1 --> ENG
  B2 --> ENG
  B3 --> ENG
  CONSENT --> ENG
  ENG --> NORM --> DEDUP --> EVT
  ENG <--> CUR
  EVT --> BOUNDARY
  SUBJ --> BOUNDARY
  PII -. "compared, never copied" .-> BOUNDARY
  CONSENT --> BOUNDARY
  BOUNDARY --> OUTQ
  OUTQ -- "HMAC-signed POST<br/>Idempotency-Key · retry/backoff" --> T2
```

## What crosses the boundary

| Leaves Tier 1 | Never leaves Tier 1 |
|---|---|
| `subject_uid` (random UUIDv4, not derived from anything) | name, email, phone, login, account id |
| normalized records of metrics with **share = on** | provider OAuth tokens, Open Wearables user ids, connection ids |
| `raw_sha256` (lets Tier 2 ask for re-derivation without seeing raw) | raw provider payloads (unless `TIER1_EGRESS_RAW=scrubbed`) |
| per-subject HMAC pseudonyms of device serials / MAC addresses | real serials, MAC addresses, filenames, free-text app names |
| retractions (records sent earlier that dedup has since superseded) | records the user only consented to *collect* |
| consent withdrawals (metric names) | implausible values (flagged, kept locally) |

Every packet is checked by `assert_no_pii()` against the account's own decrypted PII
(email, name tokens, phone with and without country code) plus a generic email pattern.
A hit blocks the packet; it is not sent "cleaned".

## Canonical record (`normalized`, schema_version 1.0)

```json
{
  "schema_version": "1.0",
  "metric": "heart_rate",
  "kind": "sample",
  "start_utc": "2026-12-17T10:25:00.000Z",
  "end_utc": "2026-12-17T10:25:00.000Z",
  "tz_offset": "+05:30",
  "local_date": "2026-12-17",
  "value": 67.2,
  "unit": "/min",
  "components": {"rr_ms": [812.5, 798.8]},
  "source": {"bridge": "direct_device", "provider": "ble_heart_rate", "device_model": "Polar H10",
             "device_type": "strap", "app": null, "device_id": "3f9a1c0d5e2b7a44"},
  "quality": {"confidence": 0.95, "method": "measured", "sampling_rate_hz": null,
              "sampling_interval_s": null, "flags": []}
}
```

Kinds: `sample` (instant), `interval` (count over a span, e.g. steps), `daily_total`
(provider-computed day value), `session` (sleep, workout; value = time asleep / duration).

Canonical units (UCUM): `/min` heart and breathing rate, `ms` HRV, `%` SpO2, `mmol/L`
glucose, `mm[Hg]` blood pressure, `Cel` temperature, `kg`, `{steps}`, `kJ`, `m`, `s`.
mmHg, /min and % are kept instead of strict SI on purpose: they are what clinicians read
and they convert exactly. Conversions are in `tier1/units.py`; a unit from the wrong
family (e.g. `kg` for glucose) is refused, never coerced.

Accuracy rules built in:
- HealthKit HRV is SDNN and is stored as `hrv_sdnn`; only Health Connect, BLE RR and
  Open Wearables' RMSSD series become `hrv_rmssd`. The two are never merged.
- HealthKit `%` units are fractions (0.97); they are converted and flagged.
- Timestamps without a zone are refused unless the upload names one.
- File columns whose unit cannot be read from the header are refused and reported.
- RR-derived RMSSD needs at least 30 artifact-filtered beats and is marked `derived`.
- Out-of-range values are kept but flagged `implausible`, capped at confidence 0.1, and
  not shared.

## Deduplication

A record is superseded if and only if a record from a **different source** matches it
in time and ranks strictly better. Because this depends only on the set of stored
records, the result is the same in any arrival order (tested).

- match, `sample`: start times within the metric's tolerance (HR 30 s, SpO2 60 s, …)
- match, other kinds: overlap of at least 50% of the shorter span
- rank: `(source_rank, -confidence, source_key, event_id)`; default bridge rank
  direct device 10 < vendor cloud 20 < OS aggregator 30, plus penalties for derived /
  user-entered values and file imports. Sleep and workouts prefer the vendor cloud.
- superseded rows are kept (with `superseded_by`), never deleted. If a record was
  already sent and later loses, Tier 2 gets a retraction.

## Sync engine and revocation

Each `(connection, stream)` has a cursor: high-water mark for incremental runs (re-read
with a 2 h overlap, because providers deliver late), a backfill target clamped by the
provider's history limit (Open Wearables `max_historical_days`, Health Connect's 30 days
before first grant), and a backfill position that moves back one chunk per run.

Failures: `TransientError` (network, 429, 5xx) → backoff with full jitter, capped at 6 h,
`Retry-After` respected. `AuthRevokedError` → stream revoked until the user reconnects.
Configuration errors (bad Open Wearables API key) → connection `error`, not "revoked".

Silent revocation: explicit signals first (auth error, provider status revoked/expired,
OS permission denied). Without one (HealthKit never reveals read denial), an empty
stream is `suspected_revoked` only if it was dense before (data on 60% or more of days)
and has been silent for at least 24 h. It is also needed that either other streams on the
same connection still deliver (this type's permission was removed), or the whole
connection has been silent two runs in a row. A stored zero (0 steps) is data, not silence.

## Consent states

The default is zero consent. `zero`, `partial` and `full` are all normal running
states: syncs run, cursors advance, revocation checks still run, and nothing outside
consent is stored. `share` without `collect` cannot be set (enforced in code and by a
CHECK constraint).
