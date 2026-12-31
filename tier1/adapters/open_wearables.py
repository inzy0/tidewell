"""Bridge 2: vendor cloud OAuth through a self-hosted Open Wearables instance (MIT,
github.com/the-momentum/open-wearables, vendored under vendor/open-wearables).

Open Wearables owns the per-vendor OAuth, webhooks and backfill for Garmin, Oura,
Whoop, Polar, Suunto, Fitbit, Withings, Ultrahuman, Strava, Google Health, and the
mobile-SDK sources (Apple, Samsung, Health Connect). Tier 1 talks to its REST API:

    POST   /api/v1/users                                   create user (NO PII sent: empty body)
    GET    /api/v1/oauth/{provider}/authorize?user_id=     authorization URL for the vendor sign-in
    GET    /api/v1/users/{id}/connections                  status active | revoked | expired
    GET    /api/v1/users/{id}/timeseries                   samples, cursor-paginated
    GET    /api/v1/users/{id}/events/sleep                 sleep sessions
    GET    /api/v1/users/{id}/events/workouts              workouts
    DELETE /api/v1/users/{id}/connections/{provider}       disconnect

The endpoints and enum values used here are checked against the vendored source by
scripts/vendor_sync.py (contract check) before any upstream update is accepted.
"""
from __future__ import annotations

import json
from datetime import timedelta

import httpx

from ..canonical import CanonicalRecord, Quality, Source
from ..timeutil import parse_dt, parse_offset
from ..units import to_canonical
from .base import (AdapterContext, AdapterError, AuthRevokedError, Capabilities, ConnectResult, DeviceAdapter,
                   PermissionReport, RawItem, SyncPage, SyncWindow, TransientError)

API = "/api/v1"
HEADER = "X-Open-Wearables-API-Key"

# Open Wearables SeriesType value -> canonical metric
SERIES_TO_METRIC = {
    "heart_rate": "heart_rate",
    "resting_heart_rate": "resting_hr",
    "heart_rate_variability_rmssd": "hrv_rmssd",
    "heart_rate_variability_sdnn": "hrv_sdnn",
    "oxygen_saturation": "spo2",
    "blood_glucose": "glucose",
    "blood_pressure_systolic": "bp_systolic",
    "blood_pressure_diastolic": "bp_diastolic",
    "respiratory_rate": "respiratory_rate",
    "body_temperature": "body_temperature",
    "weight": "body_mass",
    "steps": "steps",
    "active_energy": "active_energy",
    "distance_walking_running": "distance",
}
METRIC_TO_SERIES = {v: k for k, v in SERIES_TO_METRIC.items()}
INTERVAL_METRICS = {"steps", "active_energy", "distance"}
TIMESERIES_METRICS = frozenset(SERIES_TO_METRIC.values())

# provider -> (bridge, display name, metrics it can deliver, max history days or None).
# History limits are taken live from Open Wearables' connection info (max_historical_days).
PROVIDERS = {
    "garmin": ("cloud_oauth", "Garmin", None, None),
    "oura": ("cloud_oauth", "Oura", None, None),
    "whoop": ("cloud_oauth", "WHOOP", None, None),
    "polar": ("cloud_oauth", "Polar", None, None),
    "suunto": ("cloud_oauth", "Suunto", None, None),
    "fitbit": ("cloud_oauth", "Fitbit", None, None),
    "withings": ("cloud_oauth", "Withings", None, None),
    "ultrahuman": ("cloud_oauth", "Ultrahuman", None, None),
    "strava": ("cloud_oauth", "Strava", frozenset({"workout"}), None),
    "google_health": ("cloud_oauth", "Google Health API", None, None),
    # mobile-SDK sources: the phone runs the Open Wearables SDK, which uploads to the same instance
    "apple": ("os_aggregator", "Apple Health via Open Wearables SDK", None, None),
    "health_connect": ("os_aggregator", "Health Connect via Open Wearables SDK", None, None),
    "samsung": ("os_aggregator", "Samsung Health via Open Wearables SDK", None, None),
}
SDK_PROVIDERS = {"apple", "health_connect", "samsung"}

