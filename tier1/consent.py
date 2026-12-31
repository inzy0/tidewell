"""Per-metric consent. Default is zero consent: nothing is collected or shared
until the user opts in. Every state (full, partial, zero) is a valid running state."""
from __future__ import annotations

from .db import Database
from .timeutil import iso_utc, now_utc
from .units import METRICS


class ConsentStore:
    def __init__(self, db: Database):
        self.db = db

    def matrix(self, account_id: str) -> dict[str, dict[str, bool]]:
        rows = {r["metric"]: r for r in self.db.q("SELECT * FROM consent_scopes WHERE account_id=?", (account_id,))}
        out = {}
        for m in METRICS:
            r = rows.get(m)
            out[m] = {"collect": bool(r and r["collect"]), "share": bool(r and r["share"])}
        return out

    def set(self, account_id: str, metric: str, collect: bool, share: bool):
        if metric not in METRICS:
            raise ValueError(f"unknown metric {metric}")
        share = bool(share and collect)  # cannot share what is not collected
        now = iso_utc(now_utc())
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO consent_scopes(account_id, metric, collect, share, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(account_id, metric) DO UPDATE SET collect=excluded.collect, share=excluded.share, "
                "updated_at=excluded.updated_at",
                (account_id, metric, int(collect), int(share), now))
            c.execute("INSERT INTO consent_log(account_id, metric, collect, share, changed_at) VALUES (?,?,?,?,?)",
                      (account_id, metric, int(collect), int(share), now))

    def set_many(self, account_id: str, values: dict[str, dict]):
        for m, v in values.items():
            self.set(account_id, m, bool(v.get("collect")), bool(v.get("share")))

    def preset(self, account_id: str, name: str):
        if name == "full":
            vals = {m: {"collect": True, "share": True} for m in METRICS}
        elif name == "zero":
            vals = {m: {"collect": False, "share": False} for m in METRICS}
        elif name == "local_only":
            vals = {m: {"collect": True, "share": False} for m in METRICS}
        else:
            raise ValueError(name)
        self.set_many(account_id, vals)

    def state(self, account_id: str) -> str:
        mx = self.matrix(account_id)
        n = sum(1 for v in mx.values() if v["collect"])
        if n == 0:
            return "zero"
        if n == len(mx) and all(v["share"] for v in mx.values()):
            return "full"
        return "partial"

    def collectable(self, account_id: str) -> set[str]:
        return {m for m, v in self.matrix(account_id).items() if v["collect"]}

    def shareable(self, account_id: str) -> set[str]:
        return {m for m, v in self.matrix(account_id).items() if v["share"]}
