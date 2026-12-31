-- Tier 1 local vault schema (SQLite). Applied by tier1/db.py on startup.
-- PII and provider secrets are stored ONLY as AES-256-GCM ciphertext (app-level
-- envelope encryption, see tier1/crypto.py). For whole-file encryption at rest,
-- open the same schema with SQLCipher; nothing here depends on plaintext PII.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Local account. Never leaves Tier 1. pii_ct holds {display_name,email,phone}.
CREATE TABLE IF NOT EXISTS accounts (
    account_id      TEXT PRIMARY KEY,
    login_hash      TEXT NOT NULL UNIQUE,      -- HMAC of normalized login id, not the email itself
    kdf_salt        BLOB NOT NULL,
    kdf_params      TEXT NOT NULL,             -- json: scrypt n/r/p
    wrapped_dek     BLOB NOT NULL,             -- data key wrapped by the password/passkey-derived key
    pii_ct          BLOB NOT NULL,             -- AES-GCM(dek, pii json)
    auth_method     TEXT NOT NULL CHECK (auth_method IN ('password','passkey')),
    created_at      TEXT NOT NULL
);

-- The anonymization boundary. One immutable random key per account.
CREATE TABLE IF NOT EXISTS subject_keys (
    account_id   TEXT PRIMARY KEY REFERENCES accounts(account_id) ON DELETE CASCADE,
    subject_uid  TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS subject_uid_immutable
BEFORE UPDATE OF subject_uid, account_id ON subject_keys
BEGIN
    SELECT RAISE(ABORT, 'subject_uid is immutable');
END;

CREATE TABLE IF NOT EXISTS device_connections (
    connection_id    TEXT PRIMARY KEY,
    account_id       TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    adapter_id       TEXT NOT NULL,            -- e.g. open_wearables:garmin, ble:heart_rate, os:healthkit
    bridge           TEXT NOT NULL CHECK (bridge IN ('os_aggregator','cloud_oauth','direct_device')),
    provider         TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('pending','active','partial','revoked','suspected_revoked','error','disconnected')),
    secrets_ct       BLOB,                     -- AES-GCM(dek, {remote_user_id, tokens, ble address...})
    granted_scopes   TEXT NOT NULL DEFAULT '[]',   -- json list of canonical metrics the provider/OS granted
    permission_meta  TEXT NOT NULL DEFAULT '{}',   -- json: e.g. {"history":false,"background":true,"granted_at":...}
    connected_at     TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    last_error       TEXT
);
CREATE INDEX IF NOT EXISTS ix_conn_account ON device_connections(account_id);

-- Per-metric consent. collect = may be stored in the vault; share = may leave toward Tier 2.
CREATE TABLE IF NOT EXISTS consent_scopes (
    account_id   TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    metric       TEXT NOT NULL,
    collect      INTEGER NOT NULL DEFAULT 0 CHECK (collect IN (0,1)),
    share        INTEGER NOT NULL DEFAULT 0 CHECK (share IN (0,1)),
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (account_id, metric),
    CHECK (share = 0 OR collect = 1)          -- cannot share what is not collected
);

-- Append-only audit of consent changes (who/when, no PII).
CREATE TABLE IF NOT EXISTS consent_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  TEXT NOT NULL,
    metric      TEXT NOT NULL,
    collect     INTEGER NOT NULL,
    share       INTEGER NOT NULL,
    changed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS biometric_events (
    event_id        TEXT PRIMARY KEY,          -- deterministic: sha256(connection, provider native id or content)
    account_id      TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    connection_id   TEXT NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    metric          TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('sample','interval','daily_total','session')),
    start_utc       TEXT NOT NULL,             -- ISO-8601 UTC, ms precision, 'Z'
    end_utc         TEXT NOT NULL,
    start_epoch_ms  INTEGER NOT NULL,          -- indexed copies for range queries
    end_epoch_ms    INTEGER NOT NULL,
    source_key      TEXT NOT NULL,             -- bridge|provider|device_model|app, used for dedup ranking
    source_rank     INTEGER NOT NULL,
    confidence      REAL NOT NULL,
    normalized      TEXT NOT NULL,             -- canonical JSON (schema_version 1)
    raw             TEXT NOT NULL,             -- untouched provider payload, JSON
    raw_sha256      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    superseded_by   TEXT,
    ingested_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evt_range ON biometric_events(account_id, metric, start_epoch_ms, end_epoch_ms);
CREATE INDEX IF NOT EXISTS ix_evt_status ON biometric_events(account_id, status);

-- Landing zone for push-based bridges (phone OS push, BLE listener, file drop,
-- vendor webhooks). The sync engine drains it through the same adapter path as pulls.
CREATE TABLE IF NOT EXISTS raw_inbox (
    inbox_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id  TEXT NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    stream         TEXT NOT NULL,
    payload        TEXT NOT NULL,
    received_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_inbox_conn ON raw_inbox(connection_id, stream, inbox_id);

-- One cursor per connection + stream (stream = metric or provider endpoint).
CREATE TABLE IF NOT EXISTS sync_cursors (
    connection_id      TEXT NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    stream             TEXT NOT NULL,
    cursor             TEXT,                   -- opaque provider cursor / anchor
    high_water_utc     TEXT,                   -- newest data time seen
    backfill_from_utc  TEXT,                   -- oldest time we intend to reach
    backfill_done_utc  TEXT,                   -- oldest time actually reached (moves backwards)
    state              TEXT NOT NULL DEFAULT 'idle' CHECK (state IN ('idle','running','backoff','revoked','done')),
    attempts           INTEGER NOT NULL DEFAULT 0,
    next_attempt_at    TEXT,
    last_success_at    TEXT,
    last_nonempty_at   TEXT,
    consecutive_empty  INTEGER NOT NULL DEFAULT 0,
    health             TEXT NOT NULL DEFAULT 'unknown'
                       CHECK (health IN ('unknown','ok','no_activity','suspected_revoked','revoked')),
    last_error         TEXT,
    PRIMARY KEY (connection_id, stream)
);

-- Offline-first outbound queue toward Tier 2. Payload is already PII-free.
CREATE TABLE IF NOT EXISTS outbound_queue (
    packet_id        TEXT PRIMARY KEY,         -- idempotency key for Tier 2
    subject_uid      TEXT NOT NULL,
    payload          TEXT NOT NULL,
    event_count      INTEGER NOT NULL,
    status           TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','dead')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  TEXT NOT NULL,
    last_error       TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT
);
CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbound_queue(status, next_attempt_at);

-- Which events have been packaged, so nothing is sent twice.
CREATE TABLE IF NOT EXISTS egress_ledger (
    event_id   TEXT PRIMARY KEY REFERENCES biometric_events(event_id) ON DELETE CASCADE,
    packet_id  TEXT NOT NULL,
    status_at_send TEXT NOT NULL
);

-- Which share state Tier 2 was last told per metric, so a withdrawal is announced exactly once.
CREATE TABLE IF NOT EXISTS consent_announcements (
    account_id  TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    metric      TEXT NOT NULL,
    shared      INTEGER NOT NULL CHECK (shared IN (0,1)),
    PRIMARY KEY (account_id, metric)
);

-- Intelligence v2: per-account parameters and the last runs (results are derived, never shared).
CREATE TABLE IF NOT EXISTS intelligence_params (
    account_id  TEXT PRIMARY KEY REFERENCES accounts(account_id) ON DELETE CASCADE,
    params      TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intelligence_runs (
    run_id      TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    summary     TEXT NOT NULL,
    result      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_intel_runs ON intelligence_runs(account_id, created_at);
