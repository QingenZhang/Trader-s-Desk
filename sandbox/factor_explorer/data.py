"""Free data sources for the factor explorer, cached in a local DuckDB file.

- Factor returns: Ken French's data library (Dartmouth), daily and monthly CSVs.
- Prices: Yahoo Finance through yfinance (adjusted close, so dividends count).
- S&P 500 list: Wikipedia's constituents table.

The cache uses short-lived DuckDB connections so the Streamlit process never
holds the file open.
"""

from __future__ import annotations

import io
import os
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import requests

from factor_sets import ETF_BENCHMARK, ETF_FACTORS

FRENCH_BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = {
    ("ff3", "daily"): "F-F_Research_Data_Factors_daily_CSV.zip",
    ("ff3", "monthly"): "F-F_Research_Data_Factors_CSV.zip",
    ("ff5", "daily"): "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    ("ff5", "monthly"): "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    ("mom", "daily"): "F-F_Momentum_Factor_daily_CSV.zip",
    ("mom", "monthly"): "F-F_Momentum_Factor_CSV.zip",
}
SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
USER_AGENT = "trader-desk-factor-explorer/0.1"

CACHE_PATH = Path(os.environ.get("FACTOR_EXPLORER_CACHE", Path(__file__).parent / ".cache" / "explorer.duckdb"))
FACTOR_MAX_AGE = timedelta(days=7)  # French updates the library monthly
PRICE_MAX_AGE = timedelta(hours=12)


# ---------------------------------------------------------------- cache


def _connect():
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(CACHE_PATH))
    con.execute("CREATE TABLE IF NOT EXISTS fetches (key VARCHAR PRIMARY KEY, fetched_at TIMESTAMP)")
    return con


def _cache_get(key: str, max_age: timedelta) -> pd.DataFrame | None:
    table = _table_name(key)
    with _connect() as con:
        row = con.execute("SELECT fetched_at FROM fetches WHERE key = ?", [key]).fetchone()
        if row is None or datetime.now() - row[0] > max_age:
            return None
        df = con.execute(f'SELECT * FROM "{table}"').df()
    return df.set_index("date").sort_index()


def _cache_put(key: str, df: pd.DataFrame) -> None:
    table = _table_name(key)
    frame = df.copy()
    frame.index.name = "date"
    frame = frame.reset_index()
    with _connect() as con:
        con.register("frame", frame)
        con.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM frame')
        con.unregister("frame")
        con.execute(
            "INSERT OR REPLACE INTO fetches VALUES (?, ?)", [key, datetime.now()]
        )


def _table_name(key: str) -> str:
    return "c_" + "".join(ch if ch.isalnum() else "_" for ch in key.lower())


# ---------------------------------------------------------------- Ken French


def parse_french_csv(text: str) -> pd.DataFrame:
    """Parse one of Ken French's CSVs into a frame of decimal returns.

    The files have free-text notes at the top, a header row, then rows keyed
    by YYYYMMDD (daily) or YYYYMM (monthly). Monthly files then repeat the data
    annually after a blank line; we keep only the first block.
    """
    lines = text.splitlines()
    header: list[str] | None = None
    rows: list[list[str]] = []
    started = False
    prev = ""
    for line in lines:
        parts = [p.strip() for p in line.split(",")]
        key = parts[0]
        is_data = key.isdigit() and len(key) in (6, 8)
        if is_data:
            if not started:
                header = [p.strip() for p in prev.split(",")][1:]
                started = True
            rows.append(parts)
        elif started:
            break
        if line.strip():
            prev = line
    if not rows or header is None:
        raise ValueError("No data rows found in Ken French file.")
    width = len(rows[0][0])
    fmt = "%Y%m%d" if width == 8 else "%Y%m"
    idx = pd.to_datetime([r[0] for r in rows], format=fmt)
    if width == 6:
        idx = idx + pd.offsets.MonthEnd(0)
    values = np.array([[float(x) for x in r[1 : len(header) + 1]] for r in rows])
    df = pd.DataFrame(values / 100.0, index=idx, columns=header)
    df.index.name = "date"
    # Missing values are coded -99.99 / -999 in some files.
    df = df.mask(df <= -0.99)
    return df.rename(columns={"Mom": "MOM", "Mkt-RF": "Mkt-RF"})


