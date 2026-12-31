"""Bridge 3a: direct Bluetooth Low Energy, standard GATT profiles (Bluetooth SIG specs):

    0x2A37 Heart Rate Measurement           (Heart Rate Service 0x180D)
    0x2A5E PLX Spot-Check Measurement       (Pulse Oximeter Service 0x1822)
    0x2A5F PLX Continuous Measurement
    0x2A35 Blood Pressure Measurement       (Blood Pressure Service 0x1810)
    0x2AA7 CGM Measurement                  (Continuous Glucose Monitoring Service 0x181F)

The listener (bleak, MIT, cross-platform) pushes each notification, or a batch of
heart-rate notifications, into raw_inbox as {"char", "hex", "received_at", ...}.
Raw bytes are kept as hex so every value can be re-parsed later.
"""
from __future__ import annotations

import asyncio
import math
import struct
from datetime import datetime, timedelta, timezone

from ..canonical import CanonicalRecord, Quality, Source
from ..timeutil import iso_utc, now_utc, parse_dt
from ..units import to_canonical
from .base import Capabilities, ConnectResult, PermissionReport, PushAdapter, RawItem

UUID_FMT = "0000{:04x}-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT, PLX_SPOT, PLX_CONT, BP_MEASUREMENT, CGM_MEASUREMENT = 0x2A37, 0x2A5E, 0x2A5F, 0x2A35, 0x2AA7
PROFILE_CHARS = {
    "heart_rate": [HR_MEASUREMENT],
    "pulse_oximeter": [PLX_SPOT, PLX_CONT],
    "blood_pressure": [BP_MEASUREMENT],
    "cgm": [CGM_MEASUREMENT],
}

# ---------------------------------------------------------------- IEEE-11073 floats
_SFLOAT_SPECIAL = {0x07FF, 0x0800, 0x07FE, 0x0802, 0x0801}  # NaN, NRes, +INF, -INF, reserved


def sfloat(raw: int) -> float | None:
    """IEEE-11073 16-bit SFLOAT: 4-bit signed exponent, 12-bit signed mantissa."""
    raw &= 0xFFFF
    if raw in _SFLOAT_SPECIAL:
        return None
    mantissa = raw & 0x0FFF
    exponent = raw >> 12
    if mantissa >= 0x0800:
        mantissa -= 0x1000
    if exponent >= 0x8:
        exponent -= 0x10
    return round(mantissa * (10 ** exponent), 6)


def _u16(b: bytes, i: int) -> int:
    return struct.unpack_from("<H", b, i)[0]


def _datetime7(b: bytes, i: int) -> datetime | None:
    year, month, day, hh, mm, ss = struct.unpack_from("<HBBBBB", b, i)
    if year == 0 or month == 0 or day == 0:
        return None
    return datetime(year, month, day, hh, mm, ss)  # GATT Date Time has no zone: caller attaches it


# ---------------------------------------------------------------- parsers
def parse_heart_rate(data: bytes) -> dict:
    flags = data[0]
    i = 1
    if flags & 0x01:
        hr = _u16(data, i)
        i += 2
    else:
        hr = data[i]
        i += 1
    contact = None
    if flags & 0x04:                    # sensor contact feature supported
        contact = bool(flags & 0x02)
    energy = None
    if flags & 0x08:
        energy = _u16(data, i)
        i += 2
    rr = []
    if flags & 0x10:
        while i + 1 < len(data):
            rr.append(round(_u16(data, i) * 1000 / 1024, 3))  # 1/1024 s -> ms
            i += 2
    return {"hr": hr, "contact": contact, "energy_kJ": energy, "rr_ms": rr}


def parse_plx_spot(data: bytes) -> dict:
    flags = data[0]
    spo2, pr = sfloat(_u16(data, 1)), sfloat(_u16(data, 3))
    i = 5
    ts = None
    if flags & 0x01:
        ts = _datetime7(data, i)
        i += 7
    return {"spo2": spo2, "pulse": pr, "timestamp": ts, "clock_not_set": bool(flags & 0x10)}


def parse_plx_continuous(data: bytes) -> dict:
    return {"spo2": sfloat(_u16(data, 1)), "pulse": sfloat(_u16(data, 3))}


def parse_blood_pressure(data: bytes) -> dict:
    flags = data[0]
    unit = "kPa" if flags & 0x01 else "mmHg"
    sys_, dia, mean = sfloat(_u16(data, 1)), sfloat(_u16(data, 3)), sfloat(_u16(data, 5))
    i = 7
    ts = None
    if flags & 0x02:
        ts = _datetime7(data, i)
        i += 7
    pulse = None
    if flags & 0x04:
        pulse = sfloat(_u16(data, i))
        i += 2
    user = None
    if flags & 0x08:
        user = data[i]
        i += 1
    status = None
    if flags & 0x10:
        status = _u16(data, i)
    return {"unit": unit, "systolic": sys_, "diastolic": dia, "map": mean, "timestamp": ts, "pulse": pulse,
            "user_id": user, "status": status}


