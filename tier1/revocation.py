"""Tell 'permission silently revoked' apart from 'the user really had no activity'.

The hard case is HealthKit: iOS never reveals whether read access was denied, it
just returns no data. A real zero (a StepsRecord with count 0) is data; a missing
record is not. The detector uses:
  1. explicit signals: auth errors, provider status revoked/expired, OS permission denied
  2. history: how regularly this stream had data before (days with data / days observed)
  3. siblings: did other streams on the same connection deliver data in the same window
"""
from __future__ import annotations

from dataclasses import dataclass

DENSE = 0.6          # stream had data on >= 60% of observed days
MIN_WINDOW_H = 24    # do not judge emptiness on windows shorter than a day
MIN_EMPTY_RUNS = 2   # connection-wide silence must repeat before it is flagged


@dataclass
class StreamObservation:
    stream: str
    n_records: int
    window_hours: float
    permission: str = "unknown"         # granted | denied | unknown
    auth_error: bool = False
    provider_status: str | None = None  # active | revoked | expired | None
    history_density: float = 0.0        # 0..1
    consecutive_empty: int = 0          # including this run


def classify(obs: StreamObservation, siblings_with_data: int) -> tuple[str, str]:
    """Return (health, reason). health in ok | no_activity | suspected_revoked | revoked."""
    if obs.auth_error:
        return "revoked", "provider rejected credentials"
    if obs.provider_status in ("revoked", "expired"):
        return "revoked", f"provider connection {obs.provider_status}"
    if obs.permission == "denied":
        return "revoked", "permission not granted for this data type"
    if obs.n_records > 0:
        return "ok", "data received"
    if obs.window_hours < MIN_WINDOW_H or obs.history_density < DENSE:
        return "no_activity", "empty, but stream is sparse or window is short"
    if obs.permission == "granted":
        return "no_activity", "permission confirmed granted; device likely not worn or not synced"
    if siblings_with_data > 0:
        return "suspected_revoked", "this data type stopped while others still arrive (likely per-type permission removed)"
    if obs.consecutive_empty >= MIN_EMPTY_RUNS:
        return "suspected_revoked", "all data types silent on a normally dense connection (revoked, or phone not syncing)"
    return "no_activity", "first empty window on a dense stream; watching"
