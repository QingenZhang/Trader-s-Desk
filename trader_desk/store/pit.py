"""Point-in-time reads and the revision-aware upsert (design 4.2, spec 3 step 4).

Every engine reads through these helpers; nobody writes the as-of SQL by hand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

import duckdb
import pandas as pd

OPEN_END = date(9999, 12, 31)


def _d(value) -> date:
    if isinstance(value, date) and not isinstance(value, pd.Timestamp):
        return value
    return pd.Timestamp(value).date()


def series_asof(con: duckdb.DuckDBPyConnection, series_key: str, as_of: date | None = None) -> pd.Series:
    """Values of a series as they were known on `as_of` (latest when None).

    Index: obs_date as Timestamp; values may contain NaN (FRED's "." missing).
    """
    if as_of is None:
        rows = con.execute(
            "SELECT obs_date, value FROM observations WHERE series_key = ? AND realtime_end = ? ORDER BY obs_date",
            [series_key, OPEN_END],
        ).fetchall()
    else:
        rows = con.execute(
            """SELECT obs_date, value FROM observations
               WHERE series_key = ? AND realtime_start <= ? AND realtime_end >= ?
               ORDER BY obs_date""",
            [series_key, as_of, as_of],
        ).fetchall()
    if not rows:
        # Keep the DatetimeIndex even when empty, so callers can resample
        # without a special case (a series not entered or not yet known).
        return pd.Series(dtype=float, name=series_key, index=pd.DatetimeIndex([], name="obs_date"))
    idx = pd.DatetimeIndex([pd.Timestamp(r[0]) for r in rows], name="obs_date")
    return pd.Series([r[1] for r in rows], index=idx, dtype=float, name=series_key)


def last_vintage(con: duckdb.DuckDBPyConnection, series_key: str) -> date | None:
    row = con.execute(
        "SELECT max(realtime_start) FROM observations WHERE series_key = ?", [series_key]
    ).fetchone()
    return row[0] if row and row[0] else None


def first_known(con: duckdb.DuckDBPyConnection, series_key: str) -> pd.Series:
    """For each obs_date, the first date a non-missing value was known."""
    rows = con.execute(
        """SELECT obs_date, min(realtime_start) FROM observations
           WHERE series_key = ? AND value IS NOT NULL GROUP BY obs_date ORDER BY obs_date""",
        [series_key],
    ).fetchall()
    return pd.Series({pd.Timestamp(r[0]): r[1] for r in rows}, dtype=object)


@dataclass
class Version:
    obs_date: date
    value: float | None
    realtime_start: date
    realtime_end: date = OPEN_END


def _same(a: float | None, b: float | None) -> bool:
    a_missing = a is None or (isinstance(a, float) and math.isnan(a))
    b_missing = b is None or (isinstance(b, float) and math.isnan(b))
    if a_missing or b_missing:
        return a_missing and b_missing
    return abs(a - b) < 1e-9


def upsert_versions(
    con: duckdb.DuckDBPyConnection,
    series_key: str,
    versions: Iterable[Version],
    entered_by: str,
    run_id: str | None,
) -> tuple[int, int]:
    """Merge value versions into `observations`. Returns (rows_new, rows_revised).

    A version whose value matches the row in force on its start date changes
    nothing (so reruns, and FRED clipping realtime_start to the query window,
    are no-ops). A different value closes the row in force at the day before
    and opens a new row. Nothing is deleted.
    """
    by_date: dict[date, list[Version]] = {}
    for v in versions:
        v = Version(_d(v.obs_date), v.value, _d(v.realtime_start), _d(v.realtime_end))
        by_date.setdefault(v.obs_date, []).append(v)
    if not by_date:
        return 0, 0

    existing = con.execute(
        """SELECT obs_date, realtime_start, realtime_end, value FROM observations
           WHERE series_key = ? AND obs_date BETWEEN ? AND ?""",
        [series_key, min(by_date), max(by_date)],
    ).fetchall()
    stored: dict[date, list[list]] = {}
    for obs, start, end, value in existing:
        stored.setdefault(obs, []).append([start, end, value, False])  # last: dirty flag

    inserts: list[tuple] = []
    new_count = revised_count = 0
    for obs, incoming in by_date.items():
        rows = sorted(stored.get(obs, []), key=lambda r: r[0])
        had_rows = bool(rows)
        for v in sorted(incoming, key=lambda x: x.realtime_start):
            cover = next((r for r in rows if r[0] <= v.realtime_start <= r[1]), None)
            if cover is not None:
                if _same(cover[2], v.value):
                    if v.realtime_end < cover[1] and cover[1] == OPEN_END:
                        cover[1] = v.realtime_end
                        cover[3] = cover[3] if cover[3] == "new" else True
                    continue
                if cover[0] == v.realtime_start:
                    # Same vintage date, different value: the source corrected
                    # itself. Close nothing; record as a revision in place.
                    cover[2] = v.value
                    cover[3] = cover[3] if cover[3] == "new" else "value"
                    revised_count += 1
                    continue
                cover[1] = v.realtime_start - timedelta(days=1)
                cover[3] = cover[3] if cover[3] == "new" else True
            else:
                before = [r for r in rows if r[1] < v.realtime_start]
                prev = before[-1] if before else None
                if prev is not None and prev[1] == v.realtime_start - timedelta(days=1) and _same(prev[2], v.value):
                    prev[1] = v.realtime_end
                    if prev[3] != "new":
                        prev[3] = True
                    continue
            nxt = [r for r in rows if r[0] > v.realtime_start]
            end = v.realtime_end
            if nxt:
                end = min(end, nxt[0][0] - timedelta(days=1))
            row = [v.realtime_start, end, v.value, "new"]
            rows.append(row)
            rows.sort(key=lambda r: r[0])
            if had_rows or len(rows) > 1:
                revised_count += 1
            else:
                new_count += 1
            had_rows = True
        stored[obs] = rows

    # New rows are written from their final state, so a later version in the
    # same batch can still close or extend them.
    inserts = [(series_key, obs, r[2], r[0], r[1], entered_by, run_id)
               for obs, rows in stored.items() for r in rows if r[3] == "new"]
    updates = [
        (r[1], r[2], series_key, obs, r[0])
        for obs, rows in stored.items()
        for r in rows
        if r[3] in (True, "value")
    ]
    if updates:
        df = pd.DataFrame(updates, columns=["realtime_end", "value", "series_key", "obs_date", "realtime_start"])
        con.register("_pit_updates", df)
        con.execute(
            """UPDATE observations AS o SET realtime_end = u.realtime_end, value = u.value
               FROM _pit_updates AS u
               WHERE o.series_key = u.series_key AND o.obs_date = u.obs_date
                 AND o.realtime_start = u.realtime_start"""
        )
        con.unregister("_pit_updates")
    if inserts:
        df = pd.DataFrame(
            inserts,
            columns=["series_key", "obs_date", "value", "realtime_start", "realtime_end", "entered_by", "ingest_run_id"],
        )
        con.register("_pit_inserts", df)
        con.execute(
            """INSERT INTO observations (series_key, obs_date, value, realtime_start, realtime_end, entered_by, ingest_run_id)
               SELECT series_key, obs_date, value, realtime_start, realtime_end, entered_by, ingest_run_id FROM _pit_inserts"""
        )
        con.unregister("_pit_inserts")
    return new_count, revised_count
