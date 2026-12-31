import base64
from datetime import datetime, timezone

import pytest

from tier1.adapters.base import AdapterContext, RawItem
from tier1.adapters.ble_gatt import (BleGattAdapter, parse_blood_pressure, parse_cgm, parse_heart_rate, parse_plx_spot,
                                     rmssd, sfloat)
from tier1.adapters.file_import import FileFormatError, FileImportAdapter
from tier1.adapters.os_aggregator import HealthConnectAdapter, HealthKitAdapter
from tier1.units import UnitError, to_canonical

from .fitgen import build_fit


def ctx(meta=None, secrets=None):
    return AdapterContext("c1", "a1", secrets or {}, meta or {}, datetime(2026, 12, 1, tzinfo=timezone.utc),
                          pseudonymize=lambda v: "p_" + v[-4:])


# ---------------------------------------------------------------- units
def test_unit_conversions():
    assert to_canonical("glucose", 90, "mg/dL") == pytest.approx(4.9957, abs=1e-3)
    assert to_canonical("active_energy", 100, "kcal") == pytest.approx(418.4)
    assert to_canonical("body_temperature", 98.6, "degF") == pytest.approx(37.0)
    assert to_canonical("bp_systolic", 16.0, "kPa") == pytest.approx(120.01, abs=0.01)
    assert to_canonical("spo2", 0.97, "fraction") == pytest.approx(97.0)
    with pytest.raises(UnitError):
        to_canonical("glucose", 5, "kg")            # wrong family is refused, never coerced
    with pytest.raises(UnitError):
        to_canonical("heart_rate", float("nan"), "bpm")


# ---------------------------------------------------------------- GATT
def test_sfloat():
    assert sfloat(0x0062) == 98
    assert sfloat(0xF3E8) == 100.0          # 1000 x 10^-1
    assert sfloat(0xFFFF) == -0.1           # mantissa -1, exp -1
    assert sfloat(0x07FF) is None           # NaN
    assert sfloat(0x0800) is None           # NRes


def test_heart_rate_measurement():
    v = parse_heart_rate(bytes([0x16, 72, 0x00, 0x04, 0xD7, 0x03]))
    assert v["hr"] == 72 and v["contact"] is True
    assert v["rr_ms"] == [1000.0, pytest.approx(959.96, abs=0.01)]
    v16 = parse_heart_rate(bytes([0x01, 0xB4, 0x00]))
    assert v16["hr"] == 180 and v16["contact"] is None
    assert parse_heart_rate(bytes([0x04, 60]))["contact"] is False  # supported, not detected


def test_plx_bp_cgm():
    spot = parse_plx_spot(bytes([0x00]) + (97).to_bytes(2, "little") + (64).to_bytes(2, "little"))
    assert spot["spo2"] == 97 and spot["pulse"] == 64
    bp = parse_blood_pressure(bytes([0x01]) + (0xF0A0).to_bytes(2, "little") + (0xF050).to_bytes(2, "little")
                              + (0xF06B).to_bytes(2, "little"))
    assert bp["unit"] == "kPa" and bp["systolic"] == 16.0 and bp["diastolic"] == 8.0
    cgm = parse_cgm(bytes([6, 0x00]) + (100).to_bytes(2, "little") + (10).to_bytes(2, "little"))
    assert cgm["glucose_mg_dl"] == 100 and cgm["time_offset_min"] == 10


def test_ble_cgm_and_bp_normalize():
    a = BleGattAdapter("cgm")
    item = RawItem("inbox", {"char": "2aa7", "hex": (bytes([6, 0]) + (100).to_bytes(2, "little") + (10).to_bytes(2, "little")).hex(),
                             "received_at": "2026-12-01T10:00:00Z", "session_start": "2026-12-01T09:00:00Z"})
    r = a.normalize(item, ctx(secrets={"address": "AA:BB:CC:DD:EE:FF"}))[0].validate()
    assert r.metric == "glucose" and r.value == pytest.approx(5.5507, abs=1e-3)
    assert r.start == datetime(2026, 12, 1, 9, 10, tzinfo=timezone.utc)
    assert r.source.device_id == "p_E:FF"      # MAC pseudonymized
    bp = BleGattAdapter("blood_pressure")
    data = bytes([0x00]) + (120).to_bytes(2, "little") + (80).to_bytes(2, "little") + (93).to_bytes(2, "little")
    recs = bp.normalize(RawItem("inbox", {"char": "2a35", "hex": data.hex(), "received_at": "2026-12-01T10:00:00Z"}), ctx())
    assert {(x.metric, x.value) for x in recs} == {("bp_systolic", 120.0), ("bp_diastolic", 80.0)}
    assert "time_from_receipt" in recs[0].quality.flags


