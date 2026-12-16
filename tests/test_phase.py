"""Phase selection, missing-data thresholds, provisional flag, regime (design 6.4, 6.6)."""

from __future__ import annotations

import pytest
from conftest import monthly_input, weekly_input

from trader_desk.engines.m1_macro.classifier import regime_of, select_phase

END = "2026-11"


def quiet_inputs():
    """Mid-cycle inputs: no rule of any phase met."""
    return {
        "sahm": monthly_input("sahm", [0.1], end=END),
        "claims_4wk": weekly_input("claims_4wk", [200.0] * 52, end="2026-12-05"),
        "hy_oas": monthly_input("hy_oas", [4.0] * 12, end=END),
        "ism_mfg": monthly_input("ism_mfg", [52.0] * 4, end=END),
        "indpro": monthly_input("indpro", [100.0] * 12 + [102.0], end=END),
        "unrate": monthly_input("unrate", [4.0] * 9 + [4.2, 4.4, 4.6], end=END),   # rising: E2, L1 not met
        "curve_10y3m": monthly_input("curve_10y3m", [0.8] * 24, end=END),          # E3, L3 not met
        "core_pce": monthly_input("core_pce", [100.0] * 12 + [102.0], end=END),
        "fed_funds": monthly_input("fed_funds", [3.0] * 19, end=END),
        "ust_2y": monthly_input("ust_2y", [3.0] * 3, end=END),
    }


def test_quiet_inputs_give_mid(rules):
    raw, prov, evals = select_phase(rules, quiet_inputs(), early_eligible=False)
    assert raw == "mid" and not prov
    assert all(e.met == 0 for e in evals.values())


def recession_inputs():
    inp = quiet_inputs()
    inp["sahm"] = monthly_input("sahm", [0.6], end=END)
    inp["hy_oas"] = monthly_input("hy_oas", [7.0] * 12, end=END)
    return inp


def test_recession_wins_over_late(rules):
    inp = recession_inputs()
    # also make Late qualify: core PCE high, curve inverted, fed hiked
    inp["core_pce"] = monthly_input("p", [100.0] * 12 + [103.0], end=END)
    inp["curve_10y3m"] = monthly_input("c", [-0.5] * 24, end=END)
    inp["fed_funds"] = monthly_input("f", [1.0] * 6 + [2.0] * 13, end=END)
    raw, _, evals = select_phase(rules, inp, early_eligible=False)
    assert evals["late"].qualifies
    assert raw == "recession"


def early_inputs():
    inp = quiet_inputs()
    inp["ism_mfg"] = monthly_input("ism", [45.0, 46, 48, 49], end=END)
    inp["unrate"] = monthly_input("u", [6.0] * 12, end=END)
    inp["curve_10y3m"] = monthly_input("c", [2.0] * 24, end=END)
    return inp


def test_early_only_when_eligible(rules):
    assert select_phase(rules, early_inputs(), early_eligible=True)[0] == "early"
    raw, _, evals = select_phase(rules, early_inputs(), early_eligible=False)
    assert raw == "mid" and not evals["early"].eligible


def test_one_recession_rule_missing_needs_2_of_3(rules):
    inp = quiet_inputs()
    inp["sahm"] = monthly_input("sahm", [0.6], end=END)
    inp["hy_oas"] = monthly_input("hy", {"2026-11": None})
    inp["hy_oas"].m = None
    raw, prov, evals = select_phase(rules, inp, early_eligible=False)
    assert evals["recession"].no_data == 1 and evals["recession"].needs == 2
    assert raw == "mid"
    assert prov  # with HY in, Recession might have had 2 of 4


def test_missing_rule_that_cannot_matter_is_not_provisional(rules):
    inp = quiet_inputs()
    inp["ism_mfg"] = monthly_input("ism", {"2026-11": None})
    inp["ism_mfg"].m = None
    raw, prov, evals = select_phase(rules, inp, early_eligible=False)
    # R4 not met (industrial production up); E1 no data but Early not eligible
    assert evals["recession"].no_data == 0
    assert raw == "mid" and not prov


def test_two_late_rules_missing(rules):
    inp = quiet_inputs()
    inp["core_pce"] = monthly_input("p", [100.0] * 12 + [103.0], end=END)       # L2 met
    inp["curve_10y3m"] = monthly_input("c", [-0.5] * 24, end=END)               # L3 met
    inp["hy_oas"] = monthly_input("hy", {"2026-11": None}); inp["hy_oas"].m = None   # L5 (and R3, E4) no data
    inp["fed_funds"] = monthly_input("f", {"2026-11": None}); inp["fed_funds"].m = None  # L4 no data
    raw, prov, evals = select_phase(rules, inp, early_eligible=False)
    assert evals["late"].no_data == 2 and evals["late"].needs == 2
    assert raw == "late" and prov   # won on the reduced threshold


def test_unknown_falls_through_as_provisional(rules):
    inp = quiet_inputs()
    for k in ("sahm", "hy_oas"):
        inp[k] = monthly_input(k, {"2026-11": None}); inp[k].m = None
    inp["claims_4wk"] = weekly_input("c", [200.0] * 10, end="2026-12-05")   # too short: no data
    raw, prov, evals = select_phase(rules, inp, early_eligible=False)
    assert evals["recession"].needs == "unknown"
    assert raw == "mid" and prov


def test_regime_market_path_wins_when_it_signals(rules):
    t = rules["thresholds"]
    inp = quiet_inputs()
    inp["fed_funds"] = monthly_input("f", [3.0] * 6 + [3.5], end=END)   # Fed: tightening
    inp["ust_2y"] = monthly_input("y", [2.8], end=END)                  # 2y - ff = -0.7: market prices cuts
    r = regime_of(rules, inp)
    assert r.fed_action == "tightening" and r.market_path == "easing" and r.regime == "easing"
    inp["ust_2y"] = monthly_input("y", [3.6], end=END)                  # inside the band
    assert regime_of(rules, inp).regime == "tightening"
    inp["fed_funds"] = monthly_input("f", [3.0] * 7, end=END)
    inp["ust_2y"] = monthly_input("y", [3.0], end=END)
    assert regime_of(rules, inp).regime == "on_hold"
