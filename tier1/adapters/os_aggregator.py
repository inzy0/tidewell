"""Bridge 1: OS aggregators (Apple HealthKit, Google Health Connect).

Both stores live on the phone, so the phone app (mobile/src) reads them and pushes
records to Tier 1's /ingest/os/{platform} endpoint, where they land in raw_inbox.
Record shapes mirror the native APIs (HKSample / androidx.health.connect records),
documented in mobile/src/osPayloads.ts.

Alternative path: run the Open Wearables mobile SDK against your self-hosted Open
Wearables instance and connect it with the open_wearables adapter (provider apple /
health_connect / samsung). Both paths normalize to the same canonical records.
"""
from __future__ import annotations

from datetime import timedelta

from ..canonical import CanonicalRecord, Quality, Source
from ..timeutil import parse_dt, parse_offset
from ..units import to_canonical
from .base import AdapterContext, Capabilities, ConnectResult, PermissionReport, PushAdapter, RawItem

# ------------------------------------------------------------------ HealthKit
HK_QUANTITY = {
    "HKQuantityTypeIdentifierHeartRate": ("heart_rate", "sample"),
    "HKQuantityTypeIdentifierRestingHeartRate": ("resting_hr", "sample"),
    "HKQuantityTypeIdentifierHeartRateVariabilitySDNN": ("hrv_sdnn", "sample"),  # SDNN, never relabelled RMSSD
    "HKQuantityTypeIdentifierOxygenSaturation": ("spo2", "sample"),
    "HKQuantityTypeIdentifierBloodGlucose": ("glucose", "sample"),
    "HKQuantityTypeIdentifierBloodPressureSystolic": ("bp_systolic", "sample"),
    "HKQuantityTypeIdentifierBloodPressureDiastolic": ("bp_diastolic", "sample"),
    "HKQuantityTypeIdentifierRespiratoryRate": ("respiratory_rate", "sample"),
    "HKQuantityTypeIdentifierBodyTemperature": ("body_temperature", "sample"),
    "HKQuantityTypeIdentifierBodyMass": ("body_mass", "sample"),
    "HKQuantityTypeIdentifierStepCount": ("steps", "interval"),
    "HKQuantityTypeIdentifierActiveEnergyBurned": ("active_energy", "interval"),
    "HKQuantityTypeIdentifierDistanceWalkingRunning": ("distance", "interval"),
}
# HKCategoryValueSleepAnalysis
HK_SLEEP = {0: "in_bed", 1: "asleep_unspecified", 2: "awake", 3: "light", 4: "deep", 5: "rem"}
ASLEEP_STAGES = {"asleep_unspecified", "light", "deep", "rem"}

# ------------------------------------------------------------------ Health Connect
HC_PERMISSION_METRICS = {
    "android.permission.health.READ_HEART_RATE": ["heart_rate"],
    "android.permission.health.READ_RESTING_HEART_RATE": ["resting_hr"],
    "android.permission.health.READ_HEART_RATE_VARIABILITY": ["hrv_rmssd"],
    "android.permission.health.READ_OXYGEN_SATURATION": ["spo2"],
    "android.permission.health.READ_BLOOD_GLUCOSE": ["glucose"],
    "android.permission.health.READ_BLOOD_PRESSURE": ["bp_systolic", "bp_diastolic"],
    "android.permission.health.READ_RESPIRATORY_RATE": ["respiratory_rate"],
    "android.permission.health.READ_BODY_TEMPERATURE": ["body_temperature"],
    "android.permission.health.READ_WEIGHT": ["body_mass"],
    "android.permission.health.READ_STEPS": ["steps"],
    "android.permission.health.READ_ACTIVE_CALORIES_BURNED": ["active_energy"],
    "android.permission.health.READ_DISTANCE": ["distance"],
    "android.permission.health.READ_SLEEP": ["sleep"],
    "android.permission.health.READ_EXERCISE": ["workout"],
}
HC_HISTORY = "android.permission.health.READ_HEALTH_DATA_HISTORY"
HC_BACKGROUND = "android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND"
HC_DEFAULT_WINDOW_DAYS = 30  # without READ_HEALTH_DATA_HISTORY, only 30 days before the first grant are readable
# SleepSessionRecord.STAGE_TYPE_*
HC_SLEEP = {0: "unknown", 1: "awake", 2: "asleep_unspecified", 3: "out_of_bed", 4: "light", 5: "deep", 6: "rem",
            7: "awake_in_bed"}
