"""Pairing sessions: one guided, observable flow per way a device can reach the vault.

    simulated  mock:*                 discover -> pair -> data types -> first sync -> check
    ble        ble:<profile>          scan (Bluetooth) -> you pick a device -> pair -> listen -> check
    oauth      open_wearables:<p>     sign in at the provider -> wait for authorisation -> first sync -> check
    phone      os:healthkit / os:health_connect
                                      QR code (or 6-digit code) -> the phone claims it and gets its own
                                      session -> it sends data (Apple Health export, or a file) -> check
    file       file:import            upload a file -> read it -> check

A session only reports success once readings for the new connection are actually stored in the vault.
Each session runs its waiting work in a daemon thread and is polled by the page.
"""
from __future__ import annotations

import asyncio
import secrets
import threading
import time
import uuid
import zipfile
from collections import deque
from pathlib import Path

from . import apple_export
from .adapters.base import AdapterError
from .timeutil import iso_utc, now_utc
from .units import METRICS

STEPS = {
    "simulated": [("discover", "Find the device"), ("pair", "Pair"), ("scopes", "Choose data types"),
                  ("first_sync", "First sync"), ("verify", "Check readings arrived")],
    "ble": [("discover", "Scan for Bluetooth devices"), ("choose", "Pick your device"), ("pair", "Pair"),
            ("first_sync", "Listen for the first readings"), ("verify", "Check readings arrived")],
    "oauth": [("pair", "Create the link"), ("authorize", "Sign in at the provider"),
              ("first_sync", "First sync"), ("verify", "Check readings arrived")],
    "phone": [("pair", "Create the link"), ("phone", "Scan the code with your phone"),
              ("first_sync", "Send data from the phone"), ("verify", "Check readings arrived")],
    "file": [("pair", "Create the link"), ("upload", "Upload a file"), ("first_sync", "Read the file"),
             ("verify", "Check readings arrived")],
}


def mode_for(adapter_id: str) -> str:
    if adapter_id.startswith("mock:"):
        return "simulated"
    if adapter_id.startswith("ble:"):
        return "ble"
    if adapter_id.startswith("open_wearables:"):
        return "oauth"
    if adapter_id.startswith("os:"):
        return "phone"
    if adapter_id.startswith("file:"):
        return "file"
    raise KeyError(f"no pairing flow for {adapter_id}")