def test_rmssd_from_rr_window():
    rr = [800 + (10 if i % 2 else -10) for i in range(40)]
    val, n = rmssd(rr)
    assert n == 40 and val == pytest.approx(20.0)
    assert rmssd([800] * 10)[0] is None          # too few beats -> no value, not a guess
    noisy = rr[:20] + [3000, 100] + rr[20:]       # artifacts are dropped
    assert rmssd(noisy)[0] == pytest.approx(20.0)


def test_ble_hr_batch_derives_hrv():
    a = BleGattAdapter("heart_rate")
    notes = []
    for i in range(20):
        rr1, rr2 = 819, 799          # 1/1024 s units -> 799.80 ms, 780.27 ms, strictly alternating
        data = bytes([0x16, 75]) + rr1.to_bytes(2, "little") + rr2.to_bytes(2, "little")
        notes.append({"char": "2a37", "hex": data.hex(), "received_at": f"2026-12-01T10:00:{i * 2:02d}Z"})
    recs = a.normalize(RawItem("inbox", {"notifications": notes}), ctx())
    assert sum(1 for r in recs if r.metric == "heart_rate") == 20
    hrv = [r for r in recs if r.metric == "hrv_rmssd"]
    expected = (819 - 799) * 1000 / 1024          # every successive difference is the same
    assert len(hrv) == 1 and hrv[0].quality.method == "derived"
    assert hrv[0].value == pytest.approx(expected, abs=0.01)


# ---------------------------------------------------------------- OS aggregators
def test_healthkit_spo2_fraction_and_sdnn():
    hk = HealthKitAdapter()
    r = hk.normalize(RawItem("inbox", {"type": "HKQuantityTypeIdentifierOxygenSaturation", "value": 0.97, "unit": "%",
                                       "start": "2026-12-01T03:00:00+05:30", "tz": "+05:30", "uuid": "u1"}), ctx())[0]
    assert r.value == pytest.approx(97.0) and "fraction_to_percent" in r.quality.flags
    h = hk.normalize(RawItem("inbox", {"type": "HKQuantityTypeIdentifierHeartRateVariabilitySDNN", "value": 45,
                                       "unit": "ms", "start": "2026-12-01T03:00:00Z", "uuid": "u2"}), ctx())[0]
    assert h.metric == "hrv_sdnn"                # never relabelled as RMSSD


def test_healthkit_sleep_stages():
    hk = HealthKitAdapter()
    samples = [{"start": "2026-11-30T23:00:00+05:30", "end": "2026-12-01T01:00:00+05:30", "value": 3},
               {"start": "2026-12-01T01:00:00+05:30", "end": "2026-12-01T02:00:00+05:30", "value": 4},
               {"start": "2026-12-01T02:00:00+05:30", "end": "2026-12-01T02:30:00+05:30", "value": 2},
               {"start": "2026-12-01T02:30:00+05:30", "end": "2026-12-01T04:00:00+05:30", "value": 5}]
    r = hk.normalize(RawItem("inbox", {"type": "HKCategoryTypeIdentifierSleepAnalysis", "samples": samples,
                                       "tz": "+05:30", "uuid": "s1"}), ctx())[0].validate()
    assert r.value == 4.5 * 3600 and r.components["stages_s"]["awake"] == 1800
    assert r.local_date() == "2026-11-30"


