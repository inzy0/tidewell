"""Deterministic cross-source deduplication.

Rule (a pure function of the set of stored records, so arrival order never matters):
    a record r is superseded  <=>  there is a record s from a DIFFERENT source_key,
    same account/metric/kind, that matches r in time and ranks strictly better.

    match (sample):                |start_r - start_s| <= metric tolerance
    match (interval/session/day):  overlap >= 50% of the shorter span
    rank (lower is better):        (source_rank, -confidence, source_key, event_id)

Same-source records are never deduplicated against each other (two HR samples
from the same strap 10 s apart are both real). Exact re-deliveries are handled
earlier by the deterministic event_id upsert.
"""
from __future__ import annotations

from .db import Database
from .units import METRICS

# Lower = more trusted. Direct device data is closest to the sensor; an OS aggregator
# is usually a copy of the same device data written by a companion app.
DEFAULT_BRIDGE_RANK = {"direct_device": 10, "cloud_oauth": 20, "os_aggregator": 30}
METHOD_PENALTY = {"measured": 0, "provider_computed": 2, "derived": 4, "user_entered": 8}
FILE_PROVIDER_PENALTY = 5   # file imports rank below a live direct connection

# Per-metric overrides: e.g. sleep staging from the vendor cloud (ring/watch algorithm)
# beats an OS copy, and also beats our own BLE-derived nothing (BLE has no sleep).
METRIC_BRIDGE_RANK: dict[str, dict[str, int]] = {
    "sleep": {"cloud_oauth": 10, "os_aggregator": 20, "direct_device": 30},
    "workout": {"cloud_oauth": 10, "direct_device": 15, "os_aggregator": 20},
}


def source_rank(metric: str, bridge: str, provider: str, method: str) -> int:
    table = METRIC_BRIDGE_RANK.get(metric, DEFAULT_BRIDGE_RANK)
    r = table.get(bridge, 50) + METHOD_PENALTY.get(method, 8)
    if provider.startswith("file"):
        r += FILE_PROVIDER_PENALTY
    return r


def _key(r):
    return (r["source_rank"], -r["confidence"], r["source_key"], r["event_id"])


def _matches(a, b, kind: str, tol_ms: int) -> bool:
    if kind == "sample":
        return abs(a["start_epoch_ms"] - b["start_epoch_ms"]) <= tol_ms
    ov = min(a["end_epoch_ms"], b["end_epoch_ms"]) - max(a["start_epoch_ms"], b["start_epoch_ms"])
    da = a["end_epoch_ms"] - a["start_epoch_ms"]
    db_ = b["end_epoch_ms"] - b["start_epoch_ms"]
    shorter = min(da, db_)
    if shorter <= 0:
        return abs(a["start_epoch_ms"] - b["start_epoch_ms"]) <= 1000
    return ov > 0 and ov >= 0.5 * shorter


def resolve(db: Database, account_id: str, metric: str, kind: str, lo_ms: int, hi_ms: int) -> dict:
    """Recompute status for every record that could be affected by data in [lo_ms, hi_ms]."""
    tol = METRICS[metric].tolerance_s * 1000
    cols = "event_id, source_key, source_rank, confidence, start_epoch_ms, end_epoch_ms, status, superseded_by"
    affected = db.q(
        f"SELECT {cols} FROM biometric_events WHERE account_id=? AND metric=? AND kind=? "
        "AND end_epoch_ms >= ? AND start_epoch_ms <= ?",
        (account_id, metric, kind, lo_ms - tol, hi_ms + tol))
    if not affected:
        return {"checked": 0, "superseded": 0}
    a_lo = min(r["start_epoch_ms"] for r in affected) - tol
    a_hi = max(r["end_epoch_ms"] for r in affected) + tol
    deciders = db.q(
        f"SELECT {cols} FROM biometric_events WHERE account_id=? AND metric=? AND kind=? "
        "AND end_epoch_ms >= ? AND start_epoch_ms <= ?",
        (account_id, metric, kind, a_lo, a_hi))
    deciders = sorted(deciders, key=lambda r: r["start_epoch_ms"])
    updates = []
    n_sup = 0
    for r in affected:
        best = None
        rk = _key(r)
        for s in deciders:
            if s["source_key"] == r["source_key"] or s["event_id"] == r["event_id"]:
                continue
            if _key(s) < rk and _matches(r, s, kind, tol):
                if best is None or _key(s) < _key(best):
                    best = s
        new_status = "superseded" if best else "active"
        new_by = best["event_id"] if best else None
        n_sup += best is not None
        if new_status != r["status"] or new_by != r["superseded_by"]:
            updates.append((new_status, new_by, r["event_id"]))
    if updates:
        with db.tx() as c:
            c.executemany("UPDATE biometric_events SET status=?, superseded_by=? WHERE event_id=?", updates)
    return {"checked": len(affected), "superseded": n_sup, "changed": len(updates)}
