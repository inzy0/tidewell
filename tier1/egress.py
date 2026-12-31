"""The anonymization boundary: build PII-free packets for Tier 2 and deliver them.

What may leave Tier 1:
    subject_uid + normalized records of metrics the user has set share=on,
    retractions (records sent earlier that dedup has since superseded),
    consent withdrawals (metrics the user stopped sharing).
What never leaves: account data, PII, provider tokens, connection ids, raw payloads
(unless TIER1_EGRESS_RAW=scrubbed), device serials (only per-subject HMAC pseudonyms),
free-text app names that are not reverse-DNS bundle ids (a filename can hold a name).

Every packet passes assert_no_pii() against the account's own decrypted PII before
it is queued; a hit blocks the packet instead of sending it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import timedelta

import httpx

from .canonical import canonical_json
from .consent import ConsentStore
from .db import Database
from .timeutil import iso_utc, now_utc
from .vault import Session, Vault

PACKET_SCHEMA = "tier1.packet/1"
MAX_EVENTS_PER_PACKET = 500
MAX_ATTEMPTS = 20
BUNDLE_ID = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}$", re.I)   # com.vendor.app
EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
ID_KEYS = {"event_id", "packet_id", "subject_uid", "device_id", "retractions", "raw_sha256"}
RAW_DROP_KEYS = re.compile(r"(name|email|phone|user|token|secret|address|serial|account|owner|birth|dob)", re.I)


class PIILeakError(Exception):
    pass


def _clean_source(src: dict) -> dict:
    out = dict(src)
    app = out.get("app")
    if str(out.get("provider", "")).startswith("file:"):
        out["app"] = None          # for file imports "app" is the filename
    elif app and not BUNDLE_ID.match(app):
        out["app"] = None          # e.g. a filename like "jane_doe_export.csv"
    return out


def scrub_raw(obj):
    if isinstance(obj, dict):
        return {k: scrub_raw(v) for k, v in obj.items() if not RAW_DROP_KEYS.search(k)}
    if isinstance(obj, list):
        return [scrub_raw(v) for v in obj]
    if isinstance(obj, str) and EMAIL.search(obj):
        return "[redacted]"
    return obj


def assert_no_pii(packet: dict, pii: dict):
    needles: list[tuple[str, re.Pattern]] = []
    if pii.get("email"):
        needles.append(("email", re.compile(re.escape(pii["email"]), re.I)))
    for tok in (pii.get("display_name") or "").split():
        if len(tok) >= 3:
            # letter boundaries, not \b: "_" counts as a word char, so \b misses "jane_doe.csv"
            needles.append(("name", re.compile(rf"(?<![a-z]){re.escape(tok)}(?![a-z])", re.I)))
    digits = re.sub(r"\D", "", pii.get("phone") or "")
    phone_variants = {d for d in (digits, digits[-10:]) if len(d) >= 7}   # with and without country code

    def walk(o, key=None):
        if key in ID_KEYS:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(k, str):
                    check(k)
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, str):
            check(o)

    def check(s: str):
        if EMAIL.search(s):
            raise PIILeakError("email-like string in packet")
        for kind, rx in needles:
            if rx.search(s):
                raise PIILeakError(f"account {kind} found in packet")
        sd = re.sub(r"\D", "", s)
        if any(v in sd for v in phone_variants):
            raise PIILeakError("account phone number found in packet")

    walk(packet)


class Egress:
    def __init__(self, db: Database, vault: Vault, consent: ConsentStore, tier2_url: str | None,
                 hmac_secret: str | None, egress_raw: str = "never", transport: httpx.BaseTransport | None = None,
                 clock=now_utc):
        self.db, self.vault, self.consent = db, vault, consent
        self.tier2_url, self.secret, self.egress_raw = tier2_url, hmac_secret, egress_raw
        self.transport = transport
        self.clock = clock

    # ------------------------------------------------------------ build
    def preview(self, s: Session, limit: int = 20) -> dict:
        events, retractions, withdrawals = self._collect(s, limit)
        return self._packet(s, events, retractions, withdrawals, packet_id="preview")

    def _collect(self, s: Session, limit: int):
        share = sorted(self.consent.shareable(s.account_id))
        events = []
        if share:
            ph = ",".join("?" * len(share))
            events = self.db.q(
                f"SELECT e.event_id, e.normalized, e.raw, e.raw_sha256 FROM biometric_events e "
                f"LEFT JOIN egress_ledger l ON l.event_id = e.event_id "
                f"WHERE e.account_id=? AND e.status='active' AND l.event_id IS NULL AND e.metric IN ({ph}) "
                f"AND json_extract(e.normalized,'$.quality.flags') NOT LIKE '%implausible%' "
                f"ORDER BY e.start_epoch_ms LIMIT ?", (s.account_id, *share, limit))
        retractions = [r["event_id"] for r in self.db.q(
            "SELECT l.event_id FROM egress_ledger l JOIN biometric_events e ON e.event_id=l.event_id "
            "WHERE e.account_id=? AND e.status='superseded' AND l.status_at_send='active' LIMIT ?", (s.account_id, limit))]
        sent_metrics = {r["metric"] for r in self.db.q(
            "SELECT DISTINCT e.metric FROM egress_ledger l JOIN biometric_events e ON e.event_id=l.event_id "
            "WHERE e.account_id=?", (s.account_id,))}
        announced = {r["metric"]: r["shared"] for r in self.db.q(
            "SELECT metric, shared FROM consent_announcements WHERE account_id=?", (s.account_id,))}
        shareable = set(share)
        withdrawals = sorted(m for m in sent_metrics if m not in shareable and announced.get(m, 1) == 1)
        return events, retractions, withdrawals

    def _packet(self, s, events, retractions, withdrawals, packet_id) -> dict:
        out_events = []
        for e in events:
            norm = json.loads(e["normalized"])
            norm["source"] = _clean_source(norm["source"])
            item = {"event_id": e["event_id"], "raw_sha256": e["raw_sha256"], **norm}
            if self.egress_raw == "scrubbed":
                item["raw"] = scrub_raw(json.loads(e["raw"]))
            out_events.append(item)
        return {"schema": PACKET_SCHEMA, "packet_id": packet_id, "subject_uid": s.subject_uid,
                "created_at": iso_utc(self.clock()), "events": out_events, "retractions": retractions,
                "consent_withdrawals": withdrawals}

    def package(self, s: Session) -> list[str]:
        """Move everything shareable and unsent into queued packets. Returns packet ids."""
        pii = self.vault.read_pii(s)
        ids = []
        while True:
            events, retractions, withdrawals = self._collect(s, MAX_EVENTS_PER_PACKET)
            if not (events or retractions or withdrawals):
                break
            pid = str(uuid.uuid4())
            packet = self._packet(s, events, retractions, withdrawals, pid)
            assert_no_pii(packet, pii)
            now = iso_utc(self.clock())
            with self.db.tx() as c:
                c.execute("INSERT INTO outbound_queue(packet_id, subject_uid, payload, event_count, next_attempt_at, "
                          "created_at) VALUES (?,?,?,?,?,?)",
                          (pid, s.subject_uid, canonical_json(packet), len(events), now, now))
                c.executemany("INSERT INTO egress_ledger(event_id, packet_id, status_at_send) VALUES (?,?,'active')",
                              [(e["event_id"], pid) for e in events])
                if retractions:
                    c.executemany("UPDATE egress_ledger SET status_at_send='superseded' WHERE event_id=?",
                                  [(r,) for r in retractions])
                states = {m: 0 for m in withdrawals}
                states.update({json.loads(e["normalized"])["metric"]: 1 for e in events})
                c.executemany("INSERT INTO consent_announcements(account_id, metric, shared) VALUES (?,?,?) "
                              "ON CONFLICT(account_id, metric) DO UPDATE SET shared=excluded.shared",
                              [(s.account_id, m, v) for m, v in states.items()])
            ids.append(pid)
            if not events and not retractions:   # withdrawals-only packet
                break
        return ids

    # ------------------------------------------------------------ deliver
    def sign(self, body: bytes, ts: str) -> str:
        return hmac.new((self.secret or "").encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()

    def flush(self, max_packets: int = 50) -> dict:
        if not self.tier2_url:
            n = self.db.one("SELECT COUNT(*) AS n FROM outbound_queue WHERE status='queued'")["n"]
            return {"sent": 0, "queued": n, "note": "TIER2_URL not set: packets stay queued (offline mode)"}
        now = self.clock()
        due = self.db.q("SELECT * FROM outbound_queue WHERE status='queued' AND next_attempt_at<=? "
                        "ORDER BY created_at LIMIT ?", (iso_utc(now), max_packets))
        sent = failed = dead = 0
        with httpx.Client(timeout=20.0, transport=self.transport) as http:
            for p in due:
                body = p["payload"].encode()
                ts = str(int(time.time()))
                try:
                    r = http.post(self.tier2_url, content=body, headers={
                        "Content-Type": "application/json", "Idempotency-Key": p["packet_id"],
                        "X-Tier1-Timestamp": ts, "X-Tier1-Signature": self.sign(body, ts)})
                    code = r.status_code
                except httpx.TransportError as e:
                    code, err = None, str(e)
                if code is not None and (200 <= code < 300 or code == 409):   # 409 = already received
                    self.db.x("UPDATE outbound_queue SET status='sent', sent_at=?, attempts=attempts+1 WHERE packet_id=?",
                              (iso_utc(self.clock()), p["packet_id"]))
                    sent += 1
                    continue
                attempts = p["attempts"] + 1
                permanent = code is not None and 400 <= code < 500 and code not in (408, 425, 429)
                if permanent or attempts >= MAX_ATTEMPTS:
                    self.db.x("UPDATE outbound_queue SET status='dead', attempts=?, last_error=? WHERE packet_id=?",
                              (attempts, f"HTTP {code}" if code else err, p["packet_id"]))
                    dead += 1
                else:
                    delay = min(6 * 3600, 30 * 2 ** (attempts - 1))
                    self.db.x("UPDATE outbound_queue SET attempts=?, next_attempt_at=?, last_error=? WHERE packet_id=?",
                              (attempts, iso_utc(now + timedelta(seconds=delay)), f"HTTP {code}" if code else err,
                               p["packet_id"]))
                    failed += 1
        return {"sent": sent, "retry_later": failed, "dead": dead}

    def queue_status(self) -> dict:
        rows = self.db.q("SELECT status, COUNT(*) AS n, SUM(event_count) AS ev FROM outbound_queue GROUP BY status")
        return {r["status"]: {"packets": r["n"], "events": r["ev"] or 0} for r in rows}


def verify_tier1_signature(secret: str, body: bytes, ts: str, sig: str, tolerance_s: int = 300) -> bool:
    """For the Tier 2 side: check a packet's signature and freshness."""
    try:
        if abs(time.time() - int(ts)) > tolerance_s:
            return False
    except ValueError:
        return False
    expected = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)

