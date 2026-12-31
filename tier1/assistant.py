"""Local vault assistant for the chat page.

Answers questions about the user's own vault: latest values, 7-day averages, trends,
device and sharing status. Runs entirely in Tier 1. If TIER1_LLM_URL points at a local
OpenAI-compatible server (e.g. LM Studio, http://127.0.0.1:1234/v1), the answer is
phrased by that model from the same computed facts; otherwise a deterministic template
answers. It describes data, never diagnoses or guesses causes.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

import httpx

from .db import Database
from .timeutil import epoch_ms, now_utc
from .units import METRICS

DISCLAIMER = "This describes your device data only; it is not medical advice."
SYNONYMS = {
    "heart_rate": ["heart rate", "heartrate", "pulse", "bpm", "hr"],
    "resting_hr": ["resting heart", "resting hr", "rhr", "resting"],
    "hrv_rmssd": ["hrv", "rmssd", "variability"],
    "hrv_sdnn": ["sdnn"],
    "spo2": ["spo2", "oxygen", "saturation"],
    "glucose": ["glucose", "sugar"],
    "bp_systolic": ["blood pressure", "systolic", "bp"],
    "bp_diastolic": ["diastolic"],
    "respiratory_rate": ["breathing", "respiratory"],
    "body_temperature": ["temperature", "temp"],
    "body_mass": ["weight", "mass"],
    "steps": ["steps", "walk"],
    "active_energy": ["energy", "calories"],
    "distance": ["distance"],
    "sleep": ["sleep", "slept"],
    "workout": ["workout", "exercise", "training"],
}
UNIT_LABEL = {"/min": "per min", "mm[Hg]": "mmHg", "Cel": "°C", "{steps}": "steps", "s": "s"}


def daily_summary(db: Database, account_id: str, days: int = 30) -> dict:
    """Per metric: daily mean (samples) or daily sum (intervals) / total (sessions) over active records."""
    since = epoch_ms(now_utc() - timedelta(days=days))
    rows = db.q(
        "SELECT metric, kind, json_extract(normalized,'$.local_date') d, COUNT(*) n, "
        "AVG(json_extract(normalized,'$.value')) avg_v, SUM(json_extract(normalized,'$.value')) sum_v, "
        "MIN(json_extract(normalized,'$.value')) min_v, MAX(json_extract(normalized,'$.value')) max_v "
        "FROM biometric_events WHERE account_id=? AND status='active' AND start_epoch_ms>=? "
        "AND json_extract(normalized,'$.value') IS NOT NULL "
        "AND json_extract(normalized,'$.quality.flags') NOT LIKE '%implausible%' "
        "GROUP BY metric, kind, d ORDER BY d", (account_id, since))
    out: dict[str, dict] = {}
    for r in rows:
        m = out.setdefault(r["metric"], {"unit": METRICS[r["metric"]].unit, "days": []})
        summed = r["kind"] in ("interval", "session")
        if r["kind"] == "daily_total" and any(x["date"] == r["d"] for x in m["days"]):
            continue  # a provider daily total next to interval data: keep the interval sum
        m["days"].append({"date": r["d"], "value": round(r["sum_v"] if summed else r["avg_v"], 3),
                          "min": r["min_v"], "max": r["max_v"], "n": r["n"], "agg": "sum" if summed else "mean"})
    for m in out.values():
        vals = [d["value"] for d in m["days"]]
        last7 = vals[-7:]
        prev7 = vals[-14:-7]
        m["latest_day"] = m["days"][-1] if m["days"] else None
        m["avg_7d"] = round(sum(last7) / len(last7), 3) if last7 else None
        m["avg_prev_7d"] = round(sum(prev7) / len(prev7), 3) if prev7 else None
    return out


def detect_metric(q: str) -> str | None:
    ql = q.lower()
    best = None
    for metric, words in SYNONYMS.items():
        for w in words:
            if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", ql) and (best is None or len(w) > best[1]):
                best = (metric, len(w))
    return best[0] if best else None


def _fmt(metric: str, v: float | None) -> str:
    if v is None:
        return "no value"
    unit = METRICS[metric].unit
    if metric in ("sleep", "workout"):
        h, mnt = divmod(int(round(v / 60)), 60)
        return f"{h} h {mnt:02d} min"
    if metric == "steps":
        return f"{int(round(v)):,} steps"
    return f"{v:.1f} {UNIT_LABEL.get(unit, unit)}"


def facts(db: Database, account_id: str, question: str, summary: dict | None = None) -> dict:
    summary = summary if summary is not None else daily_summary(db, account_id)
    metric = detect_metric(question)
    conns = [dict(r) for r in db.q("SELECT adapter_id, status FROM device_connections WHERE account_id=? "
                                   "AND status!='disconnected'", (account_id,))]
    f = {"metric": metric, "connections": conns,
         "metrics_available": sorted(summary)}
    if metric and metric in summary:
        s = summary[metric]
        f.update({"latest_day": s["latest_day"], "avg_7d": s["avg_7d"], "avg_prev_7d": s["avg_prev_7d"],
                  "days_with_data": len(s["days"])})
    return f


def template_answer(question: str, f: dict) -> str:
    q = question.lower()
    m = f["metric"]
    if any(w in q for w in ("device", "connected", "connection", "paired")) and not m:
        if not f["connections"]:
            return "No devices are connected yet. Open Devices to pair one."
        bad = [c for c in f["connections"] if c["status"] not in ("active",)]
        s = f"{len(f['connections'])} connection(s): " + ", ".join(f"{c['adapter_id']} ({c['status']})" for c in f["connections"]) + "."
        if bad:
            s += " Anything not 'active' needs a look on the Sync page."
        return s
    if any(w in q for w in ("share", "shared", "research", "tier 2", "leave")) and not m:
        return ("Only data types you set to Share leave this device, labelled with your random subject key and "
                "nothing else. The Outbox page shows the exact packet.")
    if not m:
        have = ", ".join(f["metrics_available"]) or "nothing yet"
        return f"I can describe your own data. Ask about one data type. Data in your vault: {have}."
    if f.get("latest_day") is None:
        return f"There is no {m.replace('_', ' ')} data in your vault for the last 30 days."
    ld, a7, p7 = f["latest_day"], f["avg_7d"], f["avg_prev_7d"]
    word = "total" if ld["agg"] == "sum" else "average"
    s = f"On {ld['date']} your {word} {m.replace('_', ' ')} was {_fmt(m, ld['value'])} ({ld['n']} records)."
    if a7 is not None:
        s += f" 7-day {word}: {_fmt(m, a7)}."
    if a7 is not None and p7:
        change = (a7 - p7) / p7 * 100
        direction = "higher" if change > 0 else "lower"
        s += f" That is {abs(change):.0f}% {direction} than the 7 days before." if abs(change) >= 1 else " About the same as the 7 days before."
    return s + " " + DISCLAIMER


def answer(db: Database, account_id: str, question: str, llm_url: str | None = None, llm_model: str | None = None,
           transport: httpx.BaseTransport | None = None) -> dict:
    f = facts(db, account_id, question)
    base = template_answer(question, f)
    if not llm_url:
        return {"answer": base, "source": "vault", "facts": f}
    try:
        with httpx.Client(timeout=30.0, transport=transport) as http:
            r = http.post(llm_url.rstrip("/") + "/chat/completions", json={
                "model": llm_model or "local-model", "temperature": 0.2, "max_tokens": 300,
                "messages": [
                    {"role": "system", "content": "You describe a person's own wearable data from the FACTS given. "
                     "Use only those numbers. Never diagnose, never speculate about causes, never give medical "
                     "advice. If FACTS lack the answer, say so. Two to four sentences, plain words."},
                    {"role": "user", "content": f"FACTS: {json.dumps(f, default=str)}\nDRAFT: {base}\nQUESTION: {question}"}]})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"].strip()
        if DISCLAIMER not in text:
            text += " " + DISCLAIMER
        return {"answer": text, "source": "local_llm", "facts": f}
    except (httpx.HTTPError, KeyError, ValueError):
        return {"answer": base, "source": "vault", "facts": f, "note": "local model unreachable"}


V2_RE = re.compile(r"\b(readiness|ready|load|ratio|acwr|fitness|fatigue|form|training|relationships?|related|"
                   r"relate|affects?|connected to|correlat\w*|linked|insights?|patterns?)\b")


def is_v2_question(question: str) -> bool:
    return bool(V2_RE.search(question.lower()))


def v2_answer(question: str, run: dict | None) -> str | None:
    """Answer readiness / load / relationship questions from the latest Intelligence v2 run."""
    q = question.lower()
    if not run or not is_v2_question(q):
        return None
    perf = run.get("performance") or {}
    parts = []
    if any(w in q for w in ("readiness", "ready")):
        rd = perf.get("readiness") or {}
        if rd.get("score") is None:
            parts.append("Readiness needs a baseline for HRV, resting heart rate or sleep first.")
        else:
            comps = ", ".join(f"{c['label']} {c['z']:+.1f} SD" for c in rd["components"] if c.get("z") is not None)
            parts.append(f"Readiness is {rd['score']} of 100, {rd['band']} for you ({comps}).")
    if any(w in q for w in ("load", "ratio", "acwr", "fitness", "fatigue", "form", "training")):
        if not perf.get("load"):
            parts.append("There are no workouts with a duration yet, so training load can't be worked out.")
        else:
            a = perf["acwr"]
            ratio = (f"the {run['params']['acute_days']}-day to {run['params']['chronic_days']}-day load ratio is "
                     f"{a['value']} ({a['state']} for your range {a['band'][0]} to {a['band'][1]})"
                     if a["value"] is not None else a["note"])
            parts.append(f"Over the window there were {perf['workouts']} workouts; {ratio}. Fitness "
                         f"{perf['fitness']['value']}, fatigue {perf['fatigue']['value']}, form {perf['form']['value']}.")
    if any(w in q for w in ("relationship", "related", "relate", "affect", "connected to", "correlat", "linked", "pattern", "insight")):
        rel = [i["text"] for i in run.get("insights", []) if i["stage"] == "relationships"][:3]
        parts.append(" ".join(rel) if rel else "No relationship has passed the checks yet.")
    if not parts:
        parts = [i["text"] for i in run.get("insights", [])[:3]]
    return " ".join(parts) + " " + "This describes your device data only; it is not medical advice, and a correlation is not a cause."
