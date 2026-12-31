"""Sync engine: incremental sync, historical backfill, retry with backoff, revocation checks.

Per connection and stream it keeps a sync_cursors row:
    high_water_utc     newest time synced; incremental runs start OVERLAP before it
    backfill_from_utc  oldest time we want (clamped by the provider/OS history limit)
    backfill_done_utc  oldest time reached so far; each run pulls one chunk further back
    state/attempts/next_attempt_at   retry bookkeeping (full-jitter exponential backoff)
    health             ok | no_activity | suspected_revoked | revoked
"""
from __future__ import annotations

import json
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import dedup
from .adapters.base import (AdapterContext, AdapterError, AuthRevokedError, DeviceAdapter, SyncWindow,
                            TransientError)
from .adapters.registry import Registry
from .canonical import CanonicalRecord, RecordError, canonical_json, raw_hash
from .consent import ConsentStore
from .db import Database
from .revocation import StreamObservation, classify
from .timeutil import epoch_ms, iso_utc, now_utc, parse_dt
from .units import UnitError
from .vault import Session, Vault

OVERLAP = timedelta(hours=2)         # re-read recent data: providers deliver late
BACKOFF_BASE_S = 30
BACKOFF_CAP_S = 6 * 3600
MAX_PAGES_PER_RUN = 50
HISTORY_DAYS_FOR_DENSITY = 14


@dataclass
class StreamResult:
    stream: str
    mode: str
    fetched: int = 0
    stored: int = 0
    rejected: int = 0
    skipped_by_consent: int = 0
    health: str = "unknown"
    reason: str = ""
    error: str | None = None


@dataclass
class SyncReport:
    connection_id: str
    adapter_id: str
    status: str
    streams: list[StreamResult] = field(default_factory=list)
    message: str | None = None

    def as_dict(self):
        return {"connection_id": self.connection_id, "adapter_id": self.adapter_id, "status": self.status,
                "message": self.message, "streams": [s.__dict__ for s in self.streams]}


