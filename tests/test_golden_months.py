"""Golden months (spec 11): historical months with known inputs give the expected raw phase.

Inputs are approximate values for those months, typed from memory of the
published data, not FRED downloads (the build sandbox cannot reach FRED).
They check that the rules behave sensibly on realistic numbers; refresh them
from ALFRED vintages when the Phase 2 backtest loads real history.
"""

from __future__ import annotations

from conftest import monthly_input, weekly_input

from trader_desk.engines.m1_macro.classifier import select_phase


def ramp(a, b, n):
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def dec_2008():
    """Run of Jan 9, 2009 (December jobs report). Deep in the 2008-09 recession."""
    end = "2008-12"
    return {
        "sahm": monthly_input("sahm", [1.0], end=end),
        "claims_4wk": weekly_input("claims_4wk", ramp(310e3, 555e3, 52), end="2009-01-03"),
        "hy_oas": monthly_input("hy_oas", ramp(6.0, 19.0, 12), end=end),
        "ism_mfg": monthly_input("ism_mfg", [43.4, 38.9, 36.2, 32.4], end=end),
        "indpro": monthly_input("indpro", [100.0] + [99.0] * 11 + [92.4], end=end),
        "unrate": monthly_input("unrate", ramp(5.0, 7.2, 12), end=end),
        "curve_10y3m": monthly_input("curve_10y3m", [0.5] * 20 + [2.0, 2.5, 3.0, 2.4], end=end),
        "core_pce": monthly_input("core_pce", ramp(100.0, 101.9, 13), end=end),
        "fed_funds": monthly_input("fed_funds", ramp(4.9, 2.0, 13) + [2.0, 1.8, 1.5, 0.4, 0.2, 0.16], end=end),
        "ust_2y": monthly_input("ust_2y", [0.8], end=end),
    }


def jun_2019():
    """Run of Jul 5, 2019. Curve inverted, Fed on hold after the 2017-18 hikes; growth steady."""
    end = "2019-06"
    return {
        "sahm": monthly_input("sahm", [0.0], end=end),
        "claims_4wk": weekly_input("claims_4wk", [215e3] * 40 + [206e3] + [218e3] * 11, end="2019-06-29"),
        "hy_oas": monthly_input("hy_oas", [3.5, 3.4, 3.3, 3.4, 4.4, 5.0, 4.4, 4.1, 3.9, 3.8, 4.1, 4.0], end=end),
        "ism_mfg": monthly_input("ism_mfg", [55.3, 52.8, 52.1, 51.7], end=end),
        "indpro": monthly_input("indpro", [100.0] * 12 + [101.3], end=end),
        "unrate": monthly_input("unrate", [3.9, 3.8, 3.7, 3.8, 3.7, 3.9, 4.0, 3.8, 3.8, 3.6, 3.6, 3.7], end=end),
        "curve_10y3m": monthly_input("curve_10y3m", [0.9] * 20 + [-0.0 - 0.02, 0.05, -0.1, -0.2], end=end),
        "core_pce": monthly_input("core_pce", ramp(100.0, 101.6, 13), end=end),
        "fed_funds": monthly_input("fed_funds", [1.30, 1.41, 1.42, 1.51, 1.69, 1.70, 1.82, 1.91, 1.91, 1.95, 2.19,
                                                 2.20, 2.27, 2.40, 2.40, 2.41, 2.42, 2.39, 2.38], end=end),
        "ust_2y": monthly_input("ust_2y", [1.81], end=end),
    }


def jul_2009():
    """Run of Aug 7, 2009. Recovery under way, but Sahm and claims keep Recession first in the order."""
    end = "2009-07"
    return {
        "sahm": monthly_input("sahm", [2.5], end=end),
        "claims_4wk": weekly_input("claims_4wk", ramp(380e3, 650e3, 40) + ramp(620e3, 555e3, 12), end="2009-08-01"),
        "hy_oas": monthly_input("hy_oas", ramp(9.0, 18.0, 6) + ramp(16.0, 8.5, 6), end=end),
        "ism_mfg": monthly_input("ism_mfg", [40.1, 42.8, 44.8, 48.9], end=end),
        "indpro": monthly_input("indpro", [100.0] + [99.0] * 11 + [87.0], end=end),
        "unrate": monthly_input("unrate", ramp(5.8, 9.4, 12), end=end),
        "curve_10y3m": monthly_input("curve_10y3m", [3.4] * 24, end=end),
        "core_pce": monthly_input("core_pce", ramp(100.0, 101.3, 13), end=end),
        "fed_funds": monthly_input("fed_funds", [0.16] * 19, end=end),
        "ust_2y": monthly_input("ust_2y", [1.0], end=end),
    }


def test_dec_2008_is_recession(rules):
    raw, prov, ev = select_phase(rules, dec_2008(), early_eligible=False)
    assert raw == "recession" and not prov
    assert ev["recession"].met == 4


def test_jun_2019_is_mid_with_curve_and_fed_rules(rules):
    raw, prov, ev = select_phase(rules, jun_2019(), early_eligible=False)
    assert raw == "mid" and not prov
    met = {r.rule_id for r in ev["late"].rules if r.status == "met"}
    assert met == {"L3", "L4"}   # 2 of 5: one short of Late


def test_jul_2009_recession_order_beats_early(rules):
    raw, _, ev = select_phase(rules, jul_2009(), early_eligible=True)
    assert ev["early"].qualifies       # E1, E3, E4 met
    assert raw == "recession"          # but Recession is tested first
