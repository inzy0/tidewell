import os

import uvicorn

from .api import create_app

if __name__ == "__main__":
    # localhost only: Tier 1 holds the PII vault and must not be reachable from the network
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.getenv("TIER1_PORT", "8780")))
