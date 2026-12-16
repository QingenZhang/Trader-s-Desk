"""Data quality checks (spec 6). Run over the whole catalog after each ingest."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np
import pandas as pd

from trader_desk.clock import fred_today
from trader_desk import config
from trader_desk.store.ids import new_id
from trader_desk.store.pit import series_asof

PERIOD = {"d": pd.DateOffset(days=1), "w": pd.DateOffset(days=7), "m": pd.DateOffset(months=1),
          "q": pd.DateOffset(months=3)}
FREQ_ALIAS = {"m": "MS", "q": "QS"}
JUMP_SIGMAS = 6  # (guess) spec 6


@dataclass
class CheckResult:
    check_name: str
    series_key: str | None
    severity: str
    message: str


def check_series(spec: config.SeriesSpec, s: pd.Series, today: date, meta_title: str | None = None) -> list[CheckResult]:
    out: list[CheckResult] = []
    key = spec.key
    s = s.dropna()
    if meta_title and "DISCONTINUED" in meta_title.upper():
        out.append(CheckResult("discontinued", key, "fail", f"FRED marks {spec.source_id} as discontinued"))
    if s.empty:
        if spec.source != "manual":
            out.append(CheckResult("staleness", key, "warn", "no observations stored"))
        else:
            out.append(CheckResult("staleness", key, "warn", f"{spec.title}: no values entered yet"))
        return out
    last = s.index[-1]
    period_end = (last + PERIOD[spec.frequency]).date()
    age = (today - period_end).days
    if spec.stale_after_days is not None and age > spec.stale_after_days:
        out.append(CheckResult("staleness", key, "warn",
                               f"latest value is for {last.date()}, {age} days old (limit {spec.stale_after_days})"))
    if spec.frequency in ("m", "q"):
        expected = pd.date_range(s.index[0], last, freq=FREQ_ALIAS[spec.frequency])
        missing = expected.difference(s.index)
        if len(missing):
            out.append(CheckResult("gaps", key, "warn",
                                   f"{len(missing)} missing periods, latest {missing[-1].date()}"))
    elif spec.frequency == "w" and len(s) > 2:
        steps = np.diff(s.index.values).astype("timedelta64[D]").astype(int)
        gaps = int((steps > 10).sum())
        if gaps:
            out.append(CheckResult("gaps", key, "warn", f"{gaps} gaps longer than a week"))
    diffs = s.diff().dropna()
    if len(diffs) > 30:
        sd = diffs.iloc[:-1].std()
        if sd > 0 and abs(diffs.iloc[-1]) > JUMP_SIGMAS * sd:
            out.append(CheckResult("jumps", key, "warn",
                                   f"latest change {diffs.iloc[-1]:+.3g} is over {JUMP_SIGMAS} standard deviations"))
    window_years = spec.extra.get("history_window_years")
    if spec.history_start and not window_years:
        start = pd.Timestamp(spec.history_start)
        if s.index[0] > start + PERIOD[spec.frequency] * 2:
            out.append(CheckResult("history_truncation", key, "warn",
                                   f"history starts {s.index[0].date()}, catalog expects {start.date()}"))
    return out


def run_checks(con: duckdb.DuckDBPyConnection, run_id: str, today: date | None = None,
               skip: set[str] | None = None) -> list[CheckResult]:
    today = today or fred_today()
    titles = dict(con.execute("SELECT series_key, title FROM series WHERE last_updated IS NOT NULL").fetchall())
    results: list[CheckResult] = []
    for spec in config.catalog().values():
        s = series_asof(con, spec.key)
        if spec.source == "manual" and s.empty:
            continue  # the ISM entry reminder covers this
        results += [r for r in check_series(spec, s, today, titles.get(spec.key)) if r.check_name not in (skip or set())]
    for r in results:
        con.execute(
            "INSERT INTO data_checks (check_id, run_id, check_name, series_key, severity, message, ingest_run_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [new_id(), run_id, r.check_name, r.series_key, r.severity, r.message, run_id],
        )
    return results


RULE_INPUT_MISSING = "rule_input_missing"


def record_missing_inputs(con: duckdb.DuckDBPyConnection, run_id: str, missing: list[str], run_month) -> None:
    """Spec 6: a classifier input with no value for the month is a failing check. The monthly
    run still writes its verdict (provisional where it matters). An empty list records a pass."""
    con.execute(
        "INSERT INTO data_checks (check_id, run_id, check_name, series_key, severity, message, ingest_run_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [new_id(), run_id, RULE_INPUT_MISSING, None, "info", f"run month {run_month}: all rule inputs present"
         if not missing else f"run month {run_month}: {len(missing)} missing", run_id],
    )
    for key in missing:
        con.execute(
            "INSERT INTO data_checks (check_id, run_id, check_name, series_key, severity, message, ingest_run_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [new_id(), run_id, RULE_INPUT_MISSING, key, "fail",
             f"no value for the month the rules need (run month {run_month}); affected rules show 'no data'", run_id],
        )


def latest_checks(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Open warnings: the most recent ingest check run, plus the latest monthly run's
    missing-input check. Info rows are not shown."""
    return con.execute(
        """WITH last_ingest AS (SELECT run_id FROM data_checks WHERE check_name <> ? ORDER BY checked_at DESC LIMIT 1),
                last_rule AS (SELECT run_id FROM data_checks WHERE check_name = ? ORDER BY checked_at DESC LIMIT 1)
           SELECT check_name, series_key, severity, message, checked_at FROM data_checks
           WHERE severity <> 'info' AND (run_id IN (SELECT run_id FROM last_ingest) OR
                 (check_name = ? AND run_id IN (SELECT run_id FROM last_rule)))
           ORDER BY severity, series_key""",
        [RULE_INPUT_MISSING, RULE_INPUT_MISSING, RULE_INPUT_MISSING],
    ).df()
