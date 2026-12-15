import numpy as np
import pandas as pd
import pytest

import data
from factor_sets import FACTOR_SETS
from model import comparison_table, fit, rolling_betas, to_monthly
from prep import excess_returns, factor_frames

DAILY_CSV = """This file was created by CMPT_ME_BEME_RETS_DAILY using the 202510 CRSP database.
The 1-month TBill return is from Ibbotson and Associates Inc.

,Mkt-RF,SMB,HML,RF
19260701,    0.09,   -0.25,   -0.27,    0.01
19260702,    0.45,   -0.33,   -0.06,    0.01
19260706,    0.17,    0.30,   -0.39,    0.01

Copyright 2025 Kenneth R. French
"""

MONTHLY_CSV = """This file was created by CMPT_ME_BEME_RETS using the 202510 CRSP database.

,Mkt-RF,SMB,HML,RF
192607,    2.89,   -2.55,   -2.39,    0.22
192608,    2.64,   -1.14,    3.81,    0.25

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RF
  1927,   29.47,   -2.46,   -3.75,    3.12
"""

MOM_CSV = """Missing data are indicated by -99.99 or -999.

,Mom
192701,   0.36
192702,  -99.99
"""


def test_parse_daily():
    df = data.parse_french_csv(DAILY_CSV)
    assert list(df.columns) == ["Mkt-RF", "SMB", "HML", "RF"]
    assert len(df) == 3
    assert df.index[0] == pd.Timestamp("1926-07-01")
    assert df.loc["1926-07-02", "Mkt-RF"] == pytest.approx(0.0045)


def test_parse_monthly_stops_before_annual_block():
    df = data.parse_french_csv(MONTHLY_CSV)
    assert len(df) == 2
    assert df.index[-1] == pd.Timestamp("1926-08-31")
    assert df.loc["1926-08-31", "HML"] == pytest.approx(0.0381)


def test_parse_missing_and_rename():
    df = data.parse_french_csv(MOM_CSV)
    assert list(df.columns) == ["MOM"]
    assert np.isnan(df.iloc[1, 0])


@pytest.fixture(scope="module")
def synth():
    return data.synthetic_dataset()


@pytest.mark.parametrize("freq", ["daily", "monthly"])
def test_recovers_known_betas(synth, freq):
    french = synth["french_daily"]
    if freq == "monthly":
        french = to_monthly(french)
    frames, rf = factor_frames(french, synth["etf_returns"], freq)
    y = excess_returns(synth["prices"]["DEMO-GROWTH"], rf, freq)
    res = fit("carhart", y, frames["carhart"], list(frames["carhart"].columns), freq)
    # Monthly has only ~180 points, so the small factors are too noisy to pin down.
    assert res.betas["Mkt-RF"] == pytest.approx(1.2, abs=0.05 if freq == "daily" else 0.15)
    if freq == "daily":
        assert res.betas["HML"] == pytest.approx(-0.5, abs=0.05)
    assert 0 < res.r2 < 1
    # CAPM fits worse than Carhart for a stock with other exposures.
    capm = fit("capm", y, frames["capm"], ["Mkt-RF"], freq)
    assert capm.r2 < res.r2


def test_every_set_fits(synth):
    frames, rf = factor_frames(synth["french_daily"], synth["etf_returns"], "daily")
    assert set(frames) == set(FACTOR_SETS)
    y = excess_returns(synth["prices"]["DEMO-VALUE"], rf, "daily")
    results = [fit(k, y, frames[k], list(frames[k].columns), "daily") for k in FACTOR_SETS]
    table = comparison_table(results, {k: s.label for k, s in FACTOR_SETS.items()})
    assert "R²" in table.index and "Alpha, annualized" in table.index
    assert list(frames["ff5"].columns) == ["Mkt-RF", "SMB", "HML", "RMW", "CMA"]
    # ETF set starts later than the academic sets.
    assert frames["etf"].index.min() > frames["ff3"].index.min()


def test_rolling_tracks_drift(synth):
    frames, rf = factor_frames(synth["french_daily"], None, "daily")
    y = excess_returns(synth["prices"]["DEMO-DRIFT"], rf, "daily")
    rb = rolling_betas(y, frames["ff3"], ["Mkt-RF", "SMB", "HML"], 252)
    assert {"Mkt-RF", "SMB", "HML", "R2"} <= set(rb.columns)
    # True HML loading drifts from -0.6 to +0.6.
    assert rb["HML"].iloc[:50].mean() < -0.3
    assert rb["HML"].iloc[-50:].mean() > 0.3


def test_rolling_too_short_returns_empty(synth):
    frames, rf = factor_frames(synth["french_daily"], None, "daily")
    y = excess_returns(synth["prices"]["DEMO-DRIFT"], rf, "daily").iloc[:100]
    assert rolling_betas(y, frames["capm"], ["Mkt-RF"], 252).empty


def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "CACHE_PATH", tmp_path / "c.duckdb")
    df = pd.DataFrame({"a": [1.0, 2.0]}, index=pd.DatetimeIndex(["2020-01-01", "2020-01-02"], name="date"))
    data._cache_put("px_BRK-B", df)
    got = data._cache_get("px_BRK-B", data.PRICE_MAX_AGE)
    pd.testing.assert_frame_equal(got, df, check_freq=False, check_index_type=False)
