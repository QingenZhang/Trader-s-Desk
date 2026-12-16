"""Rules at, above and below threshold; three-valued logic (design 6.3)."""

from __future__ import annotations

import pytest
from conftest import monthly_input, weekly_input

from trader_desk.engines.m1_macro.rules import MET, NO_DATA, NOT_MET, combine, evaluate_rule

END = "2026-11"


def rule(rules_cfg, rid):
    for phase, p in rules_cfg["phases"].items():
        if rid in (p.get("rules") or {}):
            return phase, p["rules"][rid]
    raise KeyError(rid)


def ev(rules_cfg, rid, **inputs):
    phase, node = rule(rules_cfg, rid)
    return evaluate_rule(rid, phase, node, inputs, rules_cfg["thresholds"]).status


@pytest.mark.parametrize("value,expected", [(0.49, NOT_MET), (0.5, MET), (0.51, MET)])
def test_r1(rules, value, expected):
    assert ev(rules, "R1", sahm=monthly_input("sahm", [value], end=END)) == expected


@pytest.mark.parametrize("last,expected", [(119.0, NOT_MET), (120.0, MET), (121.0, MET)])
def test_r2(rules, last, expected):
    c = weekly_input("claims_4wk", [100.0] * 51 + [last], end="2026-12-05")
    assert ev(rules, "R2", claims_4wk=c) == expected


@pytest.mark.parametrize("vals,expected", [
    ([4.0, 4, 4, 6.0], NOT_MET),      # level 6.0 is not above 6.0; change 2.0 meets the widening leg
    ([4.1, 4, 4, 6.0], NOT_MET),
    ([4.0, 4, 4, 5.99], NOT_MET),
    ([3.9, 4, 4, 5.9], MET),          # widened 2.0 in 3 months
    ([6.1, 6.1, 6.1, 6.1], MET),      # above 6.0
])
def test_r3(rules, vals, expected):
    if vals == [4.0, 4, 4, 6.0]:
        expected = MET  # change_3m = 2.0 >= 2.0
    assert ev(rules, "R3", hy_oas=monthly_input("hy_oas", vals, end=END)) == expected


def test_r4_ism_missing_but_indpro_up_is_not_met(rules):
    ism = monthly_input("ism_mfg", {"2026-10": 44.0, "2026-11": None})
    ism.m = None  # not entered for any month
    ind = monthly_input("indpro", [100.0] * 12 + [101.0], end=END)
    assert ev(rules, "R4", ism_mfg=ism, indpro=ind) == NOT_MET
    ind_down = monthly_input("indpro", [100.0] * 12 + [99.0], end=END)
    assert ev(rules, "R4", ism_mfg=ism, indpro=ind_down) == NO_DATA


@pytest.mark.parametrize("ism,expected", [(44.9, MET), (45.0, NOT_MET)])
def test_r4_threshold(rules, ism, expected):
    ind = monthly_input("indpro", [100.0] * 12 + [99.0], end=END)
    assert ev(rules, "R4", ism_mfg=monthly_input("ism_mfg", [ism], end=END), indpro=ind) == expected


@pytest.mark.parametrize("vals,expected", [([46, 47, 48, 49.0], MET), ([46, 47, 48, 48.9], NOT_MET),
                                           ([50, 51, 52, 53.0], NOT_MET)])
def test_e1(rules, vals, expected):
    assert ev(rules, "E1", ism_mfg=monthly_input("ism_mfg", vals, end=END)) == expected


@pytest.mark.parametrize("vals,expected", [([5.0, 5, 5, 5.0], MET), ([5.0, 5, 5, 5.1], NOT_MET)])
def test_e2(rules, vals, expected):
    assert ev(rules, "E2", unrate=monthly_input("unrate", vals, end=END)) == expected


@pytest.mark.parametrize("v,expected", [(1.0, NOT_MET), (1.01, MET)])
def test_e3(rules, v, expected):
    assert ev(rules, "E3", curve_10y3m=monthly_input("c", [v], end=END)) == expected


@pytest.mark.parametrize("vals,expected", [([5, 5, 5, 4.9], MET), ([5, 5, 5, 5.0], NOT_MET)])
def test_e4(rules, vals, expected):
    assert ev(rules, "E4", hy_oas=monthly_input("hy", vals, end=END)) == expected


@pytest.mark.parametrize("vals,expected", [
    ([4.0] * 9 + [3.7, 3.7, 4.0], MET),       # 0.3 above low, flat over 3m
    ([4.0] * 9 + [3.7, 3.7, 4.01], NOT_MET),  # 0.31 above low
    ([4.2] * 9 + [4.0, 3.9, 3.9], NOT_MET),   # still falling over 3 months
])
def test_l1(rules, vals, expected):
    assert ev(rules, "L1", unrate=monthly_input("unrate", vals, end=END)) == expected


@pytest.mark.parametrize("last,expected", [(102.5, NOT_MET), (102.51, MET)])
def test_l2(rules, last, expected):
    assert ev(rules, "L2", core_pce=monthly_input("p", [100.0] * 12 + [last], end=END)) == expected


def test_l3(rules):
    assert ev(rules, "L3", curve_10y3m=monthly_input("c", [0.5] * 23 + [0.24], end=END)) == MET
    assert ev(rules, "L3", curve_10y3m=monthly_input("c", [0.5] * 23 + [0.25], end=END)) == NOT_MET
    assert ev(rules, "L3", curve_10y3m=monthly_input("c", [-0.1] + [0.5] * 23, end=END)) == MET


def test_l4_net_rise_counts_only_while_not_easing(rules):
    # hiked 1.5 over the window, then on hold: met
    hold = monthly_input("ff", [1.0] * 4 + [1.5, 2.0, 2.5] + [2.5] * 12, end=END)
    assert ev(rules, "L4", fed_funds=hold) == MET
    # hiked 1.5 then cut 0.5 within 6 months: easing, so not met
    cut = monthly_input("ff", [1.0] * 4 + [1.5, 2.0, 2.5] + [2.5] * 6 + [2.25] * 3 + [2.0] * 3, end=END)
    assert ev(rules, "L4", fed_funds=cut) == NOT_MET
    # tightening now: met regardless of the window
    tight = monthly_input("ff", [2.0] * 13 + [2.5, 2.75], end=END)
    assert ev(rules, "L4", fed_funds=tight) == MET


def test_l5_fresh_widening_off_cycle_low(rules):
    fresh = monthly_input("hy", [4.0] * 9 + [3.0, 3.4, 3.8], end=END)
    assert ev(rules, "L5", hy_oas=fresh) == MET
    old_low = monthly_input("hy", [4.0, 3.0] + [3.5] * 6 + [3.6, 3.6, 3.6, 4.4], end=END)
    assert ev(rules, "L5", hy_oas=old_low) == NOT_MET   # 3m low 3.6 is not the 12m low


def test_combine_three_valued():
    assert combine("all", [MET, NO_DATA]) == NO_DATA
    assert combine("all", [NOT_MET, NO_DATA]) == NOT_MET
    assert combine("any", [MET, NO_DATA]) == MET
    assert combine("any", [NOT_MET, NO_DATA]) == NO_DATA
    assert combine("any", [NOT_MET, NOT_MET]) == NOT_MET
