import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tier1.adapters.registry import Registry  # noqa: E402
from tier1.config import Settings  # noqa: E402
from tier1.consent import ConsentStore  # noqa: E402
from tier1.crypto import InstallPepper  # noqa: E402
from tier1.db import Database  # noqa: E402
from tier1.egress import Egress  # noqa: E402
from tier1.sync_engine import SyncEngine  # noqa: E402
from tier1.vault import Vault  # noqa: E402

import random  # noqa: E402

PII = {"display_name": "Zarina Quellbrook", "email": "zarina.q@example.org", "phone": "+91 98765 43210"}


class Clock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock(datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))


@pytest.fixture
def stack(tmp_path, clock):
    settings = Settings(data_dir=tmp_path, demo_adapters=True, backfill_days=30)
    db = Database(settings.db_path)
    vault = Vault(db, InstallPepper(settings.pepper_path))
    consent = ConsentStore(db)
    registry = Registry(settings)
    engine = SyncEngine(db, vault, consent, registry, backfill_days=30, clock=clock, rng=random.Random(7))
    egress = Egress(db, vault, consent, None, "test-secret", clock=clock)
    s = vault.register_password("zarina", "correct horse battery", PII)

    class S:
        pass

    st = S()
    st.settings, st.db, st.vault, st.consent, st.registry, st.engine, st.egress, st.s, st.clock = (
        settings, db, vault, consent, registry, engine, egress, s, clock)
    return st
