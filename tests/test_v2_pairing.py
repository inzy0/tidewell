"""Intelligence v2 (statistics, the pipeline, parameters) and guided pairing flows."""
import base64
import math
import time

import pytest
from fastapi.testclient import TestClient

from tier1.config import Settings
from tier1.intelligence import Intelligence, bh, spearman, t_crit, t_p_two_sided, validate_params


# ---------------------------------------------------------------- statistics against known values
def test_t_distribution_matches_tables():
    assert t_p_two_sided(2.0, 10) == pytest.approx(0.0734, abs=2e-4)
    assert t_p_two_sided(2.228, 10) == pytest.approx(0.05, abs=5e-4)
    assert t_crit(10) == pytest.approx(2.228, abs=2e-3)
    assert t_crit(30) == pytest.approx(2.042, abs=2e-3)


def test_spearman_and_ties():
    assert spearman([1, 2, 3, 4, 5, 6], [2, 4, 6, 8, 10, 12])["rho"] == pytest.approx(1, abs=1e-5)
    assert spearman([1, 2, 3, 4, 5, 6], [6, 5, 4, 3, 2, 1])["rho"] == pytest.approx(-1, abs=1e-5)
    # a tie: y = 2,1,4,3,3 ranks to 2,1,5,3.5,3.5; Pearson on ranks = 5.5 / sqrt(10 * 9.5)
    r = spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 3])
    assert r["rho"] == pytest.approx(5.5 / math.sqrt(95), abs=1e-9)
    lo, hi = r["ci"]
    assert -1 <= lo < r["rho"] < hi <= 1


def test_benjamini_hochberg():
    q = bh([0.01, 0.04, 0.03, 0.005])
    assert q == pytest.approx([0.02, 0.04, 0.04, 0.02])


def test_params_are_bounded_and_consistent():
    with pytest.raises(ValueError):
        validate_params({"hr_max": 400})
    with pytest.raises(ValueError):
        validate_params({"acute_days": 14, "chronic_days": 14})
    with pytest.raises(ValueError):
        validate_params({"nope": 1})
    assert validate_params({"hr_max": "185"})["hr_max"] == 185


# ---------------------------------------------------------------- the pipeline finds the simulated couplings
def test_v2_pipeline_on_training_watch(stack):
    stack.consent.preset(stack.s.account_id, "full")
    cid = stack.engine.create_connection(stack.s, "mock:training_watch", {})["connection_id"]
    for _ in range(9):
        stack.engine.sync_connection(stack.s, cid)
    intel = Intelligence(stack.db, stack.registry, stack.engine, clock=stack.clock)
    r = intel.run(stack.s, stack.s.account_id, pull=True)
    assert all(s["status"] in ("ok", "skipped") for s in r["stages"]), r["stages"]
    pairs = {(t["a"], t["b"], t["lag"]): t for t in r["relationships"]["pairs"]}

    def find(a, b, lag):
        return pairs.get((a, b, lag)) or (pairs.get((b, a, lag)) if lag == 0 else None)
    sleep_hrv = find("hrv", "sleep", 0)
    load_rhr = find("load", "resting_hr", 1)
    load_hrv = find("load", "hrv", 1)
    assert sleep_hrv["kept"] and sleep_hrv["rho"] > 0.5
    assert load_rhr["kept"] and load_rhr["rho"] > 0.4
    assert load_hrv["kept"] and load_hrv["rho"] < -0.3
    perf = r["performance"]
    assert perf["workouts"] > 10 and perf["acwr"]["value"] is not None
    assert 0 <= perf["readiness"]["score"] <= 100
    assert math.isclose(perf["form"]["value"], perf["fitness"]["series"][-1] - perf["fatigue"]["series"][-1], abs_tol=0.11)
    # no PII and nothing but this account's data in the run
    assert "Zarina" not in str(r)
    ids = {n["id"] for n in r["graph"]["nodes"]}
    assert {"d:load", "d:readiness", "m:hrv", "m:sleep"} <= ids
    assert any(e["kind"] == "correlation" for e in r["graph"]["edges"])
    # unchanged data and parameters reuse the stored run; a parameter change recomputes
    assert intel.latest_or_run(stack.s, stack.s.account_id).get("reused")
    intel.set_params(stack.s.account_id, {"hr_max": 180})
    again = intel.latest_or_run(stack.s, stack.s.account_id)
    assert not again.get("reused") and again["params"]["hr_max"] == 180


