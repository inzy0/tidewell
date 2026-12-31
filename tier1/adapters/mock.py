"""Deterministic mock bridges for the demo pipeline and tests.

Each mock produces the same data for the same (seed, time) every run, so dedup,
backfill and revocation behaviour can be checked exactly. Simulation switches in
permission_meta["simulate"]:
    "revoked"              every sync raises AuthRevokedError
    "silent_drop:<metric>" that metric returns nothing from `drop_after` onwards (HealthKit-style)
    "flaky:<n>"            the first n sync calls raise TransientError
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta

from ..canonical import CanonicalRecord, Quality, Source
from ..timeutil import iso_utc, parse_dt, parse_offset
from ..units import to_canonical
from .base import (AuthRevokedError, Capabilities, ConnectResult, DeviceAdapter, PermissionReport, RawItem, SyncPage,
                   TransientError)

PAGE = 200


def _u(seed: str) -> float:
    return int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


class MockAdapter(DeviceAdapter):
    def __init__(self, adapter_id, bridge, provider, display_name, device_model, app=None, hr_lag_s=0,
                 metrics=("heart_rate", "steps", "resting_hr", "sleep"), seed="subject-a", device_type="watch"):
        self.device_type = device_type
        self.adapter_id, self.bridge, self.provider, self.display_name = adapter_id, bridge, provider, display_name
        self.device_model, self.app, self.hr_lag_s, self.seed = device_model, app, hr_lag_s, seed
        self.capabilities = Capabilities(metrics=frozenset(metrics), auth="none", max_history_days=90)
        self._calls: dict[str, int] = {}

    def connect(self, ctx, params):
        return ConnectResult(status="active", granted_scopes=sorted(self.capabilities.metrics),
                             permission_meta={"simulate": params.get("simulate"), "drop_after": params.get("drop_after"),
                                              "tz": params.get("tz", "+05:30")})

    def check_permissions(self, ctx):
        if ctx.permission_meta.get("simulate") == "revoked":
            return PermissionReport(provider_status="revoked", denied=set(self.capabilities.metrics))
        # behave like HealthKit for the OS mock: read access never disclosed
        if self.bridge == "os_aggregator":
            return PermissionReport(unknown=set(self.capabilities.metrics), provider_status="active")
        return PermissionReport(granted=set(self.capabilities.metrics), provider_status="active")

    def _gen(self, metric: str, start: datetime, end: datetime, tzs: str) -> list[dict]:
        tz = parse_offset(tzs)
        out = []
        if metric == "heart_rate":
            step = 300
            t = datetime.fromtimestamp(math.ceil(start.timestamp() / step) * step, start.tzinfo)
            while t < end:
                ts = t + timedelta(seconds=self.hr_lag_s)
                hour = t.astimezone(tz).hour + t.minute / 60
                base = 58 if hour < 7 else 72
                v = base + 6 * math.sin(hour / 24 * 2 * math.pi) + (_u(f"{self.seed}hr{int(t.timestamp())}") - 0.5) * 6
                # OS copy of the same watch reading differs slightly (rounding by the companion app)
                if self.bridge == "os_aggregator":
                    v = round(v)
                out.append({"type": "hr", "t": iso_utc(ts), "bpm": round(v, 1)})
                t += timedelta(seconds=step)
        elif metric == "steps":
            step = 900
            t = datetime.fromtimestamp(math.ceil(start.timestamp() / step) * step, start.tzinfo)
            while t < end:
                hour = t.astimezone(tz).hour
                n = 0 if hour < 7 or hour > 22 else int(_u(f"{self.seed}st{int(t.timestamp())}") * 900)
                out.append({"type": "steps", "start": iso_utc(t), "end": iso_utc(t + timedelta(seconds=step)), "count": n})
                t += timedelta(seconds=step)
        elif metric in ("resting_hr", "sleep"):
            d = start.astimezone(tz).date()
            while True:
                day0 = datetime(d.year, d.month, d.day, tzinfo=tz)
                if day0 >= end:
                    break
                if metric == "resting_hr" and start <= day0 + timedelta(hours=8) < end:
                    out.append({"type": "rhr", "t": iso_utc(day0 + timedelta(hours=8)),
                                "bpm": round(54 + _u(f"{self.seed}rhr{d}") * 6, 1)})
                if metric == "sleep":
                    s0 = day0 - timedelta(hours=1) + timedelta(minutes=int(_u(f"{self.seed}sl{d}") * 40))
                    s1 = day0 + timedelta(hours=7)
                    if start <= s0 < end:
                        dur = (s1 - s0).total_seconds()
                        out.append({"type": "sleep", "start": iso_utc(s0), "end": iso_utc(s1),
                                    "stages_min": {"awake": round(dur * 0.06 / 60), "light": round(dur * 0.5 / 60),
                                                   "deep": round(dur * 0.2 / 60), "rem": round(dur * 0.24 / 60)}})
                d += timedelta(days=1)
        return out

    def sync(self, ctx, stream, cursor, window):
        sim = ctx.permission_meta.get("simulate") or ""
        if sim == "revoked":
            raise AuthRevokedError("mock: token revoked")
        if sim.startswith("flaky:"):
            n = self._calls.get(ctx.connection_id, 0)
            self._calls[ctx.connection_id] = n + 1
            if n < int(sim.split(":")[1]):
                raise TransientError("mock: 503", retry_after=None)
        start = window.start
        if sim.startswith("silent_drop:") and sim.split(":")[1] == stream and ctx.permission_meta.get("drop_after"):
            cut = parse_dt(ctx.permission_meta["drop_after"])
            if window.end <= cut:
                pass
            else:
                window_end = max(start, cut)
                rows = self._gen(stream, start, window_end, ctx.permission_meta.get("tz", "+05:30")) if window_end > start else []
                return self._page(stream, rows, cursor)
        rows = self._gen(stream, start, window.end, ctx.permission_meta.get("tz", "+05:30"))
        return self._page(stream, rows, cursor)

    def _page(self, stream, rows, cursor):
        off = int(cursor or 0)
        chunk = rows[off:off + PAGE]
        more = off + PAGE < len(rows)
        return SyncPage([RawItem(stream, r) for r in chunk], str(off + PAGE) if more else None, more)

    def normalize(self, item: RawItem, ctx):
        p = item.payload
        tzs = ctx.permission_meta.get("tz", "+05:30")
        src = Source(self.bridge, self.provider, self.device_model, self.device_type, self.app)
        if p["type"] in ("hr", "rhr"):
            t = parse_dt(p["t"])
            m = "heart_rate" if p["type"] == "hr" else "resting_hr"
            return [CanonicalRecord(m, "sample", t, t, to_canonical(m, p["bpm"], "bpm"), src,
                                    Quality(0.9 if self.bridge != "os_aggregator" else 0.85,
                                            method="measured" if m == "heart_rate" else "provider_computed",
                                            sampling_interval_s=300 if m == "heart_rate" else None), tz_offset=tzs)]
        if p["type"] == "steps":
            return [CanonicalRecord("steps", "interval", parse_dt(p["start"]), parse_dt(p["end"]), float(p["count"]), src,
                                    Quality(0.9, sampling_interval_s=900), tz_offset=tzs)]
        if p["type"] == "sleep":
            st = {k: v * 60 for k, v in p["stages_min"].items()}
            asleep = sum(v for k, v in st.items() if k != "awake")
            return [CanonicalRecord("sleep", "session", parse_dt(p["start"]), parse_dt(p["end"]), float(asleep), src,
                                    Quality(0.85, method="provider_computed"), components={"stages_s": st}, tz_offset=tzs)]
        return []

    def revoke(self, ctx):
        return None


class MockTrainingWatch(MockAdapter):
    """A simulated sport watch with day-level physiology, for trying the v2 engine.

    Each local day draws a workout (or rest), a night's sleep and morning readings from a seeded
    generator, with built-in couplings so the engine has something real to find:
        HRV_d  = 48 + 7.5 * (sleep_d - 7 h) - 0.09 * load_(d-1) + noise
        RHR_d  = 56 - 1.8 * (sleep_d - 7 h) + 0.035 * load_(d-1) + noise
        resp_d = 14.2 + 0.08 * (RHR_d - 56) + noise
    Temperature, SpO2 and steps are independent of the rest. load is Banister TRIMP with
    HRmax 190 and HRrest 56. The numbers are invented; they only need to be plausible.
    """

    METRICS_ = ("hrv_rmssd", "resting_hr", "respiratory_rate", "body_temperature", "spo2", "sleep", "workout", "steps")

    def __init__(self, adapter_id="mock:training_watch", seed="subject-a"):
        super().__init__(adapter_id, "cloud_oauth", "mock_sport_watch", "Demo: sport watch with training",
                         "Forerunner-like", metrics=self.METRICS_, seed=seed, device_type="watch")

    def _day(self, d) -> dict:
        u = lambda k: _u(f"{self.seed}{k}{d}")  # noqa: E731
        workout = None
        if u("wo") < 0.62:
            dur = 30 + 60 * u("wd")
            hr = 118 + 45 * u("wh")
            hrr = min(1.0, max(0.0, (hr - 56) / (190 - 56)))
            workout = {"dur_min": round(dur), "avg_hr": round(hr), "load": dur * hrr * 0.64 * math.exp(1.92 * hrr)}
        return {"workout": workout, "sleep_h": 5.9 + 2.3 * u("sl"), "steps": int(5500 + 6500 * u("st")),
                "n_hrv": u("hv") - 0.5, "n_rhr": u("rh") - 0.5, "n_rr": u("rr") - 0.5,
                "temp": 36.55 + 0.25 * (u("tp") - 0.5), "spo2": 96.8 + 1.2 * (u("o2") - 0.5)}

    def _gen(self, metric, start, end, tzs):
        tz = parse_offset(tzs)
        out = []
        d = (start.astimezone(tz) - timedelta(days=1)).date()
        while True:
            day0 = datetime(d.year, d.month, d.day, tzinfo=tz)
            if day0 >= end:
                break
            today, yday = self._day(d), self._day(d - timedelta(days=1))
            prev_load = yday["workout"]["load"] if yday["workout"] else 0.0
            ds = today["sleep_h"] - 7
            hrv = 48 + 7.5 * ds - 0.09 * prev_load + 8 * today["n_hrv"]
            rhr = 56 - 1.8 * ds + 0.035 * prev_load + 2.4 * today["n_rhr"]
            rows = {
                "hrv_rmssd": [(day0 + timedelta(hours=7), {"type": "hrv", "ms": round(hrv, 1)})],
                "resting_hr": [(day0 + timedelta(hours=7, minutes=5), {"type": "rhr", "bpm": round(rhr, 1)})],
                "respiratory_rate": [(day0 + timedelta(hours=6, minutes=50),
                                      {"type": "resp", "brpm": round(14.2 + 0.08 * (rhr - 56) + 0.8 * today["n_rr"], 2)})],
                "body_temperature": [(day0 + timedelta(hours=6, minutes=55), {"type": "temp", "c": round(today["temp"], 2)})],
                "spo2": [(day0 + timedelta(hours=6, minutes=45), {"type": "spo2", "pct": round(today["spo2"], 1)})],
                "steps": [(day0 + timedelta(hours=7), {"type": "steps", "end_h": 22, "count": today["steps"]
                                                        + (2500 if today["workout"] else 0)})],
            }
            s1 = day0 + timedelta(hours=7)
            s0 = s1 - timedelta(hours=today["sleep_h"], minutes=20)
            rows["sleep"] = [(s0, {"type": "sleep", "start": iso_utc(s0), "end": iso_utc(s1),
                                   "stages_min": {"awake": 20, "light": round(today["sleep_h"] * 60 * 0.52),
                                                  "deep": round(today["sleep_h"] * 60 * 0.22),
                                                  "rem": round(today["sleep_h"] * 60 * 0.26)}})]
            if today["workout"]:
                w0 = day0 + timedelta(hours=18)
                rows["workout"] = [(w0, {"type": "workout", "start": iso_utc(w0),
                                         "end": iso_utc(w0 + timedelta(minutes=today["workout"]["dur_min"])),
                                         "avg_hr": today["workout"]["avg_hr"], "sport": "running"})]
            for t, p in rows.get(metric, []):
                if start <= t < end:
                    if "t" not in p and p["type"] not in ("sleep", "workout"):
                        p["t"] = iso_utc(t)
                    out.append(p)
            d += timedelta(days=1)
        return out

    def normalize(self, item, ctx):
        p = item.payload
        tzs = ctx.permission_meta.get("tz", "+05:30")
        src = Source(self.bridge, self.provider, self.device_model, self.device_type, self.app)
        simple = {"hrv": ("hrv_rmssd", "ms", "ms"), "resp": ("respiratory_rate", "brpm", "brpm"),
                  "temp": ("body_temperature", "c", "degC"), "spo2": ("spo2", "pct", "%")}
        if p["type"] in simple:
            m, key, unit = simple[p["type"]]
            t = parse_dt(p["t"])
            return [CanonicalRecord(m, "sample", t, t, to_canonical(m, p[key], unit), src,
                                    Quality(0.85, method="provider_computed"), tz_offset=tzs)]
        if p["type"] == "steps":
            t = parse_dt(p["t"])
            t1 = t + timedelta(hours=p["end_h"] - 7)
            return [CanonicalRecord("steps", "interval", t, t1, float(p["count"]), src, Quality(0.9), tz_offset=tzs)]
        if p["type"] == "workout":
            s0, s1 = parse_dt(p["start"]), parse_dt(p["end"])
            return [CanonicalRecord("workout", "session", s0, s1, (s1 - s0).total_seconds(), src,
                                    Quality(0.9, method="measured"),
                                    components={"avg_hr": p["avg_hr"], "sport": p["sport"]}, tz_offset=tzs)]
        return super().normalize(item, ctx)
