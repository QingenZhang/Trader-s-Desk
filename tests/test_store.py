"""Point-in-time store (spec 11, first row)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from datetime import date

import pytest

from trader_desk import store
from trader_desk.store.history import history
from trader_desk.store.pit import OPEN_END, Version, series_asof, upsert_versions


def rows(con, key):
    return con.execute(
        "SELECT obs_date, value, realtime_start, realtime_end FROM observations WHERE series_key = ? ORDER BY obs_date, realtime_start",
        [key]).fetchall()


def test_revision_closes_old_row_and_opens_new(desk):
    with store.write() as con:
        upsert_versions(con, "payems", [Version(date(2026, 10, 1), 100.0, date(2026, 11, 6))], "fred", "r1")
        new, rev = upsert_versions(con, "payems", [Version(date(2026, 10, 1), 110.0, date(2026, 12, 4))], "fred", "r2")
        assert (new, rev) == (0, 1)
        r = rows(con, "payems")
    assert r == [
        (date(2026, 10, 1), 100.0, date(2026, 11, 6), date(2026, 12, 3)),
        (date(2026, 10, 1), 110.0, date(2026, 12, 4), OPEN_END),
    ]


def test_rerun_is_idempotent_and_clipped_start_is_noop(desk):
    v = [Version(date(2026, 10, 1), 100.0, date(2026, 11, 6))]
    with store.write() as con:
        upsert_versions(con, "payems", v, "fred", "r1")
        assert upsert_versions(con, "payems", v, "fred", "r1") == (0, 0)
        # FRED clips realtime_start to the query window: same value, later start date
        assert upsert_versions(con, "payems", [Version(date(2026, 10, 1), 100.0, date(2026, 12, 10))], "fred", "r2") == (0, 0)
        assert len(rows(con, "payems")) == 1


def test_as_of_query_returns_value_known_then(desk):
    with store.write() as con:
        upsert_versions(con, "payems", [
            Version(date(2026, 10, 1), 100.0, date(2026, 11, 6), date(2026, 12, 3)),
            Version(date(2026, 10, 1), 110.0, date(2026, 12, 4)),
        ], "fred", "r")
        assert series_asof(con, "payems", date(2026, 11, 20)).iloc[0] == 100.0
        assert series_asof(con, "payems", date(2026, 12, 4)).iloc[0] == 110.0
        assert series_asof(con, "payems", date(2026, 11, 5)).empty
        assert series_asof(con, "payems").iloc[0] == 110.0


def test_missing_values_are_null(desk):
    with store.write() as con:
        upsert_versions(con, "hy_oas", [Version(date(2026, 1, 1), None, date(2026, 1, 2))], "fred", "r")
        assert con.execute("SELECT value IS NULL FROM observations").fetchone()[0]


def test_history_percentile(desk):
    with store.write() as con:
        upsert_versions(con, "unrate", [Version(date(2020 + i // 12, i % 12 + 1, 1), float(i % 10), date(2030, 1, 1))
                                         for i in range(60)], "fred", "r")
        h = history(con, "unrate", lookback="20y")
    assert h.latest == 9.0
    assert h.percentile == 100.0
    assert h.changes[1] == 1.0


HOLDER = textwrap.dedent("""
    import sys, time, duckdb
    con = duckdb.connect(sys.argv[1], read_only=True)
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
    con.close()
""")


def _hold_reader(seconds: float):
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(store.db_path()), str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_writer_fails_cleanly_when_reader_holds_file(desk):
    p = _hold_reader(4)
    try:
        t0 = time.monotonic()
        with pytest.raises(store.StoreBusy):
            with store.write(wait_seconds=1):
                pass
        assert time.monotonic() - t0 < 4
    finally:
        p.wait()


def test_writer_waits_for_reader_then_writes(desk):
    p = _hold_reader(1.5)
    try:
        with store.write(wait_seconds=15) as con:
            con.execute("SELECT 1")
    finally:
        p.wait()


def test_dashboard_read_leaves_no_connection_open(desk):
    from trader_desk.dashboard.view import build_page
    with store.read() as con:
        build_page(con)
    with store.write(wait_seconds=1) as con:  # would raise StoreBusy if a reader lingered
        con.execute("SELECT 1")
