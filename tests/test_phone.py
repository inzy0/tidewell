"""Phone pairing by QR code, and reading an Apple Health export."""
import io
import time
import zipfile
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from tier1 import apple_export
from tier1.config import Settings

EXPORT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE HealthData [<!ELEMENT HealthData (ExportDate,Me,(Record|Workout)*)>]>
<HealthData locale="en_GB">
 <ExportDate value="2026-12-31 09:00:00 +0100"/>
 <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexNotSet"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" sourceVersion="11.0" device="&lt;&lt;HKDevice: 0x1&gt;, name:Apple Watch, manufacturer:Apple Inc., model:Watch, hardware:Watch7,2, software:11.0&gt;" unit="count/min" creationDate="2026-12-30 08:00:05 +0100" startDate="2026-12-30 08:00:00 +0100" endDate="2026-12-30 08:00:00 +0100" value="62"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" unit="count/min" creationDate="2026-12-30 09:00:05 +0100" startDate="2026-12-30 09:00:00 +0100" endDate="2026-12-30 09:00:00 +0100" value="71">
  <MetadataEntry key="HKMetadataKeyHeartRateMotionContext" value="0"/>
 </Record>
 <Record type="HKQuantityTypeIdentifierRestingHeartRate" sourceName="Watch" unit="count/min" creationDate="2026-12-30 23:00:00 +0100" startDate="2026-12-30 00:00:00 +0100" endDate="2026-12-30 23:59:00 +0100" value="54"/>
 <Record type="HKQuantityTypeIdentifierOxygenSaturation" sourceName="Watch" unit="%" creationDate="2026-12-30 03:00:00 +0100" startDate="2026-12-30 03:00:00 +0100" endDate="2026-12-30 03:00:00 +0100" value="0.97"/>
 <Record type="HKQuantityTypeIdentifierActiveEnergyBurned" sourceName="iPhone" unit="Cal" creationDate="2026-12-30 10:10:00 +0100" startDate="2026-12-30 10:00:00 +0100" endDate="2026-12-30 10:10:00 +0100" value="25"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="iPhone" unit="count" creationDate="2026-12-30 10:10:00 +0100" startDate="2026-12-30 10:00:00 +0100" endDate="2026-12-30 10:10:00 +0100" value="840"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" unit="count/min" creationDate="2025-01-01 08:00:00 +0100" startDate="2025-01-01 08:00:00 +0100" endDate="2025-01-01 08:00:00 +0100" value="80"/>
 <Record type="HKQuantityTypeIdentifierDietaryWater" sourceName="App" unit="mL" creationDate="2026-12-30 10:00:00 +0100" startDate="2026-12-30 10:00:00 +0100" endDate="2026-12-30 10:00:00 +0100" value="250"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Watch" creationDate="2026-12-30 07:00:00 +0100" startDate="2026-12-29 23:10:00 +0100" endDate="2026-12-30 01:00:00 +0100" value="HKCategoryValueSleepAnalysisAsleepCore"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Watch" creationDate="2026-12-30 07:00:00 +0100" startDate="2026-12-30 01:00:00 +0100" endDate="2026-12-30 02:30:00 +0100" value="HKCategoryValueSleepAnalysisAsleepDeep"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Watch" creationDate="2026-12-30 07:00:00 +0100" startDate="2026-12-30 02:30:00 +0100" endDate="2026-12-30 02:40:00 +0100" value="HKCategoryValueSleepAnalysisAwake"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Watch" creationDate="2026-12-30 07:00:00 +0100" startDate="2026-12-30 02:40:00 +0100" endDate="2026-12-30 06:40:00 +0100" value="HKCategoryValueSleepAnalysisAsleepREM"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="iPhone" creationDate="2026-12-30 07:00:00 +0100" startDate="2026-12-29 22:50:00 +0100" endDate="2026-12-30 06:50:00 +0100" value="HKCategoryValueSleepAnalysisInBed"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="32.5" durationUnit="min" sourceName="Watch" creationDate="2026-12-30 18:40:00 +0100" startDate="2026-12-30 18:05:00 +0100" endDate="2026-12-30 18:37:30 +0100">
  <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned" startDate="2026-12-30 18:05:00 +0100" endDate="2026-12-30 18:37:30 +0100" sum="356" unit="Cal"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" startDate="2026-12-30 18:05:00 +0100" endDate="2026-12-30 18:37:30 +0100" sum="5.4" unit="km"/>
 </Workout>
