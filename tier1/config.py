from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(v: str | None, default=False) -> bool:
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


# The public interface (GitHub Pages) talks to the vault on this computer; only these sites may.
PUBLIC_ORIGIN = "https://inzy0.github.io"


def lan_urls(port: int) -> list[str]:
    """This computer's address on the home network. Connecting a UDP socket sends nothing."""
    import socket
    ips = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
            so.connect(("10.255.255.255", 1))
            ips.append(so.getsockname()[0])
    except OSError:
        pass
    try:
        ips += [i for i in socket.gethostbyname_ex(socket.gethostname())[2] if i not in ips]
    except OSError:
        pass
    private = [i for i in ips if i.startswith(("192.168.", "10.")) or
               (i.startswith("172.") and 16 <= int(i.split(".")[1]) <= 31)]
    return [f"http://{i}:{port}" for i in private]


def load_env_file(path: Path) -> list[str]:
    """Read KEY=VALUE lines from a local .env (kept out of git). Real environment variables win.
    Returns the names it set, never the values."""
    if not path.is_file():
        return []
    done = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            done.append(k)
    return done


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
    # phone pairing: TIER1_LAN=1 listens on the home network too; TIER1_PUBLIC_URL is an https address
    # in front of the vault (a tunnel or a server). Off by default: the vault stays on this computer.
    lan: bool = field(default_factory=lambda: _bool(os.getenv("TIER1_LAN"), False))
    public_url: str | None = field(default_factory=lambda: (os.getenv("TIER1_PUBLIC_URL") or "").rstrip("/") or None)
    port: int = field(default_factory=lambda: int(os.getenv("TIER1_PORT", "8780")))
    allowed_origins: list[str] = field(default_factory=lambda: [o.strip().rstrip("/") for o in os.getenv(
        "TIER1_ALLOWED_ORIGINS", PUBLIC_ORIGIN).split(",") if o.strip()])

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vault.sqlite3"

    @property
    def pepper_path(self) -> Path:
        return self.data_dir / "install.pepper"
