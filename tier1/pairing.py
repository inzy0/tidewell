"""Pairing sessions: one guided, observable flow per way a device can reach the vault.

    simulated  mock:*                 discover -> pair -> data types -> first sync -> check
    ble        ble:<profile>          scan (Bluetooth) -> you pick a device -> pair -> listen -> check
    oauth      open_wearables:<p>     sign in at the provider -> wait for authorisation -> first sync -> check
    phone      os:healthkit / os:health_connect
                                      pairing code for the phone bridge -> wait for its first upload -> check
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
    "phone": [("pair", "Create the link"), ("phone", "Enter the code on your phone"),
              ("first_sync", "Wait for the phone's first upload"), ("verify", "Check readings arrived")],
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
                 poll_s: float = 3.0, timeout_s: float = 900.0):
        self.db, self.engine, self.registry = db, engine, registry
        self.ble_scan, self.ble_listen = ble_scan, ble_listen
        self.pace, self.poll_s, self.timeout_s = pace, poll_s, timeout_s
        self.sessions: dict[str, dict] = {}
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ public
    def start(self, s, adapter_id: str, params: dict | None = None) -> dict:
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
              "_check": False}
        with self.lock:
            self._gc()
            self.sessions[sid] = ps
        threading.Thread(target=self._run, args=(ps,), daemon=True).start()
        return self.view(s, sid)

    def view(self, s, sid: str) -> dict:
        ps = self._get(s, sid)
        with self.lock:
            return {k: v for k, v in ps.items() if not k.startswith("_") and k != "account_id"}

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
        rows = self.db.q("SELECT metric, COUNT(*) n, MIN(start_epoch_ms) a, MAX(end_epoch_ms) b FROM biometric_events "
                         "WHERE connection_id=? GROUP BY metric ORDER BY n DESC", (ps["connection_id"],))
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
        self._step(ps, "phone", "active", "Open the Tidewell phone bridge and enter the code with this vault's address")
        self._wait(ps, lambda: self._inbox(ps) > 0 or self._readings(ps) > 0, "the phone's first upload")
        self._step(ps, "phone", "done", "Phone linked")
        self._step(ps, "first_sync", "active")
        stored = self._sync(ps)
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