# Device.TYPE_*
HC_DEVICE = {0: "unknown", 1: "watch", 2: "phone", 3: "scale", 4: "ring", 5: "head_mounted", 6: "band",
             7: "strap", 8: "display"}
# Metadata.RECORDING_METHOD_*
HC_METHOD = {0: "measured", 1: "measured", 2: "measured", 3: "user_entered"}

ALL = frozenset(["heart_rate", "resting_hr", "hrv_rmssd", "hrv_sdnn", "spo2", "glucose", "bp_systolic",
                 "bp_diastolic", "respiratory_rate", "body_temperature", "body_mass", "steps", "active_energy",
                 "distance", "sleep", "workout"])


def _device_type_from_model(model: str | None) -> str | None:
    if not model:
        return None
    m = model.lower()
    for key, t in (("watch", "watch"), ("iphone", "phone"), ("oura", "ring"), ("ring", "ring"), ("band", "band"),
                   ("strap", "strap"), ("scale", "scale")):
        if key in m:
            return t
    return "unknown"


class HealthKitAdapter(PushAdapter):
    adapter_id = "os:healthkit"
    bridge = "os_aggregator"
    provider = "apple_healthkit"
    display_name = "Apple Health (HealthKit)"
    capabilities = Capabilities(metrics=ALL - {"hrv_rmssd"}, auth="os_permission", push_based=True)

    def connect(self, ctx, params):
        requested = [m for m in params.get("metrics", sorted(self.capabilities.metrics)) if m in self.capabilities.metrics]
        return ConnectResult(
            status="active", granted_scopes=requested,
            permission_meta={"requested": requested, "read_access_disclosed": False},
            message="Grant read access in the iOS Health sheet. iOS never reports read denials, so silent "
                    "revocation is inferred from data gaps.")

    def check_permissions(self, ctx):
        req = set(ctx.permission_meta.get("requested", []))
        return PermissionReport(unknown=req, provider_status="active")

    def normalize(self, item: RawItem, ctx: AdapterContext):
        p = item.payload
        t = p.get("type")
        src = p.get("source") or {}
        dev = p.get("device") or {}
        model = dev.get("hardwareVersion") or dev.get("model")
        device_id = dev.get("localIdentifier") or dev.get("udiDeviceIdentifier")
        source = Source(bridge=self.bridge, provider=self.provider, device_model=model,
                        device_type=_device_type_from_model(dev.get("model") or model),
                        app=src.get("bundleId") or src.get("name"),
                        device_id=ctx.pseudonymize(device_id) if (device_id and ctx.pseudonymize) else None)
        tz = parse_offset(p.get("tz"))
        user_entered = bool((p.get("metadata") or {}).get("HKWasUserEntered"))
        q = Quality(confidence=0.6 if user_entered else 0.9, method="user_entered" if user_entered else "measured")

        if t in HK_QUANTITY:
            metric, kind = HK_QUANTITY[t]
            value, unit = float(p["value"]), p["unit"]
            if metric == "spo2" and unit in ("%", "percent") and value <= 1.0:
                unit = "fraction"          # HKUnit.percent() is 0..1
                q.flags.append("fraction_to_percent")
            start = parse_dt(p["start"], tz)
            end = parse_dt(p.get("end") or p["start"], tz)
            # instant metrics: HK sometimes gives a span (resting HR covers a day); the instant is its start
            return [CanonicalRecord(metric, kind, start, end if kind != "sample" else start,
                                    to_canonical(metric, value, unit), source, q, native_id=p.get("uuid"),
                                    tz_offset=p.get("tz"))]

        if t == "HKCategoryTypeIdentifierSleepAnalysis":
            samples = p["samples"]
            stages: dict[str, float] = {}
            starts, ends = [], []
            for s in samples:
                a, b = parse_dt(s["start"], tz), parse_dt(s["end"], tz)
                starts.append(a)
                ends.append(b)
                name = HK_SLEEP.get(int(s["value"]), "unknown")
                stages[name] = stages.get(name, 0.0) + (b - a).total_seconds()
            asleep = sum(v for k, v in stages.items() if k in ASLEEP_STAGES)
            return [CanonicalRecord("sleep", "session", min(starts), max(ends), asleep, source, q,
                                    components={"stages_s": stages, "n_segments": len(samples)},
                                    native_id=p.get("uuid") or samples[0].get("uuid"), tz_offset=p.get("tz"))]

        if t == "HKWorkout":
            start, end = parse_dt(p["start"], tz), parse_dt(p["end"], tz)
            comp = {"activity": p.get("activityType")}
            if p.get("totalEnergyBurned"):
                e = p["totalEnergyBurned"]
                comp["energy_kJ"] = round(to_canonical("active_energy", e["value"], e["unit"]), 3)
            if p.get("totalDistance"):
                d = p["totalDistance"]
                comp["distance_m"] = round(to_canonical("distance", d["value"], d["unit"]), 3)
            dur = float(p.get("duration") or (end - start).total_seconds())
            return [CanonicalRecord("workout", "session", start, end, dur, source, q, components=comp,
                                    native_id=p.get("uuid"), tz_offset=p.get("tz"))]
        raise ValueError(f"unsupported HealthKit type {t!r}")