def parse_cgm(data: bytes) -> dict:
    size, flags = data[0], data[1]
    glucose = sfloat(_u16(data, 2))       # mg/dL
    offset_min = _u16(data, 4)
    i = 6
    status_octets = sum(1 for bit in (0x20, 0x40, 0x80) if flags & bit)
    i += status_octets
    trend = quality = None
    if flags & 0x01:
        trend = sfloat(_u16(data, i))
        i += 2
    if flags & 0x02:
        quality = sfloat(_u16(data, i))
        i += 2
    return {"size": size, "glucose_mg_dl": glucose, "time_offset_min": offset_min, "trend": trend, "quality": quality}


# ---------------------------------------------------------------- HRV from RR
def rmssd(rr_ms: list[float]) -> tuple[float | None, int]:
    """RMSSD over artifact-filtered RR intervals. Drops RR outside 300-2000 ms and any beat
    differing >20% from the previous kept beat (common ectopic/artifact rule)."""
    kept = []
    for r in rr_ms:
        if not 300 <= r <= 2000:
            continue
        if kept and abs(r - kept[-1]) > 0.2 * kept[-1]:
            continue
        kept.append(r)
    if len(kept) < 30:
        return None, len(kept)
    diffs = [(b - a) ** 2 for a, b in zip(kept, kept[1:])]
    return math.sqrt(sum(diffs) / len(diffs)), len(kept)


class BleGattAdapter(PushAdapter):
    bridge = "direct_device"

    def __init__(self, profile: str):
        if profile not in PROFILE_CHARS:
            raise ValueError(profile)
        self.profile = profile
        self.adapter_id = f"ble:{profile}"
        self.provider = f"ble_{profile}"
        self.display_name = {"heart_rate": "Bluetooth heart-rate strap / watch broadcast",
                             "pulse_oximeter": "Bluetooth pulse oximeter",
                             "blood_pressure": "Bluetooth blood-pressure cuff",
                             "cgm": "Bluetooth CGM (standard GATT profile)"}[profile]
        metrics = {"heart_rate": {"heart_rate", "hrv_rmssd"}, "pulse_oximeter": {"spo2", "heart_rate"},
                   "blood_pressure": {"bp_systolic", "bp_diastolic", "heart_rate"}, "cgm": {"glucose"}}[profile]
        self.capabilities = Capabilities(metrics=frozenset(metrics), auth="ble", push_based=True,
                                         supports_backfill=False)

    def connect(self, ctx, params):
        addr = params.get("address")
        if not addr:
            return ConnectResult(status="pending", message="Scan and pick a device (GET /ble/scan), then connect with its address.")
        return ConnectResult(status="active", secrets={"address": addr, "name": params.get("name")},
                             granted_scopes=sorted(self.capabilities.metrics),
                             permission_meta={"tz_minutes": int(params.get("tz_minutes", 0))})  # device clock offset

    def check_permissions(self, ctx):
        return PermissionReport(granted=set(self.capabilities.metrics),
                                provider_status="active" if ctx.secrets.get("address") else "not_connected")

    def _source(self, ctx):
        addr = ctx.secrets.get("address")
        return Source(bridge=self.bridge, provider=self.provider, device_model=ctx.secrets.get("name"),
                      device_type={"heart_rate": "strap", "pulse_oximeter": "meter", "blood_pressure": "meter",
                                   "cgm": "cgm"}[self.profile],
                      device_id=ctx.pseudonymize(addr) if (addr and ctx.pseudonymize) else None)

    def normalize(self, item: RawItem, ctx):
        p = item.payload
        src = self._source(ctx)
        if "notifications" in p:          # batched heart-rate window
            out, rr_all = [], []
            for n in p["notifications"]:
                recs = self._one(n, src, ctx)
                out += recs
                rr_all += (recs[0].components.get("rr_ms", []) if recs else [])
            val, n_kept = rmssd(rr_all)
            if val is not None:
                a, b = parse_dt(p["notifications"][0]["received_at"]), parse_dt(p["notifications"][-1]["received_at"])
                rec = CanonicalRecord("hrv_rmssd", "sample", a, a, round(val, 2), src,
                                      Quality(confidence=0.7, method="derived", flags=["ultra_short_window"]),
                                      components={"rr_count": n_kept, "window_s": (b - a).total_seconds()},
                                      raw={"rr_ms": rr_all})
                out.append(rec)
            return out
        return self._one(p, src, ctx)

    def _one(self, n: dict, src: Source, ctx) -> list[CanonicalRecord]:
        char = int(n["char"], 16)
        data = bytes.fromhex(n["hex"])
        rx = parse_dt(n["received_at"])
        tz_dev = timezone(timedelta(minutes=int(ctx.permission_meta.get("tz_minutes", 0))))
        if char == HR_MEASUREMENT:
            v = parse_heart_rate(data)
            q = Quality(confidence=0.95, method="measured")
            if v["contact"] is False:
                q.flags.append("no_skin_contact")
                q.confidence = 0.2
            return [CanonicalRecord("heart_rate", "sample", rx, rx, float(v["hr"]), src, q,
                                    components={"rr_ms": v["rr_ms"], "energy_kJ": v["energy_kJ"]}, raw=n)]
        if char in (PLX_SPOT, PLX_CONT):
            v = parse_plx_spot(data) if char == PLX_SPOT else parse_plx_continuous(data)
            t = rx
            q = Quality(confidence=0.9)
            if v.get("timestamp") and not v.get("clock_not_set"):
                t = v["timestamp"].replace(tzinfo=tz_dev)
            elif char == PLX_SPOT:
                q.flags.append("time_from_receipt")
            out = []
            if v["spo2"] is not None:
                out.append(CanonicalRecord("spo2", "sample", t, t, v["spo2"], src, q, raw=n))
            if v["pulse"] is not None:
                out.append(CanonicalRecord("heart_rate", "sample", t, t, v["pulse"], src, Quality(confidence=0.85), raw=n))
            return out
        if char == BP_MEASUREMENT:
            v = parse_blood_pressure(data)
            t = v["timestamp"].replace(tzinfo=tz_dev) if v["timestamp"] else rx
            q = Quality(confidence=0.9, flags=[] if v["timestamp"] else ["time_from_receipt"])
            out = []
            for metric, key in (("bp_systolic", "systolic"), ("bp_diastolic", "diastolic")):
                if v[key] is not None:
                    out.append(CanonicalRecord(metric, "sample", t, t, to_canonical(metric, v[key], v["unit"]), src,
                                               Quality(q.confidence, flags=list(q.flags)),
                                               components={"map": v["map"], "unit_sent": v["unit"]}, raw=n))
            if v["pulse"] is not None:
                out.append(CanonicalRecord("heart_rate", "sample", t, t, v["pulse"], src, Quality(0.85), raw=n))
            return out
        if char == CGM_MEASUREMENT:
            v = parse_cgm(data)
            if v["glucose_mg_dl"] is None:
                return []
            start = n.get("session_start")
            q = Quality(confidence=0.85)
            if start:
                t = parse_dt(start) + timedelta(minutes=v["time_offset_min"])
            else:
                t = rx
                q.flags.append("time_from_receipt")
            return [CanonicalRecord("glucose", "sample", t, t, to_canonical("glucose", v["glucose_mg_dl"], "mg/dL"),
                                    src, q, components={"trend": v["trend"]}, raw=n)]
        return []