class Pairing:
    def __init__(self, db, engine, registry, ble_scan=None, ble_listen=None, pace: float = 0.6,
                 poll_s: float = 3.0, timeout_s: float = 900.0, vault=None, address_fn=None):
        self.db, self.engine, self.registry = db, engine, registry
        self.ble_scan, self.ble_listen = ble_scan, ble_listen
        self.pace, self.poll_s, self.timeout_s = pace, poll_s, timeout_s
        self.vault, self.address_fn = vault, address_fn     # phone pairing: new sessions, reachable address
        self.sessions: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.sync_lock = threading.Lock()                     # one sync at a time per vault
        self.fails: deque[float] = deque()                    # wrong phone codes, for throttling
        self.phone_links: dict[str, str] = {}                 # phone session token -> pairing session id
        self.jobs: dict[str, dict] = {}

    # ------------------------------------------------------------------ public
    def start(self, s, adapter_id: str, params: dict | None = None) -> dict:
        adapter = self.registry.get(adapter_id)
        switched = None
        if adapter_id.startswith("open_wearables:"):
            ready, reason = self.registry.ow_status()
            if not ready:
                # Open Wearables is off: switch to the first way in that works here and keep the others as options.
                addr = self.address_fn() if self.address_fn else {}
                # a phone that can't reach this vault yet would stall a phone route: the routes that work now go first
                fb, help_ = self.registry.fallbacks(adapter_id, phone_ok=bool(addr.get("public_url") or addr.get("lan_urls")))
                keep = self.engine.consent.collectable(s.account_id)
                usable = [i for i in fb if keep & set(self.registry.get(i).capabilities.metrics)] or fb
                if not usable:
                    raise RuntimeError(f"{reason}, and {adapter.display_name} has no other way in yet.")
                switched = {"adapter_id": adapter_id, "name": adapter.display_name, "reason": reason, "help": help_,
                            "others": [{"adapter_id": i, "name": self.registry.get(i).display_name} for i in fb if i != usable[0]]}
                adapter_id = usable[0]
                adapter = self.registry.get(adapter_id)
        if not (self.engine.consent.collectable(s.account_id) & set(adapter.capabilities.metrics)):
            raise PermissionError("Nothing from this device is set to be kept yet. "
                                  "Choose which of its data types your vault keeps, then pair.")
        mode = mode_for(adapter_id)
        sid = str(uuid.uuid4())
        ps = {"session_id": sid, "account_id": s.account_id, "adapter_id": adapter_id,
              "name": adapter.display_name, "mode": mode, "state": "running", "created_at": iso_utc(now_utc()),
              "steps": [{"key": k, "label": lab, "state": "pending", "detail": None, "at": None} for k, lab in STEPS[mode]],
              "connection_id": None, "candidates": None, "code": None, "authorization_url": None,
              "result": None, "error": None, "params": params or {}, "_s": s, "_cancel": False, "_select": None,
              "_check": False, "switched_from": switched}
        with self.lock:
            self._gc()
            self.sessions[sid] = ps
        threading.Thread(target=self._run, args=(ps,), daemon=True).start()
        return self.view(s, sid)

    def view(self, s, sid: str) -> dict:
        ps = self._get(s, sid)
        with self.lock:
            v = {k: v for k, v in ps.items() if not k.startswith("_") and k != "account_id"}
            v["phone"] = ps.get("_claimed")
            v["uploads"] = [self.job_view(s, j) for j in ps.get("_jobs", []) if j in self.jobs]
            return v

    def select(self, s, sid: str, address: str) -> dict:
        ps = self._get(s, sid)
        cands = {c["address"]: c for c in ps["candidates"] or []}
        if address not in cands:
            raise KeyError("that device is not in the scan results")
        ps["_select"] = cands[address]
        return self.view(s, sid)

    def check(self, s, sid: str) -> dict:
        """The page uploaded the file (or wants an immediate re-check)."""
        self._get(s, sid)["_check"] = True
        return self.view(s, sid)

    def cancel(self, s, sid: str) -> dict:
        ps = self._get(s, sid)
        ps["_cancel"] = True
        if ps["state"] == "running":
            self._finish(ps, "cancelled", "Stopped. Nothing else was changed.")
        return self.view(s, sid)

    # ------------------------------------------------------------------ phone
    def claim(self, token: str | None, code: str | None, device: str | None) -> dict:
        """The phone scanned the QR (token) or typed the 6-digit code. No sign-in: possession of a
        code that an unlocked vault is showing right now is the proof. Wrong guesses are throttled."""
        if self.vault is None:
            raise RuntimeError("phone pairing is not set up")
        now = time.time()
        with self.lock:
            while self.fails and self.fails[0] < now - 60:
                self.fails.popleft()
            if len(self.fails) >= 10:
                raise OverflowError("Too many wrong codes. Wait a minute, then scan again.")
            for ps in self.sessions.values():
                if ps["mode"] != "phone" or ps["state"] != "running" or ps.get("_claimed") or not ps.get("code"):
                    continue
                if (token and secrets.compare_digest(token, ps["_claim"])) or \
                        (code and secrets.compare_digest(code.strip(), ps["code"])):
                    ps["_claimed"] = (device or "Phone").strip()[:60] or "Phone"
                    ps["_check"] = True
                    ps["qr_url"] = None                     # single use: the code is spent
                    phone = self.vault.derive_session(ps["_s"])
                    self.phone_links[phone.token] = ps["session_id"]
                    return {"token": phone.token, "subject": phone.subject_uid, "connection_id": ps["connection_id"],
                            "adapter_id": ps["adapter_id"], "name": ps["name"], "expires_at": phone.expires_at}
            self.fails.append(now)
        raise PermissionError("That code isn't waiting for a phone. Show a new code on the computer and scan again.")

    def upload(self, s, cid: str, path: Path, filename: str, days: int | None, tz_offset: str | None) -> dict:
        """Read an uploaded file in the background: an Apple Health export, or a FIT/TCX/CSV/JSON file."""
        row = self.db.one("SELECT adapter_id FROM device_connections WHERE connection_id=? AND account_id=?",
                          (cid, s.account_id))
        if row is None:
            raise KeyError("no such connection")
        job = {"job_id": str(uuid.uuid4()), "state": "running", "filename": filename, "kind": None,
               "read": 0, "stored": None, "error": None, "stats": None, "connection_id": None,
               "_account": s.account_id}
        with self.lock:
            self.jobs[job["job_id"]] = job
            sid = self.phone_links.get(s.token)
            if sid and sid in self.sessions:
                self.sessions[sid].setdefault("_jobs", []).append(job["job_id"])
        threading.Thread(target=self._do_upload, args=(job, s, cid, row["adapter_id"], path, filename, days, tz_offset),
                         daemon=True).start()
        return self.job_view(s, job["job_id"])

    def job_view(self, s, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None or job["_account"] != s.account_id:
            raise KeyError("no such upload")
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def _ensure(self, s, adapter_id: str) -> str:
        r = self.db.one("SELECT connection_id FROM device_connections WHERE account_id=? AND adapter_id=? "
                        "AND status != 'disconnected' ORDER BY rowid DESC LIMIT 1", (s.account_id, adapter_id))
        return r["connection_id"] if r else self.engine.create_connection(s, adapter_id, {})["connection_id"]

    def _do_upload(self, job, s, cid, adapter_id, path: Path, filename, days, tz_offset):
        try:
            ext = Path(filename).suffix.lower().lstrip(".")
            head = path.open("rb").read(4096)
            apple = (zipfile.is_zipfile(path) and ext == "zip") or b"<HealthData" in head or b"HealthData" in head
            if apple:
                job["kind"] = "apple_health_export"
                target = cid if adapter_id == "os:healthkit" else self._ensure(s, "os:healthkit")
                stats: dict = {}
                batch: list[dict] = []
                for p in apple_export.read_export(path, apple_export.cutoff(days), stats):
                    batch.append(p)
                    if len(batch) >= 2000:
                        self.engine.push(s, target, "inbox", batch)
                        job["read"] += len(batch)
                        batch = []
                if batch:
                    self.engine.push(s, target, "inbox", batch)
                    job["read"] += len(batch)
                job["stats"] = stats
            elif ext in ("csv", "json", "fit", "tcx"):
                import base64
                job["kind"] = ext
                target = cid if adapter_id == "file:import" else self._ensure(s, "file:import")
                raw = path.read_bytes()
                item = {"format": ext, "filename": filename, "tz_offset": tz_offset, "device_label": None}
                if ext == "fit":
                    item["content_b64"] = base64.b64encode(raw).decode()
                else:
                    item["text"] = raw.decode("utf-8-sig")
                self.engine.push(s, target, "inbox", [item])
                job["read"] = 1
            else:
                raise ValueError("This isn't a file the vault reads. Send the Apple Health export (export.zip), "
                                 "or a FIT, TCX, CSV or JSON file.")
            job["connection_id"] = target
            count = lambda: self.db.one("SELECT COUNT(*) n FROM biometric_events WHERE connection_id=?", (target,))["n"]
            with self.sync_lock:
                before = count()
                self.engine.sync_connection(s, target)
                # new rows only: a re-sent export updates the same rows (deterministic ids) and adds none
                job["stored"] = count() - before
            job["state"] = "done"
        except Exception as e:  # shown on the phone as it is
            job["state"], job["error"] = "failed", str(e) or type(e).__name__
        finally:
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------------ internals
    def _get(self, s, sid):
        ps = self.sessions.get(sid)
        if ps is None or ps["account_id"] != s.account_id:
            raise KeyError("no such pairing session")
        return ps

    def _gc(self):
        cutoff = time.time() - 3600
        for sid in [k for k, v in self.sessions.items() if v.get("_t", time.time()) < cutoff]:
            del self.sessions[sid]

    def _step(self, ps, key, state, detail=None):
        with self.lock:
            for st in ps["steps"]:
                if st["key"] == key:
                    st["state"], st["at"] = state, iso_utc(now_utc())
                    if detail is not None:
                        st["detail"] = detail
            ps["_t"] = time.time()

    def _finish(self, ps, state, error=None):
        if state == "failed" and ps["adapter_id"].startswith("open_wearables:") and not ps.get("fallbacks"):
            fb, help_ = self.registry.fallbacks(ps["adapter_id"])
            ps["fallbacks"] = [{"adapter_id": i, "name": self.registry.get(i).display_name} for i in fb]
            ps["fallback_help"] = help_
            self.registry._ow_seen = None    # look again next time instead of trusting the cached "running"
        with self.lock:
            ps["state"] = state
            ps["error"] = error
            for st in ps["steps"]:
                if st["state"] == "active":
                    st["state"] = "failed" if state == "failed" else "skipped"
            ps["_t"] = time.time()

    def _sleep(self, ps, sec):
        end = time.time() + sec
        while time.time() < end:
            if ps["_cancel"]:
                raise _Cancelled()
            time.sleep(min(0.1, sec))

    def _wait(self, ps, ready, what: str):
        """Poll ready() until it is true; time out with a clear message."""
        end = time.time() + self.timeout_s
        while time.time() < end:
            if ps["_cancel"]:
                raise _Cancelled()
            if ready():
                return
            t = time.time() + self.poll_s
            while time.time() < t and not ps["_cancel"] and not ps["_check"]:
                time.sleep(0.1)
            ps["_check"] = False
        raise _Failed(f"Nothing arrived within {int(self.timeout_s // 60)} minutes while waiting for {what}.")

    def _connect(self, ps, params):
        self._step(ps, "pair", "active")
        try:
            r = self.engine.create_connection(ps["_s"], ps["adapter_id"], params)
        except AdapterError as e:
            raise _Failed(f"{ps['name']} could not be linked: {e}") from e
        ps["connection_id"] = r["connection_id"]
        self._step(ps, "pair", "done", "Linked to your vault")
        return r

    def _sync(self, ps) -> int:
        with self.sync_lock:
            rep = self.engine.sync_connection(ps["_s"], ps["connection_id"]).as_dict()
        return sum(x.get("stored", 0) for x in rep.get("streams", []))

    def _readings(self, ps) -> int:
        r = self.db.one("SELECT COUNT(*) n FROM biometric_events WHERE connection_id=?", (ps["connection_id"],))
        return r["n"]

    def _inbox(self, ps) -> int:
        r = self.db.one("SELECT COUNT(*) n FROM raw_inbox WHERE connection_id=?", (ps["connection_id"],))
        return r["n"]

    def _verify(self, ps):
        self._step(ps, "verify", "active")
        # a phone's file can land in a sibling connection (file import, HealthKit); count those too
        cids = [ps["connection_id"]] + sorted({self.jobs[j]["connection_id"] for j in ps.get("_jobs", [])
                                               if j in self.jobs and self.jobs[j]["connection_id"]} - {ps["connection_id"]})
        rows = self.db.q("SELECT metric, COUNT(*) n, MIN(start_epoch_ms) a, MAX(end_epoch_ms) b FROM biometric_events "
                         f"WHERE connection_id IN ({','.join('?' * len(cids))}) GROUP BY metric ORDER BY n DESC", cids)
        total = sum(r["n"] for r in rows)
        if total == 0:
            raise _Failed("The device linked, but no readings were stored. Check that its data types are switched on "
                          "under Sharing, then sync again.")
        first = min(r["a"] for r in rows)
        last = max(r["b"] for r in rows)
        ps["result"] = {"readings": total,
                        "metrics": [{"metric": r["metric"], "label": METRICS[r["metric"]].description.split(" (")[0],
                                     "n": r["n"]} for r in rows],
                        "first_at": iso_utc(_ms(first)), "last_at": iso_utc(_ms(last))}
        self._step(ps, "verify", "done", f"{total:,} readings across {len(rows)} data type(s)")
        self._finish(ps, "success")

    def _run(self, ps):
        try:
            getattr(self, "_run_" + ps["mode"])(ps)
        except _Cancelled:
            self._finish(ps, "cancelled", "Stopped. Nothing else was changed.")
        except _Failed as e:
            self._finish(ps, "failed", str(e))
        except Exception as e:  # unexpected: show it rather than hang
            self._finish(ps, "failed", f"{type(e).__name__}: {e}")

    # -- the five flows
    def _run_simulated(self, ps):
        self._step(ps, "discover", "active")
        self._sleep(ps, self.pace)
        self._step(ps, "discover", "done", f"Found {ps['name']} (simulated)")
        self._connect(ps, ps["params"])
        self._step(ps, "scopes", "active")
        self._sleep(ps, self.pace)
        scopes = self.registry.get(ps["adapter_id"]).capabilities.metrics
        self._step(ps, "scopes", "done", f"{len(scopes)} data type(s) granted")
        self._step(ps, "first_sync", "active")
        stored = self._sync(ps)
        stored += self._sync(ps)  # a second pass reaches one more backfill chunk
        self._step(ps, "first_sync", "done", f"{stored:,} new reading(s)")
        self._verify(ps)

    def _run_ble(self, ps):
        if self.ble_scan is None:
            raise _Failed("Bluetooth support is not installed on this computer (pip install bleak).")
        self._step(ps, "discover", "active")
        profile = ps["adapter_id"].split(":", 1)[1]
        try:
            found = asyncio.run(self.ble_scan(8.0))
        except Exception as e:
            raise _Failed(f"Bluetooth is off or unavailable on this computer ({e}). Turn it on and try again.") from e
        matches = [d for d in found if profile in d.get("profiles", [])]
        others = len(found) - len(matches)
        if not matches:
            raise _Failed(f"No device offering the {profile.replace('_', ' ')} service was found "
                          f"({others} other Bluetooth device(s) nearby). Wake the device, for example by wearing the "
                          "strap or starting a measurement, then scan again.")
        ps["candidates"] = sorted(matches, key=lambda d: -(d.get("rssi") or -999))
        self._step(ps, "discover", "done", f"{len(matches)} matching device(s), {others} other(s) ignored")
        self._step(ps, "choose", "active")
        self._wait(ps, lambda: ps["_select"] is not None, "you to pick a device")
        dev = ps["_select"]
        self._step(ps, "choose", "done", f"{dev.get('name') or 'Unnamed'} · {dev['address']}")
        self._connect(ps, {"address": dev["address"], "name": dev.get("name")})
        self._step(ps, "first_sync", "active", "Listening for 30 seconds")
        stop = threading.Event()

        def push(stream, payload):
            self.engine.push(ps["_s"], ps["connection_id"], stream, [payload])

        async def main():
            ev = asyncio.Event()
            loop = asyncio.get_running_loop()
            loop.call_later(30, ev.set)

            async def watch():
                while not ev.is_set():
                    if stop.is_set() or ps["_cancel"]:
                        ev.set()
                    await asyncio.sleep(0.2)
            await asyncio.gather(self.ble_listen(dev["address"], profile, push, hr_window_s=8.0, stop=ev), watch())

        t = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        t.start()
        try:
            self._wait(ps, lambda: self._inbox(ps) > 0, "the first Bluetooth notification")
        finally:
            stop.set()
        stored = self._sync(ps)
        self._step(ps, "first_sync", "done", f"{stored:,} new reading(s)")
        self._verify(ps)

    def _run_oauth(self, ps):
        r = self._connect(ps, ps["params"])
        self._step(ps, "authorize", "active")
        if r.get("authorization_url"):
            ps["authorization_url"] = r["authorization_url"]
            self._step(ps, "authorize", "active", "Waiting for you to approve access in the provider's tab")
        elif r.get("message"):
            self._step(ps, "authorize", "active", r["message"])

        def authorised():
            self._sync(ps)
            row = self.db.one("SELECT status FROM device_connections WHERE connection_id=?", (ps["connection_id"],))
            return row["status"] in ("active", "partial") and self._readings(ps) > 0
        self._wait(ps, authorised, "the provider to authorise access and send data")
        self._step(ps, "authorize", "done", "Access approved")
        self._step(ps, "first_sync", "done", f"{self._readings(ps):,} reading(s) stored")
        self._verify(ps)

    def _run_phone(self, ps):
        self._connect(ps, ps["params"])
        ps["code"] = f"{secrets.randbelow(10**6):06d}"
        ps["_claim"] = secrets.token_urlsafe(18)
        addr = self.address_fn() if self.address_fn else {}
        base = addr.get("public_url") or next(iter(addr.get("lan_urls") or []), None)
        ps["vault_url"] = base
        ps["qr_url"] = f"{base}/#/phone?t={ps['_claim']}" if base else None
        self._step(ps, "phone", "active", "Point the phone's camera at the code" if base else
                   "Your phone can't reach this vault yet. Turn on home-network access (see beside)")
        self._wait(ps, lambda: ps.get("_claimed"), "your phone to scan the code")
        self._step(ps, "phone", "done", f"Linked: {ps['_claimed']}")
        self._step(ps, "first_sync", "active", "On the phone, send your Health export or a file")

        def sent():
            jobs = [self.jobs[j] for j in ps.get("_jobs", []) if j in self.jobs]
            if any(j["state"] == "done" for j in jobs):
                return True
            return not any(j["state"] == "running" for j in jobs) and (self._inbox(ps) > 0 or self._readings(ps) > 0)
        self._wait(ps, sent, "the phone to send data")
        stored = self._sync(ps)
        stored += sum((self.jobs[j]["stored"] or 0) for j in ps.get("_jobs", []) if j in self.jobs)
        self._step(ps, "first_sync", "done", f"{stored:,} new reading(s)")
        self._verify(ps)

    def _run_file(self, ps):
        self._connect(ps, ps["params"])
        self._step(ps, "upload", "active", "Choose a FIT, TCX, CSV or JSON export")
        self._wait(ps, lambda: self._inbox(ps) > 0, "a file upload")
        self._step(ps, "upload", "done", "File received")
        self._step(ps, "first_sync", "active")
        stored = self._sync(ps)
        self._step(ps, "first_sync", "done", f"{stored:,} new reading(s)")
        self._verify(ps)


def _ms(v):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(v / 1000, timezone.utc)


class _Cancelled(Exception):
    pass


class _Failed(Exception):
    pass
