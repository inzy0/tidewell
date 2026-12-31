"""In-process fake of the Open Wearables REST API, shaped after the vendored schemas
(TimeSeriesSample, SleepSession, Workout, PaginatedResponse, UserConnectionWithCapabilities)."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx


class FakeOpenWearables:
    def __init__(self, api_key="ow-key"):
        self.api_key = api_key
        self.users: dict[str, dict] = {}
        self.connections: dict[str, dict[str, dict]] = {}
        self.samples: dict[str, list[dict]] = {}
        self.sleep: dict[str, list[dict]] = {}
        self.created_bodies: list[dict] = []
        self.requests: list[httpx.Request] = []
        self.fail_next = 0

    def complete_oauth(self, uid, provider="garmin"):
        self.connections.setdefault(uid, {})[provider] = {
            "id": str(uuid.uuid4()), "user_id": uid, "provider": provider, "status": "active", "scope": "x",
            "last_synced_at": None, "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
            "max_historical_days": 10}

    def seed(self, uid, start: datetime, n=1200, provider="garmin"):
        rows = []
        for i in range(n):
            t = start + timedelta(minutes=i)
            rows.append({"timestamp": t.isoformat(), "zone_offset": "+01:00", "type": "heart_rate", "value": 60 + i % 7,
                         "unit": "bpm", "source": {"provider": provider, "device": "Forerunner 965", "device_type": "watch",
                                                   "device_id": "SERIAL123456"}})
        rows.append({"timestamp": start.isoformat(), "zone_offset": "+01:00", "type": "blood_glucose", "value": 90,
                     "unit": "mg_dl", "source": {"provider": provider}})
        rows.append({"timestamp": start.replace(hour=0, minute=0).isoformat(), "type": "steps", "value": 8123,
                     "unit": "count", "is_daily_total": True, "source": {"provider": provider}})
        self.samples[uid] = rows
        self.sleep[uid] = [{"id": str(uuid.uuid4()), "start_time": (start - timedelta(hours=8)).isoformat(),
                            "end_time": start.isoformat(), "zone_offset": "+01:00", "source": {"provider": provider},
                            "duration_seconds": 28800, "sleep_duration_seconds": 26400,
                            "stages": {"awake_minutes": 40, "light_minutes": 220, "deep_minutes": 90, "rem_minutes": 130},
                            "efficiency_percent": 91.7, "is_nap": False}]

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.headers.get("X-Open-Wearables-API-Key") != self.api_key:
            return httpx.Response(401, json={"detail": "bad key"})
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(503, headers={"Retry-After": "5"})
        path, q = req.url.path, req.url.params
        parts = path.removeprefix("/api/v1/").split("/")
        if req.method == "POST" and path == "/api/v1/users":
            body = json.loads(req.content or b"{}")
            self.created_bodies.append(body)
            uid = str(uuid.uuid4())
            self.users[uid] = body
            return httpx.Response(201, json={"id": uid, "created_at": "2026-12-01T00:00:00Z"})
        if parts[0] == "oauth" and parts[2] == "authorize":
            return httpx.Response(200, json={"authorization_url": f"https://connect.garmin.example/oauth?state={q['user_id']}",
                                             "state": "s"})
        if parts[0] == "users" and parts[2] == "connections":
            uid = parts[1]
            if req.method == "DELETE":
                self.connections.get(uid, {}).pop(parts[3], None)
                return httpx.Response(204)
            return httpx.Response(200, json=list(self.connections.get(uid, {}).values()))
        if parts[0] == "users" and parts[2] in ("timeseries", "events"):
            uid = parts[1]
            if parts[2] == "timeseries":
                s, e = q["start_time"], q["end_time"]
                types = set(q.get_list("types"))
                rows = [r for r in self.samples.get(uid, []) if r["type"] in types]
                rows = [r for r in rows if _p(s) <= _p(r["timestamp"]) <= _p(e)]
            else:
                s, e = q["start_date"], q["end_date"]
                rows = [r for r in self.sleep.get(uid, []) if _p(s) <= _p(r["start_time"]) <= _p(e)] if parts[3] == "sleep" else []
            rows = [r for r in rows if r.get("source", {}).get("provider") == q.get("provider")]
            off = int(q.get("cursor") or 0)
            lim = int(q.get("limit", 50))
            page = rows[off:off + lim]
            more = off + lim < len(rows)
            return httpx.Response(200, json={"data": page, "pagination": {"next_cursor": str(off + lim) if more else None,
                                                                          "has_more": more, "total_count": len(rows)},
                                             "metadata": {}})
        return httpx.Response(404, json={"detail": "not found"})

    def transport(self):
        return httpx.MockTransport(self.handler)


def _p(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
