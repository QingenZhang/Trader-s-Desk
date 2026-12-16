"""Monthly values for the classifier (spec 9.1, design 6.4 step 1).

Each input becomes a `SeriesInput`: monthly values indexed by Period('M')
(missing months are NaN) and the month m the rules evaluate. Weekly claims
stay weekly. Daily series become calendar-month means; a complete month with
fewer than 10 daily values is missing, and the partial current month is never
used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb
import pandas as pd

from trader_desk import config
from trader_desk.store.pit import series_asof

MIN_DAILY_VALUES = 10


@dataclass
class SeriesInput:
    key: str
    frequency: str                # m, w, d (as stored)
    values: pd.Series             # monthly (PeriodIndex 'M') or weekly (DatetimeIndex)
    m: pd.Period | pd.Timestamp | None
    daily: pd.Series | None = None  # raw daily values, kept for alert 5

    @property
    def is_weekly(self) -> bool:
        return self.frequency == "w"

    def label(self) -> str | None:
        if self.m is None:
            return None
        return str(self.m) if isinstance(self.m, pd.Period) else self.m.date().isoformat()


def monthly_from_daily(daily: pd.Series, as_of: date) -> tuple[pd.Series, pd.Period]:
    last_complete = pd.Period(as_of, "M") - 1
    d = daily.dropna()
    if d.empty:
        return pd.Series(dtype=float), last_complete
    grouped = d.groupby(d.index.to_period("M"))
    means = grouped.mean()
    counts = grouped.count()
    means[counts < MIN_DAILY_VALUES] = float("nan")
    means = means[means.index <= last_complete]
    if not means.empty:
        full = pd.period_range(means.index[0], last_complete, freq="M")
        means = means.reindex(full)
    return means, last_complete


def to_monthly(raw: pd.Series) -> tuple[pd.Series, pd.Period | None]:
    if raw.empty:
        return pd.Series(dtype=float, index=pd.PeriodIndex([], freq="M")), None
    s = raw.copy()
    s.index = pd.DatetimeIndex(s.index).to_period("M")
    s = s[~s.index.duplicated(keep="last")]
    present = s.dropna()
    if present.empty:
        return s, None
    full = pd.period_range(s.index[0], s.index[-1], freq="M")
    return s.reindex(full), present.index[-1]


_AS_OF = "as_of"


def build_input(con: duckdb.DuckDBPyConnection, key: str, as_of: date, frequency: str | None = None,
                series_key: str | None = None, vintage: date | None | str = _AS_OF) -> SeriesInput:
    """`key` is the name rules use; `series_key` the stored series (they differ under a variant swap).

    `as_of` sets which month is evaluated; `vintage` which version of the
    data is read: the default is the data as known on `as_of`, None the
    latest stored values (used by `desk export --latest`, never by rules).
    """
    stored_key = series_key or key
    freq = frequency or config.catalog()[stored_key].frequency
    raw = series_asof(con, stored_key, as_of if vintage == _AS_OF else vintage)
    if freq == "d":
        values, m = monthly_from_daily(raw, as_of)
        return SeriesInput(key, freq, values, m, daily=raw.dropna())
    if freq == "w":
        s = raw.dropna()
        return SeriesInput(key, freq, raw, s.index[-1] if not s.empty else None)
    values, m = to_monthly(raw)
    lag = config.catalog()[stored_key].extra.get("expected_month_lag")
    if lag is not None:
        expected = pd.Period(as_of, "M") - int(lag)
        if m is None or m < expected:
            if not values.empty:
                values = values.reindex(pd.period_range(values.index[0], expected, freq="M"))
            m = expected  # the expected month is missing: rules read it as no data (design 6.2)
    return SeriesInput(key, freq, values, m)


def build_inputs(con: duckdb.DuckDBPyConnection, keys: dict[str, str], as_of: date,
                 vintage: date | None | str = _AS_OF) -> dict[str, SeriesInput]:
    """`keys` maps rule-facing names to stored series keys."""
    return {name: build_input(con, name, as_of, series_key=stored, vintage=vintage) for name, stored in keys.items()}
