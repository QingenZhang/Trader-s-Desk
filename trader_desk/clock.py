"""FRED's calendar date.

FRED's real-time dates are US Eastern calendar dates. A machine east of New
York (Asia, Europe) is already on tomorrow's date for part of the US day, and
FRED rejects a real-time date in its future. So every default "today" that
reaches FRED or names a run date comes from here, never from date.today().
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

FRED_TZ = ZoneInfo("America/New_York")


def fred_today() -> date:
    return datetime.now(FRED_TZ).date()
