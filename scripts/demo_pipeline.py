"""End-to-end demo of the Tier 1 pipeline with mock and sample data, no hardware needed.

    python scripts/demo_pipeline.py

1. creates a local vault account (PII encrypted), consent = collect all, share all but steps
2. pairs one device per bridge:
     direct  : mock Polar H10 over BLE  + real GATT bytes for a BP cuff + a CSV file drop
     OS      : mock Apple Health copy of the same strap + one HealthKit push payload
     cloud   : mock Oura ring via vendor cloud
3. syncs (incremental + backfill), deduplicates across sources
4. builds anonymized subject_uid packets and delivers them to the mock Tier 2 receiver
Writes a summary and a sample packet to out/demo/.
"""
from __future__ import annotations

import json
import random
import shutil
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from mock_tier2 import Receiver  # noqa: E402

from tier1.adapters.registry import Registry  # noqa: E402
from tier1.config import Settings  # noqa: E402
from tier1.consent import ConsentStore  # noqa: E402
from tier1.crypto import InstallPepper  # noqa: E402
from tier1.db import Database  # noqa: E402
from tier1.egress import Egress  # noqa: E402
from tier1.sync_engine import SyncEngine  # noqa: E402
from tier1.timeutil import iso_utc, now_utc  # noqa: E402
from tier1.vault import Vault  # noqa: E402

OUT = ROOT / "out" / "demo"
SECRET = "demo-shared-secret"


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    settings = Settings(data_dir=OUT / "vault", demo_adapters=True, backfill_days=14)
    db = Database(settings.db_path)
    vault = Vault(db, InstallPepper(settings.pepper_path))
    consent = ConsentStore(db)
    engine = SyncEngine(db, vault, consent, Registry(settings), backfill_days=14, rng=random.Random(42))

    s = vault.register_password("demo-user", "demo password 123",
                                {"display_name": "Demo Person", "email": "demo.person@example.org", "phone": "+1 555 0100 222"})
    consent.preset(s.account_id, "full")
    consent.set(s.account_id, "steps", collect=True, share=False)
    print(f"vault created, subject_uid={s.subject_uid}, consent={consent.state(s.account_id)}")

    conns = {}
    for a in ("mock:polar_ble", "mock:apple_health", "mock:oura_cloud", "os:healthkit", "ble:blood_pressure", "file:import"):
        params = {"address": "C4:7C:8D:6A:11:02", "name": "Generic BP cuff"} if a == "ble:blood_pressure" else {}
        conns[a] = engine.create_connection(s, a, params)["connection_id"]

    t = iso_utc(now_utc())
    engine.push(s, conns["os:healthkit"], "inbox", [{
        "type": "HKQuantityTypeIdentifierOxygenSaturation", "value": 0.97, "unit": "%", "start": t, "tz": "+05:30",
        "uuid": "hk-demo-1", "source": {"bundleId": "com.apple.health"}, "device": {"model": "Watch", "hardwareVersion": "Watch7,1"}}])
    bp = bytes([0x00]) + (124).to_bytes(2, "little") + (79).to_bytes(2, "little") + (94).to_bytes(2, "little")
    engine.push(s, conns["ble:blood_pressure"], "inbox", [{"char": "2a35", "hex": bp.hex(), "received_at": t}])
    engine.push(s, conns["file:import"], "inbox", [{
        "format": "csv", "filename": "demo_person_glucose_log.csv", "tz_offset": "+05:30",
        "text": "timestamp,glucose_mg_dl\n2026-12-30 07:45,96\n2026-12-30 13:10,141\n2026-12-30 20:30,118\n"}])

    for run in range(3):                         # three runs: incremental + two more backfill chunks
        reports = engine.sync_all(s)
    for r in reports:
        print(f"  {r['adapter_id']:<22} {r['status']:<10} " + ", ".join(
            f"{x['stream']}:{x['health']}" for x in r["streams"]))

    counts = {r["metric"]: {} for r in db.q("SELECT DISTINCT metric FROM biometric_events")}
    for r in db.q("SELECT metric, status, COUNT(*) n FROM biometric_events GROUP BY metric, status"):
        counts[r["metric"]][r["status"]] = r["n"]

    rx = Receiver(SECRET, OUT / "tier2")
    transport = httpx.MockTransport(lambda req: httpx.Response(*rx.receive(req.content, dict(req.headers))[:1]))
    egress = Egress(db, vault, consent, "http://tier2.mock/ingest", SECRET, transport=transport)
    pids = egress.package(s)
    delivery = egress.flush(max_packets=1000)
    sample = json.loads(db.one("SELECT payload FROM outbound_queue ORDER BY created_at")["payload"])
    sample["events"] = sample["events"][:3]

    summary = {"subject_uid": s.subject_uid, "events_by_metric": counts, "packets_built": len(pids),
               "delivery": delivery, "tier2_received_events": rx.subjects,
               "pii_in_any_packet": any(v in (OUT / "tier2" / "packets.jsonl").read_text()
                                        for v in ("Demo Person", "demo.person@example.org", "555 0100", s.account_id))}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
    (OUT / "sample_packet.json").write_text(json.dumps(sample, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "events_by_metric"}, indent=2))
    print("events by metric:", json.dumps(counts))
    print(f"wrote {OUT / 'summary.json'} and {OUT / 'sample_packet.json'}")


if __name__ == "__main__":
    main()
