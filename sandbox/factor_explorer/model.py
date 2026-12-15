"""Regression code: full-period and rolling factor regressions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.regression.rolling import RollingOLS

PERIODS_PER_YEAR = {"daily": 252, "monthly": 12}


@dataclass
class FitResult:
    set_key: str
    betas: pd.Series  # factor -> beta
    tstats: pd.Series  # factor -> t-stat (incl. "alpha")
    alpha_annual: float  # alpha annualized, as a fraction
    alpha_t: float
    r2: float
    adj_r2: float
    n_obs: int
    start: pd.Timestamp
    end: pd.Timestamp


def align(stock_excess: pd.Series, factors: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Join stock excess returns with the chosen factor columns, dropping gaps."""
    df = factors[cols].join(stock_excess.rename("y"), how="inner")
    return df.dropna()


def fit(
    set_key: str,
    stock_excess: pd.Series,
    factors: pd.DataFrame,
    cols: list[str],
    freq: str,
    hac_lags: int | None = None,
) -> FitResult:
    """OLS of stock excess return on factors, with Newey-West (HAC) t-stats.

    HAC standard errors guard against the autocorrelation and changing
    volatility that daily returns have; plain OLS t-stats overstate significance.
    """
    df = align(stock_excess, factors, cols)
    if len(df) < len(cols) + 10:
        raise ValueError(f"Only {len(df)} overlapping observations, too few to fit.")
    X = sm.add_constant(df[cols])
    if hac_lags is None:
        hac_lags = 5 if freq == "daily" else 3
    res = sm.OLS(df["y"], X).fit(cov_type="HAC", cov_kwds={"maxlags": hac_lags})
    ppy = PERIODS_PER_YEAR[freq]
    tstats = res.tvalues.rename({"const": "alpha"})
    return FitResult(
        set_key=set_key,
        betas=res.params.drop("const"),
        tstats=tstats,
        alpha_annual=float((1 + res.params["const"]) ** ppy - 1),
        alpha_t=float(tstats["alpha"]),
        r2=float(res.rsquared),
        adj_r2=float(res.rsquared_adj),
        n_obs=int(res.nobs),
        start=df.index.min(),
        end=df.index.max(),
    )


def rolling_betas(
    stock_excess: pd.Series, factors: pd.DataFrame, cols: list[str], window: int
) -> pd.DataFrame:
    """Rolling-window betas (one row per period end), plus rolling R²."""
    df = align(stock_excess, factors, cols)
    if len(df) < window:
        return pd.DataFrame(columns=[*cols, "R2"])
    X = sm.add_constant(df[cols])
    res = RollingOLS(df["y"], X, window=window, min_nobs=window).fit()
    out = res.params.drop(columns="const")
    out["R2"] = res.rsquared
    return out.dropna(how="all")


def comparison_table(results: list[FitResult], labels: dict[str, str]) -> pd.DataFrame:
    """Side-by-side table: one row per factor, one column per set, 'beta (t)' cells."""
    all_factors: list[str] = []
    for r in results:
        for f in r.betas.index:
            if f not in all_factors:
                all_factors.append(f)
    rows: dict[str, dict[str, str]] = {}
    for f in all_factors:
        rows[f] = {
            labels[r.set_key]: (f"{r.betas[f]:+.2f}  (t {r.tstats[f]:+.1f})" if f in r.betas else "")
            for r in results
        }
    rows["Alpha, annualized"] = {
        labels[r.set_key]: f"{r.alpha_annual:+.1%}  (t {r.alpha_t:+.1f})" for r in results
    }
    rows["R²"] = {labels[r.set_key]: f"{r.r2:.2f}" for r in results}
    rows["Observations"] = {labels[r.set_key]: f"{r.n_obs:,}" for r in results}
    rows["Period"] = {
        labels[r.set_key]: f"{r.start:%Y-%m} to {r.end:%Y-%m}" for r in results
    }
    return pd.DataFrame(rows).T


def to_monthly(daily_returns: pd.Series | pd.DataFrame):
    """Compound daily simple returns into calendar-month returns (month-end index)."""
    return (1 + daily_returns).resample("ME").prod(min_count=1) - 1
