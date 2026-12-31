"""Build web/public/demo/v2.json: a real Intelligence v2 run over the simulated sport watch.

The hosted demo (GitHub Pages) has no vault, so it shows this file. Every number in it comes from
the actual pipeline in tier1/intelligence.py; only the input data is simulated (MockTrainingWatch).
    python scripts/build_demo_v2.py
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tier1.adapters.registry import Registry  # noqa: E402
from tier1.config import Settings  # noqa: E402
from tier1.consent import ConsentStore  # noqa: E402
from tier1.crypto import InstallPepper  # noqa: E402
from tier1.db import Database  # noqa: E402
from tier1.intelligence import Intelligence  # noqa: E402
from tier1.sync_engine import SyncEngine  # noqa: E402
from tier1.vault import Vault  # noqa: E402


def main() -> Path:
    with tempfile.TemporaryDirectory() as d:
        st = Settings(data_dir=Path(d), demo_adapters=True, backfill_days=60)
        db = Database(st.db_path)
        vault = Vault(db, InstallPepper(st.pepper_path))
        consent = ConsentStore(db)
        registry = Registry(st)
        engine = SyncEngine(db, vault, consent, registry, backfill_days=60, rng=random.Random(7))
        s = vault.register_password("demo-builder", "not a real account", {})
        consent.preset(s.account_id, "full")
        cid = engine.create_connection(s, "mock:training_watch", {})["connection_id"]
        for _ in range(10):
            engine.sync_connection(s, cid)
        run = Intelligence(db, registry, engine).run(s, s.account_id, pull=False, trigger="demo build")
        db.close()
    run["demo_note"] = "Computed by the real engine from a simulated sport watch (60 days)."
    out = ROOT / "web" / "public" / "demo" / "v2.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(run, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return out


if __name__ == "__main__":
    p = main()
    print(p, p.stat().st_size, "bytes")
