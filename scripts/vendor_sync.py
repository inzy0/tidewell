"""Vendor sync with a contract check and automatic rollback.

    python scripts/vendor_sync.py --check      verify the vendored Open Wearables still matches what Tier 1 calls
    python scripts/vendor_sync.py --clone      clone any missing vendored repo at its pinned commit
    python scripts/vendor_sync.py --update     fetch upstream heads; keep a new commit only if the contract
                                               check AND the test suite pass, else roll back to the pin

The contract is everything tier1/adapters/open_wearables.py depends on: routes, query
parameter names, the API-key header, enum values (SeriesType, ProviderName,
ConnectionStatus), response fields, and that every mapped series' unit converts to the
canonical unit. A drift is reported by name, so the fix is obvious.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LOCK = ROOT / "vendor.lock.json"
VENDOR = ROOT / "vendor"

from tier1.adapters.open_wearables import PROVIDERS, SERIES_TO_METRIC  # noqa: E402
from tier1.units import UNIT_ALIASES, METRICS  # noqa: E402


def _read(rel: str) -> str:
    return (VENDOR / "open-wearables" / "backend" / "app" / rel).read_text(encoding="utf-8")


def _enum_values(src: str, cls: str) -> set[str]:
    m = re.search(rf"class {cls}\([^)]*\):(.*?)(?=\nclass |\n[A-Za-z_]+\s*[:=]|\Z)", src, re.S)
    if not m:
        return set()
    return set(re.findall(r'^\s+[A-Za-z_0-9]+\s*=\s*"([^"]+)"', m.group(1), re.M))


def _class_fields(src: str, cls: str) -> set[str]:
    m = re.search(rf"class {cls}\([^)]*\):(.*?)(?=\nclass |\Z)", src, re.S)
    return set(re.findall(r"^    ([a-z_][a-z0-9_]*)\s*:", m.group(1), re.M)) if m else set()


def contract_check() -> list[str]:
    problems: list[str] = []
    try:
        routes = {p.name: p.read_text(encoding="utf-8") for p in (VENDOR / "open-wearables/backend/app/api/routes/v1").glob("*.py")}
        series = _read("schemas/enums/series_types.py")
        provider = _read("schemas/enums/provider.py")
        status = _read("schemas/auth/connection_status.py")
        samples = _read("schemas/responses/activity/data_point_responses.py")
        events = _read("schemas/responses/activity/events.py")
        pagination = _read("schemas/utils/pagination.py")
        summaries = _read("schemas/responses/activity/summaries.py")
        auth = _read("services/api_key_service.py")
        v1 = routes.get("__init__.py", "")
    except FileNotFoundError as e:
        return [f"vendored file missing: {e.filename}"]

    def need_route(file, pattern, what):
        if not re.search(pattern, routes.get(file, "")):
            problems.append(f"route changed or removed: {what} ({file})")

    need_route("users.py", r'@router\.post\("/users"', "POST /users")
    need_route("timeseries.py", r'@router\.get\("/users/\{user_id\}/timeseries"', "GET /users/{id}/timeseries")
    need_route("events.py", r'@router\.get\("/users/\{user_id\}/events/sleep"', "GET /users/{id}/events/sleep")
    need_route("events.py", r'@router\.get\("/users/\{user_id\}/events/workouts"', "GET /users/{id}/events/workouts")
    need_route("connections.py", r'@router\.get\("/users/\{user_id\}/connections"', "GET /users/{id}/connections")
    need_route("connections.py", r'@router\.delete\("/users/\{user_id\}/connections/\{provider\}"', "DELETE connection")
    need_route("oauth.py", r'"/\{provider\}/authorize"', "GET /oauth/{provider}/authorize")
    if 'prefix="/oauth"' not in v1:
        problems.append("oauth router prefix is no longer /oauth")
    for name in ("start_time", "end_time", "types", "resolution", "cursor", "limit", "provider", "source_selection"):
        if not re.search(rf"\b{name}\b", routes.get("timeseries.py", "")):
            problems.append(f"timeseries query parameter missing: {name}")
    for name in ("start_date", "end_date", "cursor", "limit", "provider"):
        if not re.search(rf"\b{name}\b", routes.get("events.py", "")):
            problems.append(f"events query parameter missing: {name}")
    if 'alias="X-Open-Wearables-API-Key"' not in auth:
        problems.append("API key header is no longer X-Open-Wearables-API-Key")

    series_values = _enum_values(series, "SeriesType")
    for s in SERIES_TO_METRIC:
        if s not in series_values:
            problems.append(f"SeriesType value removed: {s}")
    units = dict(re.findall(r'\(\d+,\s*SeriesType\.([a-z0-9_]+),\s*"([^"]+)"\)', series))
    for s, metric in SERIES_TO_METRIC.items():
        u = units.get(s)
        alias = UNIT_ALIASES.get((u or "").lower())
        if u is None:
            problems.append(f"no unit defined upstream for {s}")
        elif alias is None or alias[0] != METRICS[metric].unit:
            problems.append(f"unit for {s} is now {u!r}, which does not convert to {METRICS[metric].unit}")
    prov = _enum_values(provider, "ProviderName")
    for p in PROVIDERS:
        if p not in prov:
            problems.append(f"ProviderName value removed: {p}")
    st = _enum_values(status, "ConnectionStatus")
    for v in ("active", "revoked", "expired"):
        if v not in st:
            problems.append(f"ConnectionStatus value removed: {v}")
    for cls, src, fields in (
        ("TimeSeriesSample", samples, {"timestamp", "zone_offset", "type", "value", "unit", "source", "is_daily_total",
                                       "window_seconds"}),
        ("SleepSession", events, {"id", "start_time", "end_time", "zone_offset", "source", "sleep_duration_seconds",
                                  "time_in_bed_seconds", "efficiency_percent", "stages", "is_nap"}),
        ("Workout", events, {"id", "type", "name", "start_time", "end_time", "zone_offset", "duration_seconds", "source",
                             "calories_kcal", "distance_meters", "avg_heart_rate_bpm", "max_heart_rate_bpm"}),
        ("Pagination", pagination, {"next_cursor", "has_more"}),
        ("SleepStagesSummary", summaries, {"awake_minutes", "light_minutes", "deep_minutes", "rem_minutes"}),
    ):
        have = _class_fields(src, cls)
        for f in sorted(fields - have):
            problems.append(f"{cls}.{f} removed or renamed")
    return problems


def git(repo: Path, *args, check=True) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def run_tests() -> bool:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", str(ROOT / "tests")], cwd=ROOT, capture_output=True, text=True)
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-500:])
    return r.returncode == 0


def clone_missing(lock: dict):
    for name, info in lock["repos"].items():
        repo = VENDOR / name
        if repo.exists():
            continue
        VENDOR.mkdir(exist_ok=True)
        subprocess.run(["git", "clone", "--filter=blob:none", "--no-checkout", info["url"], str(repo)], check=True)
        git(repo, "checkout", "--detach", info["commit"])
        print(f"cloned {name} at {info['commit'][:10]}")


def update(lock: dict) -> int:
    changed = False
    rc = 0
    for name, info in lock["repos"].items():
        repo = VENDOR / name
        old = git(repo, "rev-parse", "HEAD")
        try:
            git(repo, "fetch", "--depth", "1", "origin", "HEAD")
        except RuntimeError as e:
            print(f"{name}: fetch failed, staying on {old[:10]} ({e})")
            continue
        new = git(repo, "rev-parse", "FETCH_HEAD")
        if new == old:
            print(f"{name}: up to date ({old[:10]})")
            continue
        git(repo, "checkout", "--detach", "-q", new)
        ok = True
        if info.get("contract"):
            problems = contract_check()
            if problems:
                ok = False
                print(f"{name}: upstream {new[:10]} breaks the contract:")
                for p in problems:
                    print("   -", p)
            elif not run_tests():
                ok = False
                print(f"{name}: tests fail against {new[:10]}")
        if ok:
            info["commit"] = new
            changed = True
            print(f"{name}: updated {old[:10]} -> {new[:10]}")
        else:
            git(repo, "checkout", "--detach", "-q", old)
            print(f"{name}: rolled back to {old[:10]}; adapter needs updating before this upstream version is used")
            rc = 1
    if changed:
        LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return rc


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--clone", action="store_true")
    g.add_argument("--update", action="store_true")
    a = ap.parse_args()
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if a.clone:
        clone_missing(lock)
        return 0
    if a.check:
        problems = contract_check()
        for name, info in lock["repos"].items():
            repo = VENDOR / name
            if repo.exists():
                head = git(repo, "rev-parse", "HEAD")
                if head != info["commit"]:
                    problems.append(f"{name} is at {head[:10]}, lock says {info['commit'][:10]}")
            else:
                problems.append(f"{name} not cloned (run --clone)")
        if problems:
            print("contract check FAILED:")
            for p in problems:
                print("  -", p)
            return 1
        print(f"contract check passed: {len(SERIES_TO_METRIC)} series types, {len(PROVIDERS)} providers, routes, "
              f"fields and units match the vendored Open Wearables")
        return 0
    return update(lock)


if __name__ == "__main__":
    sys.exit(main())
