import json
import sqlite3
from datetime import timedelta

import pytest

from tier1.revocation import StreamObservation, classify
from tier1.vault import AuthError

from .conftest import PII


def active(st, metric):
    return st.db.q("SELECT * FROM biometric_events WHERE metric=? AND status='active'", (metric,))


def connect(st, adapter_id, **params):
    return st.engine.create_connection(st.s, adapter_id, params)["connection_id"]


# ---------------------------------------------------------------- vault
def test_pii_is_encrypted_and_subject_uid_immutable(stack):
    raw = open(stack.settings.db_path, "rb").read()
    for v in PII.values():
        assert v.encode() not in raw
    assert stack.vault.read_pii(stack.s) == PII
    with pytest.raises(AuthError):
        stack.vault.login_password("zarina", "wrong password!!")
    s2 = stack.vault.login_password("ZARINA ", "correct horse battery")      # login is normalized
    assert s2.subject_uid == stack.s.subject_uid
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        stack.db.x("UPDATE subject_keys SET subject_uid='x'")


def test_passkey_prf_unlock(stack):
    prf = bytes(range(32))
    s = stack.vault.register_passkey("pk-user", prf, {"email": "pk@example.org"})
    assert stack.vault.login_passkey("pk-user", prf).subject_uid == s.subject_uid
    with pytest.raises(AuthError):
        stack.vault.login_passkey("pk-user", bytes(32))
    with pytest.raises(AuthError):
        stack.vault.login_password("pk-user", "whatever-password")


# ---------------------------------------------------------------- consent
def test_zero_consent_runs_without_crash_and_stores_nothing(stack):
    assert stack.consent.state(stack.s.account_id) == "zero"
    cid = connect(stack, "mock:polar_ble")
    rep = stack.engine.sync_connection(stack.s, cid)
    assert rep.status == "active"
    assert stack.db.one("SELECT COUNT(*) n FROM biometric_events")["n"] == 0
    assert "consent is zero" in rep.message


def test_partial_consent_filters_metrics_and_share_requires_collect(stack):
    stack.consent.set(stack.s.account_id, "heart_rate", collect=True, share=True)
    stack.consent.set(stack.s.account_id, "steps", collect=False, share=True)   # share without collect -> off
    assert stack.consent.matrix(stack.s.account_id)["steps"] == {"collect": False, "share": False}
    cid = connect(stack, "mock:polar_ble")
    stack.engine.sync_connection(stack.s, cid)
    metrics = {r["metric"] for r in stack.db.q("SELECT DISTINCT metric FROM biometric_events")}
    assert metrics == {"heart_rate"}
    assert stack.consent.state(stack.s.account_id) == "partial"


# ---------------------------------------------------------------- dedup
def _dedup_state(st):
    return sorted((r["source_key"].split("|")[1], r["start_epoch_ms"], r["status"])
                  for r in st.db.q("SELECT * FROM biometric_events WHERE metric='heart_rate'"))


@pytest.mark.parametrize("order", [("mock:polar_ble", "mock:apple_health"), ("mock:apple_health", "mock:polar_ble")])
def test_dedup_direct_beats_os_copy_regardless_of_order(stack, order):
    stack.consent.preset(stack.s.account_id, "full")
    cids = [connect(stack, a) for a in order]
    for c in cids:
        stack.engine.sync_connection(stack.s, c)
    ble = [r for r in active(stack, "heart_rate") if "polar_h10" in r["source_key"]]
    os_ = stack.db.q("SELECT * FROM biometric_events WHERE metric='heart_rate' AND source_key LIKE '%healthkit%'")
    assert ble and os_
    assert all(r["status"] == "superseded" for r in os_)             # Apple Health copy loses to the strap
    assert {r["superseded_by"] for r in os_} <= {r["event_id"] for r in ble}
    assert not [r for r in active(stack, "heart_rate") if "healthkit" in r["source_key"]]


