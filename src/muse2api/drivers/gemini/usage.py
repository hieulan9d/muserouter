"""Reads the text of gemini.google.com/usage (Vietnamese, surveyed 2026-12-23)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

_USED = re.compile(r"(\d+)(?:[.,]\d+)?\s*%")
_TIME = re.compile(r"Đặt lại (?:lúc|vào)\s*(?:(\d{1,2})\s*thg\s*(\d{1,2})\s*lúc\s*)?(\d{1,2}):(\d{2})")


def _reset_at(text: str, now: datetime) -> float | None:
    m = _TIME.search(text)
    if not m:
        return None
    day, month, hour, minute = m.groups()
    try:
        at = now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        if day:
            at = at.replace(day=1).replace(month=int(month)).replace(day=int(day))
            if at < now - timedelta(days=2):  # a January date read in December
                at = at.replace(year=at.year + 1)
        elif at < now - timedelta(minutes=5):  # a time that already went by is tomorrow's
            at += timedelta(days=1)
    except ValueError:
        return None
    return at.timestamp()


def parse_usage(text: str, now: float) -> dict[str, Any]:
    """Percent used and reset time of the current and the weekly allowance; None if not shown."""
    at = datetime.fromtimestamp(now)  # the page shows this computer's local time
    flat = " ".join(text.split())
    _, found, rest = flat.partition("Mức sử dụng hiện tại")
    current, _, week = rest.partition("Hạn mức hằng tuần")
    used, week_used = _USED.search(current), _USED.search(week.split("Tận hưởng")[0])
    return {
        "used": int(used[1]) if found and used else None,
        "resets_at": _reset_at(current, at),
        "week_used": int(week_used[1]) if week_used else None,
        "week_resets_at": _reset_at(week, at),
        "overage": bool(re.search(r"Sử dụng vượt mức\s+Đang bật", flat)),
    }
