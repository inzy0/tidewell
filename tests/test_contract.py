import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("vendor_sync", ROOT / "scripts" / "vendor_sync.py")
vs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vs)

pytestmark = pytest.mark.skipif(not (ROOT / "vendor" / "open-wearables").exists(), reason="vendor not cloned")


def test_contract_matches_vendored_open_wearables():
    assert vs.contract_check() == []


def test_parsers_really_read_the_source():
    series = vs._read("schemas/enums/series_types.py")
    assert len(vs._enum_values(series, "SeriesType")) > 50
    assert {"active", "revoked", "expired"} <= vs._enum_values(vs._read("schemas/auth/connection_status.py"), "ConnectionStatus")
    assert "is_daily_total" in vs._class_fields(vs._read("schemas/responses/activity/data_point_responses.py"), "TimeSeriesSample")


def test_drift_is_reported(monkeypatch):
    monkeypatch.setitem(vs.SERIES_TO_METRIC, "made_up_series", "heart_rate")
    monkeypatch.setitem(vs.SERIES_TO_METRIC, "steps", "glucose")       # unit 'count' cannot become mmol/L
    problems = vs.contract_check()
    assert "SeriesType value removed: made_up_series" in problems
    assert any(p.startswith("unit for steps") for p in problems)
