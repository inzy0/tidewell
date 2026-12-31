import os
from pathlib import Path

import uvicorn

from .config import load_env_file

if __name__ == "__main__":
    # the .env next to the project, not the current folder, so the vault finds it wherever it is started from
    names = load_env_file(Path(__file__).resolve().parent.parent / ".env")
    if names:
        print("Loaded from .env: " + ", ".join(sorted(names)))
    from .api import create_app
    from .config import Settings, lan_urls
    settings = Settings()
    # localhost only unless TIER1_LAN=1: Tier 1 holds the PII vault. On the home network, devices other
    # than this computer can only claim a phone code and use the session it gives (see api.py).
    host = "0.0.0.0" if settings.lan else "127.0.0.1"
    if settings.lan:
        print("Home-network access is on. Phones can reach the vault at: " + (", ".join(lan_urls(settings.port)) or "no address found"))
    uvicorn.run(create_app(settings), host=host, port=settings.port)
