"""Synthetic data so the page and tests run without network (FRED is not
reachable from every environment). Numbers are made up but shaped like the
real series: a recession in 2008-09 and 2020, a late-cycle stretch at the end.
Values are stamped with plausible release dates so point-in-time reads behave
as they would on real vintages.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from trader_desk import config, store
from trader_desk.ingest.runs import RunRecord
from trader_desk.store.pit import Version, upsert_versions

START = pd.Timestamp("2000-01-01")
RECESSIONS = [("2001-03", "2001-11"), ("2008-01", "2009-06"), ("2020-02", "2020-04")]


def _first_friday(ts: pd.Timestamp) -> date:
    d = ts.date().replace(day=1)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def _stress(months: pd.PeriodIndex) -> np.ndarray:
    """0..1 recession intensity per month, with a ramp before and decay after."""
    s = np.zeros(len(months))
    for a, b in RECESSIONS:
        pa, pb = pd.Period(a, "M"), pd.Period(b, "M")
        for i, m in enumerate(months):
            if pa <= m <= pb:
                s[i] = 1.0
            elif pb < m <= pb + 18:
                s[i] = max(s[i], 1 - (m - pb).n / 18)
            elif pa - 6 <= m < pa:
                s[i] = max(s[i], 0.3 * (1 - (pa - m).n / 6))
    return s


def monthly_frame(end: date) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    months = pd.period_range(START, pd.Period(end, "M") - 1, freq="M")
    n = len(months)
    stress = _stress(months)
    t = np.arange(n)
    late = np.clip((t - (n - 30)) / 30, 0, 1)  # gentle late-cycle drift in the last 30 months
    unrate = 4.2 + 4.5 * stress + 0.3 * late + rng.normal(0, 0.06, n)
    unrate = pd.Series(unrate).rolling(2, min_periods=1).mean().to_numpy()
    u3 = pd.Series(unrate).rolling(3, min_periods=1).mean()
    sahm = (u3 - u3.rolling(12, min_periods=1).min().shift(1).fillna(u3)).clip(lower=0).to_numpy()
    indpro = 100 * np.exp(np.cumsum(0.0015 - 0.012 * stress + rng.normal(0, 0.002, n)))
    core_pce = 100 * np.exp(np.cumsum(0.0019 + 0.0006 * late + rng.normal(0, 0.0005, n)))
    fed = np.clip(5.0 - 4.8 * pd.Series(stress).rolling(6, min_periods=1).max().to_numpy() + 0.5 * np.sin(t / 25), 0.05, 6)
    fed = np.round(fed * 4) / 4
    ism = 52 - 12 * stress + 2.0 * np.sin(t / 9) - 3 * late + rng.normal(0, 0.8, n)
    payems = 130000 + np.cumsum(150 - 600 * stress + rng.normal(0, 40, n))
    df = pd.DataFrame({
        "unrate": unrate.round(1), "sahm": sahm.round(2), "indpro": indpro.round(3),
        "core_pce": core_pce.round(3), "fed_funds": fed, "ism_mfg": ism.round(1),
        "payems": payems.round(0), "cpi": (core_pce * 1.02).round(3), "core_cpi": (core_pce * 1.01).round(3),
        "retail_sales": (300000 * indpro / 100).round(0), "m2": (5000 * np.exp(t * 0.005)).round(1),
        "baa": (6.5 + 2 * stress).round(2), "gs10": (4.0 - 1.5 * stress + 0.5 * np.sin(t / 30)).round(2),
        "tb3ms": (fed - 0.1).clip(0).round(2), "cfnai": (0.1 - 2.5 * stress + rng.normal(0, 0.2, n)).round(2),
        "usrec": (stress >= 1).astype(float),
    }, index=months)
    return df


def daily_frame(end: date, monthly: pd.DataFrame) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    days = pd.bdate_range(START, pd.Timestamp(end) - pd.Timedelta(days=1))
    per = days.to_period("M")
    stress = pd.Series(_stress(monthly.index), index=monthly.index).reindex(per, method="ffill").fillna(0).to_numpy()
    fed = monthly["fed_funds"].reindex(per, method="ffill").to_numpy()
    n = len(days)
    t = np.arange(n)
    late = np.clip((t - (n - 650)) / 650, 0, 1)
    curve = 1.6 - 2.0 * late - 1.2 * np.clip(stress - 0.5, 0, 1) + 0.4 * np.sin(t / 400) + rng.normal(0, 0.05, n)
    hy = 3.6 + 5.5 * stress + 0.4 * late + np.abs(rng.normal(0, 0.06, n))
    ust2 = fed - 0.15 + 0.3 * np.sin(t / 300) + rng.normal(0, 0.03, n)
    return pd.DataFrame({
        "curve_10y3m": curve.round(2), "hy_oas": hy.round(2), "ust_2y": ust2.round(2), "fed_funds_daily": fed,
        "ust_10y": (ust2 + curve * 0.6).round(2), "curve_10y2y": (curve * 0.6).round(2),
        "real_10y": (ust2 - 1.2).round(2), "breakeven_5y": (2.2 + 0.2 * np.sin(t / 200)).round(2),
        "baa_10y": (1.8 + 2 * stress).round(2), "ig_oas": (1.0 + 1.5 * stress).round(2),
        "dollar": (110 + 5 * np.sin(t / 500)).round(2), "wti": (70 + 15 * np.sin(t / 350)).round(2),
    }, index=days)


def weekly_frame(end: date, monthly: pd.DataFrame) -> pd.DataFrame:
    rng = np.random.default_rng(13)
    weeks = pd.date_range(START, pd.Timestamp(end) - pd.Timedelta(days=6), freq="W-SAT")
    per = weeks.to_period("M")
    stress = pd.Series(_stress(monthly.index), index=monthly.index).reindex(per, method="ffill").fillna(0).to_numpy()
    claims = 225000 + 330000 * stress + rng.normal(0, 4000, len(weeks))
    claims = pd.Series(claims).rolling(4, min_periods=1).mean().round(-2).to_numpy()
    return pd.DataFrame({"claims_4wk": claims, "fed_balance_sheet": (np.linspace(700000, 6800000, len(weeks)) + rng.normal(0, 20000, len(weeks))).round(0),
                         "nfci": (-0.4 + 1.2 * stress).round(3)}, index=weeks)


def quarterly_frame(end: date) -> pd.DataFrame:
    qs = pd.period_range(START, pd.Period(end, "Q") - 1, freq="Q")
    stress = _stress(pd.PeriodIndex([q.asfreq("M", "start") for q in qs]))
    return pd.DataFrame({"gdp_real": (2.3 - 6 * stress).round(1), "corp_profits": (1500 * np.exp(np.arange(len(qs)) * 0.012)).round(0)},
                        index=qs)


def synthetic_versions(end: date) -> dict[str, list[Version]]:
    """Every catalog series, with release-like realtime_start dates, known as of `end`."""
    m = monthly_frame(end)
    d = daily_frame(end, m)
    w = weekly_frame(end, m)
    q = quarterly_frame(end)
    out: dict[str, list[Version]] = {}
    lags = {"core_pce": 27, "indpro": 16, "ism_mfg": 1, "cpi": 12, "core_cpi": 12, "retail_sales": 15}
    for col in m.columns:
        vs = []
        for p, v in m[col].items():
            obs = p.start_time
            nxt = (p + 1).start_time
            if col in ("payems", "unrate", "sahm"):
                rt = _first_friday(nxt)
            elif col == "ism_mfg":
                rt = (nxt + pd.offsets.BDay(0)).date()
            else:
                rt = (nxt + pd.Timedelta(days=lags.get(col, 3))).date()
            if rt <= end:
                vs.append(Version(obs.date(), float(v), rt))
        out[col] = vs
    hy_start = pd.Timestamp(end) - pd.DateOffset(years=3)
    for col in d.columns:
        s = d[col]
        if col in ("hy_oas", "ig_oas"):
            s = s[s.index >= hy_start]
        out[col] = [Version(ts.date(), float(v), (ts + pd.Timedelta(days=1)).date()) for ts, v in s.items()
                    if (ts + pd.Timedelta(days=1)).date() <= end]
    for col in w.columns:
        out[col] = [Version(ts.date(), float(v), (ts + pd.Timedelta(days=5)).date()) for ts, v in w[col].items()
                    if (ts + pd.Timedelta(days=5)).date() <= end]
    for col in q.columns:
        out[col] = [Version(p.start_time.date(), float(v), (p + 1).start_time.date() + timedelta(days=28))
                    for p, v in q[col].items() if (p + 1).start_time.date() + timedelta(days=28) <= end]
    # ISM: only the last 27 months are entered by hand (design 6.2)
    cutoff = (pd.Period(end, "M") - 28).start_time.date()
    out["ism_mfg"] = [v for v in out["ism_mfg"] if v.obs_date > cutoff]
    return {k: v for k, v in out.items() if k in config.catalog()}


def load_into(con, end: date) -> RunRecord:
    from trader_desk.ingest.jobs import sync_catalog
    run = RunRecord(job="demo_synthetic")
    sync_catalog(con)
    for key, versions in synthetic_versions(end).items():
        src = "manual:demo" if key == "ism_mfg" else "demo"
        new, rev = upsert_versions(con, key, versions, entered_by=src, run_id=run.run_id)
        run.rows_new += new
        run.rows_revised += rev
        run.touched.append(key)
    run.save(con)
    return run


def build_demo(end: date):
    from trader_desk.engines.m1_macro.runner import run_m1
    from trader_desk.ingest import checks
    with store.write() as con:
        run = load_into(con, end)
        checks.run_checks(con, run.run_id, end, skip={"history_truncation"})  # demo history starts in 2000
    run_m1(end, fetch=False, write_notes=False)
    run_m1(end, mode="weekly", fetch=False, write_notes=False)
    return store.db_path()
