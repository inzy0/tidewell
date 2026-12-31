"""Bridge 3b: open file formats for devices without a cloud API.

    csv   long  : timestamp, metric, value, unit [, end_timestamp]
          wide  : timestamp, <metric>_<unit> columns, e.g. heart_rate_bpm, glucose_mg_dl, spo2_pct
    json        : list of {metric, start, end?, value, unit, kind?}
    fit         : Garmin/ANT FIT activity files (record -> heart_rate, session -> workout), via fitdecode (MIT)
    tcx         : Training Center XML (Trackpoint HeartRateBpm, Lap totals)

Timestamps without a timezone are refused unless the upload names one (tz_offset):
guessing a timezone silently shifts every record. Columns whose unit cannot be
read from the header are refused and reported, never guessed.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import timedelta, timezone

from ..canonical import CanonicalRecord, Quality, Source
from ..timeutil import parse_dt, parse_offset
from ..units import METRICS, UnitError, to_canonical
from .base import Capabilities, ConnectResult, PermissionReport, PushAdapter, RawItem

# wide CSV header patterns -> (metric, unit)
WIDE_COLUMNS = [
    (r"^(heart_rate|hr)(_bpm)?$", "heart_rate", "bpm"),
    (r"^resting_(heart_rate|hr)(_bpm)?$", "resting_hr", "bpm"),
    (r"^(hrv_)?rmssd(_ms)?$", "hrv_rmssd", "ms"),
    (r"^(hrv_)?sdnn(_ms)?$", "hrv_sdnn", "ms"),
    (r"^spo2(_pct|_percent)?$", "spo2", "%"),
    (r"^glucose_mg_?dl$", "glucose", "mg/dL"),
    (r"^glucose_mmol(_l)?$", "glucose", "mmol/L"),
    (r"^(bp_)?systolic(_mmhg)?$", "bp_systolic", "mmHg"),
    (r"^(bp_)?diastolic(_mmhg)?$", "bp_diastolic", "mmHg"),
    (r"^respiratory_rate(_brpm)?$", "respiratory_rate", "/min"),
    (r"^(body_)?temp(erature)?_c(el)?$", "body_temperature", "Cel"),
    (r"^(body_)?temp(erature)?_f$", "body_temperature", "degF"),
    (r"^(weight|body_mass)_kg$", "body_mass", "kg"),
    (r"^(weight|body_mass)_lbs?$", "body_mass", "lb"),
    (r"^steps$", "steps", "count"),
]
TIME_COLS = ("timestamp", "time", "datetime", "date_time", "start", "start_time")
TCX_NS = {"t": "http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"}


class FileFormatError(ValueError):
    pass


def _wide_map(header: list[str]):
    mapped, refused = {}, []
    for col in header:
        key = col.strip().lower().replace(" ", "_").replace("-", "_").replace("(", "").replace(")", "").replace("/", "_")
        if key in TIME_COLS or key in ("end", "end_time", "end_timestamp", "tz", "tz_offset"):
            continue
        for pat, metric, unit in WIDE_COLUMNS:
            if re.match(pat, key):
                mapped[col] = (metric, unit)
                break
        else:
            refused.append(col)
    return mapped, refused


class FileImportAdapter(PushAdapter):
    adapter_id = "file:import"
    bridge = "direct_device"
    provider = "file"
    display_name = "File import (CSV / JSON / FIT / TCX)"
    capabilities = Capabilities(metrics=frozenset(METRICS), auth="file", push_based=True, supports_backfill=False)

    def connect(self, ctx, params):
        return ConnectResult(status="active", granted_scopes=sorted(METRICS),
                             permission_meta={"device_label": params.get("device_label")})

    def check_permissions(self, ctx):
        return PermissionReport(granted=set(METRICS), provider_status="active")

    def normalize(self, item: RawItem, ctx):
        p = item.payload
        fmt = (p.get("format") or "").lower()
        tz = parse_offset(p.get("tz_offset"))
        src = Source(bridge=self.bridge, provider=f"file:{fmt}",
                     device_model=p.get("device_label") or ctx.permission_meta.get("device_label"), app=p.get("filename"))
        if fmt == "csv":
            return self._csv(p["text"], tz, src, p.get("tz_offset"))
        if fmt == "json":
            return self._json(json.loads(p["text"]), tz, src)
        if fmt == "fit":
            return self._fit(base64.b64decode(p["content_b64"]), src)
        if fmt == "tcx":
            return self._tcx(p["text"], src)
        raise FileFormatError(f"unsupported format {fmt!r}")

    # ------------------------------------------------------------ csv
    def _csv(self, text, tz, src, tz_str):
        rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
        if not rows:
            return []
        header = list(rows[0].keys())
        low = {h.strip().lower(): h for h in header}
        tcol = next((low[c] for c in TIME_COLS if c in low), None)
        if tcol is None:
            raise FileFormatError(f"no timestamp column (expected one of {TIME_COLS})")
        out = []
        rejected = 0
        if "metric" in low and "value" in low:                     # long format
            if "unit" not in low:
                raise FileFormatError("long-format CSV needs a unit column")
            end_col = low.get("end_timestamp") or low.get("end")
            for i, r in enumerate(rows):
                try:
                    unit = (r[low["unit"]] or "").strip()
                    if not unit:
                        raise FileFormatError("empty unit")
                    out.append(self._rec(r[low["metric"]].strip(), r[tcol], r.get(end_col) if end_col else None,
                                         float(r[low["value"]]), unit, tz, src, f"row{i}", r, tz_str))
                except FileFormatError as e:
                    if "timezone" in str(e):
                        raise
                    rejected += 1
                except (ValueError, UnitError):
                    rejected += 1
            if rejected and out:
                out[0].quality.flags.append(f"rows_rejected:{rejected}")
            return out
        mapped, refused = _wide_map(header)
        if not mapped:
            raise FileFormatError(f"no recognised metric columns; refused: {refused}")
        for i, r in enumerate(rows):
            for col, (metric, unit) in mapped.items():
                v = (r.get(col) or "").strip()
                if v == "":
                    continue
                try:
                    out.append(self._rec(metric, r[tcol], None, float(v), unit, tz, src, f"row{i}:{col}",
                                         {"row": r, "column": col}, tz_str))
                except FileFormatError as e:
                    if "timezone" in str(e):
                        raise
                    rejected += 1
                except (ValueError, UnitError):
                    rejected += 1
        if rejected and out:
            out[0].quality.flags.append(f"values_rejected:{rejected}")
        if refused and out:
            out[0].quality.flags.append("columns_refused:" + ",".join(refused))
        return out

    def _rec(self, metric, start, end, value, unit, tz, src, nid, raw, tz_str):
        if metric not in METRICS:
            raise FileFormatError(f"unknown metric {metric!r}")
        try:
            a = parse_dt(start, tz)
        except ValueError as e:
            raise FileFormatError(f"{e}; pass tz_offset with the upload") from e
        b = parse_dt(end, tz) if end else a
        kind = METRICS[metric].kinds[0]
        if kind == "session":
            value = (b - a).total_seconds() if value is None else value
        return CanonicalRecord(metric, kind, a, b, to_canonical(metric, value, unit), src,
                               Quality(confidence=0.75, method="measured"), native_id=f"{src.app}:{nid}",
                               tz_offset=tz_str, raw=raw)

    # ------------------------------------------------------------ json
    def _json(self, data, tz, src):
        if isinstance(data, dict):
            data = data.get("records", [])
        out = []
        for i, r in enumerate(data):
            rec = self._rec(r["metric"], r["start"], r.get("end"), r.get("value"), r.get("unit") or METRICS[r["metric"]].unit,
                            tz, src, r.get("id", f"i{i}"), r, r.get("tz_offset"))
            if r.get("kind"):
                rec.kind = r["kind"]
            out.append(rec)
        return out

    # ------------------------------------------------------------ fit
    def _fit(self, blob: bytes, src: Source):
        import fitdecode

        out = []
        with fitdecode.FitReader(io.BytesIO(blob), check_crc=fitdecode.CrcCheck.RAISE) as fr:
            for frame in fr:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "file_id":
                    man, prod = frame.get_value("manufacturer", fallback=None), frame.get_value("garmin_product", fallback=None) or frame.get_value("product", fallback=None)
                    src.device_model = " ".join(str(x) for x in (man, prod) if x is not None) or src.device_model
                elif frame.name == "record":
                    ts, hr = frame.get_value("timestamp", fallback=None), frame.get_value("heart_rate", fallback=None)
                    if ts is not None and hr is not None:
                        ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)  # FIT timestamps are UTC
                        out.append(CanonicalRecord("heart_rate", "sample", ts, ts, float(hr), src,
                                                   Quality(confidence=0.85), native_id=f"{src.app}:r{ts.timestamp():.0f}",
                                                   raw={"timestamp": ts.isoformat(), "heart_rate": hr}))
                elif frame.name == "session":
                    st = frame.get_value("start_time", fallback=None)
                    el = frame.get_value("total_elapsed_time", fallback=None)
                    if st is None or el is None:
                        continue
                    st = st if st.tzinfo else st.replace(tzinfo=timezone.utc)
                    comp = {"activity": str(frame.get_value("sport", fallback="unknown"))}
                    cal = frame.get_value("total_calories", fallback=None)
                    dist = frame.get_value("total_distance", fallback=None)
                    if cal is not None:
                        comp["energy_kJ"] = round(cal * 4.184, 3)
                    if dist is not None:
                        comp["distance_m"] = float(dist)
                    out.append(CanonicalRecord("workout", "session", st, st + timedelta(seconds=float(el)), float(el), src,
                                               Quality(confidence=0.85), components=comp,
                                               native_id=f"{src.app}:s{st.timestamp():.0f}", raw={"session": comp}))
        return out

    # ------------------------------------------------------------ tcx
    def _tcx(self, text: str, src: Source):
        if "<!ENTITY" in text:
            raise FileFormatError("XML entities are not accepted")
        root = ET.fromstring(text)
        out = []
        for act in root.iterfind(".//t:Activity", TCX_NS):
            sport = act.get("Sport")
            for lap in act.iterfind("t:Lap", TCX_NS):
                st = parse_dt(lap.get("StartTime"))
                tot = float(lap.findtext("t:TotalTimeSeconds", "0", TCX_NS))
                comp = {"activity": sport}
                if lap.findtext("t:DistanceMeters", None, TCX_NS):
                    comp["distance_m"] = float(lap.findtext("t:DistanceMeters", None, TCX_NS))
                if lap.findtext("t:Calories", None, TCX_NS):
                    comp["energy_kJ"] = round(float(lap.findtext("t:Calories", None, TCX_NS)) * 4.184, 3)
                out.append(CanonicalRecord("workout", "session", st, st + timedelta(seconds=tot), tot, src,
                                           Quality(confidence=0.8), components=comp,
                                           native_id=f"{src.app}:lap{st.timestamp():.0f}", raw={"lap_start": lap.get("StartTime"), **comp}))
                for tp in lap.iterfind(".//t:Trackpoint", TCX_NS):
                    t = tp.findtext("t:Time", None, TCX_NS)
                    hr = tp.findtext("t:HeartRateBpm/t:Value", None, TCX_NS)
                    if t and hr:
                        ts = parse_dt(t)
                        out.append(CanonicalRecord("heart_rate", "sample", ts, ts, float(hr), src, Quality(confidence=0.8),
                                                   native_id=f"{src.app}:tp{ts.timestamp():.0f}", raw={"time": t, "hr": hr}))
        return out


__all__ = ["FileImportAdapter", "FileFormatError", "UnitError"]
