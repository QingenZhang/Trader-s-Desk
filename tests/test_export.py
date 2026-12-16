"""desk export (one row per official M1 month)."""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd
from builders import monthly_world, store_world
from click.testing import CliRunner

from trader_desk import config, store
from trader_desk.cli import main
from trader_desk.engines.m1_macro import runner
from trader_desk.export import export_m1
from trader_desk.store.pit import Version, upsert_versions

DEC_RUN = date(2026, 12, 4)


def seeded():
    world = monthly_world("2023-06", "2026-12")
    with store.write() as con:
        store_world(con, world, date(2027, 1, 8))
        runner.monthly(con, config.load_rules(), DEC_RUN)


def test_csv_has_one_row_per_month_with_rules_and_inputs(desk, tmp_path):
    seeded()
    path, n = export_m1(tmp_path / "m1.csv", "csv")
    df = pd.read_csv(path)
    assert n == len(df) == 25 and df["run_month"].is_unique
    assert {"phase", "provisional", "regime", "rule_R1", "rule_L1", "unrate", "unrate_period"} <= set(df.columns)
    assert set(df["rule_R1"]) <= {"met", "not_met", "no_data"}
    assert df["unrate"].notna().all()


def test_latest_reads_revised_values_for_the_same_months(desk, tmp_path):
    seeded()
    known, _ = export_m1(tmp_path / "k.csv", "csv")
    k = pd.read_csv(known).set_index("run_month")
    period = k.loc["2026-11", "unrate_period"]
    with store.write() as con:  # a later revision of that month
        upsert_versions(con, "unrate", [Version(pd.Period(period).start_time.date(), 9.9, date(2027, 2, 6))],
                        entered_by="test", run_id="rev")
    latest, _ = export_m1(tmp_path / "l.csv", "csv", latest=True)
    lt = pd.read_csv(latest).set_index("run_month")
    assert lt.loc["2026-11", "unrate"] == 9.9 and k.loc["2026-11", "unrate"] != 9.9
    assert lt.loc["2026-11", "unrate_period"] == period
    assert (lt["rule_R1"] == k["rule_R1"]).all()  # rules stay as decided


def test_parquet_and_cli_work_while_a_reader_is_open(desk, tmp_path):
    seeded()
    out = tmp_path / "m1.parquet"
    with store.read():  # e.g. the dashboard holding a read connection
        res = CliRunner().invoke(main, ["export", "--format", "parquet", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "25 months" in res.output
    assert duckdb.connect().execute(f"SELECT count(*) FROM '{out}'").fetchone()[0] == 25