# When Open Wearables isn't running (or isn't set up), each provider still has a way in that needs nothing else running.
# First entry = what pairing switches to automatically; the rest are offered as buttons. "help" says how to get the data out.
FALLBACKS = {
    "apple": (["os:healthkit", "file:import"], "On the iPhone: Health app, your picture, Export All Health Data. Send the export.zip from the phone (scan the code) or upload it here."),
    "health_connect": (["os:health_connect", "file:import"], "Link the phone with the code, or upload a CSV, FIT or TCX file from any app that writes to Health Connect."),
    "samsung": (["os:health_connect", "file:import"], "Samsung Health shares into Health Connect. Link the phone with the code, or upload an exported CSV, FIT or TCX file."),
    "garmin": (["file:import", "ble:heart_rate"], "Garmin Connect (web): open an activity, the gear icon, Export Original (FIT) or Export to TCX, then upload it. For live heart rate, turn on Broadcast Heart Rate on the watch and use Bluetooth."),
    "polar": (["file:import", "ble:heart_rate"], "Polar Flow (web): open a training session, Export session, choose TCX or the original file, then upload it. Polar straps and watches can also send live heart rate over Bluetooth."),
    "suunto": (["file:import", "ble:heart_rate"], "Suunto app: open a workout, the menu, Export as FIT, then upload it. Many Suunto watches can also broadcast heart rate over Bluetooth."),
    "whoop": (["ble:heart_rate", "file:import"], "WHOOP app: turn on Broadcast Heart Rate to stream it over Bluetooth, or export your data from the app and upload a CSV with time and value columns."),
    "fitbit": (["os:health_connect", "file:import"], "Fitbit shares into Health Connect (Android) and supports Google Takeout. Link the phone with the code, or upload a CSV, FIT or TCX export."),
    "oura": (["os:healthkit", "os:health_connect", "file:import"], "The Oura app writes to Apple Health and Health Connect. Link the phone with the code, or upload a CSV export."),
    "withings": (["os:healthkit", "os:health_connect", "file:import"], "Withings Health Mate writes to Apple Health and Health Connect. Link the phone with the code, or upload a CSV export."),
    "ultrahuman": (["os:healthkit", "os:health_connect", "file:import"], "The Ultrahuman app writes to Apple Health and Health Connect. Link the phone with the code, or upload a CSV export."),
    "strava": (["file:import"], "Strava: open an activity, the ... menu, Export Original (FIT, TCX or GPX), then upload it."),
    "google_health": (["os:health_connect", "file:import"], "Link the phone with the code (Health Connect), or upload a CSV, FIT or TCX export."),
}
PAGE_LIMIT = 500


