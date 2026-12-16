"""Ingestion (spec 11, second row). No test calls FRED."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from trader_desk import store
from trader_desk.ingest import jobs
from trader_desk.ingest.fred import EARLIEST_REALTIME, parse_value
from trader_desk.ingest.http import HttpError, RateLimiter, get_json
from trader_desk.ingest.manual import EntryError, enter_value
from trader_desk.store.pit import series_asof

FIX = Path(__file__).parent / "fixtures" / "fred"


class FakeFred:
    """Serves recorded-shape responses; records calls so tests can check the plan."""

    def __init__(self, obs: dict[str, list[dict]] | None = None, vintages: dict[str, list[date]] | None = None,
                 fail: set[str] | None = None):
        self.obs = obs or {}
        self.vintages = vintages or {}
        self.fail = fail or set()
        self.calls: list[tuple] = []

    def vintage_dates(self, series_id, realtime_start):
        self.calls.append(("vintages", series_id, realtime_start))
        return [d for d in self.vintages.get(series_id, []) if d >= realtime_start]

    def observations(self, series_id, realtime_start):
        self.calls.append(("obs", series_id, realtime_start))
        if series_id in self.fail:
            raise HttpError(500, "boom")
        return [o for o in self.obs.get(series_id, []) if o["realtime_end"] >= realtime_start.isoformat()]

    def series_meta(self, series_id):
        return {"id": series_id, "title": series_id, "units_short": "x", "last_updated": "2026-12-05 07:44:02-06",
                "observation_end": "2026-11-01"}


def load(name):
    return json.loads((FIX / name).read_text())["observations"]


def test_vintages_become_rows_with_release_dates(desk):
    src = FakeFred(obs={"PAYEMS": load("PAYEMS_observations.json")})
    run = jobs.ingest_fred(["payems"], full=True, source=src, today=date(2026, 12, 16))
    assert run.status == "ok"
    with store.read() as con:
        r = con.execute("SELECT obs_date, value, realtime_start, realtime_end FROM observations "
                        "WHERE series_key='payems' AND obs_date='2026-10-01' ORDER BY realtime_start").fetchall()
        starts = {x[0] for x in con.execute("SELECT DISTINCT realtime_start FROM observations").fetchall()}
        assert series_asof(con, "payems", date(2026, 11, 20)).loc["2026-10-01"] == 159250
    assert [(x[1], x[2].isoformat()) for x in r] == [(159250.0, "2026-11-07"), (159220.0, "2026-12-05")]
    assert date(2026, 12, 16) not in starts  # never stamped with the fetch date
    assert ("obs", "PAYEMS", EARLIEST_REALTIME) in src.calls


def test_missing_dot_values_parse_to_null(desk):
    assert parse_value(".") is None and parse_value("3.4") == 3.4
    src = FakeFred(obs={"BAMLH0A0HYM2": load("BAMLH0A0HYM2_observations.json")})
    jobs.ingest_fred(["hy_oas"], full=True, source=src)
    with store.read() as con:
        s = series_asof(con, "hy_oas")
    assert len(s) == 4 and s.isna().sum() == 1


def test_nightly_skips_series_without_new_vintage(desk):
    src = FakeFred(obs={"PAYEMS": load("PAYEMS_observations.json")})
    jobs.ingest_fred(["payems"], full=True, source=src)
    src.calls.clear()
    run = jobs.ingest_fred(["payems"], source=src)
    assert [c[0] for c in src.calls] == ["vintages"]  # no observations call
    assert run.rows_new == run.rows_revised == 0


def test_nightly_fetches_from_first_new_vintage(desk):
    obs = load("PAYEMS_observations.json")
    src = FakeFred(obs={"PAYEMS": [o for o in obs if o["realtime_start"] < "2026-12-05"]})
    jobs.ingest_fred(["payems"], full=True, source=src)
    # FRED's view a month later, clipped to the query window
    src.obs["PAYEMS"] = obs
    src.vintages["PAYEMS"] = [date(2026, 12, 5)]
    run = jobs.ingest_fred(["payems"], source=src)
    assert ("obs", "PAYEMS", date(2026, 12, 5)) in src.calls
    assert run.rows_new == 1 and run.rows_revised == 2


def test_partial_failure_keeps_other_series(desk):
    src = FakeFred(obs={"PAYEMS": load("PAYEMS_observations.json")}, fail={"UNRATE"})
    run = jobs.ingest_fred(["payems", "unrate"], full=True, source=src)
    assert run.status == "partial" and "unrate" in run.errors
    with store.read() as con:
        assert con.execute("SELECT status FROM ingest_runs").fetchone()[0] == "partial"
        assert con.execute("SELECT count(*) FROM observations WHERE series_key='payems'").fetchone()[0] == 6


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_rate_limiter_spaces_calls():
    clock = FakeClock()
    lim = RateLimiter(60, clock=clock.now, sleep=clock.sleep)
    for _ in range(3):
        lim.wait()
    assert clock.slept == [1.0, 1.0]


class Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self.reason = "x"
        self.text = json.dumps(body or {})
        self._body = body or {}

    def json(self):
        return self._body


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        return self.responses.pop(0)


def test_retries_5xx_then_succeeds_and_4xx_fails_fast():
    slept = []
    s = Session([Resp(500), Resp(429), Resp(200, {"ok": 1})])
    assert get_json("u", {}, session=s, sleep=slept.append) == {"ok": 1}
    assert slept == [1, 2]
    s = Session([Resp(400)])
    with pytest.raises(HttpError):
        get_json("u", {}, session=s, sleep=slept.append)
    assert s.calls == 1


def test_ism_entry_uses_release_date_and_validates(desk):
    with store.write() as con:
        enter_value(con, "ism_mfg", date(2026, 11, 1), 48.2, date(2026, 12, 1), today=date(2026, 12, 16))
        assert series_asof(con, "ism_mfg", date(2026, 12, 1)).iloc[0] == 48.2
        assert series_asof(con, "ism_mfg", date(2026, 11, 30)).empty
        with pytest.raises(EntryError):
            enter_value(con, "ism_mfg", date(2026, 11, 1), 49.0, date(2026, 12, 1), today=date(2026, 12, 16))
        with pytest.raises(EntryError):
            enter_value(con, "ism_mfg", date(2026, 10, 1), 80.0, date(2026, 11, 1), today=date(2026, 12, 16))
        enter_value(con, "ism_mfg", date(2026, 11, 1), 49.0, date(2026, 12, 1), correct=True, today=date(2026, 12, 16))
        assert series_asof(con, "ism_mfg", date(2026, 12, 10)).iloc[0] == 48.2  # history kept
        assert series_asof(con, "ism_mfg").iloc[0] == 49.0


def test_checks_flag_stale_and_truncated(desk):
    from trader_desk import config
    from trader_desk.ingest.checks import check_series
    import pandas as pd
    spec = config.catalog()["unrate"]
    s = pd.Series([4.0] * 3, index=pd.to_datetime(["2026-01-01", "2026-02-01", "2026-04-01"]))
    names = {r.check_name for r in check_series(spec, s, date(2026, 12, 16))}
    assert {"staleness", "gaps", "history_truncation"} <= names


class FredSession:
    """Fake FRED HTTP: answers 400 like FRED when a real-time range spans over 2,000 vintages."""

    def __init__(self, vintages):
        self.vintages = vintages
        self.obs_calls = []

    def get(self, url, params=None, timeout=None):
        if url.endswith("series/vintagedates"):
            start = date.fromisoformat(params["realtime_start"])
            v = [d.isoformat() for d in self.vintages if d >= start]
            return Resp(200, {"count": len(v), "vintage_dates": v})
        a, b = date.fromisoformat(params["realtime_start"]), date.fromisoformat(params["realtime_end"])
        self.obs_calls.append((a, b))
        inside = [d for d in self.vintages if a <= d <= b]
        if len(inside) > 2000:
            r = Resp(400, {"error_code": 400, "error_message": "Bad Request. The vintage dates exceed the limit."})
            return r
        # one observation per day, each first known the day after; values never revised
        rows = [{"date": (d - pd_one).isoformat(), "value": "1.0",
                 "realtime_start": max(d, a).isoformat(), "realtime_end": b.isoformat()}
                for d in self.vintages if d <= b]
        return Resp(200, {"count": len(rows), "observations": rows})


pd_one = __import__("datetime").timedelta(days=1)


def test_daily_series_backfill_is_chunked_and_rejoined(desk):
    from datetime import timedelta
    from trader_desk.ingest.fred import FredClient
    vintages = [date(2010, 1, 1) + timedelta(days=i) for i in range(4500)]
    sess = FredSession(vintages)
    client = FredClient("k", limiter=RateLimiter(10**6), session=sess)
    rows = client.observations("T10Y3M", EARLIEST_REALTIME)
    assert len(sess.obs_calls) == 3 and sess.obs_calls[0][0] == EARLIEST_REALTIME
    assert all(b + timedelta(days=1) == a2 for (_, b), (a2, _) in zip(sess.obs_calls, sess.obs_calls[1:]))
    with store.write() as con:
        from trader_desk.ingest.fred import store_series
        store_series(con, "curve_10y3m", rows, "r")
        n, open_rows = con.execute("SELECT count(*), count(*) FILTER (WHERE realtime_end = '9999-12-31') "
                                   "FROM observations WHERE series_key='curve_10y3m'").fetchone()
    assert n == open_rows == 4500   # values split at window edges are joined back into one row each


def test_http_error_carries_fred_message():
    s = Session([Resp(400, {"error_code": 400, "error_message": "Bad Request. Something specific."})])
    with pytest.raises(HttpError, match="Something specific"):
        get_json("u", {}, session=s, sleep=lambda x: None)


def test_nightly_never_asks_fred_about_its_future(desk):
    """A machine ahead of New York (e.g. UTC+8) must not send tomorrow's date."""
    from trader_desk.ingest.fred import plan_start
    src = FakeFred(obs={"PAYEMS": load("PAYEMS_observations.json")})
    jobs.ingest_fred(["payems"], full=True, source=src)
    src.calls.clear()
    with store.read() as con:
        # last stored vintage is 2026-12-05; FRED's today is that same day
        assert plan_start(con, src, "payems", "PAYEMS", False, today=date(2026, 12, 5)) is None
        assert plan_start(con, src, "payems", "PAYEMS", False, today=date(2026, 12, 6)) is None
    assert src.calls == [("vintages", "PAYEMS", date(2026, 12, 5))]  # only the second call reaches FRED


