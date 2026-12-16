"""Manual entry of series FRED does not carry, first ISM manufacturing PMI (design 6.2)."""

from __future__ import annotations

from datetime import date

import duckdb

from trader_desk.clock import fred_today
from trader_desk.ingest.runs import RunRecord
from trader_desk.store.pit import Version, series_asof, upsert_versions

LIMITS = {"ism_mfg": (25.0, 75.0)}


class EntryError(ValueError):
    pass


def enter_value(
    con: duckdb.DuckDBPyConnection,
    series_key: str,
    month: date,
    value: float,
    released: date,
    by: str = "troy",
    correct: bool = False,
    today: date | None = None,
) -> RunRecord:
    """Record one monthly value.

    `realtime_start` is the official release date, so the value counts as known
    on that day (design 4.2); the entry time is kept in `ingested_at`. A
    correction (`correct=True`) is known from the day it is entered, which
    closes the old row like any revision.
    """
    today = today or fred_today()
    month = month.replace(day=1)
    lo, hi = LIMITS.get(series_key, (float("-inf"), float("inf")))
    if not lo <= value <= hi:
        raise EntryError(f"{value} is outside the plausible range {lo:g} to {hi:g}")
    if released > today:
        raise EntryError(f"release date {released} is in the future")
    if released < month:
        raise EntryError(f"release date {released} is before the month it describes ({month:%Y-%m})")
    current = series_asof(con, series_key)
    exists = not current.empty and month in {ts.date() for ts in current.index}
    if exists and not correct:
        raise EntryError(f"{series_key} for {month:%Y-%m} is already entered; use --correct to replace it")
    start = today if exists else released
    run = RunRecord(job=f"manual_{series_key}")
    new, revised = upsert_versions(con, series_key, [Version(month, value, start)],
                                   entered_by=f"manual:{by}", run_id=run.run_id)
    run.rows_new, run.rows_revised = new, revised
    run.touched.append(series_key)
    run.save(con)
    return run


def entered_months(con: duckdb.DuckDBPyConnection, series_key: str = "ism_mfg") -> list[date]:
    s = series_asof(con, series_key).dropna()
    return [ts.date() for ts in s.index]
