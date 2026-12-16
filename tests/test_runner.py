"""Monthly run, first-run seed, catch-up, redo, Monday rerun, weekly check, variants (spec 11)."""

from __future__ import annotations

import copy
from datetime import date

import pandas as pd
import pytest
from builders import monthly_world, store_world

from trader_desk import store
from trader_desk.engines.m1_macro import runner
from trader_desk.ingest.manual import enter_value
from trader_desk.store.pit import Version, upsert_versions

DEC_RUN = date(2026, 12, 4)    # first Friday: the November jobs report
JAN_RUN = date(2027, 1, 8)


def build(overrides=None, start="2023-06", end="2026-12", known_by=JAN_RUN):
    world = monthly_world(start, end, overrides)
    with store.write() as con:
        store_world(con, world, known_by)
    return world


def monthly(as_of, mode="monthly", rules_cfg=None):
    from trader_desk import config
    with store.write() as con:
        return runner.monthly(con, rules_cfg or config.load_rules(), as_of, mode=mode)


def q(sql, *args):
    with store.read() as con:
        return con.execute(sql, list(args)).fetchall()


def test_first_run_seeds_24_months_then_runs_current(desk):
    build()
    rep = monthly(DEC_RUN)
    assert rep.seeded == 24
    kinds = dict(q("SELECT run_kind, count(*) FROM verdicts GROUP BY run_kind"))
    assert kinds == {"seed": 24, "monthly": 1}
    assert q("SELECT count(*) FROM alerts")[0][0] == 0
    assert len(rep.pending_notes) == 1           # only the live month asks for a note
    assert rep.summary.startswith("Mid cycle, On hold")
    months = q("SELECT min(run_month), max(run_month) FROM m1_state")[0]
    assert months == (date(2024, 12, 1), date(2026, 12, 1))
    rep2 = monthly(DEC_RUN)
    assert rep2.seeded == 0 and "already has its official verdict" in " ".join(rep2.messages)
    assert q("SELECT count(*) FROM verdicts")[0][0] == 25


def test_not_due_before_payrolls(desk):
    build(known_by=date(2026, 12, 3))
    with store.write() as con:
        con.execute("DELETE FROM observations WHERE series_key='payems' AND obs_date >= '2026-10-01'")
    rep = monthly(date(2026, 12, 3))
    # November run is not due; October's (Nov 6) is the latest due month
    assert q("SELECT max(run_month) FROM m1_state")[0][0] == date(2026, 10, 1)


def test_missed_month_is_caught_up_without_delivery(desk):
    late = {"core_pce": lambda m: 100 * 1.004 ** (m - pd.Period("2023-06", "M")).n,   # ~4.9% y/y: L2
            "curve_10y3m": {"2026-10": -0.2, "2026-11": -0.2, "2026-12": -0.2},          # L3
            "fed_funds": lambda m: 2.0 if m < pd.Period("2025-12", "M") else 3.25}      # L4 (net rise, on hold)
    build(late)
    monthly(date(2026, 10, 2))                   # September report; then the machine is off in November
    rep = monthly(DEC_RUN)
    assert rep.caught_up == 1
    rows = q("SELECT run_month, run_kind, confidence->>'catch_up' FROM verdicts WHERE run_kind='monthly' ORDER BY run_month")
    assert [(r[0], r[2]) for r in rows] == [(date(2026, 10, 1), None), (date(2026, 11, 1), "true"), (date(2026, 12, 1), None)]
    # Late raw from November: candidate in Nov (caught up), confirmed in Dec -> alert 1 delivered once
    alerts = q("SELECT rule_id, run_month, delivered_via FROM alerts ORDER BY run_month")
    assert ("alert1", date(2026, 12, 1), "dashboard") in alerts