def test_vintage_check_server_error_falls_back_to_fetch(desk):
    from trader_desk.ingest.fred import plan_start

    class Down(FakeFred):
        def vintage_dates(self, series_id, realtime_start):
            raise HttpError(500, "Internal Server Error")

    src = FakeFred(obs={"PAYEMS": load("PAYEMS_observations.json")})
    jobs.ingest_fred(["payems"], full=True, source=src)
    with store.read() as con:
        assert plan_start(con, Down(), "payems", "PAYEMS", False, today=date(2026, 12, 16)) == date(2026, 12, 6)


def test_client_clamps_future_realtime_start(monkeypatch):
    from trader_desk.ingest import fred as fredmod
    from trader_desk.ingest.fred import FredClient
    monkeypatch.setattr(fredmod, "fred_today", lambda: date(2026, 12, 16))
    sess = FredSession([date(2026, 12, 1)])
    client = FredClient("k", limiter=RateLimiter(10**6), session=sess)
    assert client.vintage_dates("UNRATE", date(2026, 12, 17)) == []
    client.observations("UNRATE", date(2026, 12, 17))
    assert sess.obs_calls[0][0] == date(2026, 12, 16)


def test_nightly_vintage_check_never_asks_an_empty_range(desk):
    """FRED answers vintagedates with HTTP 500 when the range holds no vintage."""

    class LikeFred(FakeFred):
        def vintage_dates(self, series_id, realtime_start):
            got = super().vintage_dates(series_id, realtime_start)
            if not got:
                raise HttpError(500, "Internal Server Error")
            return got

    src = LikeFred(obs={"PAYEMS": load("PAYEMS_observations.json")}, vintages={"PAYEMS": [date(2026, 12, 5)]})
    jobs.ingest_fred(["payems"], full=True, source=src)
    src.calls.clear()
    run = jobs.ingest_fred(["payems"], source=src)
    assert run.status == "ok" and [c[0] for c in src.calls] == ["vintages"]


def test_debug_prints_url_with_key_masked(caplog):
    import logging
    from trader_desk import progress
    from trader_desk.ingest.fred import FredClient
    sess = FredSession([date(2026, 12, 1)])
    client = FredClient("SECRETKEY", limiter=RateLimiter(10**6), session=sess)
    progress.set_debug(True)
    try:
        with caplog.at_level(logging.INFO, logger="desk.progress"):
            client.vintage_dates("UNRATE", date(2026, 12, 1))
    finally:
        progress.set_debug(False)
    text = caplog.text
    assert "series/vintagedates?series_id=UNRATE" in text and "api_key=%2A%2A%2A" in text
    assert "SECRETKEY" not in text