def test_dedup_is_order_independent(tmp_path, clock):
    from .conftest import Settings, Database, Vault, InstallPepper, ConsentStore, Registry, SyncEngine
    import random
    states = []
    for order in (("mock:polar_ble", "mock:apple_health", "mock:oura_cloud"),
                  ("mock:oura_cloud", "mock:apple_health", "mock:polar_ble")):
        d = tmp_path / "-".join(o.split(":")[1] for o in order)
        st = Settings(data_dir=d, demo_adapters=True)
        db = Database(st.db_path)
        vault = Vault(db, InstallPepper(st.pepper_path))
        consent = ConsentStore(db)
        eng = SyncEngine(db, vault, consent, Registry(st), clock=clock, rng=random.Random(1))
        s = vault.register_password("u", "0123456789ab", {})
        consent.preset(s.account_id, "full")
        for a in order:
            eng.sync_connection(s, eng.create_connection(s, a, {})["connection_id"])
        states.append(sorted((r["metric"], r["source_key"], r["start_epoch_ms"], r["status"])
                             for r in db.q("SELECT * FROM biometric_events")))
    assert states[0] == states[1]


def test_same_source_samples_are_not_deduplicated(stack):
    stack.consent.preset(stack.s.account_id, "full")
    cid = connect(stack, "mock:polar_ble")
    stack.engine.sync_connection(stack.s, cid)
    assert stack.db.one("SELECT COUNT(*) n FROM biometric_events WHERE status='superseded'")["n"] == 0


def test_sleep_vendor_cloud_beats_os_copy(stack):
    stack.consent.preset(stack.s.account_id, "full")
    for a in ("mock:apple_health", "mock:oura_cloud"):
        stack.engine.sync_connection(stack.s, connect(stack, a))
    sleep = stack.db.q("SELECT source_key, status FROM biometric_events WHERE metric='sleep'")
    assert sleep and all(r["status"] == ("active" if "oura" in r["source_key"] else "superseded") for r in sleep)


# ---------------------------------------------------------------- sync engine
def test_resync_is_idempotent(stack):
    stack.consent.preset(stack.s.account_id, "full")
    cid = connect(stack, "mock:polar_ble")
    stack.engine.sync_connection(stack.s, cid)
    n1 = stack.db.one("SELECT COUNT(*) n FROM biometric_events")["n"]
    stack.db.x("UPDATE sync_cursors SET high_water_utc=NULL, backfill_done_utc=NULL")  # force a full re-read
    stack.engine.sync_connection(stack.s, cid)
    n2 = stack.db.one("SELECT COUNT(*) n FROM biometric_events")["n"]
    stack.engine.sync_connection(stack.s, cid)
    assert n1 > 0 and stack.db.one("SELECT COUNT(*) n FROM biometric_events")["n"] >= n2
    dup = stack.db.one("SELECT COUNT(*) n FROM (SELECT start_epoch_ms FROM biometric_events WHERE metric='heart_rate' "
                       "GROUP BY start_epoch_ms HAVING COUNT(*) > 1)")["n"]
    assert dup == 0


def test_backfill_walks_back_to_the_limit(stack):
    stack.consent.set(stack.s.account_id, "resting_hr", True, True)
    cid = connect(stack, "mock:polar_ble")
    for _ in range(6):
        stack.engine.sync_connection(stack.s, cid)
    cur = stack.db.one("SELECT * FROM sync_cursors WHERE connection_id=? AND stream='resting_hr'", (cid,))
    assert cur["state"] == "done" and cur["backfill_done_utc"] == cur["backfill_from_utc"]
    days = {json.loads(r["normalized"])["local_date"] for r in active(stack, "resting_hr")}
    assert len(days) == 30                     # one resting HR per day for the whole 30-day backfill


def test_transient_errors_back_off_then_recover(stack):
    stack.consent.set(stack.s.account_id, "heart_rate", True, True)
    cid = connect(stack, "mock:polar_ble", simulate="flaky:1")
    rep = stack.engine.sync_connection(stack.s, cid)
    hr = [r for r in rep.streams if r.stream == "heart_rate"][0]
    assert hr.error and "503" in hr.error
    cur = stack.db.one("SELECT * FROM sync_cursors WHERE stream='heart_rate'")
    assert cur["state"] == "backoff" and cur["attempts"] == 1
    rep2 = stack.engine.sync_connection(stack.s, cid)                    # still inside the backoff window
    assert [r for r in rep2.streams if r.stream == "heart_rate"][0].mode == "skipped"
    stack.clock.advance(hours=7)                                         # past the 6 h cap
    rep3 = stack.engine.sync_connection(stack.s, cid)
    assert [r for r in rep3.streams if r.stream == "heart_rate"][0].stored > 0
    assert stack.db.one("SELECT state, attempts FROM sync_cursors WHERE stream='heart_rate'")["attempts"] == 0


