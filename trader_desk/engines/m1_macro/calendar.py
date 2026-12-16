"""m1_run_calendar: the jobs-report date each monthly run belongs to (design 7).

For month M, `as_of` is the first PAYEMS vintage that holds month M-1. Where
no plausible vintage exists (before ALFRED's payrolls history), the first
Friday of M stands in, flagged `fallback`. A month whose payrolls have not
been published yet is not in the calendar: its run is not due.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import pandas as pd

from trader_desk.store.pit import first_known

PAYROLLS = "payems"
MAX_PLAUSIBLE_LAG_DAYS = 45  # a vintage later than this after M starts is not the first release


def first_friday(month: date) -> date:
    d = month.replace(day=1)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def compute_calendar(known: pd.Series, start: date, end: date) -> list[tuple[date, date, str]]:
    """Rows (month, as_of, source) for run months start..end (inclusive), skipping months not yet due.

    `known` maps each payrolls obs_date to the first date it was known. Values
    loaded before ALFRED's payrolls history all carry the first vintage date,
    so a date equal to that first vintage and long after the month is treated
    as unknown and gets the first-Friday fallback. A late but genuine release
    (a government shutdown) keeps its real date.
    """
    rows = []
    first_vintage = min(known.values) if len(known) else None
    last_obs = known.index[-1] if len(known) else None
    for p in pd.period_range(pd.Period(start, "M"), pd.Period(end, "M"), freq="M"):
        month = p.start_time.date()
        prior = (p - 1).start_time
        first = known.get(prior)
        if first is not None:
            clipped = first == first_vintage and (first - month).days > MAX_PLAUSIBLE_LAG_DAYS
            if clipped:
                rows.append((month, first_friday(month), "fallback"))
            else:
                rows.append((month, first, "payems_vintage"))
        elif last_obs is None or prior < known.index[0]:
            rows.append((month, first_friday(month), "fallback"))
        # else: payrolls for M-1 not published yet, so the run is not due
    return rows


def refresh(con: duckdb.DuckDBPyConnection, start: date, end: date, run_id: str | None = None) -> list[tuple]:
    rows = compute_calendar(first_known(con, PAYROLLS), start, end)
    for month, as_of, source in rows:
        con.execute(
            """INSERT INTO m1_run_calendar (month, as_of, source, ingest_run_id) VALUES (?, ?, ?, ?)
               ON CONFLICT (month) DO UPDATE SET as_of = excluded.as_of, source = excluded.source,
                   ingest_run_id = excluded.ingest_run_id""",
            [month, as_of, source, run_id],
        )
    return rows