# ---------------------------------------------------------------- pairing over HTTP
def _client(tmp_path):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(Settings(data_dir=tmp_path, demo_adapters=True))
    app.state.pairing.pace, app.state.pairing.poll_s, app.state.pairing.timeout_s = 0.01, 0.05, 10
    c = TestClient(app)
    tok = c.post("/api/auth/register", json={"login": "pair1", "password": "long enough pw"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    c.post("/api/consent/preset/full", headers=h)
    return app, c, h


def _until_done(c, h, sid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        v = c.get(f"/api/pair/{sid}", headers=h).json()
        if v["state"] != "running":
            return v
        time.sleep(0.05)
    raise AssertionError("pairing did not finish")


def test_pair_simulated_device_reports_success_only_with_data(tmp_path):
    app, c, h = _client(tmp_path)
    v = c.post("/api/pair", json={"adapter_id": "mock:training_watch"}, headers=h).json()
    assert v["mode"] == "simulated" and v["state"] == "running"
    v = _until_done(c, h, v["session_id"])
    assert v["state"] == "success", v
    assert v["result"]["readings"] > 0 and all(s["state"] == "done" for s in v["steps"])
    run = c.post("/api/v2/run", json={"pull": False}, headers=h).json()
    assert run["monitoring"]["connections"][0]["readings"] == v["result"]["readings"]


def test_pair_file_flow(tmp_path):
    app, c, h = _client(tmp_path)
    v = c.post("/api/pair", json={"adapter_id": "file:import"}, headers=h).json()
    sid = v["session_id"]
    for _ in range(100):
        v = c.get(f"/api/pair/{sid}", headers=h).json()
        if v["connection_id"]:
            break
        time.sleep(0.02)
    csv = "timestamp,heart_rate_bpm\n2026-12-01T08:00:00+05:30,61\n2026-12-01T08:05:00+05:30,63\n"
    up = c.post(f"/api/ingest/{v['connection_id']}/file", headers=h,
                json={"filename": "hr.csv", "content_b64": base64.b64encode(csv.encode()).decode()})
    assert up.status_code == 200, up.text
    c.post(f"/api/pair/{sid}/check", headers=h)
    v = _until_done(c, h, sid)
    assert v["state"] == "success" and v["result"]["readings"] == 2


def test_pair_bluetooth_unavailable_fails_clearly(tmp_path):
    app, c, h = _client(tmp_path)

    async def broken_scan(timeout):
        raise OSError("adapter powered off")
    app.state.pairing.ble_scan = broken_scan
    v = c.post("/api/pair", json={"adapter_id": "ble:heart_rate"}, headers=h).json()
    v = _until_done(c, h, v["session_id"])
    assert v["state"] == "failed" and "Bluetooth is off" in v["error"]


def test_pair_bluetooth_choose_then_listen(tmp_path):
    app, c, h = _client(tmp_path)

    async def scan(timeout):
        return [{"address": "AA:BB", "name": "Strap", "rssi": -50, "profiles": ["heart_rate"]},
                {"address": "CC:DD", "name": "Speaker", "rssi": -40, "profiles": []}]

    async def listen(address, profile, push, hr_window_s=8.0, stop=None):
        # flags 0x10 (RR present), HR 62, one RR of 1000/1024 s
        push("inbox", {"notifications": [{"char": "2a37", "hex": "103e0004", "received_at": "2026-12-01T08:00:00Z"}]})
    app.state.pairing.ble_scan, app.state.pairing.ble_listen = scan, listen
    sid = c.post("/api/pair", json={"adapter_id": "ble:heart_rate"}, headers=h).json()["session_id"]
    for _ in range(100):
        v = c.get(f"/api/pair/{sid}", headers=h).json()
        if v["candidates"]:
            break
        time.sleep(0.02)
    assert [d["address"] for d in v["candidates"]] == ["AA:BB"]         # the speaker is filtered out
    assert c.post(f"/api/pair/{sid}/select", json={"address": "ZZ"}, headers=h).status_code == 404
    c.post(f"/api/pair/{sid}/select", json={"address": "AA:BB"}, headers=h)
    v = _until_done(c, h, sid)
    assert v["state"] == "success", v
    assert any(m["metric"] == "heart_rate" for m in v["result"]["metrics"])


def test_v2_params_api_rejects_bad_values(tmp_path):
    app, c, h = _client(tmp_path)
    assert c.put("/api/v2/params", json={"params": {"fdr_q": 0.9}}, headers=h).status_code == 422
    ok = c.put("/api/v2/params", json={"params": {"fdr_q": 0.05}}, headers=h).json()
    assert ok["params"]["fdr_q"] == 0.05
    assert c.put("/api/v2/params", json={"reset": True}, headers=h).json()["params"]["fdr_q"] == 0.10


def test_chat_answers_readiness_from_v2(tmp_path):
    app, c, h = _client(tmp_path)
    sid = c.post("/api/pair", json={"adapter_id": "mock:training_watch"}, headers=h).json()["session_id"]
    assert _until_done(c, h, sid)["state"] == "success"
    a = c.post("/api/chat", json={"question": "What is my readiness and training load?"}, headers=h).json()["answer"]
    assert "Readiness" in a and "workouts" in a and "not medical advice" in a


def test_v2_question_matching_is_word_based():
    from tier1.assistant import is_v2_question
    assert is_v2_question("How is my training load?") and is_v2_question("Is sleep related to HRV?")
    assert not is_v2_question("What information do you keep?") and not is_v2_question("Did my download finish?")
    assert not is_v2_question("Which devices are connected?")


def test_pair_refuses_until_some_data_type_is_kept(tmp_path):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(Settings(data_dir=tmp_path, demo_adapters=True))
    app.state.pairing.pace, app.state.pairing.poll_s, app.state.pairing.timeout_s = 0.01, 0.05, 10
    c = TestClient(app)
    h = {"Authorization": "Bearer " + c.post("/api/auth/register", json={"login": "pair2", "password": "long enough pw"}).json()["token"]}
    r = c.post("/api/pair", json={"adapter_id": "mock:training_watch"}, headers=h)
    assert r.status_code == 409 and "kept" in r.json()["detail"]
    assert c.put("/api/consent", json={"hrv_rmssd": {"collect": True, "share": False}}, headers=h).status_code == 200
    v = _until_done(c, h, c.post("/api/pair", json={"adapter_id": "mock:training_watch"}, headers=h).json()["session_id"])
    assert v["state"] == "success" and {m["metric"] for m in v["result"]["metrics"]} == {"hrv_rmssd"}


def test_public_site_may_reach_the_local_vault_and_others_may_not(tmp_path):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(Settings(data_dir=tmp_path))
    c = TestClient(app)
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Private-Network": "true",
           "Access-Control-Request-Headers": "content-type"}
    ok = c.options("/api/auth/register", headers={**pre, "Origin": "https://inzy0.github.io"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "https://inzy0.github.io"
    assert ok.headers.get("access-control-allow-private-network") == "true"
    bad = c.options("/api/auth/register", headers={**pre, "Origin": "https://evil.example"})
    # a failed preflight (400, no allow-origin) is what stops the browser; nothing else is needed
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers


def test_env_file_loads_without_overriding(tmp_path, monkeypatch):
    from tier1.config import load_env_file
    f = tmp_path / ".env"
    f.write_text("# comment\nOW_BASE_URL=http://localhost:8000\nexport TIER1_X_TEST='a b'\nTIER1_Y_TEST=from-file\n")
    monkeypatch.setenv("TIER1_Y_TEST", "from-env")
    monkeypatch.delenv("OW_BASE_URL", raising=False); monkeypatch.delenv("TIER1_X_TEST", raising=False)
    assert sorted(load_env_file(f)) == ["OW_BASE_URL", "TIER1_X_TEST"]
    import os
    assert os.environ["TIER1_X_TEST"] == "a b" and os.environ["TIER1_Y_TEST"] == "from-env"
    monkeypatch.delenv("OW_BASE_URL"); monkeypatch.delenv("TIER1_X_TEST")


# ---------------------------------------------------------------- Open Wearables switched off: every device still has a way in
def test_open_wearables_down_switches_to_a_way_that_works(tmp_path):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(
        Settings(data_dir=tmp_path, demo_adapters=True, ow_base_url="http://127.0.0.1:9", ow_api_key="k"))  # nothing listens on port 9
    app.state.pairing.pace, app.state.pairing.poll_s, app.state.pairing.timeout_s = 0.01, 0.05, 10
    c = TestClient(app)
    h = {"Authorization": "Bearer " + c.post("/api/auth/register", json={"login": "owdown", "password": "long enough pw"}).json()["token"]}
    c.post("/api/consent/preset/full", headers=h)
    cat = {a["adapter_id"]: a for v in c.get("/api/bridges", headers=h).json().values() for a in v}
    for p in ("garmin", "fitbit", "oura", "whoop", "apple", "health_connect", "samsung", "strava"):
        a = cat[f"open_wearables:{p}"]
        assert a["available"] and a["ow_ready"] is False and a["fallbacks"], p
        assert "isn't running" in a["unavailable_reason"]
    v = c.post("/api/pair", json={"adapter_id": "open_wearables:health_connect"}, headers=h).json()
    assert v["adapter_id"] in ("os:health_connect", "file:import")   # phone first only when a phone can reach the vault
    assert v["switched_from"]["adapter_id"] == "open_wearables:health_connect" and v["switched_from"]["help"]
    v = c.post("/api/pair", json={"adapter_id": "open_wearables:garmin"}, headers=h).json()
    assert v["adapter_id"] == "file:import" and any(o["adapter_id"] == "ble:heart_rate" for o in v["switched_from"]["others"])
    # the file route it switched to really stores readings
    sid = v["session_id"]
    for _ in range(100):
        v = c.get(f"/api/pair/{sid}", headers=h).json()
        if v["connection_id"]:
            break
        time.sleep(0.02)
    csv = "timestamp,heart_rate_bpm\n2026-12-01T08:00:00+05:30,61\n"
    assert c.post(f"/api/ingest/{v['connection_id']}/file", headers=h, json={"filename": "hr.csv", "content_b64": base64.b64encode(csv.encode()).decode()}).status_code == 200
    c.post(f"/api/pair/{sid}/check", headers=h)
    assert _until_done(c, h, sid)["state"] == "success"


def test_open_wearables_failure_mid_pairing_offers_other_ways(tmp_path):
    app, c, h = _client(tmp_path)
    reg = app.state.pairing.registry
    reg._ow_seen = (time.monotonic(), True, None)          # looked up as running, then it stops before the link is made
    reg.settings.ow_base_url, reg.settings.ow_api_key = "http://127.0.0.1:9", "k"
    v = c.post("/api/pair", json={"adapter_id": "open_wearables:oura"}, headers=h).json()
    assert v["mode"] == "oauth"
    v = _until_done(c, h, v["session_id"])
    assert v["state"] == "failed" and {f["adapter_id"] for f in v["fallbacks"]} >= {"os:healthkit", "file:import"}