def test_health_connect_records_and_history_window():
    hc = HealthConnectAdapter()
    bp = hc.normalize(RawItem("inbox", {"recordType": "BloodPressureRecord", "time": "2026-12-01T08:00:00Z",
                                        "zoneOffset": "+01:00", "systolic": {"inMillimetersOfMercury": 118},
                                        "diastolic": {"inMillimetersOfMercury": 76},
                                        "metadata": {"id": "r1", "recordingMethod": 3}}), ctx())
    assert [(x.metric, x.value, x.quality.method) for x in bp] == [("bp_systolic", 118, "user_entered"),
                                                                    ("bp_diastolic", 76, "user_entered")]
    hr = hc.normalize(RawItem("inbox", {"recordType": "HeartRateRecord", "startTime": "2026-12-01T08:00:00Z",
                                        "endTime": "2026-12-01T08:01:00Z", "metadata": {"id": "r2", "device": {"type": 1}},
                                        "samples": [{"time": "2026-12-01T08:00:00Z", "beatsPerMinute": 61},
                                                    {"time": "2026-12-01T08:00:30Z", "beatsPerMinute": 63}]}), ctx())
    assert len(hr) == 2 and hr[0].source.device_type == "watch" and hr[0].native_id != hr[1].native_id
    st = hc.update_permissions({"granted_permissions": ["android.permission.health.READ_HEART_RATE"],
                                "first_granted_at": "2026-12-01T00:00:00+00:00"}, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert st["granted_scopes"] == ["heart_rate"] and st["permission_meta"]["history"] is False
    assert st["permission_meta"]["history_window_start"].startswith("2026-11-01")
    st2 = hc.update_permissions({"granted_permissions": ["android.permission.health.READ_HEART_RATE",
                                                        "android.permission.health.READ_HEALTH_DATA_HISTORY"]},
                                datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert st2["permission_meta"]["history_window_start"] is None


# ---------------------------------------------------------------- files
def test_csv_refuses_naive_time_without_tz():
    f = FileImportAdapter()
    item = RawItem("inbox", {"format": "csv", "filename": "x.csv", "text": "timestamp,heart_rate_bpm\n2026-12-01 08:00,61\n"})
    with pytest.raises(FileFormatError, match="timezone"):
        f.normalize(item, ctx())
    item.payload["tz_offset"] = "+05:30"
    r = f.normalize(item, ctx())[0].validate()
    assert r.start == datetime(2026, 12, 1, 2, 30, tzinfo=timezone.utc)


def test_csv_wide_units_and_refused_columns():
    f = FileImportAdapter()
    text = "timestamp,glucose_mg_dl,glucose,spo2_pct\n2026-12-01T08:00:00Z,90,5.0,98\n2026-12-01T09:00:00Z,abc,,97\n"
    recs = f.normalize(RawItem("inbox", {"format": "csv", "filename": "x.csv", "text": text}), ctx())
    g = [r for r in recs if r.metric == "glucose"]
    assert len(g) == 1 and g[0].value == pytest.approx(4.9957, abs=1e-3)
    flags = recs[0].quality.flags
    assert any(x.startswith("columns_refused:") and "glucose" in x for x in flags)   # unitless column refused
    assert "values_rejected:1" in flags


def test_csv_long_needs_units():
    f = FileImportAdapter()
    with pytest.raises(FileFormatError):
        f.normalize(RawItem("inbox", {"format": "csv", "filename": "x.csv",
                                      "text": "timestamp,metric,value\n2026-12-01T08:00:00Z,heart_rate,60\n"}), ctx())
    recs = f.normalize(RawItem("inbox", {"format": "csv", "filename": "x.csv",
                                         "text": "timestamp,metric,value,unit\n2026-12-01T08:00:00Z,body_mass,154,lb\n"
                                                 "2026-12-01T08:00:00Z,body_mass,70,stone\n"}), ctx())
    assert len(recs) == 1 and recs[0].value == pytest.approx(69.853, abs=1e-3)
    assert "rows_rejected:1" in recs[0].quality.flags


def test_fit_file():
    start = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    blob = build_fit(start, [100, 110, 120, 130], step_s=5, calories=50)
    recs = FileImportAdapter().normalize(RawItem("inbox", {"format": "fit", "filename": "run.fit",
                                                           "content_b64": base64.b64encode(blob).decode()}), ctx())
    hr = [r for r in recs if r.metric == "heart_rate"]
    wk = [r for r in recs if r.metric == "workout"]
    assert [r.value for r in hr] == [100, 110, 120, 130]
    assert hr[1].start == datetime(2026, 12, 1, 6, 0, 5, tzinfo=timezone.utc)
    assert len(wk) == 1 and wk[0].value == 20 and wk[0].components["energy_kJ"] == pytest.approx(209.2)


def test_tcx_file():
    tcx = """<?xml version="1.0"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
 <Activities><Activity Sport="Running"><Id>2026-12-01T06:00:00Z</Id>
  <Lap StartTime="2026-12-01T06:00:00Z"><TotalTimeSeconds>600</TotalTimeSeconds><DistanceMeters>2000</DistanceMeters>
   <Calories>150</Calories><Track>
    <Trackpoint><Time>2026-12-01T06:00:00Z</Time><HeartRateBpm><Value>120</Value></HeartRateBpm></Trackpoint>
    <Trackpoint><Time>2026-12-01T06:05:00Z</Time><HeartRateBpm><Value>150</Value></HeartRateBpm></Trackpoint>
   </Track></Lap></Activity></Activities></TrainingCenterDatabase>"""
    recs = FileImportAdapter().normalize(RawItem("inbox", {"format": "tcx", "filename": "a.tcx", "text": tcx}), ctx())
    assert sorted(r.metric for r in recs) == ["heart_rate", "heart_rate", "workout"]
    with pytest.raises(FileFormatError):
        FileImportAdapter().normalize(RawItem("inbox", {"format": "tcx", "filename": "b.tcx",
                                                        "text": '<!DOCTYPE x [<!ENTITY a "b">]><x/>'}), ctx())