class SyncEngine:
    def __init__(self, db: Database, vault: Vault, consent: ConsentStore, registry: Registry,
                 backfill_days: int = 30, clock=now_utc, rng: random.Random | None = None):
        self.db, self.vault, self.consent, self.registry = db, vault, consent, registry
        self.backfill_days = backfill_days
        self.clock = clock
        self.rng = rng or random.Random()

    # ------------------------------------------------------------------ connections
    def create_connection(self, s: Session, adapter_id: str, params: dict) -> dict:
        adapter = self.registry.get(adapter_id)
        cid = str(uuid.uuid4())
        ctx = self._ctx(s, cid, {}, {}, adapter)
        res = adapter.connect(ctx, params or {})
        if res.secrets.get("ow_user_id"):
            # keyed lookup so a signed Open Wearables webhook can find this connection while the vault is locked
            res.permission_meta["ow_user_lookup"] = self.vault.pepper.login_hash("ow:" + res.secrets["ow_user_id"])
        now = iso_utc(self.clock())
        with self.db.tx() as c:
            c.execute("INSERT INTO device_connections(connection_id, account_id, adapter_id, bridge, provider, status, "
                      "secrets_ct, granted_scopes, permission_meta, connected_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, s.account_id, adapter.adapter_id, adapter.bridge, adapter.provider, res.status,
                       self.vault.seal_secrets(s, cid, res.secrets), json.dumps(res.granted_scopes),
                       json.dumps(res.permission_meta), now, now))
        return {"connection_id": cid, "status": res.status, "authorization_url": res.authorization_url,
                "message": res.message, "granted_scopes": res.granted_scopes}

    def update_permissions(self, s: Session, connection_id: str, granted_scopes: list[str], meta: dict):
        conn = self._conn(s, connection_id)
        merged = {**json.loads(conn["permission_meta"]), **meta}
        self.db.x("UPDATE device_connections SET granted_scopes=?, permission_meta=?, updated_at=? WHERE connection_id=?",
                  (json.dumps(sorted(granted_scopes)), json.dumps(merged), iso_utc(self.clock()), connection_id))

    def revoke(self, s: Session, connection_id: str, purge_data: bool = False):
        conn = self._conn(s, connection_id)
        adapter = self.registry.get(conn["adapter_id"])
        ctx = self._ctx_from_row(s, conn, adapter)
        try:
            adapter.revoke(ctx)
        finally:
            with self.db.tx() as c:
                c.execute("UPDATE device_connections SET status='disconnected', secrets_ct=NULL, updated_at=? "
                          "WHERE connection_id=?", (iso_utc(self.clock()), connection_id))
                c.execute("UPDATE sync_cursors SET state='revoked', health='revoked' WHERE connection_id=?", (connection_id,))
                if purge_data:
                    c.execute("DELETE FROM biometric_events WHERE connection_id=?", (connection_id,))
                    c.execute("DELETE FROM raw_inbox WHERE connection_id=?", (connection_id,))

    def push(self, s: Session, connection_id: str, stream: str, payloads: list[dict]) -> int:
        """Land pushed payloads (phone OS bridge, BLE listener, file drop, webhook) in raw_inbox."""
        conn = self._conn(s, connection_id)
        if conn["status"] == "disconnected":
            raise AdapterError("connection is disconnected")
        now = iso_utc(self.clock())
        with self.db.tx() as c:
            c.executemany("INSERT INTO raw_inbox(connection_id, stream, payload, received_at) VALUES (?,?,?,?)",
                          [(connection_id, stream, canonical_json(p), now) for p in payloads])
        return len(payloads)

    # ------------------------------------------------------------------ sync
    def sync_all(self, s: Session) -> list[dict]:
        # pending connections are included: the permission check is what moves them to active after OAuth
        rows = self.db.q("SELECT connection_id FROM device_connections WHERE account_id=? AND status != 'disconnected'",
                         (s.account_id,))
        return [self.sync_connection(s, r["connection_id"]).as_dict() for r in rows]

    def sync_connection(self, s: Session, connection_id: str) -> SyncReport:
        conn = self._conn(s, connection_id)
        adapter = self.registry.get(conn["adapter_id"])
        ctx = self._ctx_from_row(s, conn, adapter)
        now = self.clock()
        report = SyncReport(connection_id, adapter.adapter_id, conn["status"])
        if ctx.permission_meta.pop("sync_requested", None):
            self.db.x("UPDATE device_connections SET permission_meta=? WHERE connection_id=?",
                      (json.dumps(ctx.permission_meta), connection_id))

        # 1. what does the provider/OS allow right now?
        try:
            perm = adapter.check_permissions(ctx)
        except AuthRevokedError as e:
            self._set_conn_status(connection_id, "revoked", str(e))
            report.status, report.message = "revoked", str(e)
            return report
        except TransientError as e:
            report.message = f"permission check deferred: {e}"
            perm = None
        except AdapterError as e:
            self._set_conn_status(connection_id, "error", str(e))
            report.status, report.message = "error", str(e)
            return report
        if perm is not None:
            if perm.meta:
                merged = {**ctx.permission_meta, **{k: v for k, v in perm.meta.items() if v is not None}}
                self.db.x("UPDATE device_connections SET permission_meta=? WHERE connection_id=?",
                          (json.dumps(merged), connection_id))
                ctx.permission_meta = merged
            if perm.provider_status == "not_connected":
                report.status, report.message = "pending", "waiting for the user to finish sign-in / permission grant"
                self._set_conn_status(connection_id, "pending", None)
                return report

        # 2. effective metric set = consent.collect ∩ adapter capability ∩ not denied by provider
        collectable = self.consent.collectable(s.account_id)
        offered = set(adapter.capabilities.metrics)
        denied = perm.denied if perm else set()
        allowed = (collectable & offered) - denied
        ctx.allowed_metrics = allowed
        if not allowed and not (perm and perm.provider_status in ("revoked", "expired")):
            report.message = ("consent is zero for this device's data types: nothing collected"
                              if not (collectable & offered) else "provider grants none of the consented data types")

        streams = adapter.streams(offered)  # always visit every stream so revocation is noticed
        results: list[StreamResult] = []
        if perm and perm.provider_status in ("revoked", "expired"):
            # explicit revocation at the provider: no point pulling, mark every stream
            for stream in streams:
                self._ensure_cursor(ctx, adapter, stream, now)
                self.db.x("UPDATE sync_cursors SET health='revoked', last_error=? WHERE connection_id=? AND stream=?",
                          (f"provider connection {perm.provider_status}", connection_id, stream))
                results.append(StreamResult(stream, "skipped", health="revoked",
                                            reason=f"provider connection {perm.provider_status}"))
            self._set_conn_status(connection_id, "revoked", f"provider connection {perm.provider_status}")
            report.streams, report.status = results, "revoked"
            report.message = "the user revoked access at the provider; reconnect to resume"
            return report
        for stream in streams:
            smetrics = adapter.stream_metrics(stream) & offered
            stream_allowed = smetrics & allowed
            if smetrics and smetrics <= denied:
                self._ensure_cursor(ctx, adapter, stream, now)
                self.db.x("UPDATE sync_cursors SET health='revoked' WHERE connection_id=? AND stream=?",
                          (connection_id, stream))
                results.append(StreamResult(stream, "denied", health="revoked",
                                            reason="permission not granted for this data type"))
                continue
            results.append(self._sync_stream(s, ctx, adapter, stream, stream_allowed, perm, now))
        report.streams = results

        # 3. revocation classification needs sibling information, so it runs after all streams
        siblings_with_data = sum(1 for r in results if r.fetched > 0)
        for r in results:
            if r.error and r.health == "revoked":
                continue
            if r.mode in ("skipped", "denied"):
                continue
            cur = self._cursor(connection_id, r.stream)
            density = self._density(s.account_id, connection_id, adapter.stream_metrics(r.stream), now)
            metric_perm = "unknown"
            if perm:
                states = {perm.state_for(m) for m in adapter.stream_metrics(r.stream) & offered}
                metric_perm = "denied" if states == {"denied"} else "granted" if "granted" in states else "unknown"
            obs = StreamObservation(r.stream, r.fetched, window_hours=0.0, permission=metric_perm,
                                    provider_status=perm.provider_status if perm else None,
                                    history_density=density, consecutive_empty=cur["consecutive_empty"])
            if r.fetched == 0:
                # judge emptiness by how long the stream has been silent, not by one short window
                last = cur["last_nonempty_at"]
                obs.window_hours = (now - parse_dt(last)).total_seconds() / 3600 if last else 0.0
            health, reason = classify(obs, siblings_with_data - (1 if r.fetched > 0 else 0))
            r.health, r.reason = health, reason
            self.db.x("UPDATE sync_cursors SET health=? WHERE connection_id=? AND stream=?", (health, connection_id, r.stream))

        healths = {r.health for r in results if r.mode != "skipped" or r.health == "revoked"}
        if "revoked" in healths and healths <= {"revoked"}:
            status = "revoked"
        elif "revoked" in healths:
            status = "partial"
        elif "suspected_revoked" in healths:
            status = "suspected_revoked"
        elif any(r.error for r in results):
            status = "error" if all(r.error for r in results) else "active"
        else:
            status = "active"
        self._set_conn_status(connection_id, status, next((r.error for r in results if r.error), None))
        report.status = status
        return report

    def _sync_stream(self, s, ctx, adapter: DeviceAdapter, stream, allowed, perm, now) -> StreamResult:
        cid = ctx.connection_id
        cur = self._ensure_cursor(ctx, adapter, stream, now)
        push = adapter.capabilities.push_based
        res = StreamResult(stream, "push" if push else "incremental")
        if cur["state"] == "revoked":
            res.mode, res.health, res.reason = "skipped", "revoked", "stream revoked; reconnect to resume"
            return res
        if cur["state"] == "backoff" and cur["next_attempt_at"] and parse_dt(cur["next_attempt_at"]) > now:
            res.mode, res.reason = "skipped", f"backing off until {cur['next_attempt_at']}"
            res.health = cur["health"]
            return res
        if not allowed and not push:
            res.mode, res.reason, res.health = "skipped", "no consented metrics in this stream", "unknown"
            return res
        try:
            if push:
                cursor, n_pages, newest = cur["cursor"], 0, None
                while True:
                    page = adapter.sync(ctx, stream, cursor, SyncWindow(now, now))
                    self._store(s, ctx, adapter, page.items, allowed, res)
                    cursor = page.next_cursor
                    n_pages += 1
                    if not page.has_more or n_pages >= MAX_PAGES_PER_RUN:
                        break
                self._cursor_success(cid, stream, cursor=cursor, high_water=None, backfill_done=None,
                                     nonempty=res.fetched > 0, now=now)
            else:
                hw = parse_dt(cur["high_water_utc"]) if cur["high_water_utc"] else now
                inc_window = SyncWindow(min(hw, now) - OVERLAP, now)
                self._pull(s, ctx, adapter, stream, inc_window, allowed, res)
                # one backfill chunk per run, moving backwards
                bf_done = parse_dt(cur["backfill_done_utc"]) if cur["backfill_done_utc"] else inc_window.start
                bf_from = parse_dt(cur["backfill_from_utc"]) if cur["backfill_from_utc"] else bf_done
                new_bf = bf_done
                if adapter.capabilities.supports_backfill and bf_done > bf_from:
                    chunk_start = max(bf_from, bf_done - timedelta(days=adapter.capabilities.page_window_days))
                    res.mode = "incremental+backfill"
                    self._pull(s, ctx, adapter, stream, SyncWindow(chunk_start, bf_done), allowed, res)
                    new_bf = chunk_start
                self._cursor_success(cid, stream, cursor=None, high_water=now, backfill_done=new_bf,
                                     nonempty=res.fetched > 0, now=now)
        except AuthRevokedError as e:
            res.error, res.health, res.reason = str(e), "revoked", "provider rejected credentials"
            self.db.x("UPDATE sync_cursors SET state='revoked', health='revoked', last_error=? WHERE connection_id=? "
                      "AND stream=?", (str(e), cid, stream))
        except TransientError as e:
            res.error = str(e)
            self._cursor_backoff(cid, stream, cur["attempts"] + 1, e.retry_after, str(e), now)
            res.health = cur["health"]
        except AdapterError as e:
            res.error = str(e)
            self._cursor_backoff(cid, stream, cur["attempts"] + 1, None, str(e), now)
        return res

    def _pull(self, s, ctx, adapter, stream, window: SyncWindow, allowed, res: StreamResult):
        cursor, pages = None, 0
        while True:
            page = adapter.sync(ctx, stream, cursor, window)
            self._store(s, ctx, adapter, page.items, allowed, res)
            pages += 1
            if not page.has_more or not page.next_cursor or pages >= MAX_PAGES_PER_RUN:
                break
            cursor = page.next_cursor

    def _store(self, s, ctx, adapter, items, allowed, res: StreamResult):
        rows, ranges = [], {}
        now = iso_utc(self.clock())
        for item in items:
            res.fetched += 1
            try:
                recs: list[CanonicalRecord] = adapter.normalize(item, ctx)
            except (RecordError, UnitError, ValueError, KeyError, TypeError) as e:
                res.rejected += 1
                res.error = res.error or f"normalize: {type(e).__name__}: {e}"
                continue
            for rec in recs:
                try:
                    rec.validate()
                except RecordError:
                    res.rejected += 1
                    continue
                if rec.metric not in allowed:
                    res.skipped_by_consent += 1
                    continue
                norm = rec.normalized()
                raw = rec.raw if rec.raw is not None else item.payload
                rank = dedup.source_rank(rec.metric, rec.source.bridge, rec.source.provider, rec.quality.method)
                eid = rec.event_id(ctx.connection_id)
                a, b = epoch_ms(rec.start), epoch_ms(rec.end)
                rows.append((eid, s.account_id, ctx.connection_id, rec.metric, rec.kind, norm["start_utc"], norm["end_utc"],
                             a, b, rec.source.key(), rank, rec.quality.confidence, canonical_json(norm),
                             canonical_json(raw), raw_hash(raw), now))
                key = (rec.metric, rec.kind)
                lo, hi = ranges.get(key, (a, b))
                ranges[key] = (min(lo, a), max(hi, b))
        if rows:
            with self.db.tx() as c:
                c.executemany(
                    "INSERT INTO biometric_events(event_id, account_id, connection_id, metric, kind, start_utc, end_utc, "
                    "start_epoch_ms, end_epoch_ms, source_key, source_rank, confidence, normalized, raw, raw_sha256, "
                    "ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(event_id) DO UPDATE SET normalized=excluded.normalized, raw=excluded.raw, "
                    "raw_sha256=excluded.raw_sha256, confidence=excluded.confidence, source_rank=excluded.source_rank",
                    rows)
            res.stored += len(rows)
            for (metric, kind), (lo, hi) in ranges.items():
                dedup.resolve(self.db, s.account_id, metric, kind, lo, hi)

    # ------------------------------------------------------------------ cursors
    def _ensure_cursor(self, ctx, adapter, stream, now):
        row = self._cursor(ctx.connection_id, stream)
        if row is None:
            wanted = now - timedelta(days=self.backfill_days)
            start = adapter.earliest_backfill(ctx, wanted) if adapter.capabilities.supports_backfill else now
            self.db.x("INSERT INTO sync_cursors(connection_id, stream, backfill_from_utc) VALUES (?,?,?)",
                      (ctx.connection_id, stream, iso_utc(start)))
            if start > wanted:
                meta = {**ctx.permission_meta, "history_truncated_to": iso_utc(start)}
                self.db.x("UPDATE device_connections SET permission_meta=? WHERE connection_id=?",
                          (json.dumps(meta), ctx.connection_id))
            row = self._cursor(ctx.connection_id, stream)
        return row

    def _cursor(self, cid, stream):
        return self.db.one("SELECT * FROM sync_cursors WHERE connection_id=? AND stream=?", (cid, stream))

    def _cursor_success(self, cid, stream, cursor, high_water, backfill_done, nonempty, now):
        n = iso_utc(now)
        self.db.x(
            "UPDATE sync_cursors SET state=CASE WHEN backfill_from_utc IS NOT NULL AND ? IS NOT NULL AND ? <= backfill_from_utc "
            "THEN 'done' ELSE 'idle' END, attempts=0, next_attempt_at=NULL, last_error=NULL, last_success_at=?, "
            "cursor=COALESCE(?, cursor), high_water_utc=COALESCE(?, high_water_utc), "
            "backfill_done_utc=COALESCE(?, backfill_done_utc), "
            "last_nonempty_at=CASE WHEN ? THEN ? ELSE last_nonempty_at END, "
            "consecutive_empty=CASE WHEN ? THEN 0 ELSE consecutive_empty + 1 END "
            "WHERE connection_id=? AND stream=?",
            (iso_utc(backfill_done) if backfill_done else None, iso_utc(backfill_done) if backfill_done else None, n,
             cursor, iso_utc(high_water) if high_water else None, iso_utc(backfill_done) if backfill_done else None,
             int(nonempty), n, int(nonempty), cid, stream))

    def backoff_delay(self, attempts: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(BACKOFF_CAP_S, max(1.0, retry_after))
        ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** max(0, attempts - 1)))
        return max(1.0, self.rng.uniform(0, ceiling))      # full jitter

    def _cursor_backoff(self, cid, stream, attempts, retry_after, err, now):
        nxt = now + timedelta(seconds=self.backoff_delay(attempts, retry_after))
        self.db.x("UPDATE sync_cursors SET state='backoff', attempts=?, next_attempt_at=?, last_error=? "
                  "WHERE connection_id=? AND stream=?", (attempts, iso_utc(nxt), err[:500], cid, stream))

    def _density(self, account_id, cid, metrics, now) -> float:
        since = epoch_ms(now - timedelta(days=HISTORY_DAYS_FOR_DENSITY))
        ph = ",".join("?" * len(metrics)) or "''"
        row = self.db.one(
            f"SELECT COUNT(DISTINCT json_extract(normalized,'$.local_date')) AS d, MIN(start_epoch_ms) AS first "
            f"FROM biometric_events WHERE account_id=? AND connection_id=? AND metric IN ({ph}) AND start_epoch_ms>=?",
            (account_id, cid, *metrics, since))
        if not row or not row["d"]:
            return 0.0
        observed_days = max(1.0, (epoch_ms(now) - row["first"]) / 86_400_000)
        return min(1.0, row["d"] / observed_days)

    # ------------------------------------------------------------------ helpers
    def _conn(self, s: Session, cid: str):
        row = self.db.one("SELECT * FROM device_connections WHERE connection_id=? AND account_id=?", (cid, s.account_id))
        if row is None:
            raise KeyError("connection not found")
        return row

    def _set_conn_status(self, cid, status, err):
        self.db.x("UPDATE device_connections SET status=?, last_error=?, updated_at=? WHERE connection_id=?",
                  (status, err, iso_utc(self.clock()), cid))

    def _inbox_reader(self, cid, cursor, limit):
        rows = self.db.q("SELECT inbox_id, payload FROM raw_inbox WHERE connection_id=? AND inbox_id>? ORDER BY inbox_id "
                         "LIMIT ?", (cid, int(cursor or 0), limit))
        return [(r["inbox_id"], json.loads(r["payload"])) for r in rows]

    def _ctx(self, s, cid, secrets, meta, adapter) -> AdapterContext:
        return AdapterContext(connection_id=cid, account_id=s.account_id, secrets=secrets, permission_meta=meta,
                              now=self.clock(), inbox_reader=self._inbox_reader,
                              pseudonymize=lambda v: self.vault.device_pseudonym(s, v))

    def _ctx_from_row(self, s, conn, adapter) -> AdapterContext:
        return self._ctx(s, conn["connection_id"], self.vault.open_secrets(s, conn["connection_id"], conn["secrets_ct"]),
                         json.loads(conn["permission_meta"]), adapter)
