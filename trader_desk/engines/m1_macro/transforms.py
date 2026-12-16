"""Transforms computed on the fly (spec 9.1). Each returns a value or NO_DATA.

x(m-k) is the monthly value k months before the series' month m. A transform
whose "Needs" are not met returns NO_DATA.
"""

from __future__ import annotations

import math
from typing import Any, Callable

import pandas as pd

from trader_desk.engines.m1_macro.inputs import SeriesInput


class _NoData:
    def __repr__(self) -> str:
        return "NO_DATA"

    def __bool__(self) -> bool:
        return False


NO_DATA = _NoData()


def _x(inp: SeriesInput, k: int) -> float | None:
    if inp.m is None or inp.is_weekly:
        return None
    v = inp.values.get(inp.m - k)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return float(v)


def _window(inp: SeriesInput, back: int) -> list[float | None]:
    """x(m-back) .. x(m), oldest first."""
    return [_x(inp, k) for k in range(back, -1, -1)]


def level(inp, **_):
    v = _x(inp, 0)
    return NO_DATA if v is None else v


def change_3m(inp, **_):
    a, b = _x(inp, 0), _x(inp, 3)
    return NO_DATA if a is None or b is None else a - b


def level_3m_ago(inp, **_):
    v = _x(inp, 3)
    return NO_DATA if v is None else v


def yoy_pct(inp, **_):
    a, b = _x(inp, 0), _x(inp, 12)
    return NO_DATA if a is None or b is None or b == 0 else 100.0 * (a / b - 1.0)


def above_low_12m(inp, **_):
    win = _window(inp, 11)
    have = [v for v in win if v is not None]
    if win[-1] is None or len(have) < 10:
        return NO_DATA
    return win[-1] - min(have)


def above_low_3m(inp, **_):
    win = _window(inp, 3)
    if any(v is None for v in win):
        return NO_DATA
    return win[-1] - min(win)


def low_3m_is_low_12m(inp, **_):
    win12 = _window(inp, 11)
    have12 = [v for v in win12 if v is not None]
    win3 = win12[-4:]
    if win12[-1] is None or len(have12) < 10 or any(v is None for v in win3):
        return NO_DATA
    return abs(min(win3) - min(have12)) < 1e-12


def pct_above_low_52w(inp, **_):
    if not inp.is_weekly or inp.m is None:
        return NO_DATA
    s = inp.values
    w = inp.m
    window = s[(s.index > w - pd.Timedelta(weeks=52)) & (s.index <= w)]
    have = window.dropna()
    latest = s.get(w)
    if latest is None or math.isnan(latest) or len(have) < 48:
        return NO_DATA
    low = have.min()
    return NO_DATA if low == 0 else 100.0 * (latest / low - 1.0)


def inverted_within(inp, *, window: int, **_):
    win = _window(inp, window - 1)
    have = [v for v in win if v is not None]
    if len(have) < window - 2:
        return NO_DATA
    return any(v < 0 for v in have)


def rise_from_low(inp, *, window: int, **_):
    win = _window(inp, window)
    have = [v for v in win if v is not None]
    if win[-1] is None or len(have) < window - 2:
        return NO_DATA
    return win[-1] - min(have)


def fed_action(inp, *, thresholds: dict, **_):
    k = int(thresholds["regime.window_months"])
    move = float(thresholds["regime.move"])
    a, b = _x(inp, 0), _x(inp, k)
    if a is None or b is None:
        return NO_DATA
    change = a - b
    if change >= move - 1e-12:
        return "tightening"
    if change <= -move + 1e-12:
        return "easing"
    return "on_hold"


def fed_change(inp, *, thresholds: dict, **_):
    """The number behind fed_action, for evidence and the page."""
    k = int(thresholds["regime.window_months"])
    a, b = _x(inp, 0), _x(inp, k)
    return NO_DATA if a is None or b is None else a - b


TRANSFORMS: dict[str, Callable[..., Any]] = {
    "level": level,
    "change_3m": change_3m,
    "level_3m_ago": level_3m_ago,
    "yoy_pct": yoy_pct,
    "above_low_12m": above_low_12m,
    "above_low_3m": above_low_3m,
    "low_3m_is_low_12m": low_3m_is_low_12m,
    "pct_above_low_52w": pct_above_low_52w,
    "inverted_within": inverted_within,
    "rise_from_low": rise_from_low,
    "fed_action": fed_action,
    "fed_change": fed_change,
}


def apply(name: str, inp: SeriesInput, **params):
    try:
        fn = TRANSFORMS[name]
    except KeyError:
        raise ValueError(f"unknown transform {name!r}; adding one is a code change (spec 9.2)") from None
    return fn(inp, **params)