def test_redo_twice_equals_once_and_count_advances_once(desk):
    build({"core_pce": lambda m: 100 * 1.004 ** (m - pd.Period("2023-06", "M")).n,
           "curve_10y3m": {"2026-11": -0.2},
           "fed_funds": lambda m: 2.0 if m < pd.Period("2025-12", "M") else 3.25})
    monthly(DEC_RUN)
    first = q("SELECT candidate_phase, candidate_count, confirmed_phase FROM m1_state WHERE NOT superseded AND run_month='2026-12-01'")
    monthly(date(2026, 12, 7), mode="redo")
    monthly(date(2026, 12, 8), mode="redo")
    again = q("SELECT candidate_phase, candidate_count, confirmed_phase FROM m1_state WHERE NOT superseded AND run_month='2026-12-01'")
    assert first == again == [("late", 1, "mid")]
    assert q("SELECT count(*) FROM verdicts WHERE run_month='2026-12-01' AND superseded_by IS NULL")[0][0] == 1
    assert q("SELECT count(*) FROM verdicts WHERE run_month='2026-12-01'")[0][0] == 3


def test_older_month_cannot_be_redone(desk):
    build()
    monthly(JAN_RUN)
    rep = monthly(date(2026, 12, 20), mode="redo")   # December is no longer the latest month
    assert "nothing to do" in " ".join(rep.messages)
    assert q("SELECT count(*) FROM verdicts WHERE superseded_by IS NOT NULL")[0][0] == 0


def test_monday_rerun_skipped_when_complete_and_nothing_new(desk):
    build()
    monthly(DEC_RUN)
    rep = monthly(date(2026, 12, 7), mode="if_needed")
    assert "nothing to redo" in " ".join(rep.messages)


def test_monday_rerun_runs_after_a_new_vintage(desk):
    build()
    monthly(DEC_RUN)
    with store.write() as con:
        upsert_versions(con, "unrate", [Version(date(2026, 11, 1), 4.9, date(2026, 12, 5))], "test", "rev")
    rep = monthly(date(2026, 12, 7), mode="if_needed")
    assert "new data for unrate" in " ".join(rep.messages)


def test_ism_entered_late_redoes_month_and_clears_provisional(desk):
    # Industrial production falling, so R4 depends on ISM; HY above 6 (R3), so R4 could make Recession
    build({"indpro": lambda m: 100 - 0.2 * (m - pd.Period("2023-06", "M")).n,
           "hy_oas": {"2026-11": 7.0},
           "ism_mfg": {"2026-11": None}})
    monthly(DEC_RUN)
    v = q("SELECT provisional, label->>'missing_inputs' FROM verdicts WHERE run_kind='monthly'")[0]
    assert v[0] is True and "ism_mfg" in v[1]
    with store.read() as con:
        from trader_desk.ingest.checks import latest_checks
        checks = latest_checks(con)
    assert ("rule_input_missing", "ism_mfg", "fail") in set(zip(checks.check_name, checks.series_key, checks.severity))
    with store.write() as con:
        enter_value(con, "ism_mfg", date(2026, 11, 1), 52.0, date(2026, 12, 1), today=date(2026, 12, 9))
    rep = monthly(date(2026, 12, 9), mode="if_needed")
    assert "provisional" in " ".join(rep.messages)
    assert q("SELECT provisional FROM verdicts WHERE run_kind='monthly' AND superseded_by IS NULL")[0][0] is False


def test_alert_reached_again_is_not_refired_and_unsupported_is_retracted(desk):
    build({"sahm": {"2026-11": 0.55}})
    monthly(DEC_RUN)
    assert [r[0] for r in q("SELECT rule_id FROM alerts")] == ["alert1", "alert3"]  # Sahm: Recession at once
    monthly(date(2026, 12, 7), mode="redo")
    assert q("SELECT count(*) FROM alerts")[0][0] == 2
    # The Sahm value is revised down below 0.5: the redo no longer supports either alert
    with store.write() as con:
        upsert_versions(con, "sahm", [Version(date(2026, 11, 1), 0.45, date(2026, 12, 8))], "test", "rev")
    rep = monthly(date(2026, 12, 8), mode="if_needed")
    assert len(rep.alerts_retracted) == 2
    reasons = q("SELECT retracted_reason FROM alerts WHERE retracted_at IS NOT NULL")
    assert all(r[0] == "Retracted after rerun on 2026-12-08" for r in reasons)


def test_weekly_check_never_touches_state(desk):
    build()
    monthly(DEC_RUN)
    before = q("SELECT count(*) FROM m1_state")[0][0]
    from trader_desk import config
    with store.write() as con:
        rep = runner.weekly(con, config.load_rules(), date(2026, 12, 10))
    assert q("SELECT count(*) FROM m1_state")[0][0] == before
    assert rep.summary.startswith("Weekly check: Recession rules 0 of 4")
    assert q("SELECT run_month FROM verdicts WHERE run_kind='weekly_check'")[0][0] is None


