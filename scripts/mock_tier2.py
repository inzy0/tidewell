"""Mock Tier 2 (research backend) receiver.

    python scripts/mock_tier2.py      listens on http://127.0.0.1:8790/ingest

Checks what a real Tier 2 should check: HMAC signature + freshness, idempotency
(a repeated packet_id answers 409), schema, and that no field looks like PII.
Accepted packets are appended to out/tier2/packets.jsonl.
Set TIER2_URL=http://127.0.0.1:8790/ingest and TIER2_HMAC_SECRET on the Tier 1 side.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tier1.egress import PACKET_SCHEMA, verify_tier1_signature  # noqa: E402

OUT = ROOT / "out" / "tier2"
EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
ALLOWED_TOP = {"schema", "packet_id", "subject_uid", "created_at", "events", "retractions", "consent_withdrawals"}
FORBIDDEN_KEYS = {"account_id", "connection_id", "email", "phone", "display_name", "name", "access_token",
                  "refresh_token", "address"}


class Receiver:
    def __init__(self, secret: str, out_dir: Path = OUT):
        self.secret = secret
        self.out = out_dir
        self.seen: set[str] = set()
        self.subjects: dict[str, int] = {}

    def receive(self, body: bytes, headers: dict) -> tuple[int, str]:
        h = {k.lower(): v for k, v in headers.items()}
        if not verify_tier1_signature(self.secret, body, h.get("x-tier1-timestamp", ""), h.get("x-tier1-signature", "")):
            return 401, "bad signature"
        pkt = json.loads(body)
        if pkt.get("schema") != PACKET_SCHEMA or set(pkt) - ALLOWED_TOP:
            return 422, f"unexpected packet shape: {sorted(set(pkt) - ALLOWED_TOP)}"
        pid = h.get("idempotency-key") or pkt["packet_id"]
        if pid in self.seen:
            return 409, "duplicate"

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in FORBIDDEN_KEYS:
                        raise ValueError(f"forbidden key {k}")
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
            elif isinstance(o, str) and EMAIL.search(o):
                raise ValueError("email-like value")
        try:
            walk(pkt)
        except ValueError as e:
            return 422, f"PII check failed: {e}"
        self.seen.add(pid)
        self.subjects[pkt["subject_uid"]] = self.subjects.get(pkt["subject_uid"], 0) + len(pkt["events"])
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.out / "packets.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(pkt) + "\n")
        return 202, "accepted"


def main():
    import uvicorn
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    rx = Receiver(os.environ.get("TIER2_HMAC_SECRET", "dev-secret"))
    app = FastAPI(title="Mock Tier 2")

    @app.post("/ingest")
    async def ingest(request: Request):
        code, msg = rx.receive(await request.body(), dict(request.headers))
        return JSONResponse({"result": msg}, status_code=code)

    @app.get("/subjects")
    def subjects():
        return rx.subjects

    uvicorn.run(app, host="127.0.0.1", port=8790)


if __name__ == "__main__":
    main()
