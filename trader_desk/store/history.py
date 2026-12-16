"""History and percentile helper (spec 7): every card shows its history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np
import pandas as pd

from trader_desk.store.pit import series_asof

PERIODS_PER_YEAR = {"d": 252, "w": 52, "m": 12, "q": 4}


@dataclass
class History:
    series: pd.Series                 # point-in-time series (transformed if asked)
    latest: float | None
    latest_date: pd.Timestamp | None
    changes: dict[int, float | None]  # change over 1, 3 and 12 periods
    percentile: float | None          # share of window at or below latest, 0-100
    window_min: float | None
    window_median: float | None
    window_max: float | None
    lookback: str


def native_transform(s: pd.Series, transform: str | None, frequency: str) -> pd.Series:
    """Card transforms on the series' native frequency."""
    s = s.dropna()
    if transform in (None, "level"):
        return s
    per_year = PERIODS_PER_YEAR[frequency]
    if transform == "yoy_pct":
        if frequency == "d":
            prior = s.reindex(s.index - pd.DateOffset(years=1), method="ffill").to_numpy()
            return pd.Series(100 * (s.to_numpy() / prior - 1), index=s.index).dropna()
        return (100 * (s / s.shift(per_year) - 1)).dropna()
    if transform == "change_1m":
        return s.diff().dropna()
    raise ValueError(f"unknown card transform {transform}")


def _window(s: pd.Series, lookback: str) -> pd.Series:
    if s.empty or lookback == "full":
        return s
    years = int(lookback.rstrip("y"))
    return s[s.index > s.index[-1] - pd.DateOffset(years=years)]


def percentile_of_latest(window: pd.Series) -> float | None:
    if window.empty:
        return None
    latest = window.iloc[-1]
    return float(100.0 * (window <= latest).sum() / len(window))


def history(
    con: duckdb.DuckDBPyConnection,
    series_key: str,
    as_of: date | None = None,
    lookback: str = "20y",
    transform: str | None = None,
    frequency: str = "m",
) -> History:
    raw = series_asof(con, series_key, as_of)
    s = native_transform(raw, transform, frequency)
    if s.empty:
        return History(s, None, None, {1: None, 3: None, 12: None}, None, None, None, None, lookback)
    changes = {k: (float(s.iloc[-1] - s.iloc[-1 - k]) if len(s) > k else None) for k in (1, 3, 12)}
    win = _window(s, lookback)
    return History(
        series=s,
        latest=float(s.iloc[-1]),
        latest_date=s.index[-1],
        changes=changes,
        percentile=percentile_of_latest(win),
        window_min=float(np.min(win)),
        window_median=float(np.median(win)),
        window_max=float(np.max(win)),
        lookback=lookback,
    )
