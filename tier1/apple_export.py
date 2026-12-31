"""Read an Apple Health export ("Export All Health Data" in the iPhone Health app).

The export is a zip holding apple_health_export/export.xml (often hundreds of MB), so the
XML is streamed with iterparse and cleared as it goes. Each element becomes the same
payload shape the HealthKit adapter already normalizes (tier1/adapters/os_aggregator.py),
so an export and a future native phone app land identically.

The export has no sample UUIDs. Each payload gets a stable id hashed from its content,
so sending the same export twice stores nothing new.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Iterator
from xml.etree import ElementTree as ET

from .adapters.os_aggregator import HK_QUANTITY

# export.xml writes sleep values as names; the adapter takes HKCategoryValueSleepAnalysis integers
SLEEP_VALUE = {
    "HKCategoryValueSleepAnalysisInBed": 0,
    "HKCategoryValueSleepAnalysisAsleep": 1,             # before iOS 16
    "HKCategoryValueSleepAnalysisAsleepUnspecified": 1,
    "HKCategoryValueSleepAnalysisAwake": 2,
    "HKCategoryValueSleepAnalysisAsleepCore": 3,
    "HKCategoryValueSleepAnalysisAsleepDeep": 4,
    "HKCategoryValueSleepAnalysisAsleepREM": 5,
}
# Apple writes kilocalories as "Cal" (capital C); lower-cased it would read as small calories
UNIT_FIX = {"Cal": "kcal"}
SLEEP_GAP = timedelta(hours=2)        # segments closer than this belong to the same night
# values can hold commas ("hardware:Watch7,2"), so a value runs until ", nextkey:" or the closing ">"
_DEV = {k: re.compile(rf"\b{k}:(.*?)(?:, [A-Za-z]+:|>|$)") for k in ("name", "model", "hardware")}


class ExportError(ValueError):
    pass


def _dt(s: str) -> datetime:
    # "2026-12-30 07:12:44 +0100"
    return datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S %z")


def _tz(d: datetime) -> str:
    off = d.utcoffset() or timedelta(0)
    m = int(off.total_seconds() // 60)
    return f"{'+' if m >= 0 else '-'}{abs(m) // 60:02d}:{abs(m) % 60:02d}"


def _device(attr: str | None) -> dict:
    if not attr:
        return {}
    out = {}
    for k, rx in _DEV.items():
        m = rx.search(attr)
        if m:
            out["hardwareVersion" if k == "hardware" else k] = m.group(1).strip()
    return out


def _uid(*parts) -> str:
    return "ax-" + hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:24]


def open_export(path: Path) -> IO[bytes]:
    """export.zip or a bare export.xml."""
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.endswith("export.xml") and not n.endswith("export_cda.xml")]
        if not names:
            raise ExportError("this zip has no export.xml; use the file from Health > Export All Health Data")
        return z.open(sorted(names, key=len)[0])
    head = path.open("rb").read(4096)
    if b"<HealthData" not in head and b"HealthData" not in head:
        raise ExportError("not an Apple Health export (no HealthData element)")
    return path.open("rb")


def read_export(path: Path, since: datetime | None = None, stats: dict | None = None) -> Iterator[dict]:
    """Yield HealthKit-shaped payloads from an export, newest-first order not guaranteed.
    stats (optional) is filled with counts per kind and what was skipped."""
    st = stats if stats is not None else {}
    st.update({"records": 0, "kept": 0, "older": 0, "unsupported": 0, "bad": 0, "by_type": defaultdict(int)})
    sleep: dict[str, list] = defaultdict(list)
    with open_export(path) as f:
        it = ET.iterparse(f, events=("start", "end"))
        root = None
        depth = 0
        for ev, el in it:
            if ev == "start":
                if root is None:
                    root = el
                    if el.tag != "HealthData":
                        raise ExportError("not an Apple Health export (no HealthData element)")
                depth += 1
                continue
            depth -= 1
            if depth != 1:              # only top-level children of HealthData
                continue
            try:
                if el.tag == "Record":
                    st["records"] += 1
                    p = _record(el, since, st, sleep)
                    if p:
                        st["kept"] += 1
                        st["by_type"][p["type"]] += 1
                        yield p
                elif el.tag == "Workout":
                    st["records"] += 1
                    p = _workout(el, since, st)
                    if p:
                        st["kept"] += 1
                        st["by_type"]["HKWorkout"] += 1
                        yield p
            except (ValueError, KeyError):
                st["bad"] += 1
            finally:
                root.clear()            # keeps memory flat on a multi-GB export
        if root is None:
            raise ExportError("the export is empty")
    for p in _nights(sleep):
        st["kept"] += 1
        st["by_type"][p["type"]] += 1
        yield p
    st["by_type"] = dict(st["by_type"])


def _meta(el) -> dict:
    return {m.get("key"): m.get("value") for m in el.findall("MetadataEntry")}


def _record(el, since, st, sleep) -> dict | None:
    t = el.get("type")
    start, end = _dt(el.get("startDate")), _dt(el.get("endDate") or el.get("startDate"))
    if since and end < since:
        st["older"] += 1
        return None
    src = {"name": el.get("sourceName")}
    dev = _device(el.get("device"))
    meta = _meta(el)
    user_entered = meta.get("HKWasUserEntered") in ("1", "true", "YES")
    if t == "HKCategoryTypeIdentifierSleepAnalysis":
        v = SLEEP_VALUE.get(el.get("value"))
        if v is None:
            st["unsupported"] += 1
            return None
        sleep[el.get("sourceName") or "?"].append((start, end, v, dev, src))
        return None
    if t not in HK_QUANTITY:
        st["unsupported"] += 1
        return None
    unit = el.get("unit") or ""
    unit = UNIT_FIX.get(unit, unit)
    value = float(el.get("value"))
    return {"type": t, "value": value, "unit": unit, "start": start.isoformat(), "end": end.isoformat(),
            "tz": _tz(start), "uuid": _uid(t, start.isoformat(), end.isoformat(), value, unit, src["name"]),
            "source": src, "device": dev, "metadata": {"HKWasUserEntered": user_entered}}


def _workout(el, since, st) -> dict | None:
    start, end = _dt(el.get("startDate")), _dt(el.get("endDate"))
    if since and end < since:
        st["older"] += 1
        return None
    dur = float(el.get("duration") or (end - start).total_seconds() / 60)
    du = (el.get("durationUnit") or "min").lower()
    dur_s = dur * {"min": 60, "s": 1, "sec": 1, "h": 3600, "hr": 3600}.get(du, 60)
    p = {"type": "HKWorkout", "start": start.isoformat(), "end": end.isoformat(), "tz": _tz(start),
         "duration": dur_s, "activityType": (el.get("workoutActivityType") or "").replace("HKWorkoutActivityType", ""),
         "source": {"name": el.get("sourceName")}, "device": _device(el.get("device"))}
    # older exports: attributes; iOS 16+: WorkoutStatistics children
    if el.get("totalEnergyBurned"):
        p["totalEnergyBurned"] = {"value": float(el.get("totalEnergyBurned")),
                                  "unit": UNIT_FIX.get(el.get("totalEnergyBurnedUnit") or "kcal", el.get("totalEnergyBurnedUnit") or "kcal")}
    if el.get("totalDistance"):
        p["totalDistance"] = {"value": float(el.get("totalDistance")), "unit": el.get("totalDistanceUnit") or "km"}
    for ws in el.findall("WorkoutStatistics"):
        kind, total, unit = ws.get("type") or "", ws.get("sum"), ws.get("unit") or ""
        if not total:
            continue
        if kind.endswith("ActiveEnergyBurned") and "totalEnergyBurned" not in p:
            p["totalEnergyBurned"] = {"value": float(total), "unit": UNIT_FIX.get(unit, unit)}
        elif "Distance" in kind and "totalDistance" not in p:
            p["totalDistance"] = {"value": float(total), "unit": unit}
    p["uuid"] = _uid("workout", p["start"], p["end"], p["activityType"], p["source"]["name"])
    return p


def _nights(sleep: dict[str, list]) -> Iterator[dict]:
    """Group each source's sleep segments into nights. Sources stay apart: iPhone 'in bed' and
    watch stages overlap, and mixing them would count the same night twice."""
    for source, segs in sleep.items():
        segs.sort(key=lambda s: s[0])
        night: list = []
        for s in segs + [None]:
            if s is not None and (not night or s[0] - max(x[1] for x in night) <= SLEEP_GAP):
                night.append(s)
                continue
            if night:
                a = min(x[0] for x in night)
                yield {"type": "HKCategoryTypeIdentifierSleepAnalysis", "tz": _tz(a),
                       "uuid": _uid("sleep", source, a.isoformat(), len(night)),
                       "source": night[0][4], "device": night[0][3],
                       "samples": [{"start": x[0].isoformat(), "end": x[1].isoformat(), "value": x[2]} for x in night]}
            night = [s] if s is not None else []


def cutoff(days: int | None, now: datetime | None = None) -> datetime | None:
    if not days:
        return None
    return (now or datetime.now(timezone.utc)) - timedelta(days=days)