class OpenWearablesClient:
    def __init__(self, base_url: str, api_key: str, transport: httpx.BaseTransport | None = None, timeout=20.0):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), headers={HEADER: api_key}, timeout=timeout,
                                 transport=transport)

    def _req(self, method: str, path: str, **kw):
        try:
            r = self.http.request(method, API + path, **kw)
        except httpx.TransportError as e:
            raise TransientError(f"Open Wearables isn't answering at {self.http.base_url}. Start it "
                                 "(docker compose up -d in vendor/open-wearables), then try again.") from e
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("Retry-After")
            raise TransientError(f"open-wearables {r.status_code}", float(ra) if ra and ra.isdigit() else None)
        if r.status_code in (401, 403):
            raise AdapterError(f"open-wearables rejected the API key ({r.status_code}); check OW_API_KEY")
        if r.status_code == 404:
            raise AuthRevokedError(f"open-wearables resource not found: {path}")
        if r.status_code >= 400:
            raise AdapterError(f"open-wearables {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def alive(self) -> bool:
        """True when anything answers at the base URL (any HTTP status): a refused connection or timeout means it isn't running."""
        try:
            self.http.get("/", timeout=1.5)
            return True
        except httpx.HTTPError:
            return False

    def create_user(self) -> str:
        # Deliberately no first_name/last_name/email: PII stays in the Tier 1 vault.
        return self._req("POST", "/users", json={})["id"]

    def authorize_url(self, provider: str, user_id: str, redirect_uri: str | None) -> str:
        params = {"user_id": user_id}
        if redirect_uri:
            params["redirect_uri"] = redirect_uri
        return self._req("GET", f"/oauth/{provider}/authorize", params=params)["authorization_url"]

    def connections(self, user_id: str) -> list[dict]:
        return self._req("GET", f"/users/{user_id}/connections") or []

    def delete_connection(self, user_id: str, provider: str):
        self._req("DELETE", f"/users/{user_id}/connections/{provider}")

    def page(self, path: str, params: dict) -> dict:
        return self._req("GET", path, params=params)


class OpenWearablesAdapter(DeviceAdapter):
    def __init__(self, provider: str, client_factory):
        if provider not in PROVIDERS:
            raise ValueError(provider)
        bridge, name, metrics, max_days = PROVIDERS[provider]
        self.provider = provider
        self.bridge = bridge
        self.adapter_id = f"open_wearables:{provider}"
        self.display_name = name
        self.capabilities = Capabilities(
            metrics=metrics or (TIMESERIES_METRICS | {"sleep", "workout"}),
            auth="os_permission" if provider in SDK_PROVIDERS else "oauth",
            max_history_days=max_days)
        self._client_factory = client_factory

    @property
    def client(self) -> OpenWearablesClient:
        return self._client_factory()

    # --------------------------------------------------------------- connect
    def connect(self, ctx, params):
        uid = ctx.secrets.get("ow_user_id") or params.get("ow_user_id") or self.client.create_user()
        secrets = {"ow_user_id": uid}
        if self.provider in SDK_PROVIDERS:
            return ConnectResult(status="pending", secrets=secrets,
                                 message="Sign the phone's Open Wearables SDK in with this user id; data appears "
                                         "after its first upload.",
                                 permission_meta={"ow_user_id_hint": uid[:8]})
        url = self.client.authorize_url(self.provider, uid, params.get("redirect_uri"))
        return ConnectResult(status="pending", secrets=secrets, authorization_url=url,
                             message=f"Open the link to sign in to {self.display_name}.")

    def check_permissions(self, ctx):
        uid = ctx.secrets.get("ow_user_id")
        if not uid:
            return PermissionReport(provider_status="not_connected")
        conns = [c for c in self.client.connections(uid) if c.get("provider") == self.provider]
        if not conns:
            return PermissionReport(provider_status="not_connected")
        c = conns[0]
        status = c.get("status")
        rep = PermissionReport(unknown=set(self.capabilities.metrics), provider_status=status,
                               meta={"scope": c.get("scope"), "last_synced_at": c.get("last_synced_at"),
                                     "max_historical_days": c.get("max_historical_days")})
        if status in ("revoked", "expired"):
            rep.denied, rep.unknown = set(self.capabilities.metrics), set()
        return rep

    def earliest_backfill(self, ctx, requested):
        days = ctx.permission_meta.get("max_historical_days") or self.capabilities.max_history_days
        return requested if days is None else max(requested, ctx.now - timedelta(days=int(days)))

    # --------------------------------------------------------------- sync
    def streams(self, metrics):
        out = []
        if metrics & TIMESERIES_METRICS & self.capabilities.metrics:
            out.append("timeseries")
        if "sleep" in metrics and "sleep" in self.capabilities.metrics:
            out.append("sleep")
        if "workout" in metrics and "workout" in self.capabilities.metrics:
            out.append("workouts")
        return out

    def stream_metrics(self, stream):
        return {"timeseries": set(TIMESERIES_METRICS), "sleep": {"sleep"}, "workouts": {"workout"}}[stream]

    def sync(self, ctx: AdapterContext, stream: str, cursor: str | None, window: SyncWindow) -> SyncPage:
        uid = ctx.secrets.get("ow_user_id")
        if not uid:
            raise AuthRevokedError("connection has no Open Wearables user")
        s, e = window.start.strftime("%Y-%m-%dT%H:%M:%SZ"), window.end.strftime("%Y-%m-%dT%H:%M:%SZ")
        if stream == "timeseries":
            types = sorted(METRIC_TO_SERIES[m] for m in ctx.allowed_metrics if m in METRIC_TO_SERIES)
            if not types:
                return SyncPage([], None, False)
            params = {"start_time": s, "end_time": e, "types": types, "resolution": "raw",
                      "source_selection": "all", "provider": self.provider, "limit": PAGE_LIMIT}
            path = f"/users/{uid}/timeseries"
        else:
            params = {"start_date": s, "end_date": e, "provider": self.provider, "limit": PAGE_LIMIT}
            path = f"/users/{uid}/events/" + ("sleep" if stream == "sleep" else "workouts")
        if cursor:
            params["cursor"] = cursor
        body = self.client.page(path, params)
        pag = body.get("pagination") or {}
        items = [RawItem(stream, d) for d in body.get("data", [])]
        return SyncPage(items, pag.get("next_cursor"), bool(pag.get("has_more")))

    # --------------------------------------------------------------- normalize
    def _source(self, src: dict | None, ctx: AdapterContext) -> Source:
        src = src or {}
        dev_id = src.get("device_id")
        return Source(bridge=self.bridge, provider=f"open_wearables:{src.get('provider') or self.provider}",
                      device_model=src.get("device"), device_type=src.get("device_type"), app=src.get("source"),
                      device_id=ctx.pseudonymize(dev_id) if (dev_id and ctx.pseudonymize) else None)

    def normalize(self, item: RawItem, ctx: AdapterContext):
        p = item.payload
        if item.stream == "timeseries":
            metric = SERIES_TO_METRIC.get(p.get("type"))
            if metric is None:
                return []
            tz = parse_offset(p.get("zone_offset"))
            t0 = parse_dt(p["timestamp"], tz)
            value, unit = float(p["value"]), p["unit"]
            q = Quality(confidence=0.85, method="measured")
            if metric == "spo2" and unit in ("percent", "%") and value <= 1.0:
                unit = "fraction"
                q.flags.append("fraction_to_percent")
            if p.get("is_daily_total"):
                kind, t1 = "daily_total", t0 + timedelta(days=1)
                q.method = "provider_computed"
            elif metric in INTERVAL_METRICS:
                kind, t1 = "interval", t0 + timedelta(seconds=int(p.get("window_seconds") or 0))
            elif metric == "resting_hr":
                kind, t1 = "sample", t0
                q.method = "provider_computed"
            else:
                kind, t1 = "sample", t0
            if p.get("window_seconds"):
                q.sampling_interval_s = float(p["window_seconds"])
            return [CanonicalRecord(metric, kind, t0, t1, to_canonical(metric, value, unit), self._source(p.get("source"), ctx),
                                    q, tz_offset=p.get("zone_offset"))]
        if item.stream == "sleep":
            tz = parse_offset(p.get("zone_offset"))
            st = p.get("stages") or {}
            stages = {k.replace("_minutes", ""): v * 60 for k, v in st.items() if v is not None}
            rec = CanonicalRecord(
                "sleep", "session", parse_dt(p["start_time"], tz), parse_dt(p["end_time"], tz),
                float(p["sleep_duration_seconds"]) if p.get("sleep_duration_seconds") is not None else None,
                self._source(p.get("source"), ctx), Quality(confidence=0.85, method="provider_computed"),
                components={"stages_s": stages, "efficiency_percent": p.get("efficiency_percent"),
                            "time_in_bed_s": p.get("time_in_bed_seconds"), "is_nap": p.get("is_nap", False)},
                native_id=p.get("id"), tz_offset=p.get("zone_offset"))
            return [rec]
        if item.stream == "workouts":
            tz = parse_offset(p.get("zone_offset"))
            a, b = parse_dt(p["start_time"], tz), parse_dt(p["end_time"], tz)
            comp = {"activity": p.get("type"), "name": p.get("name"),
                    "energy_kJ": round(p["calories_kcal"] * 4.184, 3) if p.get("calories_kcal") is not None else None,
                    "distance_m": p.get("distance_meters"), "avg_hr": p.get("avg_heart_rate_bpm"),
                    "max_hr": p.get("max_heart_rate_bpm"), "elevation_gain_m": p.get("elevation_gain_meters")}
            return [CanonicalRecord("workout", "session", a, b, float(p.get("duration_seconds") or (b - a).total_seconds()),
                                    self._source(p.get("source"), ctx), Quality(confidence=0.85, method="measured"),
                                    components={k: v for k, v in comp.items() if v is not None},
                                    native_id=p.get("id"), tz_offset=p.get("zone_offset"))]
        raise ValueError(item.stream)

    def revoke(self, ctx):
        uid = ctx.secrets.get("ow_user_id")
        if uid and self.provider not in SDK_PROVIDERS:
            try:
                self.client.delete_connection(uid, self.provider)
            except AuthRevokedError:
                pass  # already gone at the provider


def verify_svix(secret: str, headers: dict, body: bytes, tolerance_s: int = 300, now: float | None = None) -> bool:
    """Verify an Open Wearables outgoing webhook (delivered by Svix)."""
    import base64
    import hashlib
    import hmac
    import time

    sid, ts, sig = headers.get("svix-id"), headers.get("svix-timestamp"), headers.get("svix-signature")
    if not (sid and ts and sig):
        return False
    try:
        if abs((now or time.time()) - int(ts)) > tolerance_s:
            return False
    except ValueError:
        return False
    key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    expected = base64.b64encode(hmac.new(key, f"{sid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(expected, part.split(",", 1)[1]) for part in sig.split() if "," in part)


def webhook_user_id(body: bytes) -> str | None:
    try:
        return (json.loads(body).get("data") or {}).get("user_id")
    except (ValueError, AttributeError):
        return None
