"""The persistence table in design 6.5, as cases."""

from __future__ import annotations

from datetime import date

from trader_desk.engines.m1_macro.persistence import State, early_eligible, step

M = [date(2026, m, 1) for m in range(1, 13)]


def s0(phase="mid"):
    return step(None, run_month=M[0], raw_phase=phase, provisional=False, r1_met=False, regime="on_hold", confirm_runs=2)


def nxt(prev, i, raw, provisional=False, r1=False, regime="on_hold"):
    return step(prev, run_month=M[i], raw_phase=raw, provisional=provisional, r1_met=r1, regime=regime, confirm_runs=2)


def test_first_month_confirms_raw():
    s = s0("late")
    assert s.confirmed_phase == "late" and s.candidate_phase is None and s.months_in_phase() == 1


def test_same_phase_clears_candidate():
    s = nxt(nxt(s0(), 1, "late"), 2, "mid")
    assert s.confirmed_phase == "mid" and s.candidate_phase is None


def test_two_runs_confirm_and_since_is_first_candidate_month():
    s = nxt(s0(), 1, "late")
    assert (s.confirmed_phase, s.candidate_phase, s.candidate_count) == ("mid", "late", 1)
    s = nxt(s, 2, "late")
    assert s.confirmed_phase == "late" and s.confirmed_since == M[1] and s.months_in_phase() == 2


def test_different_candidate_restarts_count():
    s = nxt(nxt(s0(), 1, "late"), 2, "recession")
    assert (s.candidate_phase, s.candidate_count, s.confirmed_phase) == ("recession", 1, "mid")


def test_sahm_exit_is_immediate():
    s = nxt(s0(), 1, "recession", r1=True)
    assert s.confirmed_phase == "recession" and s.confirmed_since == M[1]


def test_provisional_cannot_complete_confirmation():
    s = nxt(nxt(s0(), 1, "late"), 2, "late", provisional=True)
    assert s.confirmed_phase == "mid" and s.candidate_count == 2
    s = nxt(s, 3, "late")
    assert s.confirmed_phase == "late" and s.confirmed_since == M[1]


def test_regime_since_moves_on_change():
    s = nxt(s0(), 1, "mid", regime="easing")
    assert s.regime_since == M[1]
    assert nxt(s, 2, "mid", regime="easing").regime_since == M[1]


def test_early_window():
    assert early_eligible(date(2025, 1, 1), date(2026, 7, 1), 18)
    assert not early_eligible(date(2025, 1, 1), date(2026, 8, 1), 18)
    assert not early_eligible(None, date(2026, 8, 1), 18)