def _download_french(name: str) -> pd.DataFrame:
    resp = requests.get(FRENCH_BASE + name, timeout=60, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        member = zf.namelist()[0]
        text = zf.read(member).decode("latin-1")
    return parse_french_csv(text)


def french_factors(freq: str) -> pd.DataFrame:
    """All academic factors for one frequency, in one frame.

    Columns: Mkt-RF, SMB, HML, RF (from the 3-factor file), MOM, and the
    5-factor file's own SMB/HML/RMW/CMA under an "ff5:" prefix, because Fama and
    French build SMB and HML slightly differently in the 5-factor model.
    """
    key = f"french_{freq}"
    cached = _cache_get(key, FACTOR_MAX_AGE)
    if cached is not None:
        return cached
    ff3 = _download_french(FRENCH_FILES[("ff3", freq)])
    ff5 = _download_french(FRENCH_FILES[("ff5", freq)])
    mom = _download_french(FRENCH_FILES[("mom", freq)])
    mom.columns = ["MOM"]
    ff5 = ff5.drop(columns=["RF"]).add_prefix("ff5:")
    out = ff3.join(mom, how="left").join(ff5, how="left")
    _cache_put(key, out)
    return out


# ---------------------------------------------------------------- prices


def daily_prices(tickers: list[str], start: str = "1990-01-01") -> pd.DataFrame:
    """Adjusted daily closes for each ticker, one column per ticker."""
    import yfinance as yf

    frames = {}
    for t in tickers:
        key = f"px_{t}"
        cached = _cache_get(key, PRICE_MAX_AGE)
        if cached is None:
            hist = yf.Ticker(t).history(start=start, auto_adjust=True)
            if hist.empty:
                raise ValueError(f"No price data for {t}.")
            s = hist["Close"].copy()
            s.index = pd.DatetimeIndex(s.index.tz_localize(None).normalize(), name="date")
            cached = s.to_frame("close")
            _cache_put(key, cached)
        frames[t] = cached["close"]
    return pd.DataFrame(frames).sort_index()


def etf_returns_daily() -> pd.DataFrame:
    """Daily returns of SPY and the iShares factor ETFs behind the custom set."""
    tickers = [ETF_BENCHMARK, *ETF_FACTORS.values()]
    return daily_prices(tickers).pct_change(fill_method=None).iloc[1:]


def etf_spreads(etf_returns: pd.DataFrame) -> pd.DataFrame:
    """Custom factors: each factor ETF's return minus SPY's, at the frame's frequency.

    Compute this after resampling to monthly, not before, so each month's
    spread is the difference of the two compounded returns.
    """
    out = pd.DataFrame(
        {name: etf_returns[etf] - etf_returns[ETF_BENCHMARK] for name, etf in ETF_FACTORS.items()}
    )
    return out.dropna(how="all")


# ---------------------------------------------------------------- universe


def sp500_tickers() -> pd.DataFrame | None:
    """Current S&P 500 constituents (ticker, name, sector), or None if unreachable."""
    key = "sp500"
    cached = _cache_get(key, timedelta(days=7))
    if cached is not None:
        return cached.reset_index(drop=True)
    try:
        html = requests.get(SP500_URL, timeout=30, headers={"User-Agent": USER_AGENT}).text
        table = pd.read_html(io.StringIO(html), attrs={"id": "constituents"})[0]
    except Exception:
        return None
    df = table.rename(columns={"Symbol": "ticker", "Security": "name", "GICS Sector": "sector"})[
        ["ticker", "name", "sector"]
    ]
    # Yahoo writes class shares with a dash (BRK-B), Wikipedia with a dot.
    df["ticker"] = df["ticker"].str.replace(".", "-", regex=False)
    df = df.sort_values("ticker").reset_index(drop=True)
    _cache_put(key, df.set_index(pd.RangeIndex(len(df))))
    return df


# ---------------------------------------------------------------- demo data


def synthetic_dataset(seed: int = 7, years: int = 15) -> dict[str, pd.DataFrame]:
    """Fake but realistic-looking data for offline use and tests.

    Returns {"french_daily", "etf_returns", "prices"} with a few made-up stocks
    whose true factor loadings are known (and drift over time for DEMO-DRIFT).
    """
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-11-30", periods=252 * years, name="date")
    n = len(idx)
    vols = {"Mkt-RF": 0.011, "SMB": 0.005, "HML": 0.006, "MOM": 0.008, "RMW": 0.004, "CMA": 0.004}
    f = pd.DataFrame({k: rng.normal(0.0002, v, n) for k, v in vols.items()}, index=idx)
    f["RF"] = 0.00008
    french = f[["Mkt-RF", "SMB", "HML", "RF", "MOM"]].copy()
    for c in ["SMB", "HML", "RMW", "CMA"]:
        french[f"ff5:{c}"] = f[c] + rng.normal(0, 0.0005, n)
    spy = f["Mkt-RF"] + f["RF"] + rng.normal(0, 0.0005, n)
    spreads = {
        "SIZE": 0.6 * f["SMB"] + rng.normal(0, 0.002, n),
        "VLUE": 0.6 * f["HML"] + rng.normal(0, 0.002, n),
        "MTUM": 0.5 * f["MOM"] + rng.normal(0, 0.002, n),
        "QUAL": 0.5 * f["RMW"] + rng.normal(0, 0.002, n),
        "USMV": -0.25 * f["Mkt-RF"] + rng.normal(0, 0.002, n),
    }
    etf = pd.DataFrame({"SPY": spy, **{k: spy + v for k, v in spreads.items()}}, index=idx)
    etf = etf.iloc[252 * 3 :]  # the ETFs have a shorter history
    drift = np.linspace(-0.6, 0.6, n)
    specs = {
        "DEMO-GROWTH": {"Mkt-RF": 1.2, "SMB": -0.2, "HML": -0.5, "MOM": 0.1, "RMW": 0.2},
        "DEMO-VALUE": {"Mkt-RF": 0.9, "SMB": 0.1, "HML": 0.7, "MOM": -0.1, "CMA": 0.3},
        "DEMO-DRIFT": {"Mkt-RF": 1.0, "HML": drift},
    }
    prices = {}
    for name, loads in specs.items():
        r = f["RF"] + rng.normal(0, 0.012, n)
        for k, b in loads.items():
            r = r + np.asarray(b) * f[k]
        prices[name] = 100 * (1 + r).cumprod()
    return {"french_daily": french, "etf_returns": etf, "prices": pd.DataFrame(prices, index=idx)}
