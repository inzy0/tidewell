from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def now_utc() -> datetime:
    return datetime.now(UTC)


def parse_dt(value: str | int | float | datetime, assume_tz: timezone | None = None) -> datetime:
    """Parse ISO-8601 / epoch seconds / epoch ms into an aware datetime.

    Naive input is refused unless assume_tz is given: guessing a timezone is the
    most common silent error in wearable exports.
    """
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        v = float(value)
        dt = datetime.fromtimestamp(v / 1000 if v > 1e11 else v, UTC)
    else:
        s = value.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        if assume_tz is None:
            raise ValueError(f"timestamp without timezone: {value!r}")
        dt = dt.replace(tzinfo=assume_tz)
    return dt


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.astimezone(UTC).microsecond // 1000:03d}Z"


def epoch_ms(dt: datetime) -> int:
    return int(round(dt.timestamp() * 1000))


def offset_str(dt: datetime) -> str:
    off = dt.utcoffset() or timedelta(0)
    total = int(off.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


def parse_offset(s: str | None) -> timezone | None:
    if not s:
        return None
    if s in ("Z", "UTC"):
        return UTC
    m = _OFFSET_RE.match(s.strip())
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