</HealthData>
"""
NOW = datetime(2026, 12, 31, 9, tzinfo=timezone.utc)


def _zip(xml=EXPORT) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("apple_health_export/export.xml", xml)
        z.writestr("apple_health_export/export_cda.xml", "<ClinicalDocument/>")
    return buf.getvalue()


def test_export_reader_maps_types_units_and_nights(tmp_path):
    f = tmp_path / "export.zip"
    f.write_bytes(_zip())
    st: dict = {}
    out = list(apple_export.read_export(f, apple_export.cutoff(90, NOW), st))
    by = {}
    for p in out:
        by.setdefault(p["type"], []).append(p)
    assert len(by["HKQuantityTypeIdentifierHeartRate"]) == 2           # the 2025 one is older than 90 days
    assert st["older"] == 1 and st["unsupported"] == 1                  # dietary water is not a vault metric
    hr = by["HKQuantityTypeIdentifierHeartRate"][0]
    assert hr["tz"] == "+01:00" and hr["device"]["hardwareVersion"] == "Watch7,2"
    assert by["HKQuantityTypeIdentifierActiveEnergyBurned"][0]["unit"] == "kcal"   # "Cal" is a kilocalorie
    nights = by["HKCategoryTypeIdentifierSleepAnalysis"]
    assert len(nights) == 2                                             # watch and iPhone kept apart
    watch = next(n for n in nights if n["source"]["name"] == "Watch")
    assert [s["value"] for s in watch["samples"]] == [3, 4, 2, 5]
    w = by["HKWorkout"][0]
    assert w["duration"] == 32.5 * 60 and w["activityType"] == "Running"
    assert w["totalEnergyBurned"] == {"value": 356.0, "unit": "kcal"} and w["totalDistance"]["value"] == 5.4
    again = list(apple_export.read_export(f, apple_export.cutoff(90, NOW)))
    assert sorted(p["uuid"] for p in again) == sorted(p["uuid"] for p in out)   # stable ids: no duplicates later


def test_export_reader_refuses_other_files(tmp_path):
    f = tmp_path / "notes.zip"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("notes.txt", "hello")
    try:
        list(apple_export.read_export(f))
        raise AssertionError("should refuse")
    except apple_export.ExportError as e:
        assert "export.xml" in str(e)


def _app(tmp_path, **kw):
    app = __import__("tier1.api", fromlist=["create_app"]).create_app(Settings(data_dir=tmp_path, **kw))
    app.state.pairing.pace, app.state.pairing.poll_s, app.state.pairing.timeout_s = 0.01, 0.05, 20
    return app


def _until(c, h, sid, pred, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        v = c.get(f"/api/pair/{sid}", headers=h).json()
        if pred(v):
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out: {v}")


def test_phone_pairs_by_qr_and_sends_apple_health_export(tmp_path):
    app = _app(tmp_path, public_url="https://vault.example")
    computer = TestClient(app, base_url="http://127.0.0.1:8780", client=("127.0.0.1", 50000))
    tok = computer.post("/api/auth/register", json={"login": "pc1", "password": "long enough pw"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    computer.post("/api/consent/preset/local_only", headers=h)
    v = computer.post("/api/pair", json={"adapter_id": "os:healthkit"}, headers=h).json()
    v = _until(computer, h, v["session_id"], lambda x: x.get("qr_url"))
    assert v["qr_url"].startswith("https://vault.example/#/phone?t=") and len(v["code"]) == 6
    token = v["qr_url"].split("t=", 1)[1]

    phone = TestClient(app, base_url="https://vault.example", client=("127.0.0.1", 50001))  # through a tunnel
    # a remote device cannot create or unlock a vault, even with the address
    assert phone.post("/api/auth/register", json={"login": "x", "password": "long enough pw"}).status_code == 403
    assert phone.post("/api/phone/claim", json={"token": "wrong"}).status_code == 403
    got = phone.post("/api/phone/claim", json={"token": token, "device": "iPhone"}).json()
    assert got["connection_id"] == v["connection_id"] and got["token"] != tok
    # single use
    assert phone.post("/api/phone/claim", json={"token": token}).status_code == 403
    v = _until(computer, h, v["session_id"], lambda x: next(s for s in x["steps"] if s["key"] == "phone")["state"] == "done")
    assert v["phone"] == "iPhone" and v["qr_url"] is None

    ph = {"Authorization": f"Bearer {got['token']}"}
    r = phone.put(f"/api/phone/upload/{got['connection_id']}?filename=export.zip&days=36500", content=_zip(), headers=ph)
    assert r.status_code == 200, r.text
    v = _until(computer, h, v["session_id"], lambda x: x["state"] != "running")
    assert v["state"] == "success", v
    metrics = {m["metric"] for m in v["result"]["metrics"]}
    assert {"heart_rate", "resting_hr", "spo2", "steps", "active_energy", "sleep", "workout"} <= metrics
    assert v["uploads"][0]["kind"] == "apple_health_export" and v["uploads"][0]["state"] == "done"

    # sending the same export again stores nothing new
    j = phone.put(f"/api/phone/upload/{got['connection_id']}?filename=export.zip&days=36500", content=_zip(), headers=ph).json()
    end = time.time() + 20
    while j["state"] == "running" and time.time() < end:
        time.sleep(0.05)
        j = phone.get(f"/api/phone/upload/{j['job_id']}", headers=ph).json()
    assert j["state"] == "done" and j["stored"] == 0, j


def test_wrong_codes_are_throttled_and_plain_vault_stays_local(tmp_path):
    app = _app(tmp_path, lan=True)
    phone = TestClient(app, base_url="http://192.168.1.20:8780", client=("192.168.1.31", 50002))
    codes = [phone.post("/api/phone/claim", json={"code": f"{i:06d}"}).status_code for i in range(11)]
    assert codes[:10] == [403] * 10 and codes[10] == 429
    # without LAN or a public address nothing is treated as remote (the vault only listens on 127.0.0.1)
    plain = TestClient(_app(tmp_path / "b"))
    assert plain.post("/api/auth/register", json={"login": "pc2", "password": "long enough pw"}).status_code == 200


def test_phone_file_goes_to_file_import(tmp_path):
    app = _app(tmp_path, public_url="https://vault.example")
    computer = TestClient(app, base_url="http://127.0.0.1:8780", client=("127.0.0.1", 50000))
    h = {"Authorization": "Bearer " + computer.post("/api/auth/register", json={"login": "pc3", "password": "long enough pw"}).json()["token"]}
    computer.post("/api/consent/preset/local_only", headers=h)
    v = computer.post("/api/pair", json={"adapter_id": "os:health_connect"}, headers=h).json()
    v = _until(computer, h, v["session_id"], lambda x: x.get("code"))
    phone = TestClient(app, base_url="https://vault.example", client=("127.0.0.1", 50001))  # through a tunnel
    got = phone.post("/api/phone/claim", json={"code": v["code"], "device": "Pixel"}).json()
    csv = b"timestamp,heart_rate_bpm\n2026-12-30T08:00:00Z,61\n2026-12-30T09:00:00Z,64\n"
    bad = phone.put(f"/api/phone/upload/{got['connection_id']}?filename=a.docx", content=b"PK\x03\x04junk",
                    headers={"Authorization": f"Bearer {got['token']}"}).json()
    phone.put(f"/api/phone/upload/{got['connection_id']}?filename=hr.csv&tz_offset=%2B00:00", content=csv,
              headers={"Authorization": f"Bearer {got['token']}"})
    v = _until(computer, h, v["session_id"], lambda x: x["state"] != "running")
    assert v["state"] == "success" and v["result"]["readings"] == 2, v
    failed = [u for u in v["uploads"] if u["job_id"] == bad["job_id"]][0]
    assert failed["state"] == "failed" and "isn't a file the vault reads" in failed["error"]


def test_sdnn_only_vault_is_labelled_sdnn_in_readiness(tmp_path):
    rows = []
    for day in range(1, 26):
        d = f"2026-12-{day:02d}"
        rows.append(f'<Record type="HKQuantityTypeIdentifierHeartRateVariabilitySDNN" sourceName="Watch" unit="ms" '
                    f'creationDate="{d} 06:00:00 +0000" startDate="{d} 06:00:00 +0000" endDate="{d} 06:00:00 +0000" value="{40 + day % 7}"/>')
        rows.append(f'<Record type="HKQuantityTypeIdentifierRestingHeartRate" sourceName="Watch" unit="count/min" '
                    f'creationDate="{d} 23:00:00 +0000" startDate="{d} 00:00:00 +0000" endDate="{d} 23:00:00 +0000" value="{52 + day % 5}"/>')
    xml = '<?xml version="1.0"?><HealthData locale="en">' + "".join(rows) + "</HealthData>"
    app = _app(tmp_path, public_url="https://vault.example")
    app.state.intel.clock = lambda: datetime(2026, 12, 26, 9, tzinfo=timezone.utc)
    computer = TestClient(app, base_url="http://127.0.0.1:8780", client=("127.0.0.1", 50000))
    h = {"Authorization": "Bearer " + computer.post("/api/auth/register", json={"login": "pc4", "password": "long enough pw"}).json()["token"]}
    computer.post("/api/consent/preset/local_only", headers=h)
    v = computer.post("/api/pair", json={"adapter_id": "os:healthkit"}, headers=h).json()
    v = _until(computer, h, v["session_id"], lambda x: x.get("code"))
    phone = TestClient(app, base_url="https://vault.example", client=("127.0.0.1", 50001))
    got = phone.post("/api/phone/claim", json={"code": v["code"]}).json()
    phone.put(f"/api/phone/upload/{got['connection_id']}?filename=export.xml&days=36500", content=xml.encode(),
              headers={"Authorization": f"Bearer {got['token']}"})
    assert _until(computer, h, v["session_id"], lambda x: x["state"] != "running")["state"] == "success"
    run = computer.post("/api/v2/run", json={"pull": False}, headers=h).json()
    labels = {c["key"]: c["label"] for c in run["performance"]["readiness"]["components"]}
    assert labels["hrv"] == "HRV (SDNN)", labels
