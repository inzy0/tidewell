import base64
import json
import time
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tier1.adapters.open_wearables import verify_svix
from tier1.adapters.registry import Registry
from tier1.config import Settings
from tier1.egress import Egress, PIILeakError, assert_no_pii, verify_tier1_signature

from .conftest import PII
from .fake_ow import FakeOpenWearables


@pytest.fixture
def ow(stack):
    fake = FakeOpenWearables()
    stack.settings.ow_base_url, stack.settings.ow_api_key = "http://ow.local", "ow-key"
    stack.engine.registry = stack.registry = Registry(stack.settings, ow_transport=fake.transport())
    return fake


# ---------------------------------------------------------------- Open Wearables bridge
def test_ow_connect_sends_no_pii_and_goes_pending_then_active(stack, ow):
    stack.consent.preset(stack.s.account_id, "full")
    res = stack.engine.create_connection(stack.s, "open_wearables:garmin", {})
    assert res["status"] == "pending" and res["authorization_url"].startswith("https://connect.garmin.example")
    assert ow.created_bodies == [{}]                                  # no name/email sent to Open Wearables
    cid = res["connection_id"]
    assert stack.engine.sync_connection(stack.s, cid).status == "pending"   # user has not finished OAuth
    uid = list(ow.users)[0]
    ow.complete_oauth(uid)
    ow.seed(uid, stack.clock() - timedelta(hours=20))
    rep = stack.engine.sync_connection(stack.s, cid)
    assert rep.status == "active"
    ts = [r for r in rep.streams if r.stream == "timeseries"][0]
    assert ts.stored >= 1202          # the incremental and backfill windows share one boundary instant
    n = stack.db.one("SELECT COUNT(*) n FROM biometric_events WHERE connection_id=? AND metric!='sleep'", (cid,))["n"]
    assert n == 1202                  # 1200 HR over 3 pages + glucose + daily steps, no duplicate rows
    g = json.loads(stack.db.one("SELECT normalized FROM biometric_events WHERE metric='glucose'")["normalized"])
    assert g["unit"] == "mmol/L" and g["value"] == pytest.approx(4.9957, abs=1e-3)
    steps = json.loads(stack.db.one("SELECT normalized FROM biometric_events WHERE metric='steps'")["normalized"])
    assert steps["kind"] == "daily_total" and steps["quality"]["method"] == "provider_computed"
    hr = json.loads(stack.db.one("SELECT normalized FROM biometric_events WHERE metric='heart_rate'")["normalized"])
    assert hr["source"]["device_id"] != "SERIAL123456" and hr["tz_offset"] == "+01:00"
    sl = json.loads(stack.db.one("SELECT normalized FROM biometric_events WHERE metric='sleep'")["normalized"])
    assert sl["value"] == 26400 and sl["components"]["stages_s"]["deep"] == 5400
    # history limit reported by Open Wearables clamps the backfill
    cur = stack.db.one("SELECT backfill_from_utc FROM sync_cursors WHERE connection_id=? AND stream='timeseries'", (cid,))
    assert cur["backfill_from_utc"].startswith("2026-11-21")


def test_ow_revoked_at_provider(stack, ow):
    stack.consent.preset(stack.s.account_id, "full")
    cid = stack.engine.create_connection(stack.s, "open_wearables:garmin", {})["connection_id"]
    uid = list(ow.users)[0]
    ow.complete_oauth(uid)
    stack.engine.sync_connection(stack.s, cid)
    ow.connections[uid]["garmin"]["status"] = "revoked"
    rep = stack.engine.sync_connection(stack.s, cid)
    assert rep.status == "revoked"


def test_ow_5xx_backs_off_with_retry_after(stack, ow):
    stack.consent.preset(stack.s.account_id, "full")
    cid = stack.engine.create_connection(stack.s, "open_wearables:garmin", {})["connection_id"]
    uid = list(ow.users)[0]
    ow.complete_oauth(uid)
    ow.fail_next = 1      # the permission check absorbs it
    rep = stack.engine.sync_connection(stack.s, cid)
    assert "deferred" in (rep.message or "")
    ow.fail_next = 3
    rep = stack.engine.sync_connection(stack.s, cid)
    nxt = stack.db.one("SELECT next_attempt_at, state FROM sync_cursors WHERE stream='timeseries'")
    assert nxt["state"] == "backoff"


