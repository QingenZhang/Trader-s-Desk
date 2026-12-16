"""Test data builders: a small synthetic 'world' of monthly values stored with
release-like vintage dates, so runner tests need no network."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from trader_desk.store.pit import Version, upsert_versions

# A quiet mid-cycle economy: no Recession, Early or Late rule should be met.
MID = {
    "unrate": 4.0, "sahm": 0.1, "indpro": 100.0, "core_pce": 100.0, "fed_funds": 3.0,
    "ism_mfg": 52.0, "payems": 150000.0, "curve_10y3m": 1.0, "hy_oas": 4.0, "ust_2y": 3.0,
    "claims_4wk": 220000.0,
}
GROWTH = {"indpro": 0.0015, "core_pce": 0.0015}  # monthly growth: ~1.8% y/y
DRIFT = {"unrate": -0.03}  # unemployment edging down, so L1 ("no longer falling") is not met


def first_friday(month: date) -> date:
    d = month.replace(day=1)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def monthly_world(start: str, end: str, overrides: dict | None = None) -> dict[str, pd.Series]:
    """Monthly values per series. overrides: {key: {"YYYY-MM": value or None}} or {key: callable(period)->value}."""
    months = pd.period_range(start, end, freq="M")
    world = {}
    for key, base in MID.items():
        vals = []
        for i, m in enumerate(months):
            v = base * (1 + GROWTH[key]) ** i if key in GROWTH else base + DRIFT.get(key, 0.0) * i
            vals.append(v)
        world[key] = pd.Series(vals, index=months, dtype=float)
    for key, spec in (overrides or {}).items():
        s = world.setdefault(key, pd.Series(float("nan"), index=months))
        if callable(spec):
            world[key] = pd.Series([spec(m) for m in months], index=months, dtype=float)
        else:
            for k, v in spec.items():
                s[pd.Period(k, "M")] = float("nan") if v is None else v
    return world


def release_date(key: str, month: pd.Period) -> date:
    nxt = (month + 1).start_time.date()
    if key in ("payems", "unrate", "sahm"):
        return first_friday(nxt)
    if key == "ism_mfg":
        return nxt + timedelta(days=(0 if nxt.weekday() < 5 else 7 - nxt.weekday()))
    if key == "core_pce":
        return nxt + timedelta(days=27)
    return nxt + timedelta(days=3)


def store_world(con, world: dict[str, pd.Series], known_by: date, run_id: str = "test") -> None:
    """Write monthly series; daily keys are expanded to business days, claims to weeks."""
    for key, s in world.items():
        versions: list[Version] = []
        if key in ("curve_10y3m", "hy_oas", "ust_2y"):
            for m, v in s.items():
                for d in pd.bdate_range(m.start_time, m.end_time):
                    rt = (d + pd.Timedelta(days=1)).date()
                    if rt <= known_by and not pd.isna(v):
                        versions.append(Version(d.date(), float(v), rt))
            key_to = key
        elif key == "claims_4wk":
            for m, v in s.items():
                for d in pd.date_range(m.start_time, m.end_time, freq="W-SAT"):
                    rt = (d + pd.Timedelta(days=5)).date()
                    if rt <= known_by and not pd.isna(v):
                        versions.append(Version(d.date(), float(v), rt))
            key_to = key
        else:
            for m, v in s.items():
                rt = release_date(key, m)
                if rt <= known_by and not pd.isna(v):
                    versions.append(Version(m.start_time.date(), float(v), rt))
            key_to = key
        upsert_versions(con, key_to, versions, entered_by="test", run_id=run_id)
