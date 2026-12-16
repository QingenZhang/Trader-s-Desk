"""Turn raw downloads into regression inputs: per-set factor frames and excess returns."""

from __future__ import annotations

import pandas as pd

from data import etf_spreads
from factor_sets import FACTOR_SETS
from model import to_monthly


def factor_frames(
    french: pd.DataFrame, etf_returns: pd.DataFrame | None, freq: str
) -> tuple[dict[str, pd.DataFrame], pd.Series]:
    """Per-set factor frames with display column names, plus the risk-free rate.

    `french` must already be at `freq`. `etf_returns` is daily and is
    resampled here when freq is monthly.
    """
    rf = french["RF"]
    frames: dict[str, pd.DataFrame] = {}
    spreads = None
    if etf_returns is not None and not etf_returns.empty:
        er = to_monthly(etf_returns) if freq == "monthly" else etf_returns
        spreads = etf_spreads(er)
    for key, fs in FACTOR_SETS.items():
        if fs.source == "ff5":
            cols = {("ff5:" + c if c != "Mkt-RF" else c): c for c in fs.factors}
            frames[key] = french[list(cols)].rename(columns=cols)
        elif fs.source == "ff3":
            frames[key] = french[list(fs.factors)]
        elif fs.source == "etf":
            if spreads is None:
                continue
            frames[key] = french[["Mkt-RF"]].join(spreads, how="inner")[list(fs.factors)]
        frames[key] = frames[key].dropna()
    return frames, rf


def excess_returns(prices: pd.Series, rf: pd.Series, freq: str) -> pd.Series:
    """Stock return minus the risk-free rate, at `freq`."""
    r = prices.pct_change(fill_method=None).iloc[1:]
    if freq == "monthly":
        r = to_monthly(r)
        # Drop the current, incomplete month.
        last = prices.dropna().index.max()
        if last < (last + pd.offsets.MonthEnd(0)) - pd.Timedelta(days=3):
            r = r.iloc[:-1]
    joined = pd.concat([r.rename("r"), rf.rename("rf")], axis=1, join="inner").dropna()
    return (joined["r"] - joined["rf"]).rename("excess")