class HealthConnectAdapter(PushAdapter):
    adapter_id = "os:health_connect"
    bridge = "os_aggregator"
    provider = "google_health_connect"
    display_name = "Google Health Connect"
    capabilities = Capabilities(metrics=ALL - {"hrv_sdnn"}, auth="os_permission", push_based=True)

    def connect(self, ctx, params):
        return ConnectResult(status="active", **self._perm_state(params, ctx.now))

    def update_permissions(self, params: dict, now) -> dict:
        """Called when the phone reports getGrantedPermissions(); returns granted_scopes/permission_meta."""
        return self._perm_state(params, now)

    def _perm_state(self, params, now):
        granted_perms = set(params.get("granted_permissions", []))
        scopes = sorted({m for perm in granted_perms for m in HC_PERMISSION_METRICS.get(perm, [])})
        granted_at = params.get("first_granted_at") or now.isoformat()
        has_history = HC_HISTORY in granted_perms
        window_start = None if has_history else (parse_dt(granted_at) - timedelta(days=HC_DEFAULT_WINDOW_DAYS)).isoformat()
        return {
            "granted_scopes": scopes,
            "permission_meta": {
                "granted_permissions": sorted(granted_perms),
                "first_granted_at": granted_at,
                "history": has_history,
                "background": HC_BACKGROUND in granted_perms,
                "history_window_start": window_start,
            },
        }

    def check_permissions(self, ctx):
        meta = ctx.permission_meta
        granted = {m for perm in meta.get("granted_permissions", []) for m in HC_PERMISSION_METRICS.get(perm, [])}
        rep = PermissionReport(granted=granted, denied=set(self.capabilities.metrics) - granted,
                               provider_status="active" if granted else "not_connected",
                               meta={"history": meta.get("history"), "background": meta.get("background")})
        return rep

    def earliest_backfill(self, ctx, requested):
        ws = ctx.permission_meta.get("history_window_start")
        return max(requested, parse_dt(ws)) if ws else requested

    def normalize(self, item: RawItem, ctx: AdapterContext):
        p = item.payload
        rt = p.get("recordType")
        md = p.get("metadata") or {}
        dev = md.get("device") or {}
        origin = (md.get("dataOrigin") or {}).get("packageName")
        method = HC_METHOD.get(int(md.get("recordingMethod", 0)), "measured")
        source = Source(bridge=self.bridge, provider=self.provider,
                        device_model=" ".join(x for x in (dev.get("manufacturer"), dev.get("model")) if x) or None,
                        device_type=HC_DEVICE.get(int(dev.get("type", 0)), "unknown") if dev else None,
                        app=origin)
        q = lambda: Quality(confidence=0.6 if method == "user_entered" else 0.9, method=method)  # noqa: E731
        rid = md.get("id")
        tz = parse_offset(p.get("zoneOffset") or p.get("startZoneOffset"))
        tzs = p.get("zoneOffset") or p.get("startZoneOffset")

        def inst(metric, value, unit, suffix=""):
            t = parse_dt(p["time"], tz)
            return CanonicalRecord(metric, "sample", t, t, to_canonical(metric, value, unit), source, q(),
                                   native_id=f"{rid}{suffix}" if rid else None, tz_offset=tzs)

        def span(metric, value, unit):
            a, b = parse_dt(p["startTime"], tz), parse_dt(p["endTime"], tz)
            return CanonicalRecord(metric, "interval", a, b, to_canonical(metric, value, unit), source, q(),
                                   native_id=rid, tz_offset=tzs)

        if rt == "HeartRateRecord":
            out = []
            for i, s in enumerate(p.get("samples", [])):
                t = parse_dt(s["time"], tz)
                out.append(CanonicalRecord("heart_rate", "sample", t, t, to_canonical("heart_rate", s["beatsPerMinute"], "bpm"),
                                           source, q(), native_id=f"{rid}:{i}" if rid else None, tz_offset=tzs))
            return out
        if rt == "RestingHeartRateRecord":
            return [inst("resting_hr", p["beatsPerMinute"], "bpm")]
        if rt == "HeartRateVariabilityRmssdRecord":
            return [inst("hrv_rmssd", p["heartRateVariabilityMillis"], "ms")]
        if rt == "OxygenSaturationRecord":
            return [inst("spo2", p["percentage"], "%")]
        if rt == "BloodGlucoseRecord":
            return [inst("glucose", p["level"]["inMillimolesPerLiter"], "mmol/L")]
        if rt == "BloodPressureRecord":
            return [inst("bp_systolic", p["systolic"]["inMillimetersOfMercury"], "mmHg", ":sys"),
                    inst("bp_diastolic", p["diastolic"]["inMillimetersOfMercury"], "mmHg", ":dia")]
        if rt == "RespiratoryRateRecord":
            return [inst("respiratory_rate", p["rate"], "/min")]
        if rt == "BodyTemperatureRecord":
            return [inst("body_temperature", p["temperature"]["inCelsius"], "Cel")]
        if rt == "WeightRecord":
            return [inst("body_mass", p["weight"]["inKilograms"], "kg")]
        if rt == "StepsRecord":
            return [span("steps", p["count"], "count")]
        if rt == "ActiveCaloriesBurnedRecord":
            return [span("active_energy", p["energy"]["inKilocalories"], "kcal")]
        if rt == "DistanceRecord":
            return [span("distance", p["distance"]["inMeters"], "m")]
        if rt == "SleepSessionRecord":
            a, b = parse_dt(p["startTime"], tz), parse_dt(p["endTime"], tz)
            stages: dict[str, float] = {}
            for s in p.get("stages", []):
                name = HC_SLEEP.get(int(s["stage"]), "unknown")
                stages[name] = stages.get(name, 0.0) + (parse_dt(s["endTime"], tz) - parse_dt(s["startTime"], tz)).total_seconds()
            asleep = sum(v for k, v in stages.items() if k in ASLEEP_STAGES) if stages else None
            rec = CanonicalRecord("sleep", "session", a, b, asleep, source, q(),
                                  components={"stages_s": stages, "title": p.get("title")}, native_id=rid, tz_offset=tzs)
            if not stages:
                rec.quality.flags.append("no_stages")
            return [rec]
        if rt == "ExerciseSessionRecord":
            a, b = parse_dt(p["startTime"], tz), parse_dt(p["endTime"], tz)
            return [CanonicalRecord("workout", "session", a, b, (b - a).total_seconds(), source, q(),
                                    components={"activity": p.get("exerciseType"), "title": p.get("title")},
                                    native_id=rid, tz_offset=tzs)]
        raise ValueError(f"unsupported Health Connect record {rt!r}")
