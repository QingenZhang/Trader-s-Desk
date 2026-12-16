"""Alerts 3-5 transitions and re-arming, the Claude note checks, the run calendar."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
from conftest import monthly_input

from trader_desk import store
from trader_desk.engines.m1_macro import alerts as al
from trader_desk.engines.m1_macro import note
from trader_desk.engines.m1_macro.calendar import compute_calendar, first_friday
from trader_desk.engines.m1_macro.inputs import SeriesInput


def ev_with(**inputs):
    return SimpleNamespace(inputs=inputs)


def daily_input(values, end="2026-12-10"):
    idx = pd.bdate_range(end=end, periods=len(values))
    s = pd.Series(values, index=idx, dtype=float)
    return SeriesInput("hy_oas", "d", pd.Series(dtype=float), None, daily=s)


def test_alert5_fires_on_widening_and_rearms_after_30_days(desk, thresholds):
    calm = daily_input([3.5] * 30)
    wide = daily_input([3.5] * 25 + [4.0, 4.5, 5.0, 5.1, 5.2])
    with store.write() as con:
        assert al.hy_widening(con, ev_with(hy_oas=calm), thresholds, date(2026, 12, 10)) is None
        c = al.hy_widening(con, ev_with(hy_oas=wide), thresholds, date(2026, 12, 10))
        assert c is not None and c.after["value"] == 5.2
        al.record(con, [c], run_month=date(2026, 12, 1), verdict_id="v", as_of=date(2026, 12, 10), deliver=True)
        con.execute("UPDATE alerts SET fired_at = ?", [datetime(2026, 12, 10)])
        assert al.hy_widening(con, ev_with(hy_oas=wide), thresholds, date(2026, 12, 20)) is None   # within 30 days
        assert al.hy_widening(con, ev_with(hy_oas=wide), thresholds, date(2027, 1, 15)) is not None


def test_alert4_needs_six_inverted_months(thresholds):
    five = monthly_input("c", [0.3] + [-0.2] * 5 + [0.1], end="2026-11")
    six = monthly_input("c", [0.3] + [-0.2] * 6 + [0.1], end="2026-11")
    still = monthly_input("c", [-0.2] * 8, end="2026-11")
    assert al.curve_uninversion(ev_with(curve_10y3m=five), thresholds) is None
    assert al.curve_uninversion(ev_with(curve_10y3m=six), thresholds).before["inverted_months"] == 6
    assert al.curve_uninversion(ev_with(curve_10y3m=still), thresholds) is None


def test_alert3_fires_on_cross_and_rearms_below_04(desk, thresholds):
    with store.write() as con:
        crossing = monthly_input("sahm", [0.3, 0.52], end="2026-10")
        c = al.sahm_trigger(con, ev_with(sahm=crossing), thresholds, date(2026, 11, 1))
        assert c is not None
        al.record(con, [c], run_month=date(2026, 11, 1), verdict_id="v", as_of=date(2026, 11, 6), deliver=True)
        held = monthly_input("sahm", [0.3, 0.52, 0.45, 0.55], end="2026-12")    # never below 0.4: not re-armed
        assert al.sahm_trigger(con, ev_with(sahm=held), thresholds, date(2027, 1, 1)) is None
        rearmed = monthly_input("sahm", [0.3, 0.52, 0.35, 0.55], end="2026-12")
        assert al.sahm_trigger(con, ev_with(sahm=rearmed), thresholds, date(2027, 1, 1)) is not None


def test_one_alert_per_rule_and_month(desk):
    c = al.AlertCandidate("alert2", {"regime": "on_hold"}, {"regime": "easing"}, "Rate regime changed")
    with store.write() as con:
        a = al.record(con, [c], run_month=date(2026, 12, 1), verdict_id="v1", as_of=date(2026, 12, 4), deliver=True)
        b = al.record(con, [c], run_month=date(2026, 12, 1), verdict_id="v2", as_of=date(2026, 12, 7), deliver=True)
    assert len(a) == 1 and b == []


def test_phase_change_alert_names_m5_impact():
    from trader_desk.engines.m1_macro.persistence import State
    prev = State(date(2026, 11, 1), "late", "late", 1, "mid", date(2025, 1, 1), "on_hold", date(2025, 1, 1))
    new = State(date(2026, 12, 1), "late", None, 0, "late", date(2026, 11, 1), "on_hold", date(2025, 1, 1))
    c = al.phase_change(prev, new, r1_met=False)
    assert "Mid cycle to Late cycle" in c.message
    assert c.m5_impact.startswith("Aggressive growth: 10 points from theme to core")


EVIDENCE = [{"rule_id": "L2", "phase": "late", "status": "met", "conditions": []},
            {"rule_id": "R1", "phase": "recession", "status": "not_met", "conditions": []}]


def test_note_kept_when_rules_are_in_evidence():
    out = note.write_note({"evidence": EVIDENCE}, None, lambda p: {"note": "Core PCE stays high (L2).", "rules_mentioned": ["L2"]})
    assert out == "Core PCE stays high (L2)."


def test_note_mentioning_unknown_rule_is_rejected():
    assert note.write_note({"evidence": EVIDENCE}, None, lambda p: {"note": "E3 moved.", "rules_mentioned": ["E3"]}) is None


def test_failed_note_call_leaves_null():
    def boom(payload):
        raise RuntimeError("API down")
    assert note.write_note({"evidence": EVIDENCE}, None, boom) is None
    assert note.write_note({"evidence": EVIDENCE}, None, lambda p: None) is None


def test_note_payload_has_only_stored_records():
    payload = note.build_payload({"headline": "Late cycle, On hold", "evidence": EVIDENCE, "secret": 1}, None)
    assert set(payload["current"]) == {"run_month", "as_of", "headline", "label", "confidence", "provisional", "evidence"}
    json.dumps(payload, default=str)


def test_calendar_uses_first_payrolls_vintage_and_falls_back_to_first_friday():
    known = pd.Series({
        pd.Timestamp("1950-01-01"): date(1955, 6, 1),       # loaded before ALFRED history: clipped date
        pd.Timestamp("1950-02-01"): date(1955, 6, 1),
        pd.Timestamp("2026-10-01"): date(2026, 11, 7),
        pd.Timestamp("2026-11-01"): date(2026, 12, 4),
    })
    rows = {m: (a, s) for m, a, s in compute_calendar(known, date(1950, 2, 1), date(2027, 1, 1))}
    assert rows[date(1950, 2, 1)] == (first_friday(date(1950, 2, 1)), "fallback")
    assert rows[date(2026, 11, 1)] == (date(2026, 11, 7), "payems_vintage")
    assert rows[date(2026, 12, 1)] == (date(2026, 12, 4), "payems_vintage")
    assert date(2027, 1, 1) not in rows      # December payrolls not out yet: not due


def test_calendar_keeps_a_late_genuine_release():
    known = pd.Series({pd.Timestamp("2025-08-01"): date(2025, 9, 5), pd.Timestamp("2025-09-01"): date(2025, 11, 20)})
    rows = {m: (a, s) for m, a, s in compute_calendar(known, date(2025, 10, 1), date(2025, 10, 1))}
    assert rows[date(2025, 10, 1)] == (date(2025, 11, 20), "payems_vintage")
