"""Canonical metric registry and unit conversion.

Canonical units are SI or SI-derived (s, m, kg, kJ, degC, mmol/L). Three
clinical conventions are kept on purpose because converting them would make
the data harder for downstream readers to check, and each is exact to convert:
heart/respiratory rate in /min, blood pressure in mmHg, SpO2 in %.
Unit strings follow UCUM spelling.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class MetricSpec:
    unit: str                 # canonical UCUM unit
    kinds: tuple[str, ...]    # allowed record kinds
    tolerance_s: int          # dedup window for instant samples
    plausible: tuple[float, float] | None  # physiologically possible range in canonical unit
    description: str


METRICS: dict[str, MetricSpec] = {
    "heart_rate":       MetricSpec("/min", ("sample",), 30, (20, 260), "Heart rate"),
    "resting_hr":       MetricSpec("/min", ("sample", "daily_total"), 6 * 3600, (20, 200), "Resting heart rate"),
    "hrv_rmssd":        MetricSpec("ms", ("sample",), 300, (1, 400), "HRV, RMSSD"),
    "hrv_sdnn":         MetricSpec("ms", ("sample",), 300, (1, 400), "HRV, SDNN (HealthKit reports SDNN, not RMSSD)"),
    "spo2":             MetricSpec("%", ("sample",), 60, (50, 100), "Blood oxygen saturation"),
    "glucose":          MetricSpec("mmol/L", ("sample",), 120, (0.5, 40), "Blood glucose"),
    "bp_systolic":      MetricSpec("mm[Hg]", ("sample",), 120, (40, 300), "Blood pressure, systolic"),
    "bp_diastolic":     MetricSpec("mm[Hg]", ("sample",), 120, (20, 200), "Blood pressure, diastolic"),
    "respiratory_rate": MetricSpec("/min", ("sample",), 120, (2, 80), "Respiratory rate"),
    "body_temperature": MetricSpec("Cel", ("sample",), 300, (25, 45), "Body temperature"),
    "body_mass":        MetricSpec("kg", ("sample",), 3600, (1, 400), "Body mass"),
    "steps":            MetricSpec("{steps}", ("interval", "daily_total"), 0, (0, 200_000), "Steps"),
    "active_energy":    MetricSpec("kJ", ("interval", "daily_total"), 0, (0, 60_000), "Active energy"),
    "distance":         MetricSpec("m", ("interval", "daily_total"), 0, (0, 500_000), "Distance walking/running"),
    "sleep":            MetricSpec("s", ("session",), 0, (0, 24 * 3600), "Sleep session (value = time asleep)"),
    "workout":          MetricSpec("s", ("session",), 0, (0, 48 * 3600), "Workout session (value = duration)"),
}

# alias -> (canonical-family, factor or converter)
_GLUCOSE_MG_PER_MMOL = 18.0156  # molar mass of glucose 180.156 g/mol / 10


def _lin(f: float, offset: float = 0.0):
    return lambda v: v * f + offset


UNIT_ALIASES: dict[str, tuple[str, object]] = {
    # rates
    "/min": ("/min", _lin(1)), "bpm": ("/min", _lin(1)), "count/min": ("/min", _lin(1)),
    "beats/min": ("/min", _lin(1)), "brpm": ("/min", _lin(1)), "breaths/min": ("/min", _lin(1)),
    "hz": ("/min", _lin(60)),
    # time
    "ms": ("ms", _lin(1)), "s": ("s", _lin(1)), "sec": ("s", _lin(1)), "seconds": ("s", _lin(1)),
    "min": ("s", _lin(60)), "minutes": ("s", _lin(60)), "h": ("s", _lin(3600)), "hours": ("s", _lin(3600)),
    # fractions
    "%": ("%", _lin(1)), "percent": ("%", _lin(1)), "fraction": ("%", _lin(100)),
    # glucose
    "mmol/l": ("mmol/L", _lin(1)), "mg/dl": ("mmol/L", _lin(1 / _GLUCOSE_MG_PER_MMOL)),
    "mg_dl": ("mmol/L", _lin(1 / _GLUCOSE_MG_PER_MMOL)),
    # pressure
    "mmhg": ("mm[Hg]", _lin(1)), "mm[hg]": ("mm[Hg]", _lin(1)), "kpa": ("mm[Hg]", _lin(7.500615613))
    ,
    # temperature
    "cel": ("Cel", _lin(1)), "celsius": ("Cel", _lin(1)), "degc": ("Cel", _lin(1)), "c": ("Cel", _lin(1)),
    "degf": ("Cel", lambda v: (v - 32) * 5 / 9), "fahrenheit": ("Cel", lambda v: (v - 32) * 5 / 9),
    "k": ("Cel", _lin(1, -273.15)),
    # mass
    "kg": ("kg", _lin(1)), "g": ("kg", _lin(0.001)), "lb": ("kg", _lin(0.45359237)),
    "lbs": ("kg", _lin(0.45359237)),
    # counts
    "count": ("{steps}", _lin(1)), "{steps}": ("{steps}", _lin(1)), "steps": ("{steps}", _lin(1)),
    # energy
    "kj": ("kJ", _lin(1)), "j": ("kJ", _lin(0.001)), "kcal": ("kJ", _lin(4.184)), "cal": ("kJ", _lin(0.004184)),
    # distance
    "m": ("m", _lin(1)), "meters": ("m", _lin(1)), "km": ("m", _lin(1000)), "mi": ("m", _lin(1609.344)),
    "ft": ("m", _lin(0.3048)),
}


class UnitError(ValueError):
    pass


def to_canonical(metric: str, value: float, unit: str) -> float:
    """Convert value in `unit` to the metric's canonical unit. Raises UnitError."""
    spec = METRICS.get(metric)
    if spec is None:
        raise UnitError(f"unknown metric {metric!r}")
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        raise UnitError(f"non-finite value for {metric}")
    alias = UNIT_ALIASES.get(unit.strip().lower()) if unit else None
    if alias is None:
        raise UnitError(f"unknown unit {unit!r} for {metric}")
    family, conv = alias
    if family != spec.unit:
        raise UnitError(f"unit {unit!r} ({family}) does not fit {metric} ({spec.unit})")
    return float(conv(float(value)))  # type: ignore[operator]


def plausible(metric: str, value: float | None) -> bool:
    spec = METRICS[metric]
    if value is None or spec.plausible is None:
        return True
    lo, hi = spec.plausible
    return lo <= value <= hi
