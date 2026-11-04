from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC3 = timezone(timedelta(hours=3))


def parse_dt(value: datetime | str | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC3)
    return dt


def to_utc3(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC3)
    return dt.astimezone(UTC3)


def tz_label(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    offset = dt.utcoffset() or timedelta(0)
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    if minutes:
        return f"UTC{sign}{hours}:{minutes:02d}"
    return f"UTC{sign}{hours}"


def fmt_hm(dt: datetime | None) -> str:
    stamped = to_utc3(dt)
    if stamped is None:
        return "??:??"
    return stamped.strftime("%H:%M")


def fmt_heading(dt: datetime | None) -> str:
    stamped = to_utc3(dt)
    if stamped is None:
        return "??:??, ??.??.????"
    return stamped.strftime("%H:%M, %d.%m.%Y")


def fmt_bound(dt: datetime) -> str:
    return to_utc3(dt).strftime("%H:%M; %d.%m.%Y")  # type: ignore[union-attr]


def fmt_ref(dt: datetime | None) -> str:
    stamped = to_utc3(dt)
    if stamped is None:
        return "время не указано, UTC+3"
    return f"{stamped.strftime('%H:%M, %d.%m.%Y')}, UTC+3"


def in_period(moment: datetime | None, since: datetime, until: datetime) -> bool | None:
    """True/False if known, None if the moment itself is unknown."""
    if moment is None:
        return None
    current = to_utc3(moment)
    start = to_utc3(since)
    end = to_utc3(until)
    assert current and start and end
    return start <= current <= end


def same_utc3_clock(dt: datetime | None) -> bool:
    if dt is None or dt.tzinfo is None:
        return True
    return tz_label(dt) == "UTC+3"
