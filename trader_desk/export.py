"""`desk export`: one row per month of official M1 verdicts, for analysis
outside the desk (notebooks, spreadsheets, models).

Columns:
- the verdict: run_month, as_of (run date), run_kind, phase (confirmed),
  raw_phase, candidate_phase, candidate_count, regime, provisional, headline;
- one `rule_<ID>` column per rule: met, not_met or no_data;
- one column per classifier input: the value of the month the rules read
  (`<input>`) and that month (`<input>_period`).

Input values are as known on each run date by default, so a row shows what
the classifier saw. `latest=True` reads the latest stored vintage for the
same months instead (revised data), to compare with what was known then.
Rule columns always show the verdict as it was made.

Reads through a short read-only connection, so it works with the dashboard
open. CSV via pandas; Parquet via DuckDB's own writer (no extra package).
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from trader_desk import config, store
from trader_desk.clock import fred_today
from trader_desk.engines.m1_macro import classifier as clf
from trader_desk.engines.m1_macro.inputs import SeriesInput, build_inputs

FORMATS = ("csv", "parquet")


def _value_at(inp: SeriesInput, m) -> float | None:
    if m is None or inp.values.empty:
        return None
    try:
        v = inp.values.get(m)
    except (KeyError, TypeError):
        return None
    return None if v is None or pd.isna(v) else float(v)


def m1_table(con: duckdb.DuckDBPyConnection, *, latest: bool = False, variant: str = "primary") -> pd.DataFrame:
    rows = con.execute(
        """SELECT run_month, as_of, run_kind, headline, label, provisional, evidence
           FROM verdicts
           WHERE module = 'm1' AND variant = ? AND superseded_by IS NULL AND run_kind IN ('monthly', 'seed')
           QUALIFY row_number() OVER (PARTITION BY run_month ORDER BY created_at DESC) = 1
           ORDER BY run_month""",
        [variant],
    ).fetchall()
    _, input_map = clf.variant_config(config.load_rules(), variant)
    out = []
    for run_month, as_of, run_kind, headline, label, provisional, evidence in rows:
        label = json.loads(label) if label else {}
        rec = {
            "run_month": pd.Period(run_month, "M").strftime("%Y-%m"),
            "as_of": as_of,
            "run_kind": run_kind,
            "phase": label.get("phase"),
            "raw_phase": label.get("raw_phase"),
            "candidate_phase": label.get("candidate_phase"),
            "candidate_count": label.get("candidate_count"),
            "regime": label.get("regime"),
            "provisional": bool(provisional),
            "headline": headline,
        }
        for r in json.loads(evidence) if evidence else []:
            rec[f"rule_{r['rule_id']}"] = r["status"]
        known = build_inputs(con, input_map, as_of)
        # --latest: the same months the classifier read, at their latest stored values
        values = build_inputs(con, input_map, as_of, vintage=None) if latest else known
        for name in sorted(known):
            rec[name] = _value_at(values[name], known[name].m)
            rec[f"{name}_period"] = known[name].label()
        out.append(rec)
    return pd.DataFrame(out)


def write(df: pd.DataFrame, path: Path, fmt: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        df.to_csv(path, index=False)
    elif fmt == "parquet":
        mem = duckdb.connect()
        try:
            mem.register("export_df", df)
            mem.execute(f"COPY export_df TO '{path.as_posix()}' (FORMAT parquet)")
        finally:
            mem.close()
    else:
        raise ValueError(f"format must be one of {FORMATS}")
    return path


def export_m1(out: Path | None = None, fmt: str = "csv", latest: bool = False) -> tuple[Path, int]:
    with store.read() as con:
        df = m1_table(con, latest=latest)
    if out is None:
        suffix = "_latest" if latest else ""
        out = config.data_dir() / "exports" / f"m1_{fred_today():%Y%m%d}{suffix}.{fmt}"
    return write(df, Path(out), fmt), len(df)
