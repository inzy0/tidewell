"""Tidewell Intelligence v2: a visible, parameterised pipeline over the vault.

    pull           optional: sync every connection first
    monitor        per source and per metric: freshness, coverage, duplicates set aside, flagged values
    physiology     daily series, personal baseline (mean +/- SD over the previous N days), z-score, trend
    performance    training load (Banister TRIMP), acute:chronic ratio, fitness / fatigue / form, readiness
    relationships  Spearman rank correlation for every pair of daily series, same day and next day,
                   with 95% confidence intervals and Benjamini-Hochberg false discovery control
    insights       plain-language statements, each tied to the numbers above

Everything runs locally on the account's active records. Every number carries the formula and
the parameters that produced it. It describes data; it does not diagnose. Correlation is not cause.
Pure Python on purpose: no numpy/scipy dependency for a handful of 60-point series.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from .db import Database
from .timeutil import iso_utc, now_utc, parse_dt, parse_offset
from .units import METRICS

DISCLAIMER = "This describes your device data only. It is not medical advice, and a correlation is not a cause."

# ---------------------------------------------------------------------------------------- parameters
DEFAULT_PARAMS: dict = {
    "window_days": 60,          # history the engine reads
    "baseline_days": 28,        # personal baseline: the N days before the latest value
    "min_baseline_days": 7,     # fewer days than this: no baseline, no z-score
    "z_alert": 1.5,             # |z| at or above this is reported
    "trend_days": 14,           # trend: least-squares slope over the last N days
    "hr_max": 190,              # beats per minute, for heart-rate reserve
    "hr_rest_fallback": 60,     # used when no resting heart rate exists for a workout's day
    "trimp_k": 1.92,            # Banister weighting; 1.92 (men) or 1.67 (women) in the original paper
    "acute_days": 7,
    "chronic_days": 28,
    "acwr_low": 0.8,
    "acwr_high": 1.3,
    "fitness_tau": 42,          # days, exponentially weighted load ("fitness", CTL)
    "fatigue_tau": 7,           # days ("fatigue", ATL)
    "w_hrv": 0.4,               # readiness weights; normalised over the components present
    "w_rhr": 0.3,
    "w_sleep": 0.3,
    "readiness_clip": 2.0,      # each component z is clipped to +/- this
    "min_pairs": 14,            # fewer overlapping days than this: the pair is not tested
    "fdr_q": 0.10,              # Benjamini-Hochberg false discovery rate
    "freshness_warn_hours": 36,
    "coverage_warn": 0.6,       # share of the window's days with data
}

PARAM_INFO: dict[str, dict] = {
    "window_days": {"label": "History read", "unit": "days", "min": 14, "max": 365, "stage": "physiology"},
    "baseline_days": {"label": "Baseline length", "unit": "days", "min": 7, "max": 120, "stage": "physiology"},
    "min_baseline_days": {"label": "Fewest days for a baseline", "unit": "days", "min": 3, "max": 60, "stage": "physiology"},
    "z_alert": {"label": "Report when |z| is at least", "unit": "SD", "min": 0.5, "max": 4, "stage": "physiology"},
    "trend_days": {"label": "Trend length", "unit": "days", "min": 5, "max": 60, "stage": "physiology"},
    "hr_max": {"label": "Maximum heart rate", "unit": "/min", "min": 120, "max": 230, "stage": "performance"},
    "hr_rest_fallback": {"label": "Resting heart rate if missing", "unit": "/min", "min": 30, "max": 100, "stage": "performance"},
    "trimp_k": {"label": "TRIMP weighting k", "unit": "", "min": 1.0, "max": 2.5, "stage": "performance"},
    "acute_days": {"label": "Acute load window", "unit": "days", "min": 3, "max": 14, "stage": "performance"},
    "chronic_days": {"label": "Chronic load window", "unit": "days", "min": 14, "max": 56, "stage": "performance"},
    "acwr_low": {"label": "Load ratio, low end", "unit": "", "min": 0.3, "max": 1.0, "stage": "performance"},
    "acwr_high": {"label": "Load ratio, high end", "unit": "", "min": 1.0, "max": 2.5, "stage": "performance"},
    "fitness_tau": {"label": "Fitness time constant", "unit": "days", "min": 14, "max": 90, "stage": "performance"},
    "fatigue_tau": {"label": "Fatigue time constant", "unit": "days", "min": 2, "max": 21, "stage": "performance"},
    "w_hrv": {"label": "Readiness weight, HRV", "unit": "", "min": 0, "max": 1, "stage": "performance"},
    "w_rhr": {"label": "Readiness weight, resting HR", "unit": "", "min": 0, "max": 1, "stage": "performance"},
    "w_sleep": {"label": "Readiness weight, sleep", "unit": "", "min": 0, "max": 1, "stage": "performance"},
    "readiness_clip": {"label": "Readiness z clip", "unit": "SD", "min": 0.5, "max": 4, "stage": "performance"},
    "min_pairs": {"label": "Fewest shared days to test a pair", "unit": "days", "min": 8, "max": 120, "stage": "relationships"},
    "fdr_q": {"label": "False discovery rate", "unit": "", "min": 0.01, "max": 0.3, "stage": "relationships"},
    "freshness_warn_hours": {"label": "Source is stale after", "unit": "h", "min": 6, "max": 240, "stage": "monitor"},
    "coverage_warn": {"label": "Coverage warning below", "unit": "", "min": 0.1, "max": 1, "stage": "monitor"},
}

FORMULAS = {
    "z": "z = (latest - baseline mean) / baseline SD, baseline = the previous {baseline_days} days",
    "trend": "slope of an ordinary least-squares line over the last {trend_days} days, per week, 95% CI",
    "trimp": "TRIMP = minutes x HRr x 0.64 x e^(k x HRr), HRr = (avg HR - resting HR) / (HRmax - resting HR)",
    "acwr": "load ratio = mean daily load over {acute_days} days / mean daily load over {chronic_days} days",
    "fitness": "fitness_t = fitness_(t-1) + (load_t - fitness_(t-1)) / {fitness_tau}",
    "fatigue": "fatigue_t = fatigue_(t-1) + (load_t - fatigue_(t-1)) / {fatigue_tau}",
    "form": "form = fitness - fatigue (yesterday's values, before today's load)",
    "readiness": "readiness = 50 + 50 x sum(w x clip(z)) / (clip x sum(w)), z of HRV (+), resting HR (-), sleep (+)",
    "spearman": "Spearman rank correlation; next-day pairs compare A on day d with B on day d+1",
    "ci": "95% CI: tanh(atanh(rho) +/- 1.96 x sqrt((1 + rho^2/2) / (n - 3)))  (Bonett-Wright)",
    "fdr": "Benjamini-Hochberg: q = min over j >= i of p_(j) x m / j; kept when q <= {fdr_q}",
}

# Daily series the engine builds. agg: mean of samples, sum of intervals, sleep by wake date.
SERIES = {
    "resting_hr": {"metric": "resting_hr", "label": "Resting heart rate", "unit": "/min", "agg": "mean", "dp": 1},
    "hrv": {"metric": "hrv_rmssd", "label": "HRV (RMSSD)", "unit": "ms", "agg": "mean", "dp": 1},
    "sleep": {"metric": "sleep", "label": "Sleep", "unit": "h", "agg": "sleep", "dp": 2},
    "respiratory_rate": {"metric": "respiratory_rate", "label": "Breathing rate", "unit": "/min", "agg": "mean", "dp": 2},
    "body_temperature": {"metric": "body_temperature", "label": "Body temperature", "unit": "°C", "agg": "mean", "dp": 2},
    "spo2": {"metric": "spo2", "label": "Blood oxygen", "unit": "%", "agg": "mean", "dp": 1},
    "heart_rate": {"metric": "heart_rate", "label": "Heart rate, daily mean", "unit": "/min", "agg": "mean", "dp": 1},
    "steps": {"metric": "steps", "label": "Steps", "unit": "steps", "agg": "sum", "dp": 0},
    "glucose": {"metric": "glucose", "label": "Glucose", "unit": "mmol/L", "agg": "mean", "dp": 2},
    "bp_systolic": {"metric": "bp_systolic", "label": "Blood pressure, systolic", "unit": "mmHg", "agg": "mean", "dp": 0},
    "body_mass": {"metric": "body_mass", "label": "Body mass", "unit": "kg", "agg": "mean", "dp": 1},
}
# readiness is built from these, so pairs between them and readiness are not tested
READINESS_PARTS = {"hrv": ("w_hrv", 1), "resting_hr": ("w_rhr", -1), "sleep": ("w_sleep", 1)}


def validate_params(patch: dict, base: dict | None = None) -> dict:
    out = dict(base or DEFAULT_PARAMS)
    for k, v in (patch or {}).items():
        if k not in PARAM_INFO:
            raise ValueError(f"unknown parameter {k!r}")
        try:
            v = float(v)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{k} must be a number") from e
        lo, hi = PARAM_INFO[k]["min"], PARAM_INFO[k]["max"]
        if not lo <= v <= hi:
            raise ValueError(f"{PARAM_INFO[k]['label']} must be between {lo} and {hi}")
        out[k] = int(v) if isinstance(DEFAULT_PARAMS[k], int) else v
    if out["acute_days"] >= out["chronic_days"]:
        raise ValueError("the acute window must be shorter than the chronic window")
    if out["acwr_low"] >= out["acwr_high"]:
        raise ValueError("the low end of the load ratio range must be below the high end")
    if out["w_hrv"] + out["w_rhr"] + out["w_sleep"] <= 0:
        raise ValueError("at least one readiness weight must be above zero")
    return out


# ---------------------------------------------------------------------------------------- statistics
def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > 1e-30 else 1e-30)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-30 else 1e-30)
        c = 1 + aa / c if abs(1 + aa / c) > 1e-30 else 1e-30
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-30 else 1e-30)
        c = 1 + aa / c if abs(1 + aa / c) > 1e-30 else 1e-30
        de = d * c
        h *= de
        if abs(de - 1) < 3e-14:
            break
    return h


def betai(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def t_p_two_sided(t: float, df: float) -> float:
    return betai(df / 2, 0.5, df / (df + t * t))


def t_crit(df: float, alpha: float = 0.05) -> float:
    lo, hi = 0.0, 100.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if t_p_two_sided(mid, df) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def mean(xs):
    return sum(xs) / len(xs)


def sd(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def pearson(x, y):
    mx, my = mean(x), mean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(x, y) -> dict | None:
    n = len(x)
    rho = pearson(ranks(x), ranks(y))
    if rho is None or n < 4:
        return None
    rho = max(-0.999999, min(0.999999, rho))
    t = rho * math.sqrt((n - 2) / (1 - rho * rho))
    p = t_p_two_sided(t, n - 2)
    se = math.sqrt((1 + rho * rho / 2) / (n - 3))
    z = math.atanh(rho)
    return {"rho": rho, "p": p, "n": n, "ci": [math.tanh(z - 1.96 * se), math.tanh(z + 1.96 * se)]}


def bh(pvals: list[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [1.0] * m
    best = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        best = min(best, pvals[i] * m / rank)
        q[i] = best
    return q


def ols_trend(ys: list[float]) -> dict | None:
    n = len(ys)
    if n < 5:
        return None
    xs = list(range(n))
    mx, my = mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    resid = [y - (a + b * x) for x, y in zip(xs, ys)]
    s2 = sum(r * r for r in resid) / (n - 2)
    se = math.sqrt(s2 / sxx) if sxx > 0 else 0.0
    tc = t_crit(n - 2)
    p = t_p_two_sided(b / se, n - 2) if se > 0 else 0.0
    return {"per_week": b * 7, "ci": [(b - tc * se) * 7, (b + tc * se) * 7], "p": p, "n": n}


# ---------------------------------------------------------------------------------------- engine
def _local_date(utc_iso: str, tz: str | None) -> str:
    t = parse_dt(utc_iso)
    return t.astimezone(parse_offset(tz or "+00:00")).date().isoformat()


class Intelligence:
    def __init__(self, db: Database, registry=None, engine=None, clock=now_utc):
        self.db, self.registry, self.engine, self.clock = db, registry, engine, clock
        # one run at a time: the series fallback (SDNN for RMSSD) is per run state kept in SERIES_FALLBACK
        self._run_lock = threading.Lock()

    # -- storage
    def params(self, account_id: str) -> dict:
        r = self.db.one("SELECT params FROM intelligence_params WHERE account_id=?", (account_id,))
        stored = json.loads(r["params"]) if r else {}
        return validate_params({k: v for k, v in stored.items() if k in PARAM_INFO})

    def set_params(self, account_id: str, patch: dict, reset: bool = False) -> dict:
        p = DEFAULT_PARAMS if reset else validate_params(patch, self.params(account_id))
        self.db.x("INSERT INTO intelligence_params(account_id, params, updated_at) VALUES (?,?,?) "
                  "ON CONFLICT(account_id) DO UPDATE SET params=excluded.params, updated_at=excluded.updated_at",
                  (account_id, json.dumps(p), iso_utc(self.clock())))
        return p

    def fingerprint(self, account_id: str, params: dict) -> str:
        r = self.db.one("SELECT COUNT(*) n, COALESCE(MAX(rowid),0) m, "
                        "SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) a FROM biometric_events WHERE account_id=?",
                        (account_id,))
        c = self.db.one("SELECT COUNT(*) n, COALESCE(MAX(updated_at),'') u FROM device_connections WHERE account_id=?",
                        (account_id,))
        raw = json.dumps([r["n"], r["m"], r["a"], c["n"], c["u"], params, self.clock().date().isoformat()], sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def latest(self, account_id: str) -> dict | None:
        r = self.db.one("SELECT result FROM intelligence_runs WHERE account_id=? ORDER BY created_at DESC LIMIT 1",
                        (account_id,))
        return json.loads(r["result"]) if r else None

    def history(self, account_id: str, limit: int = 20) -> list[dict]:
        rows = self.db.q("SELECT run_id, created_at, fingerprint, summary FROM intelligence_runs WHERE account_id=? "
                         "ORDER BY created_at DESC LIMIT ?", (account_id, limit))
        return [{"run_id": r["run_id"], "created_at": r["created_at"], "fingerprint": r["fingerprint"],
                 **json.loads(r["summary"])} for r in rows]

    def latest_or_run(self, s, account_id: str) -> dict:
        """The stored result if the data and parameters have not changed since; otherwise a fresh run."""
        last = self.latest(account_id)
        if last and last.get("fingerprint") == self.fingerprint(account_id, self.params(account_id)):
            return {**last, "reused": True}
        return self.run(s, account_id, pull=False, trigger="data changed")

    # -- the run
    def run(self, s, account_id: str, pull: bool = False, trigger: str = "manual") -> dict:
        with self._run_lock:
            return self._run(s, account_id, pull, trigger)

    def _run(self, s, account_id: str, pull: bool, trigger: str) -> dict:
        p = self.params(account_id)
        started = self.clock()
        stages: list[dict] = []

        def stage(name, fn):
            t0 = time.perf_counter()
            try:
                out, summary = fn()
                stages.append({"name": name, "status": "ok", "ms": round((time.perf_counter() - t0) * 1000, 1),
                               "summary": summary})
                return out
            except Exception as e:  # a failed stage is shown, the rest still run
                stages.append({"name": name, "status": "failed", "ms": round((time.perf_counter() - t0) * 1000, 1),
                               "summary": f"{type(e).__name__}: {e}"})
                return None

        if pull and self.engine is not None and s is not None:
            def do_pull():
                rep = self.engine.sync_all(s)
                reports = rep
                stored = sum(x.get("stored", 0) for r in reports for x in r.get("streams", []))
                return reports, f"{len(reports)} connection(s) synced, {stored} new reading(s)"
            stage("pull", do_pull)
        else:
            stages.append({"name": "pull", "status": "skipped", "ms": 0,
                           "summary": "used the readings already in the vault"})

        series = self._series(account_id, p)
        monitoring = stage("monitor", lambda: self._monitor(account_id, p, series))
        physiology = stage("physiology", lambda: self._physiology(series, p))
        performance = stage("performance", lambda: self._performance(account_id, series, physiology or {}, p))
        relationships = stage("relationships", lambda: self._relationships(series, performance or {}, p))
        graph = self._graph(account_id, monitoring or {}, physiology or {}, performance or {}, relationships or {})
        insights = stage("insights", lambda: self._insights(monitoring or {}, physiology or {}, performance or {},
                                                            relationships or {}, p))

        result = {
            "version": 2, "run_id": str(uuid.uuid4()), "trigger": trigger, "started_at": iso_utc(started),
            "finished_at": iso_utc(self.clock()), "fingerprint": self.fingerprint(account_id, p),
            "params": p, "param_info": PARAM_INFO, "formulas": {k: v.format(**p) for k, v in FORMULAS.items()},
            "stages": stages, "monitoring": monitoring, "physiology": physiology, "performance": performance,
            "relationships": relationships, "graph": graph, "insights": insights, "disclaimer": DISCLAIMER,
        }
        summary = {"trigger": trigger, "stages_ok": sum(1 for x in stages if x["status"] == "ok"),
                   "stages": len(stages), "insights": len(insights or []),
                   "readiness": ((performance or {}).get("readiness") or {}).get("score"),
                   "relationships": len([e for e in (relationships or {}).get("pairs", []) if e["kept"]])}
        with self.db.tx() as c:
            c.execute("INSERT INTO intelligence_runs(run_id, account_id, created_at, fingerprint, summary, result) "
                      "VALUES (?,?,?,?,?,?)", (result["run_id"], account_id, result["finished_at"], result["fingerprint"],
                                               json.dumps(summary), json.dumps(result)))
            c.execute("DELETE FROM intelligence_runs WHERE account_id=? AND run_id NOT IN (SELECT run_id FROM "
                      "intelligence_runs WHERE account_id=? ORDER BY created_at DESC LIMIT 20)", (account_id, account_id))
        return result

    # -- stage 0: daily series
    def _series(self, account_id: str, p: dict) -> dict[str, dict[str, float]]:
        today = self.clock().date()
        since = datetime.combine(today - timedelta(days=p["window_days"] + 1), datetime.min.time(), timezone.utc)
        since_ms = int(since.timestamp() * 1000)
        out: dict[str, dict[str, float]] = {}
        SERIES_FALLBACK.clear()
        for key, spec in SERIES.items():
            rows = self.db.q(
                "SELECT normalized FROM biometric_events WHERE account_id=? AND metric=? AND status='active' "
                "AND start_epoch_ms>=? AND json_extract(normalized,'$.value') IS NOT NULL "
                "AND json_extract(normalized,'$.quality.flags') NOT LIKE '%implausible%'",
                (account_id, spec["metric"], since_ms))
            if not rows and key == "hrv":  # fall back to SDNN when no RMSSD source exists
                spec = {**spec, "metric": "hrv_sdnn", "label": "HRV (SDNN)"}
                SERIES_FALLBACK[key] = spec
                rows = self.db.q(
                    "SELECT normalized FROM biometric_events WHERE account_id=? AND metric='hrv_sdnn' AND status='active' "
                    "AND start_epoch_ms>=? AND json_extract(normalized,'$.value') IS NOT NULL", (account_id, since_ms))
            buckets: dict[str, list[float]] = {}
            for r in rows:
                n = json.loads(r["normalized"])
                if spec["agg"] == "sleep":
                    d = _local_date(n["end_utc"], n.get("tz_offset"))
                    buckets.setdefault(d, []).append(n["value"] / 3600)
                else:
                    buckets.setdefault(n["local_date"], []).append(n["value"])
            daily = {}
            for d, vals in buckets.items():
                v = sum(vals) if spec["agg"] in ("sum", "sleep") else mean(vals)
                daily[d] = round(v, spec["dp"] + 2)
            if daily:
                out[key] = dict(sorted(daily.items()))
        return out

    # -- stage 1: monitor
    def _monitor(self, account_id: str, p: dict, series: dict) -> tuple[dict, str]:
        now = self.clock()
        names = {}
        if self.registry is not None:
            for a in self.registry.adapters.values():
                names[a.adapter_id] = a.display_name
        conns = []
        for c in self.db.q("SELECT connection_id, adapter_id, provider, status, connected_at FROM device_connections "
                           "WHERE account_id=? AND status!='disconnected' ORDER BY connected_at", (account_id,)):
            ev = self.db.one("SELECT COUNT(*) n, MAX(end_epoch_ms) last FROM biometric_events WHERE connection_id=?",
                             (c["connection_id"],))
            health = [r["health"] for r in self.db.q("SELECT health FROM sync_cursors WHERE connection_id=?",
                                                       (c["connection_id"],))]
            last = datetime.fromtimestamp(ev["last"] / 1000, timezone.utc) if ev["last"] else None
            fresh_h = round((now - last).total_seconds() / 3600, 1) if last else None
            worst = next((h for h in ("revoked", "suspected_revoked", "stale", "error", "degraded") if h in health), None)
            state = ("bad" if c["status"] in ("revoked", "error") or worst in ("revoked", "error") else
                     "warn" if c["status"] != "active" or worst or fresh_h is None or fresh_h > p["freshness_warn_hours"]
                     else "ok")
            conns.append({"connection_id": c["connection_id"], "adapter_id": c["adapter_id"],
                          "name": names.get(c["adapter_id"], c["provider"]), "status": c["status"],
                          "readings": ev["n"], "last_reading_at": iso_utc(last) if last else None,
                          "freshness_hours": fresh_h, "stream_health": sorted(set(health)), "state": state})
        since_ms = int((now - timedelta(days=p["window_days"])).timestamp() * 1000)
        metrics = []
        for r in self.db.q(
                "SELECT metric, SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) active, "
                "SUM(CASE WHEN status='superseded' THEN 1 ELSE 0 END) superseded, "
                "SUM(CASE WHEN json_extract(normalized,'$.quality.flags') LIKE '%implausible%' THEN 1 ELSE 0 END) flagged, "
                "COUNT(DISTINCT json_extract(normalized,'$.source.provider')) sources, MAX(end_epoch_ms) last "
                "FROM biometric_events WHERE account_id=? AND start_epoch_ms>=? GROUP BY metric", (account_id, since_ms)):
            key = next((k for k, s in SERIES.items() if s["metric"] == r["metric"]), None)
            days = len(series.get(key, {})) if key else None
            if r["metric"] == "workout":
                days = None
            last = datetime.fromtimestamp(r["last"] / 1000, timezone.utc) if r["last"] else None
            fresh_h = round((now - last).total_seconds() / 3600, 1) if last else None
            coverage = round(days / p["window_days"], 3) if days is not None else None
            state = ("warn" if (fresh_h is not None and fresh_h > p["freshness_warn_hours"])
                     or (coverage is not None and coverage < p["coverage_warn"]) else "ok")
            metrics.append({"metric": r["metric"], "label": METRICS[r["metric"]].description.split(" (")[0],
                            "active": r["active"], "superseded": r["superseded"], "flagged": r["flagged"],
                            "sources": r["sources"], "days_with_data": days, "coverage": coverage,
                            "last_reading_at": iso_utc(last) if last else None, "freshness_hours": fresh_h,
                            "state": state})
        metrics.sort(key=lambda m: m["metric"])
        warn = sum(1 for x in conns + metrics if x["state"] != "ok")
        return ({"connections": conns, "metrics": metrics},
                f"{len(conns)} source(s), {len(metrics)} metric(s), {warn} need a look")

    # -- stage 2: physiology
    def _physiology(self, series: dict, p: dict) -> tuple[dict, str]:
        out = {}
        for key, daily in series.items():
            spec = {**SERIES[key], **SERIES_FALLBACK.get(key, {})}
            dates = list(daily)
            vals = list(daily.values())
            latest_d, latest_v = dates[-1], vals[-1]
            ld = date.fromisoformat(latest_d)
            base = [v for d, v in daily.items()
                    if ld - timedelta(days=p["baseline_days"]) <= date.fromisoformat(d) < ld]
            entry = {"key": key, "metric": spec["metric"], "label": spec["label"], "unit": spec["unit"],
                     "latest": {"date": latest_d, "value": round(latest_v, spec["dp"])}, "days": len(vals),
                     "series": [{"date": d, "value": round(v, spec["dp"])} for d, v in daily.items()],
                     "baseline": None, "z": None, "trend": None}
            if len(base) >= p["min_baseline_days"]:
                m, s_ = mean(base), sd(base)
                entry["baseline"] = {"mean": round(m, spec["dp"] + 1), "sd": round(s_, spec["dp"] + 1), "n": len(base)}
                entry["z"] = round((latest_v - m) / s_, 2) if s_ > 0 else None
            tail = [v for d, v in daily.items() if date.fromisoformat(d) > ld - timedelta(days=p["trend_days"])]
            tr = ols_trend(tail)
            if tr:
                entry["trend"] = {"per_week": round(tr["per_week"], spec["dp"] + 1),
                                  "ci": [round(x, spec["dp"] + 1) for x in tr["ci"]], "n": tr["n"],
                                  "p": round(tr["p"], 4),
                                  "direction": "flat" if tr["ci"][0] <= 0 <= tr["ci"][1]
                                  else ("up" if tr["per_week"] > 0 else "down")}
            out[key] = entry
        flagged = sum(1 for e in out.values() if e["z"] is not None and abs(e["z"]) >= p["z_alert"])
        return out, f"{len(out)} daily series, {flagged} outside ±{p['z_alert']} SD of baseline"

    # -- stage 3: performance
    def _performance(self, account_id: str, series: dict, phys: dict, p: dict) -> tuple[dict, str]:
        today = self.clock().date()
        start = today - timedelta(days=p["window_days"])
        rhr = series.get("resting_hr", {})
        rows = self.db.q("SELECT normalized FROM biometric_events WHERE account_id=? AND metric='workout' AND "
                         "status='active' AND start_epoch_ms>=?",
                         (account_id, int(datetime.combine(start, datetime.min.time(), timezone.utc).timestamp() * 1000)))
        load: dict[str, float] = {}
        workouts, estimated = 0, 0
        for r in rows:
            n = json.loads(r["normalized"])
            d = n["local_date"]
            minutes = n["value"] / 60
            avg_hr = (n.get("components") or {}).get("avg_hr")
            rest = rhr.get(d) or ((phys.get("resting_hr") or {}).get("baseline") or {}).get("mean") or p["hr_rest_fallback"]
            if avg_hr:
                hrr = min(1.0, max(0.0, (avg_hr - rest) / max(1.0, p["hr_max"] - rest)))
            else:
                hrr, estimated = 0.5, estimated + 1
            load[d] = load.get(d, 0.0) + minutes * hrr * 0.64 * math.exp(p["trimp_k"] * hrr)
            workouts += 1
        out: dict = {"workouts": workouts, "estimated_intensity": estimated, "load": None, "acwr": None,
                     "fitness": None, "fatigue": None, "form": None, "readiness": None}
        if load:
            first = min(date.fromisoformat(d) for d in load)
            days = [first + timedelta(days=i) for i in range((today - first).days + 1)]
            daily = [load.get(d.isoformat(), 0.0) for d in days]
            fit = fat = 0.0
            fit_s, fat_s = [], []
            for v in daily:
                fit_s.append(fit)
                fat_s.append(fat)
                fit += (v - fit) / p["fitness_tau"]
                fat += (v - fat) / p["fatigue_tau"]
            acute = daily[-p["acute_days"]:]
            chronic = daily[-p["chronic_days"]:]
            acwr = mean(acute) / mean(chronic) if len(daily) >= p["chronic_days"] and mean(chronic) > 0 else None
            out["load"] = {"series": [{"date": d.isoformat(), "value": round(v, 1)} for d, v in zip(days, daily)],
                           "today": round(daily[-1], 1), "acute_mean": round(mean(acute), 1),
                           "chronic_mean": round(mean(chronic), 1), "history_days": len(daily)}
            out["acwr"] = {"value": round(acwr, 2) if acwr is not None else None,
                           "band": [p["acwr_low"], p["acwr_high"]],
                           "state": None if acwr is None else ("low" if acwr < p["acwr_low"] else
                                                               "high" if acwr > p["acwr_high"] else "in range"),
                           "note": None if acwr is not None else f"needs {p['chronic_days']} days of load history"}
            out["fitness"] = {"value": round(fit, 1), "series": [round(x, 1) for x in fit_s]}
            out["fatigue"] = {"value": round(fat, 1), "series": [round(x, 1) for x in fat_s]}
            out["form"] = {"value": round(fit_s[-1] - fat_s[-1], 1)}
            series["load"] = {d.isoformat(): v for d, v in zip(days, daily)}
        # readiness from today's z-scores
        comps, wsum, acc = [], 0.0, 0.0
        clip = p["readiness_clip"]
        for key, (wk, sign) in READINESS_PARTS.items():
            e = phys.get(key)
            w = p[wk]
            if not e or e["z"] is None or w <= 0:
                comps.append({"key": key, "label": _label(key), "weight": w, "z": None, "contribution": None})
                continue
            zc = max(-clip, min(clip, e["z"] * sign))
            wsum += w
            acc += w * zc
            comps.append({"key": key, "label": _label(key), "weight": w, "z": e["z"], "signed_clipped_z": round(zc, 2),
                          "contribution": None})
        if wsum > 0:
            score = 50 + 50 * acc / (clip * wsum)
            for c in comps:
                if c.get("signed_clipped_z") is not None:
                    c["contribution"] = round(50 * c["weight"] * c["signed_clipped_z"] / (clip * wsum), 1)
            out["readiness"] = {"score": round(score), "components": comps,
                                "band": "below usual" if score < 40 else "above usual" if score > 60 else "usual"}
            # a daily readiness series for the chart (not used in relationship tests: built from their parts)
            rs = []
            for d in sorted(set().union(*[set(series.get(k, {})) for k in READINESS_PARTS])):
                a2, w2 = 0.0, 0.0
                for key, (wk, sign) in READINESS_PARTS.items():
                    daily = series.get(key, {})
                    if d not in daily or p[wk] <= 0:
                        continue
                    dd = date.fromisoformat(d)
                    base = [v for k2, v in daily.items()
                            if dd - timedelta(days=p["baseline_days"]) <= date.fromisoformat(k2) < dd]
                    if len(base) < p["min_baseline_days"] or sd(base) == 0:
                        continue
                    z = (daily[d] - mean(base)) / sd(base)
                    a2 += p[wk] * max(-clip, min(clip, z * sign))
                    w2 += p[wk]
                if w2 > 0:
                    rs.append({"date": d, "value": round(50 + 50 * a2 / (clip * w2))})
            out["readiness"]["series"] = rs
        else:
            out["readiness"] = {"score": None, "components": comps,
                                "note": "needs a baseline for at least one of HRV, resting heart rate or sleep"}
        parts = []
        if out["load"]:
            parts.append(f"{workouts} workout(s)")
            parts.append(f"load ratio {out['acwr']['value']}" if out["acwr"]["value"] is not None else "load ratio pending")
        else:
            parts.append("no workouts with duration")
        parts.append(f"readiness {out['readiness']['score']}" if out["readiness"]["score"] is not None else "readiness pending")
        return out, ", ".join(parts)

    # -- stage 4: relationships
    def _relationships(self, series: dict, perf: dict, p: dict) -> tuple[dict, str]:
        keys = [k for k in series if len(series[k]) >= p["min_pairs"]]
        labels = {k: (SERIES.get(k, {}).get("label") or {"load": "Training load"}.get(k, k)) for k in keys}
        labels.update({k: v["label"] for k, v in SERIES_FALLBACK.items() if k in labels})
        tests = []
        for i, a in enumerate(keys):
            for b in keys:
                if a == b:
                    continue
                for lag in (0, 1):
                    if lag == 0 and b < a:
                        continue  # same-day pairs are symmetric
                    xa, xb = series[a], series[b]
                    xs, ys = [], []
                    for d, v in xa.items():
                        d2 = (date.fromisoformat(d) + timedelta(days=lag)).isoformat()
                        if d2 in xb:
                            xs.append(v)
                            ys.append(xb[d2])
                    if len(xs) < p["min_pairs"]:
                        continue
                    r = spearman(xs, ys)
                    if r is None:
                        continue
                    tests.append({"a": a, "b": b, "lag": lag, "a_label": labels[a], "b_label": labels[b], **r,
                                  "points": [[round(x, 3), round(y, 3)] for x, y in zip(xs, ys)]})
        qs = bh([t["p"] for t in tests]) if tests else []
        for t, q in zip(tests, qs):
            t["q"] = q
            t["kept"] = q <= p["fdr_q"]
            t["strength"] = ("strong" if abs(t["rho"]) >= 0.5 else "moderate" if abs(t["rho"]) >= 0.3 else "weak")
            for k in ("rho", "p", "q"):
                t[k] = round(t[k], 4)
            t["ci"] = [round(x, 3) for x in t["ci"]]
        tests.sort(key=lambda t: (not t["kept"], t["q"], -abs(t["rho"])))
        kept = sum(1 for t in tests if t["kept"])
        skipped = [k for k in series if k not in keys]
        return ({"tested": len(tests), "kept": kept, "pairs": tests, "series": keys, "too_short": skipped},
                f"{len(tests)} pair(s) tested, {kept} kept at q ≤ {p['fdr_q']}")

    # -- the interconnection graph
    def _graph(self, account_id, mon, phys, perf, rel) -> dict:
        nodes, edges = [], []
        for c in mon.get("connections", []):
            nodes.append({"id": f"src:{c['connection_id']}", "kind": "source", "label": c["name"], "state": c["state"],
                          "value": c["readings"], "unit": "readings"})
        metric_node = {}
        for key, e in phys.items():
            nid = f"m:{key}"
            metric_node[e["metric"]] = nid
            nodes.append({"id": nid, "kind": "metric", "label": e["label"], "value": e["latest"]["value"],
                          "unit": e["unit"], "z": e["z"], "state": "warn" if e["z"] is not None and abs(e["z"]) >= 1.5 else "ok"})
        if perf.get("workouts"):
            metric_node["workout"] = "m:workout"
            nodes.append({"id": "m:workout", "kind": "metric", "label": "Workouts", "value": perf["workouts"],
                          "unit": "sessions", "state": "ok"})
        for c in mon.get("connections", []):
            for r in self.db.q("SELECT metric, COUNT(*) n FROM biometric_events WHERE connection_id=? AND status='active' "
                               "GROUP BY metric", (c["connection_id"],)):
                if r["metric"] in metric_node:
                    edges.append({"from": f"src:{c['connection_id']}", "to": metric_node[r["metric"]], "kind": "feeds",
                                  "label": f"{r['n']} readings", "weight": r["n"]})
        if perf.get("load"):
            nodes.append({"id": "d:load", "kind": "derived", "label": "Training load", "value": perf["load"]["today"],
                          "unit": "TRIMP", "state": "ok"})
            edges.append({"from": "m:workout", "to": "d:load", "kind": "formula", "label": "TRIMP"})
            if "m:resting_hr" in [n["id"] for n in nodes]:
                edges.append({"from": "m:resting_hr", "to": "d:load", "kind": "formula", "label": "HR reserve"})
            for nid, lab, key in (("d:acwr", "Load ratio", "acwr"), ("d:fitness", "Fitness", "fitness"),
                                  ("d:fatigue", "Fatigue", "fatigue")):
                v = (perf.get(key) or {}).get("value")
                st = "warn" if key == "acwr" and (perf["acwr"] or {}).get("state") in ("low", "high") else "ok"
                nodes.append({"id": nid, "kind": "derived", "label": lab, "value": v, "unit": "", "state": st})
                edges.append({"from": "d:load", "to": nid, "kind": "formula", "label": FORMULAS[key].split(" =")[0]})
            nodes.append({"id": "d:form", "kind": "derived", "label": "Form", "value": perf["form"]["value"], "unit": "",
                          "state": "ok"})
            edges += [{"from": "d:fitness", "to": "d:form", "kind": "formula", "label": "fitness − fatigue"},
                      {"from": "d:fatigue", "to": "d:form", "kind": "formula", "label": "fitness − fatigue"}]
        rd = perf.get("readiness") or {}
        if rd.get("score") is not None:
            nodes.append({"id": "d:readiness", "kind": "derived", "label": "Readiness", "value": rd["score"], "unit": "/100",
                          "state": "warn" if rd["band"] != "usual" else "ok"})
            for c in rd["components"]:
                if c.get("contribution") is not None:
                    edges.append({"from": f"m:{c['key']}", "to": "d:readiness", "kind": "formula",
                                  "label": f"w {c['weight']}", "weight": c["contribution"]})
        ids = {n["id"] for n in nodes}
        for t in rel.get("pairs", []):
            if not t["kept"]:
                continue
            a = "d:load" if t["a"] == "load" else f"m:{t['a']}"
            b = "d:load" if t["b"] == "load" else f"m:{t['b']}"
            if a in ids and b in ids:
                edges.append({"from": a, "to": b, "kind": "correlation", "lag": t["lag"], "rho": t["rho"], "q": t["q"],
                              "n": t["n"], "label": f"ρ {t['rho']:+.2f}{' next day' if t['lag'] else ''}"})
        return {"nodes": nodes, "edges": edges}

    # -- stage 5: insights
    def _insights(self, mon, phys, perf, rel, p) -> tuple[list, str]:
        out = []

        def fmt(e, v):
            return f"{v:.{SERIES.get(e['key'], {}).get('dp', 1)}f}"
        for c in mon.get("connections", []):
            if c["state"] != "ok":
                why = (f"no reading for {c['freshness_hours']} h" if c["freshness_hours"] and c["freshness_hours"] > p["freshness_warn_hours"]
                       else "no readings yet" if not c["readings"] else f"status {c['status']}")
                out.append({"level": "watch", "stage": "monitor", "refs": [f"src:{c['connection_id']}"],
                            "text": f"{c['name']}: {why}. Run a sync or check the connection."})
        rd = perf.get("readiness") or {}
        if rd.get("score") is not None:
            parts = [f"{c['label'].lower()} {c['z']:+.1f} SD" for c in rd["components"] if c.get("z") is not None]
            out.append({"level": "info" if rd["band"] == "usual" else "watch", "stage": "performance",
                        "refs": ["d:readiness"],
                        "text": f"Readiness {rd['score']} of 100, {rd['band']} for you ({', '.join(parts)})."})
        for key, e in phys.items():
            if e["z"] is not None and abs(e["z"]) >= p["z_alert"]:
                b = e["baseline"]
                out.append({"level": "watch", "stage": "physiology", "refs": [f"m:{key}"],
                            "text": f"{e['label']} {fmt(e, e['latest']['value'])} {e['unit']} on {e['latest']['date']} is "
                                    f"{abs(e['z']):.1f} SD {'above' if e['z'] > 0 else 'below'} your {b['n']}-day baseline "
                                    f"({fmt(e, b['mean'])} ± {fmt(e, b['sd'])})."})
            tr = e.get("trend")
            if tr and tr["direction"] != "flat":
                out.append({"level": "info", "stage": "physiology", "refs": [f"m:{key}"],
                            "text": f"{e['label']} has moved {tr['direction']} about {abs(tr['per_week']):.{SERIES.get(key, {}).get('dp', 1)}f} "
                                    f"{e['unit']} a week over {tr['n']} days (95% CI {tr['ci'][0]} to {tr['ci'][1]})."})
        acwr = perf.get("acwr") or {}
        if acwr.get("value") is not None and acwr["state"] != "in range":
            out.append({"level": "watch", "stage": "performance", "refs": ["d:acwr"],
                        "text": f"Load ratio {acwr['value']} is {acwr['state']} against your range "
                                f"{acwr['band'][0]} to {acwr['band'][1]} ({p['acute_days']}-day vs {p['chronic_days']}-day load)."})
        for t in [t for t in rel.get("pairs", []) if t["kept"]][:4]:
            when = "the next day" if t["lag"] else "on the same day"
            out.append({"level": "info", "stage": "relationships",
                        "refs": ["d:load" if t["a"] == "load" else f"m:{t['a']}", "d:load" if t["b"] == "load" else f"m:{t['b']}"],
                        "text": f"Days with {_more(t['a'], t['a_label'], 1)} tended to come with "
                                f"{_more(t['b'], t['b_label'], t['rho'])} {when} (ρ {t['rho']:+.2f}, 95% CI "
                                f"{t['ci'][0]:+.2f} to {t['ci'][1]:+.2f}, {t['n']} days, q {'<0.001' if t['q'] < 0.001 else format(t['q'], '.3f')})."})
        if not rel.get("kept") and rel.get("tested"):
            out.append({"level": "info", "stage": "relationships", "refs": [],
                        "text": f"No relationship passed the false discovery check across {rel['tested']} tested pairs."})
        order = {"alert": 0, "watch": 1, "info": 2}
        out.sort(key=lambda x: order[x["level"]])
        return out, f"{len(out)} statement(s)"


SERIES_FALLBACK: dict[str, dict] = {}


def _label(key: str) -> str:
    """The series' label for this run: 'HRV (SDNN)' when RMSSD was missing and SDNN stood in."""
    return SERIES_FALLBACK.get(key, SERIES[key])["label"]
_AMOUNTS = {"sleep", "steps", "load"}


def _noun(label: str) -> str:
    return label if len(label) > 1 and label[1].isupper() else label[0].lower() + label[1:]


def _more(key: str, label: str, sign: float) -> str:
    word = ("more" if sign > 0 else "less") if key in _AMOUNTS else ("higher" if sign > 0 else "lower")
    return f"{word} {_noun(label)}"
