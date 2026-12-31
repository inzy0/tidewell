"""The one contract every bridge implements.

    connect(ctx, params)            -> ConnectResult      start pairing / OAuth / permission grant
    check_permissions(ctx)          -> PermissionReport   what the provider/OS currently allows
    sync(ctx, stream, cursor, win)  -> SyncPage           pull one page (or drain the push inbox)
    normalize(item, ctx)            -> [CanonicalRecord]  raw payload -> canonical records
    revoke(ctx)                     -> None               disconnect at the provider and forget tokens

A new wearable needs only a subclass registered in adapters/registry.py.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from ..canonical import CanonicalRecord


class AdapterError(Exception):
    """Base adapter failure."""


class TransientError(AdapterError):
    """Network, 5xx, 429: retry with backoff. retry_after in seconds if the provider said so."""

    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class AuthRevokedError(AdapterError):
    """401/403 or a revoked token: stop syncing this connection until the user reconnects."""


@dataclass
class Capabilities:
    metrics: frozenset[str]
    auth: str                       # oauth | os_permission | ble | file | none
    push_based: bool = False        # data arrives in raw_inbox instead of being pulled
    supports_backfill: bool = True
    max_history_days: int | None = None
    page_window_days: int = 7       # backfill chunk size


@dataclass
class AdapterContext:
    connection_id: str
    account_id: str
    secrets: dict[str, Any]
    permission_meta: dict[str, Any]
    now: datetime
    inbox_reader: Callable[[str, str | None, int], list[tuple[int, dict]]] | None = None
    pseudonymize: Callable[[str], str] | None = None
    allowed_metrics: set[str] = field(default_factory=set)   # consent.collect AND provider grant


@dataclass
class ConnectResult:
    status: str                                  # active | pending
    secrets: dict[str, Any] = field(default_factory=dict)
    granted_scopes: list[str] = field(default_factory=list)
    permission_meta: dict[str, Any] = field(default_factory=dict)
    authorization_url: str | None = None
    message: str | None = None


@dataclass
class PermissionReport:
    granted: set[str] = field(default_factory=set)
    denied: set[str] = field(default_factory=set)
    unknown: set[str] = field(default_factory=set)   # e.g. HealthKit read access is never disclosed
    provider_status: str | None = None               # active | revoked | expired | not_connected
    meta: dict[str, Any] = field(default_factory=dict)

    def state_for(self, metric: str) -> str:
        if metric in self.denied:
            return "denied"
        if metric in self.granted:
            return "granted"
        return "unknown"


@dataclass
class RawItem:
    stream: str
    payload: dict[str, Any]


@dataclass
class SyncWindow:
    start: datetime
    end: datetime

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


@dataclass
class SyncPage:
    items: list[RawItem]
    next_cursor: str | None = None
    has_more: bool = False


class DeviceAdapter(abc.ABC):
    adapter_id: str
    bridge: str
    provider: str
    display_name: str
    capabilities: Capabilities

    @abc.abstractmethod
    def connect(self, ctx: AdapterContext, params: dict[str, Any]) -> ConnectResult: ...

    @abc.abstractmethod
    def check_permissions(self, ctx: AdapterContext) -> PermissionReport: ...

    def streams(self, metrics: set[str]) -> list[str]:
        """Default: one stream per metric."""
        return sorted(metrics & self.capabilities.metrics)

    def stream_metrics(self, stream: str) -> set[str]:
        return {stream}

    @abc.abstractmethod
    def sync(self, ctx: AdapterContext, stream: str, cursor: str | None, window: SyncWindow) -> SyncPage: ...

    @abc.abstractmethod
    def normalize(self, item: RawItem, ctx: AdapterContext) -> list[CanonicalRecord]: ...

    @abc.abstractmethod
    def revoke(self, ctx: AdapterContext) -> None: ...

    def earliest_backfill(self, ctx: AdapterContext, requested: datetime) -> datetime:
        if self.capabilities.max_history_days is None:
            return requested
        return max(requested, ctx.now - timedelta(days=self.capabilities.max_history_days))

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "bridge": self.bridge,
            "provider": self.provider,
            "display_name": self.display_name,
            "metrics": sorted(self.capabilities.metrics),
            "auth": self.capabilities.auth,
            "push_based": self.capabilities.push_based,
            "max_history_days": self.capabilities.max_history_days,
        }


class PushAdapter(DeviceAdapter):
    """Base for bridges where data is pushed into raw_inbox (phone OS push, BLE, files, webhooks).
    sync() drains the inbox after the stored cursor (an inbox id)."""

    PAGE = 500

    def streams(self, metrics: set[str]) -> list[str]:
        return ["inbox"]

    def stream_metrics(self, stream: str) -> set[str]:
        return set(self.capabilities.metrics)

    def sync(self, ctx, stream, cursor, window):
        assert ctx.inbox_reader is not None
        rows = ctx.inbox_reader(ctx.connection_id, cursor, self.PAGE)
        items = [RawItem(stream, payload) for _, payload in rows]
        nxt = str(rows[-1][0]) if rows else cursor
        return SyncPage(items, nxt, has_more=len(rows) == self.PAGE)

    def revoke(self, ctx):
        return None
