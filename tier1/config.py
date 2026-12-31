from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(v: str | None, default=False) -> bool:
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("TIER1_DATA_DIR", Path.home() / ".tier1-vault")))
    # Bridge 2: self-hosted Open Wearables
    ow_base_url: str | None = field(default_factory=lambda: os.getenv("OW_BASE_URL"))      # e.g. http://localhost:8000
    ow_api_key: str | None = field(default_factory=lambda: os.getenv("OW_API_KEY"))
    ow_webhook_secret: str | None = field(default_factory=lambda: os.getenv("OW_WEBHOOK_SECRET"))  # whsec_...
    # Tier 2 research backend
    tier2_url: str | None = field(default_factory=lambda: os.getenv("TIER2_URL"))          # e.g. https://.../ingest
    tier2_hmac_secret: str | None = field(default_factory=lambda: os.getenv("TIER2_HMAC_SECRET"))
    egress_raw: str = field(default_factory=lambda: os.getenv("TIER1_EGRESS_RAW", "never"))  # never | scrubbed
    demo_adapters: bool = field(default_factory=lambda: _bool(os.getenv("TIER1_DEMO"), True))
    backfill_days: int = field(default_factory=lambda: int(os.getenv("TIER1_BACKFILL_DAYS", "30")))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vault.sqlite3"

    @property
    def pepper_path(self) -> Path:
        return self.data_dir / "install.pepper"
