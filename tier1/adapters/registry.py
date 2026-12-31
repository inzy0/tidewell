from __future__ import annotations

from ..config import Settings
from .base import DeviceAdapter
from .ble_gatt import PROFILE_CHARS, BleGattAdapter
from .file_import import FileImportAdapter
from .mock import MockAdapter, MockTrainingWatch
import time

from .open_wearables import FALLBACKS, PROVIDERS, OpenWearablesAdapter, OpenWearablesClient
from .os_aggregator import HealthConnectAdapter, HealthKitAdapter


class Registry:
    def __init__(self, settings: Settings, ow_transport=None):
        self.settings = settings
        self._ow_transport = ow_transport
        self.adapters: dict[str, DeviceAdapter] = {}
        for a in (HealthKitAdapter(), HealthConnectAdapter()):
            self.add(a)
        for p in PROVIDERS:
            self.add(OpenWearablesAdapter(p, self._ow_client))
        for prof in PROFILE_CHARS:
            self.add(BleGattAdapter(prof))
        self.add(FileImportAdapter())
        if settings.demo_adapters:
            self.add(MockAdapter("mock:polar_ble", "direct_device", "mock_polar_h10", "Demo: chest strap over BLE",
                                 "Polar H10", device_type="strap"))
            self.add(MockAdapter("mock:apple_health", "os_aggregator", "mock_healthkit", "Demo: Apple Health copy",
                                 "Watch7,1", app="com.polar.polarflow", hr_lag_s=12))
            self.add(MockAdapter("mock:oura_cloud", "cloud_oauth", "mock_oura", "Demo: ring via vendor cloud",
                                 "Oura Gen4", metrics=("heart_rate", "resting_hr", "sleep"), hr_lag_s=40,
                                 device_type="ring"))
            self.add(MockTrainingWatch())

    def add(self, a: DeviceAdapter):
        self.adapters[a.adapter_id] = a

    def get(self, adapter_id: str) -> DeviceAdapter:
        try:
            return self.adapters[adapter_id]
        except KeyError:
            raise KeyError(f"unknown adapter {adapter_id}") from None

    def _ow_client(self) -> OpenWearablesClient:
        if getattr(self, "_ow", None) is None:
            s = self.settings
            if not (s.ow_base_url and s.ow_api_key):
                from .base import AdapterError
                raise AdapterError("Open Wearables is not configured (set OW_BASE_URL and OW_API_KEY)")
            self._ow = OpenWearablesClient(s.ow_base_url, s.ow_api_key, transport=self._ow_transport)
        return self._ow

    def ow_status(self) -> tuple[bool, str | None]:
        """(ready, reason). Checked live (cached 20 s), because a configured instance can still be switched off."""
        s = self.settings
        if not (s.ow_base_url and s.ow_api_key):
            return False, "Open Wearables isn't set up on this vault"
        now = time.monotonic()
        cached = getattr(self, "_ow_seen", None)
        if cached and now - cached[0] < 20:
            return cached[1], cached[2]
        ok = self._ow_client().alive()
        reason = None if ok else f"Open Wearables isn't running at {s.ow_base_url}"
        self._ow_seen = (now, ok, reason)
        return ok, reason

    def fallbacks(self, adapter_id: str, phone_ok: bool = True) -> tuple[list[str], str | None]:
        """Ways in that don't need Open Wearables, for an open_wearables:<provider> adapter. When a phone can't reach
        this vault yet, phone routes go last, so the first one offered works straight away."""
        if not adapter_id.startswith("open_wearables:"):
            return [], None
        ids, help_ = FALLBACKS.get(adapter_id.split(":", 1)[1], (["file:import"], None))
        ids = [i for i in ids if i in self.adapters]
        if not phone_ok:
            ids = [i for i in ids if not i.startswith("os:")] + [i for i in ids if i.startswith("os:")]
        return ids, help_

    def catalog(self, phone_ok: bool = True) -> dict[str, list[dict]]:
        ow_ready, ow_reason = self.ow_status()
        out: dict[str, list[dict]] = {"os_aggregator": [], "cloud_oauth": [], "direct_device": []}
        for a in self.adapters.values():
            d = a.describe()
            d["available"] = True
            if a.adapter_id.startswith("open_wearables:"):
                fb, help_ = self.fallbacks(a.adapter_id, phone_ok)
                d["ow_ready"] = ow_ready
                if not ow_ready:     # still offered: pairing switches to a way in that works here
                    d["unavailable_reason"] = ow_reason
                    d["fallbacks"] = [{"adapter_id": i, "name": self.adapters[i].display_name} for i in fb]
                    d["fallback_help"] = help_
                    d["available"] = bool(fb)
            d["demo"] = a.adapter_id.startswith("mock:")
            out[a.bridge].append(d)
        return out
