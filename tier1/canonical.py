"""Canonical record: the one shape every bridge produces.

normalized = brand-independent, canonical units, UTC timestamps + the local offset.
raw        = the provider payload exactly as received (kept in Tier 1).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .timeutil import epoch_ms, iso_utc, offset_str
from .units import METRICS, plausible

SCHEMA_VERSION = "1.0"
BRIDGES = ("os_aggregator", "cloud_oauth", "direct_device")
METHODS = ("measured", "derived", "provider_computed", "user_entered")


class RecordError(ValueError):
    pass


@dataclass
class Source:
    bridge: str
    provider: str
    device_model: str | None = None
    device_type: str | None = None   # watch, ring, band, phone, strap, meter, scale, cgm, unknown
    app: str | None = None           # writer app inside an aggregator (e.g. "Connect" in HealthKit)
    device_id: str | None = None     # pseudonymized before egress

    def key(self) -> str:
        return "|".join([self.bridge, self.provider, self.device_model or "", self.app or ""])


@dataclass
class Quality:
    confidence: float = 0.9
    method: str = "measured"
    sampling_rate_hz: float | None = None
    sampling_interval_s: float | None = None
    flags: list[str] = field(default_factory=list)


@dataclass
class CanonicalRecord:
    metric: str
    kind: str
    start: datetime
    end: datetime
    value: float | None
    source: Source
    quality: Quality = field(default_factory=Quality)
    components: dict[str, Any] = field(default_factory=dict)
    native_id: str | None = None
    tz_offset: str | None = None
    raw: Any = None   # the part of the provider payload this record came from (None = the whole item)

    def validate(self) -> "CanonicalRecord":
        spec = METRICS.get(self.metric)
        if spec is None:
            raise RecordError(f"unknown metric {self.metric!r}")
        if self.kind not in spec.kinds:
            raise RecordError(f"kind {self.kind!r} not allowed for {self.metric}")
        for name, dt in (("start", self.start), ("end", self.end)):
            if not isinstance(dt, datetime) or dt.tzinfo is None:
                raise RecordError(f"{name} must be timezone-aware")
        if self.end < self.start:
            raise RecordError("end before start")
        if self.source.bridge not in BRIDGES:
            raise RecordError(f"unknown bridge {self.source.bridge!r}")
        if self.quality.method not in METHODS:
            raise RecordError(f"unknown method {self.quality.method!r}")
        if self.value is not None:
            if not math.isfinite(self.value):
                raise RecordError("value is not finite")
            if not plausible(self.metric, self.value) and "implausible" not in self.quality.flags:
                self.quality.flags.append("implausible")
                self.quality.confidence = min(self.quality.confidence, 0.1)
        self.quality.confidence = max(0.0, min(1.0, float(self.quality.confidence)))
        if self.tz_offset is None:
            self.tz_offset = offset_str(self.start)
        return self

    def local_date(self) -> str:
        from .timeutil import parse_offset

        tz = parse_offset(self.tz_offset) or self.start.tzinfo
        return self.start.astimezone(tz).date().isoformat()

    def normalized(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "metric": self.metric,
            "kind": self.kind,
            "start_utc": iso_utc(self.start),
            "end_utc": iso_utc(self.end),
            "tz_offset": self.tz_offset,
            "local_date": self.local_date(),
            "value": None if self.value is None else round(self.value, 6),
            "unit": METRICS[self.metric].unit,
            "components": self.components,
            "source": {
                "bridge": self.source.bridge,
                "provider": self.source.provider,
                "device_model": self.source.device_model,
                "device_type": self.source.device_type,
                "app": self.source.app,
                "device_id": self.source.device_id,
            },
            "quality": {
                "confidence": round(self.quality.confidence, 4),
                "method": self.quality.method,
                "sampling_rate_hz": self.quality.sampling_rate_hz,
                "sampling_interval_s": self.quality.sampling_interval_s,
                "flags": sorted(set(self.quality.flags)),
            },
        }

    def event_id(self, connection_id: str) -> str:
        """Deterministic id: re-syncing the same data never creates a second row."""
        if self.native_id:
            basis = f"{connection_id}|{self.metric}|{self.native_id}"
        else:
            basis = "|".join([connection_id, self.metric, self.kind, str(epoch_ms(self.start)),
                              str(epoch_ms(self.end)), repr(self.value), self.source.key()])
        return hashlib.sha256(basis.encode()).hexdigest()[:32]


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def raw_hash(raw: Any) -> str:
    return hashlib.sha256(canonical_json(raw).encode()).hexdigest()
