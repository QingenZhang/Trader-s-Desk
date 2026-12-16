"""The five major-change alerts (design 6.7). Each fires on a transition only.

Armed and re-armed state is derived each time from the `alerts` table and the
point-in-time inputs, not stored (spec 12, "weekly alert state").
Delivery is the dashboard banner for now; `Sender` is the seam for email or
Slack once the alert channel is decided (design 10).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Protocol

import duckdb
import pandas as pd
import yaml

from trader_desk import config
from trader_desk.engines.m1_macro.classifier import PHASE_NAMES, REGIME_NAMES, Evaluation
from trader_desk.engines.m1_macro.persistence import State
from trader_desk.store.ids import new_id

PROFILES = ("Aggressive growth", "Balanced", "Conservative")


@dataclass
class AlertCandidate:
    rule_id: str
    before: dict
    after: dict
    message: str
    m5_impact: str | None = None


class Sender(Protocol):
    name: str

    def send(self, alert: AlertCandidate, retraction: bool = False) -> None: ...


class DashboardSender:
    """The banner reads the alerts table, so delivery is just the record."""

    name = "dashboard"

    def send(self, alert: AlertCandidate, retraction: bool = False) -> None:
        return None


@lru_cache(maxsize=1)
def cycle_response() -> dict:
    return yaml.safe_load((config.CONFIG_DIR / "profiles" / "cycle_response.yaml").read_text())


def m5_impact(new_phase: str) -> str:
    row = cycle_response().get(new_phase, {})
    return "; ".join(f"{p}: {row[p]}" for p in PROFILES if p in row)


def _r(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 4)


# ------------------------------------------------------------------ rules


def phase_change(prev: State | None, new: State, r1_met: bool) -> AlertCandidate | None:
    if prev is None or prev.confirmed_phase == new.confirmed_phase:
        return None
    why = "Sahm rule triggered, so Recession takes effect at once" if (
        r1_met and new.confirmed_phase == "recession") else "confirmed after 2 monthly runs"
    return AlertCandidate(
        "alert1",
        {"phase": prev.confirmed_phase},
        {"phase": new.confirmed_phase, "run_month": new.run_month.isoformat()},
        f"Cycle phase changed: {PHASE_NAMES[prev.confirmed_phase]} to {PHASE_NAMES[new.confirmed_phase]} ({why})",
        m5_impact(new.confirmed_phase),
    )


def regime_change(prev: State | None, new: State) -> AlertCandidate | None:
    if prev is None or prev.regime is None or new.regime is None or prev.regime == new.regime:
        return None
    return AlertCandidate(
        "alert2", {"regime": prev.regime}, {"regime": new.regime},
        f"Rate regime changed: {REGIME_NAMES[prev.regime]} to {REGIME_NAMES[new.regime]}",
    )


def _last_alert(con: duckdb.DuckDBPyConnection, rule_id: str, before_month: date | None = None):
    sql = "SELECT run_month, fired_at, \"after\" FROM alerts WHERE rule_id = ? AND retracted_at IS NULL"
    args: list = [rule_id]
    if before_month is not None:
        sql += " AND run_month < ?"
        args.append(before_month)
    row = con.execute(sql + " ORDER BY fired_at DESC LIMIT 1", args).fetchone()
    if not row:
        return None
    return {"run_month": row[0], "fired_at": row[1], "after": json.loads(row[2]) if row[2] else {}}


def sahm_trigger(con, ev: Evaluation, thresholds: dict, alert_month: date) -> AlertCandidate | None:
    inp = ev.inputs["sahm"]
    if inp.m is None:
        return None
    level = float(thresholds["R1.level"])
    rearm = float(thresholds["alert3.rearm_below"])
    now = inp.values.get(inp.m)
    if now is None or pd.isna(now) or now < level:
        return None
    last = _last_alert(con, "alert3", before_month=alert_month)
    if last is None:
        prev = inp.values.get(inp.m - 1)
        armed = prev is None or pd.isna(prev) or prev < level
    else:
        since = pd.Period(last["after"].get("month", str(inp.m)), "M")
        later = inp.values[(inp.values.index > since) & (inp.values.index < inp.m)].dropna()
        armed = bool((later < rearm).any())
    if not armed:
        return None
    return AlertCandidate(
        "alert3", {"value": _r(inp.values.get(inp.m - 1))}, {"value": _r(now), "month": str(inp.m)},
        f"Sahm rule triggered: {now:.2f} for {inp.m.strftime('%b %Y')} (trigger {level:.2f})",
    )


def curve_uninversion(ev: Evaluation, thresholds: dict) -> AlertCandidate | None:
    inp = ev.inputs["curve_10y3m"]
    if inp.m is None:
        return None
    now = inp.values.get(inp.m)
    if now is None or pd.isna(now) or now <= 0:
        return None
    need = int(thresholds["alert4.inverted_months"])
    run = 0
    k = 1
    while True:
        v = inp.values.get(inp.m - k)
        if v is None or pd.isna(v) or v >= 0:
            break
        run += 1
        k += 1
    if run < need:
        return None
    return AlertCandidate(
        "alert4", {"inverted_months": run, "value": _r(inp.values.get(inp.m - 1))},
        {"value": _r(now), "month": str(inp.m)},
        f"Yield curve un-inverted: 10y minus 3m averaged {now:+.2f} in {inp.m.strftime('%b %Y')} after {run} months inverted",
    )


def hy_widening(con, ev: Evaluation, thresholds: dict, as_of: date) -> AlertCandidate | None:
    daily = ev.inputs["hy_oas"].daily
    if daily is None or len(daily) < 2:
        return None
    days = int(thresholds["alert5.window_trading_days"])
    widen = float(thresholds["alert5.hy_widening"])
    latest_date, latest = daily.index[-1], float(daily.iloc[-1])
    prior = daily.iloc[-1 - days:-1]
    if prior.empty:
        return None
    low = float(prior.min())
    if latest - low < widen - 1e-12:
        return None
    last = _last_alert(con, "alert5")
    if last is not None:
        rearm = int(thresholds["alert5.rearm_days"])
        if pd.Timestamp(last["fired_at"]).date() > as_of - timedelta(days=rearm):
            return None
    return AlertCandidate(
        "alert5", {"low": _r(low), "low_window_days": days}, {"value": _r(latest), "date": latest_date.date().isoformat()},
        f"High-yield spread widened {latest - low:.2f} points within {days} trading days, to {latest:.2f}%",
    )


# ------------------------------------------------------------------ records


def record(con: duckdb.DuckDBPyConnection, cands: list[AlertCandidate], *, run_month: date, verdict_id: str,
           as_of: date, deliver: bool, sender: Sender | None = None) -> list[str]:
    """Write new alerts, one per (rule_id, run_month). Returns the ids fired now."""
    sender = sender or DashboardSender()
    fired = []
    for c in cands:
        exists = con.execute(
            "SELECT alert_id FROM alerts WHERE rule_id = ? AND run_month = ? AND retracted_at IS NULL",
            [c.rule_id, run_month],
        ).fetchone()
        if exists:
            continue
        aid = new_id()
        now = datetime.now()
        if deliver:
            sender.send(c)
        con.execute(
            """INSERT INTO alerts (alert_id, rule_id, run_month, verdict_id, fired_at, as_of, "before", "after",
                                   message, m5_impact, delivered_via, delivered_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [aid, c.rule_id, run_month, verdict_id, now, as_of, json.dumps(c.before), json.dumps(c.after),
             c.message, c.m5_impact, sender.name if deliver else None, now if deliver else None],
        )
        fired.append(aid)
    return fired


def reconcile_redo(con: duckdb.DuckDBPyConnection, old_verdict_id: str, new_verdict_id: str,
                   cands: list[AlertCandidate], redo_date: date, sender: Sender | None = None) -> list[str]:
    """After a redo: keep alerts the new verdict reaches again, retract the rest (design 6.5.2)."""
    sender = sender or DashboardSender()
    still = {c.rule_id for c in cands}
    retracted = []
    rows = con.execute(
        "SELECT alert_id, rule_id, message FROM alerts WHERE verdict_id = ? AND retracted_at IS NULL", [old_verdict_id]
    ).fetchall()
    for aid, rule_id, message in rows:
        if rule_id in still:
            con.execute("UPDATE alerts SET verdict_id = ? WHERE alert_id = ?", [new_verdict_id, aid])
            continue
        sender.send(AlertCandidate(rule_id, {}, {}, message), retraction=True)
        con.execute(
            "UPDATE alerts SET retracted_at = ?, retracted_reason = ? WHERE alert_id = ?",
            [datetime.now(), f"Retracted after rerun on {redo_date.isoformat()}", aid],
        )
        retracted.append(aid)
    return retracted
