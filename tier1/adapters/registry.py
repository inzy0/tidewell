from __future__ import annotations

from ..config import Settings
from .base import DeviceAdapter
from .ble_gatt import PROFILE_CHARS, BleGattAdapter
from .file_import import FileImportAdapter
from .mock import MockAdapter, MockTrainingWatch
from .open_wearables import PROVIDERS, OpenWearablesAdapter, OpenWearablesClient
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

    def catalog(self) -> dict[str, list[dict]]:
        ow_ready = bool(self.settings.ow_base_url and self.settings.ow_api_key)
        out: dict[str, list[dict]] = {"os_aggregator": [], "cloud_oauth": [], "direct_device": []}
        for a in self.adapters.values():
            d = a.describe()
            d["available"] = ow_ready if a.adapter_id.startswith("open_wearables:") else True
            d["demo"] = a.adapter_id.startswith("mock:")
            out[a.bridge].append(d)
        return out
