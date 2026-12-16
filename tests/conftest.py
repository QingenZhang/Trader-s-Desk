from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from trader_desk import config, store  # noqa: E402
from trader_desk.engines.m1_macro.inputs import SeriesInput  # noqa: E402


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """An empty desk database in a temp data dir."""
    monkeypatch.setenv("DESK_DATA_DIR", str(tmp_path / "data"))
    with store.write() as con:
        from trader_desk.ingest.jobs import sync_catalog
        sync_catalog(con)
    return tmp_path / "data"


@pytest.fixture
def rules():
    return config.load_rules()


@pytest.fixture
def thresholds(rules):
    return rules["thresholds"]


def monthly_input(key: str, values: dict[str, float | None] | list, end: str | None = None) -> SeriesInput:
    """SeriesInput from {"YYYY-MM": value} or a list ending at `end`."""
    if isinstance(values, list):
        idx = pd.period_range(end=pd.Period(end, "M"), periods=len(values), freq="M")
        s = pd.Series(values, index=idx, dtype=float)
    else:
        s = pd.Series({pd.Period(k, "M"): (float("nan") if v is None else v) for k, v in values.items()}, dtype=float)
        s = s.reindex(pd.period_range(s.index.min(), s.index.max(), freq="M"))
    present = s.dropna()
    return SeriesInput(key, "m", s, present.index[-1] if not present.empty else None)


def weekly_input(key: str, values: list[float], end: str) -> SeriesInput:
    idx = pd.date_range(end=pd.Timestamp(end), periods=len(values), freq="W-SAT")
    s = pd.Series(values, index=idx, dtype=float)
    return SeriesInput(key, "w", s, s.dropna().index[-1])