def test_backoff_delay_is_bounded_full_jitter(stack):
    for attempts in range(1, 15):
        d = stack.engine.backoff_delay(attempts, None)
        assert 1 <= d <= min(6 * 3600, 30 * 2 ** (attempts - 1))
    assert stack.engine.backoff_delay(3, 120) == 120                     # provider Retry-After wins


def test_health_connect_history_clamped_to_30_days(stack):
    stack.consent.preset(stack.s.account_id, "full")
    hc = stack.registry.get("os:health_connect")
    cid = connect(stack, "os:health_connect",
                  granted_permissions=["android.permission.health.READ_HEART_RATE"],
                  first_granted_at="2026-11-25T00:00:00+00:00")
    ctx = stack.engine._ctx_from_row(stack.s, stack.engine._conn(stack.s, cid), hc)
    earliest = hc.earliest_backfill(ctx, stack.clock() - timedelta(days=365))
    assert earliest.isoformat().startswith("2026-10-26")                 # first grant - 30 days


# ---------------------------------------------------------------- revocation
def test_classify_rules():
    base = dict(stream="heart_rate", n_records=0, window_hours=48, history_density=0.95, consecutive_empty=3)
    assert classify(StreamObservation(**{**base, "n_records": 5}), 0)[0] == "ok"
    assert classify(StreamObservation(**base, auth_error=True), 0)[0] == "revoked"
    assert classify(StreamObservation(**base, provider_status="expired"), 0)[0] == "revoked"
    assert classify(StreamObservation(**base), siblings_with_data=2)[0] == "suspected_revoked"
    assert classify(StreamObservation(**{**base, "history_density": 0.2}), 2)[0] == "no_activity"   # sparse stream
    assert classify(StreamObservation(**base, permission="granted"), 2)[0] == "no_activity"
    assert classify(StreamObservation(**{**base, "window_hours": 3}), 2)[0] == "no_activity"


def test_real_zero_steps_is_activity_not_revocation(stack):
    # a stored record whose value is 0 is data; only missing records can mean revocation
    stack.consent.set(stack.s.account_id, "steps", True, True)
    cid = connect(stack, "mock:polar_ble")
    stack.engine.sync_connection(stack.s, cid)
    zeros = stack.db.one("SELECT COUNT(*) n FROM biometric_events WHERE metric='steps' AND "
                         "json_extract(normalized,'$.value')=0")["n"]
    assert zeros > 0
    assert stack.db.one("SELECT health FROM sync_cursors WHERE stream='steps'")["health"] == "ok"


def test_silent_healthkit_style_drop_is_flagged(stack):
    stack.consent.preset(stack.s.account_id, "full")
    drop = (stack.clock() + timedelta(hours=1)).isoformat()
    cid = connect(stack, "mock:apple_health", simulate="silent_drop:heart_rate", drop_after=drop)
    for _ in range(6):                                  # finish the 30-day backfill: dense history
        stack.engine.sync_connection(stack.s, cid)
    health = {}
    for _ in range(4):                                  # four more days, HR silently gone, steps still flowing
        stack.clock.advance(days=1)
        rep = stack.engine.sync_connection(stack.s, cid)
        health = {r.stream: r.health for r in rep.streams}
    assert health["heart_rate"] == "suspected_revoked"
    assert health["steps"] == "ok"
    assert stack.db.one("SELECT status FROM device_connections WHERE connection_id=?", (cid,))["status"] == "suspected_revoked"


def test_explicit_revocation(stack):
    stack.consent.preset(stack.s.account_id, "full")
    cid = connect(stack, "mock:oura_cloud", simulate="revoked")
    rep = stack.engine.sync_connection(stack.s, cid)
    assert rep.status == "revoked"
    assert {r.health for r in rep.streams} == {"revoked"}