# ---------------------------------------------------------------- live listener (optional, needs hardware)
async def scan(timeout: float = 6.0) -> list[dict]:
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    out = []
    for dev, adv in found.values():
        services = [u.lower() for u in (adv.service_uuids or [])]
        profiles = [p for p, sv in (("heart_rate", 0x180D), ("pulse_oximeter", 0x1822), ("blood_pressure", 0x1810),
                                    ("cgm", 0x181F)) if UUID_FMT.format(sv) in services]
        out.append({"address": dev.address, "name": dev.name or adv.local_name, "rssi": adv.rssi, "profiles": profiles})
    return out


async def listen(address: str, profile: str, push, hr_window_s: float = 60.0, stop: asyncio.Event | None = None):
    """Subscribe to the profile's characteristics and call push(stream, payload) for each item.
    Heart-rate notifications are batched into windows so RR-derived HRV can be computed."""
    from bleak import BleakClient

    stop = stop or asyncio.Event()
    batch: list[dict] = []
    started = [now_utc()]

    def handler_for(char: int):
        def handler(_sender, data: bytearray):
            n = {"char": f"{char:04x}", "hex": bytes(data).hex(), "received_at": iso_utc(now_utc())}
            if char == HR_MEASUREMENT:
                batch.append(n)
                if (now_utc() - started[0]).total_seconds() >= hr_window_s:
                    push("inbox", {"notifications": list(batch)})
                    batch.clear()
                    started[0] = now_utc()
            else:
                push("inbox", n)
        return handler

    async with BleakClient(address) as client:
        for char in PROFILE_CHARS[profile]:
            try:
                await client.start_notify(UUID_FMT.format(char), handler_for(char))
            except Exception:  # characteristic not offered by this device
                continue
        await stop.wait()
    if batch:
        push("inbox", {"notifications": batch})