def test_shadow_variant_when_enabled(desk):
    from trader_desk import config
    build({"baa_10y": lambda m: 2.0, "cfnai": lambda m: 0.1})
    rules_cfg = copy.deepcopy(config.load_rules())
    shadow = rules_cfg["variants"]["shadow"]
    shadow["enabled"] = True
    shadow["thresholds"] = {"R3.level": 4.0, "R3.change_3m": 1.0, "E4.hy_change_3m": 0, "L5.hy_change_3m": 0.4,
                            "R4.ism_level": -0.7, "R4.indpro_yoy": 0, "E1.ism_change_3m": 0.5, "E1.ism_start_below": 0}
    with store.write() as con:
        # daily substitute for the swap: expand monthly baa_10y to business days
        days = pd.bdate_range("2023-06-01", "2026-12-31")
        upsert_versions(con, "baa_10y", [Version(d.date(), 2.0, (d + pd.Timedelta(days=1)).date()) for d in days
                                         if (d + pd.Timedelta(days=1)).date() <= JAN_RUN], "test", "t")
    rep = monthly(DEC_RUN, rules_cfg=rules_cfg)
    vs = q("SELECT variant, count(*) FROM verdicts WHERE run_kind IN ('monthly') GROUP BY variant ORDER BY variant")
    assert vs == [("primary", 1), ("shadow", 1)]
    shadow_ev = q("SELECT evidence FROM verdicts WHERE variant='shadow' AND run_kind='monthly'")[0][0]
    assert '"series_key": "hy_oas"' in shadow_ev and "4.0" in shadow_ev   # rule name kept, rescaled threshold used
    assert all(v[0] == "primary" for v in q("SELECT v.variant FROM alerts a JOIN verdicts v USING (verdict_id)"))
    assert all(n[1]["variant"] == "primary" for n in rep.pending_notes)


def test_shadow_without_rescaled_thresholds_refuses(desk):
    from trader_desk import config
    from trader_desk.engines.m1_macro.rules import RulesConfigError
    build()
    rules_cfg = copy.deepcopy(config.load_rules())
    rules_cfg["variants"]["shadow"]["enabled"] = True
    with pytest.raises(RulesConfigError):
        monthly(DEC_RUN, rules_cfg=rules_cfg)


def test_run_fetches_first_and_sees_friday_payrolls(desk):
    """A Friday run whose fetch brings November payrolls (published 08:30) runs November's report."""
    build(known_by=date(2026, 12, 3))
    with store.write() as con:
        con.execute("DELETE FROM observations WHERE series_key='payems' AND obs_date='2026-11-01'")

    class Fred:
        calls = []

        def vintage_dates(self, sid, start):
            self.calls.append(("v", sid))
            return [DEC_RUN] if sid == "PAYEMS" else []

        def observations(self, sid, start):
            self.calls.append(("o", sid))
            return [{"date": "2026-11-01", "value": "160000", "realtime_start": "2026-12-04", "realtime_end": "9999-12-31"}]

    notes_seen = []
    rep = runner.run_m1(DEC_RUN, fetch=True, fred_source=Fred(),
                        note_fn=lambda payload: notes_seen.append(payload) or {"note": "Quiet month.", "rules_mentioned": []})
    assert ("o", "PAYEMS") in Fred.calls
    assert q("SELECT max(run_month) FROM m1_state")[0][0] == date(2026, 12, 1)
    assert q("SELECT note FROM verdicts WHERE run_kind='monthly'")[0][0] == "Quiet month."
    assert notes_seen and notes_seen[0]["current"]["headline"].startswith("Mid cycle")


def test_seed_runs_with_inputs_never_stored(desk):
    """ISM not entered yet and HY spreads absent for early seed months: no data, not a crash."""
    world = monthly_world("2023-06", "2026-12")
    world.pop("ism_mfg", None)
    world.pop("hy_oas", None)
    with store.write() as con:
        store_world(con, world, JAN_RUN)
    monthly(DEC_RUN)
    assert q("SELECT count(*) FROM verdicts")[0][0] == 25
