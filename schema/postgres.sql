-- Tier 1 vault schema, Postgres + JSONB variant (for a self-hosted, user-owned
-- deployment next to Open Wearables). Same tables and rules as schema/sqlite.sql.
-- PII columns are ciphertext produced by the application (tier1/crypto.py).

CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS accounts (
    account_id   uuid PRIMARY KEY,
    login_hash   text NOT NULL UNIQUE,
    kdf_salt     bytea NOT NULL,
    kdf_params   jsonb NOT NULL,
    wrapped_dek  bytea NOT NULL,
    pii_ct       bytea NOT NULL,
    auth_method  text NOT NULL CHECK (auth_method IN ('password','passkey')),
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS subject_keys (
    account_id   uuid PRIMARY KEY REFERENCES accounts(account_id) ON DELETE CASCADE,
    subject_uid  uuid NOT NULL UNIQUE,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION forbid_subject_uid_change() RETURNS trigger AS $$
BEGIN
    IF NEW.subject_uid <> OLD.subject_uid OR NEW.account_id <> OLD.account_id THEN
        RAISE EXCEPTION 'subject_uid is immutable';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS subject_uid_immutable ON subject_keys;
CREATE TRIGGER subject_uid_immutable BEFORE UPDATE ON subject_keys
    FOR EACH ROW EXECUTE FUNCTION forbid_subject_uid_change();

CREATE TABLE IF NOT EXISTS device_connections (
    connection_id    uuid PRIMARY KEY,
    account_id       uuid NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    adapter_id       text NOT NULL,
    bridge           text NOT NULL CHECK (bridge IN ('os_aggregator','cloud_oauth','direct_device')),
    provider         text NOT NULL,
    status           text NOT NULL CHECK (status IN ('pending','active','partial','revoked','suspected_revoked','error','disconnected')),
    secrets_ct       bytea,
    granted_scopes   jsonb NOT NULL DEFAULT '[]',
    permission_meta  jsonb NOT NULL DEFAULT '{}',
    connected_at     timestamptz NOT NULL,
    updated_at       timestamptz NOT NULL,
    last_error       text
);
CREATE INDEX IF NOT EXISTS ix_conn_account ON device_connections(account_id);

CREATE TABLE IF NOT EXISTS consent_scopes (
    account_id  uuid NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    metric      text NOT NULL,
    collect     boolean NOT NULL DEFAULT false,
    share       boolean NOT NULL DEFAULT false,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, metric),
    CHECK (NOT share OR collect)
);

CREATE TABLE IF NOT EXISTS consent_log (
    id          bigserial PRIMARY KEY,
    account_id  uuid NOT NULL,
    metric      text NOT NULL,
    collect     boolean NOT NULL,
    share       boolean NOT NULL,
    changed_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS biometric_events (
    event_id       text PRIMARY KEY,
    account_id     uuid NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    connection_id  uuid NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    metric         text NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('sample','interval','daily_total','session')),
    span           tstzrange NOT NULL,         -- [start_utc, end_utc]
    source_key     text NOT NULL,
    source_rank    int NOT NULL,
    confidence     real NOT NULL,
    normalized     jsonb NOT NULL,
    raw            jsonb NOT NULL,
    raw_sha256     text NOT NULL,
    status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
    superseded_by  text,
    ingested_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_evt_span ON biometric_events USING gist (account_id, metric, span);
CREATE INDEX IF NOT EXISTS ix_evt_norm ON biometric_events USING gin (normalized jsonb_path_ops);

CREATE TABLE IF NOT EXISTS raw_inbox (
    inbox_id       bigserial PRIMARY KEY,
    connection_id  uuid NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    stream         text NOT NULL,
    payload        jsonb NOT NULL,
    received_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_inbox_conn ON raw_inbox(connection_id, stream, inbox_id);

CREATE TABLE IF NOT EXISTS sync_cursors (
    connection_id      uuid NOT NULL REFERENCES device_connections(connection_id) ON DELETE CASCADE,
    stream             text NOT NULL,
    cursor             text,
    high_water_utc     timestamptz,
    backfill_from_utc  timestamptz,
    backfill_done_utc  timestamptz,
    state              text NOT NULL DEFAULT 'idle' CHECK (state IN ('idle','running','backoff','revoked','done')),
    attempts           int NOT NULL DEFAULT 0,
    next_attempt_at    timestamptz,
    last_success_at    timestamptz,
    last_nonempty_at   timestamptz,
    consecutive_empty  int NOT NULL DEFAULT 0,
    health             text NOT NULL DEFAULT 'unknown'
                       CHECK (health IN ('unknown','ok','no_activity','suspected_revoked','revoked')),
    last_error         text,
    PRIMARY KEY (connection_id, stream)
);

CREATE TABLE IF NOT EXISTS outbound_queue (
    packet_id        uuid PRIMARY KEY,
    subject_uid      uuid NOT NULL,
    payload          jsonb NOT NULL,
    event_count      int NOT NULL,
    status           text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','dead')),
    attempts         int NOT NULL DEFAULT 0,
    next_attempt_at  timestamptz NOT NULL DEFAULT now(),
    last_error       text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    sent_at          timestamptz
);
CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbound_queue(status, next_attempt_at);

CREATE TABLE IF NOT EXISTS egress_ledger (
    event_id        text PRIMARY KEY REFERENCES biometric_events(event_id) ON DELETE CASCADE,
    packet_id       uuid NOT NULL,
    status_at_send  text NOT NULL
);

CREATE TABLE IF NOT EXISTS consent_announcements (
    account_id  uuid NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
    metric      text NOT NULL,
    shared      boolean NOT NULL,
    PRIMARY KEY (account_id, metric)
);