def test_svix_signature():
    secret = "whsec_" + base64.b64encode(b"k" * 24).decode()
    body = b'{"type":"sleep.created","data":{"user_id":"u1"}}'
    import hashlib
    import hmac
    ts = str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"k" * 24, f"m1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    assert verify_svix(secret, {"svix-id": "m1", "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}, body)
    assert not verify_svix(secret, {"svix-id": "m1", "svix-timestamp": ts, "svix-signature": "v1,AAAA"}, body)
    assert not verify_svix(secret, {"svix-id": "m1", "svix-timestamp": str(int(ts) - 1000), "svix-signature": f"v1,{sig}"}, body)


# ---------------------------------------------------------------- egress boundary
def _sync_demo(stack):
    stack.consent.preset(stack.s.account_id, "full")
    for a in ("mock:polar_ble", "mock:apple_health"):
        stack.engine.sync_connection(stack.s, stack.engine.create_connection(stack.s, a, {})["connection_id"])


def test_packets_are_pii_free_and_only_shared_metrics(stack):
    _sync_demo(stack)
    stack.consent.set(stack.s.account_id, "steps", True, False)       # keep locally, do not share
    pids = stack.egress.package(stack.s)
    assert pids
    blob = " ".join(r["payload"] for r in stack.db.q("SELECT payload FROM outbound_queue"))
    for v in PII.values():
        assert v not in blob
    assert stack.s.account_id not in blob                            # account id never leaves either
    assert '"metric":"steps"' not in blob
    pkt = json.loads(stack.db.one("SELECT payload FROM outbound_queue")["payload"])
    assert pkt["subject_uid"] == stack.s.subject_uid and "raw" not in pkt["events"][0]
    sent_ids = {e["event_id"] for r in stack.db.q("SELECT payload FROM outbound_queue")
                for e in json.loads(r["payload"])["events"]}
    superseded = {r["event_id"] for r in stack.db.q("SELECT event_id FROM biometric_events WHERE status='superseded'")}
    assert sent_ids and not (sent_ids & superseded)                  # duplicates never leave
    assert stack.egress.package(stack.s) == []                       # nothing is sent twice


def test_pii_guard_blocks_leaks():
    pii = {"display_name": "Zarina Quellbrook", "email": "z@example.org", "phone": "+91 98765 43210"}
    with pytest.raises(PIILeakError):
        assert_no_pii({"events": [{"source": {"app": "quellbrook-export"}}]}, pii)
    with pytest.raises(PIILeakError):
        assert_no_pii({"events": [{"note": "call 98765-43210"}]}, pii)
    with pytest.raises(PIILeakError):
        assert_no_pii({"events": [{"x": "someone@else.com"}]}, pii)
    assert_no_pii({"event_id": "9876543210abcdef", "events": [{"source": {"app": "com.polar.polarflow"}}]}, pii)


def test_filename_app_is_dropped_on_egress(stack):
    stack.consent.preset(stack.s.account_id, "full")
    cid = stack.engine.create_connection(stack.s, "file:import", {})["connection_id"]
    stack.engine.push(stack.s, cid, "inbox", [{"format": "csv", "filename": "zarina_quellbrook_hr.csv",
                                               "text": "timestamp,heart_rate_bpm\n2026-12-01T08:00:00Z,61\n"}])
    stack.engine.sync_connection(stack.s, cid)
    pkt = stack.egress.preview(stack.s)
    assert pkt["events"][0]["source"]["app"] is None
    stack.egress.package(stack.s)                                    # passes the guard


def test_retraction_when_better_source_arrives_later(stack):
    stack.consent.preset(stack.s.account_id, "full")
    os_cid = stack.engine.create_connection(stack.s, "mock:apple_health", {})["connection_id"]
    stack.engine.sync_connection(stack.s, os_cid)
    stack.egress.package(stack.s)                                    # OS copy sent first
    stack.engine.sync_connection(stack.s, stack.engine.create_connection(stack.s, "mock:polar_ble", {})["connection_id"])
    stack.egress.package(stack.s)
    retracted = [e for r in stack.db.q("SELECT payload FROM outbound_queue ORDER BY created_at")
                 for e in json.loads(r["payload"])["retractions"]]
    assert retracted, "superseded records that were already sent must be retracted"


def test_consent_withdrawal_is_announced(stack):
    _sync_demo(stack)
    stack.egress.package(stack.s)
    stack.clock.advance(minutes=1)
    stack.consent.set(stack.s.account_id, "heart_rate", True, False)
    stack.egress.package(stack.s)
    last = json.loads(stack.db.q("SELECT payload FROM outbound_queue ORDER BY created_at DESC")[0]["payload"])
    assert last["consent_withdrawals"] == ["heart_rate"]


