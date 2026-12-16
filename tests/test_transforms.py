"""Transforms against hand-computed values (spec 9.1)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from conftest import monthly_input, weekly_input

from trader_desk.engines.m1_macro import transforms as tf
from trader_desk.engines.m1_macro.inputs import monthly_from_daily


def test_basic_monthly_transforms():
    inp = monthly_input("x", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13.2], end="2026-11")
    assert tf.level(inp) == 13.2
    assert tf.change_3m(inp) == pytest.approx(13.2 - 10)
    assert tf.level_3m_ago(inp) == 10
    assert tf.yoy_pct(inp) == pytest.approx(100 * (13.2 / 1 - 1))


def test_needs_return_no_data():
    inp = monthly_input("x", {"2026-08": 1.0, "2026-09": None, "2026-10": 2.0, "2026-11": 3.0})
    assert tf.change_3m(inp) == 2.0
    assert tf.above_low_3m(inp) is tf.NO_DATA        # a month missing inside the window
    assert tf.yoy_pct(inp) is tf.NO_DATA


def test_lows_and_windows():
    vals = [5, 4, 3, 3.5, 4, 4.2, 4.4, 4.1, 4.0, 4.3, 4.6, 4.8]
    inp = monthly_input("x", vals, end="2026-11")
    assert tf.above_low_12m(inp) == pytest.approx(1.8)
    assert tf.above_low_3m(inp) == pytest.approx(0.8)       # low of last 4 months = 4.0
    assert tf.low_3m_is_low_12m(inp) is False                 # 12m low is 3
    inp2 = monthly_input("x", [5, 5, 5, 5, 5, 5, 5, 5, 5, 3, 3.5, 4], end="2026-11")
    assert tf.low_3m_is_low_12m(inp2) is True
    # above_low_12m needs at least 10 of 12 months
    inp3 = monthly_input("x", [None, None, None, 1, 1, 1, 1, 1, 1, 1, 1, 2], end="2026-11")
    assert tf.above_low_12m(inp3) is tf.NO_DATA


def test_inverted_within_and_rise_from_low():
    inp = monthly_input("x", [-0.1] + [0.3] * 23, end="2026-11")
    assert tf.inverted_within(inp, window=24) is True
    assert tf.inverted_within(inp, window=12) is False
    ff = monthly_input("ff", [1.0, 0.5] + [1.0, 1.5, 2.0] + [2.0] * 14, end="2026-11")
    assert tf.rise_from_low(ff, window=18) == pytest.approx(1.5)


def test_fed_action(thresholds):
    up = monthly_input("ff", [3, 3, 3, 3, 3, 3, 3.5], end="2026-11")
    down = monthly_input("ff", [3, 3, 3, 3, 3, 3, 2.5], end="2026-11")
    flat = monthly_input("ff", [3, 3, 3, 3, 3, 3, 3.25], end="2026-11")
    assert tf.fed_action(up, thresholds=thresholds) == "tightening"
    assert tf.fed_action(down, thresholds=thresholds) == "easing"
    assert tf.fed_action(flat, thresholds=thresholds) == "on_hold"


def test_claims_pct_above_52w_low():
    vals = [200.0] * 50 + [230.0, 250.0]
    inp = weekly_input("c", vals, end="2026-12-05")
    assert tf.pct_above_low_52w(inp) == pytest.approx(25.0)
    short = weekly_input("c", [200.0] * 40, end="2026-12-05")
    assert tf.pct_above_low_52w(short) is tf.NO_DATA


def test_daily_month_rule_uses_last_complete_month():
    days = pd.bdate_range("2026-10-01", "2026-12-04")
    s = pd.Series(1.0, index=days)
    s[s.index.month == 11] = 2.0
    s[s.index.month == 12] = 9.0
    means, m = monthly_from_daily(s, date(2026, 12, 4))   # first-Friday as_of
    assert str(m) == "2026-11" and means[m] == 2.0
    assert pd.Period("2026-12", "M") not in means.index


def test_daily_month_with_few_values_is_missing():
    days = pd.bdate_range("2026-10-01", "2026-11-30")
    s = pd.Series(1.0, index=days)
    s = s[(s.index.month == 10) | (s.index.day < 8)]       # November has 5 values
    means, m = monthly_from_daily(s, date(2026, 12, 4))
    assert pd.isna(means[m])
