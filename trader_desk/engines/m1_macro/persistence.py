"""Persistence state machine (design 6.5). Pure functions; the runner stores the rows."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

import pandas as pd


def month_add(month: date, k: int) -> date:
    p = pd.Period(month, "M") + k
    return p.start_time.date()


def months_between(start: date, end: date) -> int:
    return (pd.Period(end, "M") - pd.Period(start, "M")).n


@dataclass(frozen=True)
class State:
    run_month: date
    raw_phase: str
    candidate_phase: str | None
    candidate_count: int
    confirmed_phase: str
    confirmed_since: date
    regime: str | None
    regime_since: date | None

    def months_in_phase(self) -> int:
        return months_between(self.confirmed_since, self.run_month) + 1


def step(prev: State | None, *, run_month: date, raw_phase: str, provisional: bool, r1_met: bool,
         regime: str | None, confirm_runs: int, immediate_exits: tuple[str, ...] = ("R1",)) -> State:
    """Next state from the previous official month's state.

    - Sahm (R1) met: Recession at once, candidate cleared.
    - Raw equals confirmed: candidate cleared.
    - Raw equals the candidate: count + 1; confirmed at `confirm_runs`, but a
      provisional run cannot complete a confirmation (design 6.4 step 6).
    - Otherwise raw becomes the new candidate with count 1.
    """
    if prev is None:
        # First seeded month: no history, so confirmed = raw (design 6.5.1).
        return State(run_month, raw_phase, None, 0, raw_phase, run_month, regime, run_month)

    regime_since = prev.regime_since if regime == prev.regime else run_month
    base = replace(prev, run_month=run_month, raw_phase=raw_phase, regime=regime, regime_since=regime_since)

    if r1_met and "R1" in immediate_exits:
        if prev.confirmed_phase == "recession":
            return replace(base, candidate_phase=None, candidate_count=0)
        return replace(base, candidate_phase=None, candidate_count=0, confirmed_phase="recession",
                       confirmed_since=run_month)
    if raw_phase == prev.confirmed_phase:
        return replace(base, candidate_phase=None, candidate_count=0)
    count = prev.candidate_count + 1 if raw_phase == prev.candidate_phase else 1
    if count >= confirm_runs and not provisional:
        since = month_add(run_month, -(count - 1))
        return replace(base, candidate_phase=None, candidate_count=0, confirmed_phase=raw_phase,
                       confirmed_since=since)
    return replace(base, candidate_phase=raw_phase, candidate_count=count)


def early_eligible(last_recession_month: date | None, run_month: date, window_months: int) -> bool:
    """Early is only eligible within `window_months` after a confirmed Recession."""
    if last_recession_month is None:
        return False  # seed assumption: last Recession more than 18 months ago (design 6.5.1)
    return months_between(last_recession_month, run_month) <= window_months