def test_flush_offline_retry_and_dead_letter(stack):
    _sync_demo(stack)
    stack.egress.package(stack.s)
    assert "offline" in stack.egress.flush()["note"]                 # no Tier 2 configured: stays queued
    calls = []

    def tier2(req: httpx.Request):
        calls.append(req)
        assert verify_tier1_signature("test-secret", req.content, req.headers["X-Tier1-Timestamp"],
                                      req.headers["X-Tier1-Signature"])
        return httpx.Response(503 if len(calls) == 1 else 202)

    eg = Egress(stack.db, stack.vault, stack.consent, "http://tier2.local/ingest", "test-secret",
                transport=httpx.MockTransport(tier2), clock=stack.clock)
    r1 = eg.flush()
    assert r1["retry_later"] >= 1
    stack.clock.advance(hours=7)
    eg.flush()
    assert eg.queue_status().get("queued") is None and eg.queue_status()["sent"]["packets"] >= 1
    assert all(c.headers["Idempotency-Key"] for c in calls)


# ---------------------------------------------------------------- HTTP API end to end
def test_api_onboarding_flow(tmp_path):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(Settings(data_dir=tmp_path, demo_adapters=True))
    c = TestClient(app)
    assert c.get("/classic").status_code == 200 and c.get("/api/health").json()["ok"]
    tok = c.post("/api/auth/register", json={"login": "user1", "password": "long enough pw", "email": "u1@example.org"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert c.get("/api/consent", headers=h).json()["state"] == "zero"
    assert c.get("/api/status").status_code == 401                   # locked without a session
    bridges = c.get("/api/bridges").json()
    assert {"os_aggregator", "cloud_oauth", "direct_device"} == set(bridges)
    c.post("/api/consent/preset/full", headers=h)
    cid = c.post("/api/connections", json={"adapter_id": "mock:polar_ble", "params": {}}, headers=h).json()["connection_id"]
    hk = c.post("/api/connections", json={"adapter_id": "os:healthkit", "params": {}}, headers=h).json()["connection_id"]
    c.post(f"/api/ingest/{hk}", headers=h, json={"items": [
        {"type": "HKQuantityTypeIdentifierHeartRate", "value": 64, "unit": "count/min",
         "start": "2026-12-01T08:00:00+05:30", "tz": "+05:30", "uuid": "hk-1"}]})
    out = c.post("/api/sync", headers=h).json()
    assert {o["connection_id"] for o in out} == {cid, hk}
    st = c.get("/api/status", headers=h).json()
    assert st["events"]["heart_rate"]["active"] > 0
    prev = c.get("/api/outbox/preview", headers=h).json()
    assert prev["subject_uid"] == st["subject_uid"] and "u1@example.org" not in json.dumps(prev)
    assert c.post("/api/outbox/package", headers=h).json()["packets"]
    assert c.delete(f"/api/connections/{cid}?purge=true", headers=h).json()["purged"]


def test_summary_and_assistant(stack):
    from tier1.assistant import answer, daily_summary, detect_metric
    stack.consent.preset(stack.s.account_id, "full")
    stack.engine.sync_connection(stack.s, stack.engine.create_connection(stack.s, "mock:polar_ble", {})["connection_id"])
    import tier1.assistant as a
    a.now_utc = lambda: stack.clock()
    summ = daily_summary(stack.db, stack.s.account_id)
    assert summ["steps"]["days"][0]["agg"] == "sum" and summ["heart_rate"]["days"][0]["agg"] == "mean"
    assert detect_metric("how was my resting heart rate?") == "resting_hr"
    assert detect_metric("what's my pulse") == "heart_rate"
    r = answer(stack.db, stack.s.account_id, "How did I sleep this week?")
    assert r["source"] == "vault" and "sleep" in r["answer"] and "not medical advice" in r["answer"]
    assert "mock:polar_ble" in answer(stack.db, stack.s.account_id, "which devices are connected")["answer"]

    def llm(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "You slept about 7 hours."}}]})
    r2 = answer(stack.db, stack.s.account_id, "sleep?", "http://llm.local/v1", transport=httpx.MockTransport(llm))
    assert r2["source"] == "local_llm" and r2["answer"].endswith("not medical advice.")
    down = answer(stack.db, stack.s.account_id, "sleep?", "http://127.0.0.1:9/v1")
    assert down["source"] == "vault" and down["note"] == "local model unreachable"
