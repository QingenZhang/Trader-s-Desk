"""Builds the Market page's M1 half (design 6.8) from the store as plain data.

Kept free of Streamlit so it can be tested against a fixture database.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import duckdb
import numpy as np
import pandas as pd

from trader_desk.clock import fred_today
from trader_desk import config
from trader_desk.engines.m1_macro.calendar import first_friday
from trader_desk.engines.m1_macro.classifier import PHASE_NAMES, REGIME_NAMES
from trader_desk.engines.m1_macro.runner import enabled_variants
from trader_desk.ingest.checks import latest_checks
from trader_desk.store.history import history
from trader_desk.store.pit import series_asof

# Short rule text for the checklist; the classifier doc's prose is the source.
RULE_TEXT = {
    "R1": "Sahm rule indicator at 0.5 or higher",
    "R2": "Claims 20%+ above 52-week low",
    "R3": "HY spread above 6.0, or +2.0 in 3m",
    "R4": "ISM below 45 and industrial production down y/y",
    "E1": "ISM up 3+ points in 3m, from below 50",
    "E2": "Unemployment stopped rising (3m change ≤ 0)",
    "E3": "Curve 10y − 3m above 1.0",
    "E4": "HY spread narrowed over 3m",
    "L1": "Unemployment near its 12-month low, not falling",
    "L2": "Core PCE inflation above 2.5%",
    "L3": "Curve below 0.25, or inverted in past 24m",
    "L4": "Fed tightening, or on hold after 1.0+ of hikes",
    "L5": "HY spread 0.75 above its 3m low, which is its 12m low",
}
OP_TEXT = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "eq": "=", "ne": "≠", "is_true": ""}

# Cards in the "Classifier inputs" grid (design 6.8 item 5), in the preview's order.
INPUT_CARDS = [
    ("curve_10y3m", "Rates", "E3 · L3", "L3.curve_level", "L3 threshold"),
    ("hy_oas", "Credit", "R3 · E4 · L5", None, None),
    ("ism_mfg", "Growth", "R4 · E1", None, None),
    ("sahm", "Labor", "R1", "R1.level", "R1 trigger"),
    ("unrate", "Labor", "E2 · L1", None, None),
    ("claims_4wk", "Labor", "R2", None, None),
    ("core_pce", "Inflation", "L2", "L2.core_pce_yoy", "L2 threshold"),
    ("fed_funds_daily", "Rates", "L4 · regime", None, None),
    ("indpro", "Growth", "R4", None, None),
    ("ust2y_minus_ff", "Rates", "Regime proxy", None, None),
]
PHASE_COLORS = {"early": "#A8D5C6", "mid": "#4A78B5", "late": "#E3A63D", "recession": "#262A33"}


@dataclass
class Card:
    key: str
    group: str
    tag: str
    title: str
    value: float | None
    units: str
    date_label: str
    change_label: str
    percentile: float | None
    spark: list[float]
    threshold: float | None = None
    threshold_label: str | None = None
    footnote: str | None = None
    full: pd.Series | None = None


@dataclass
class RuleRow:
    rule_id: str
    text: str
    now: str
    needs: str
    status: str


@dataclass
class RuleTable:
    phase: str
    title: str
    met: int
    total: int
    needs: object
    rows: list[RuleRow]


@dataclass
class Page:
    has_verdict: bool
    as_of: date | None = None
    run_month: date | None = None
    headline_phase: str = ""
    headline_regime: str = ""
    confidence_line: list[tuple[str, str]] = field(default_factory=list)
    next_run: date | None = None
    note: str | None = None
    provisional: bool = False
    missing_inputs: list[str] = field(default_factory=list)
    shadow_line: str = ""
    shadow_disagrees: bool = False
    regime: dict = field(default_factory=dict)
    weekly: dict | None = None
    tables: list[RuleTable] = field(default_factory=list)
    all_tables: list[RuleTable] = field(default_factory=list)
    history: pd.DataFrame | None = None
    nber: pd.Series | None = None
    cards: list[Card] = field(default_factory=list)
    other_cards: list[Card] = field(default_factory=list)
    freshness: str = ""
    checks: pd.DataFrame | None = None
    alerts: list[dict] = field(default_factory=list)
    ism_due: str | None = None


# ------------------------------------------------------------------ formatting


def fmt_num(v, digits: int = 2, signed: bool = False) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, str):
        return v.replace("_", " ")
    s = f"{v:+.{digits}f}" if signed else f"{v:.{digits}f}"
    return s.replace("-", "−")


def _deciding(rule: dict) -> dict:
    conds = rule["conditions"]
    status = rule["status"]
    for c in conds:
        if c["status"] == status:
            return c
    return conds[0]


def rule_row(rule: dict) -> RuleRow:
    c = _deciding(rule)
    signed = c["transform"] in ("change_3m", "above_low_12m", "above_low_3m", "rise_from_low", "pct_above_low_52w")
    if c["transform"] in ("inverted_within", "low_3m_is_low_12m", "fed_action"):
        now = fmt_num(c["value"])
        needs = {"inverted_within": "inverted", "low_3m_is_low_12m": "yes"}.get(c["transform"],
                                                                                 f"{OP_TEXT[c['op']]} {fmt_num(c['threshold'])}")
    else:
        digits = 0 if c["transform"] == "pct_above_low_52w" else 2
        now = fmt_num(c["value"], digits, signed)
        if c["transform"] == "pct_above_low_52w" and c["value"] is not None:
            now += "%"
        needs = f"{OP_TEXT[c['op']]} {fmt_num(c['threshold'], digits, signed)}".strip()
        if c["transform"] == "pct_above_low_52w":
            needs += "%"
    return RuleRow(rule["rule_id"], RULE_TEXT.get(rule["rule_id"], rule["rule_id"]), now, needs, rule["status"])


def _table(phase: str, label: dict, evidence: list[dict], suffix: str = "") -> RuleTable:
    pe = label["phases"].get(phase, {})
    rows = [rule_row(r) for r in evidence if r["phase"] == phase]
    title = f"{PHASE_NAMES[phase].replace(' cycle', '')} {'cycle ' if phase in ('early', 'late') else ''}rules{suffix}"
    return RuleTable(phase, title, pe.get("met", 0), pe.get("total", len(rows)),
                     pe.get("needs") if pe.get("needs") is not None else pe.get("needs_full"), rows)


def nearest_competing(label: dict, confirmed: str) -> str | None:
    others = [p for p in label["phases"].values() if p["phase"] != confirmed and p["eligible"]]
    if not others:
        return None
    return min(others, key=lambda p: (p["needs_full"] - p["met"], -p["met"]))["phase"]


# ------------------------------------------------------------------ cards


def _card(con, key: str, group: str, tag: str, thr_key: str | None, thr_label: str | None, thresholds: dict,
          as_of: date | None) -> Card:
    cat = config.catalog()
    if key == "ust2y_minus_ff":
        two = series_asof(con, "ust_2y", as_of).dropna()
        ff = series_asof(con, "fed_funds_daily", as_of).dropna()
        s = (two - ff.reindex(two.index, method="ffill")).dropna()
        spec_title, units, freq, scale, transform = "2-year minus fed funds", "pts", "d", 1.0, None
        band = float(thresholds["regime.market_path"])
        foot = f"On hold band ±{band:.2f}"
        full = s
    else:
        spec = cat[key]
        transform = spec.card_transform
        h = history(con, key, as_of, "20y", transform, spec.frequency)
        s = h.series
        spec_title = spec.card_title or spec.title
        units = "%" if transform == "yoy_pct" else spec.units
        freq, scale = spec.frequency, spec.scale
        foot = "Manual entry" if spec.source == "manual" else None
        full = s
    if s.empty:
        return Card(key, group, tag, spec_title, None, units, "no data", "", None, [], footnote=foot)
    s = s * scale
    latest, last_date = float(s.iloc[-1]), s.index[-1]
    win20 = s[s.index > last_date - pd.DateOffset(years=20)]
    pct = float(100 * (win20 <= latest).sum() / len(win20))
    spark_src = s[s.index > last_date - pd.DateOffset(years=5)]
    if freq == "d":
        spark_src = spark_src.resample("W").last().dropna()
    if key == "claims_4wk":
        low = s[s.index > last_date - pd.DateOffset(weeks=52)].min()
        change = f"{fmt_num(100 * (latest / low - 1), 0, True)}% vs 52w low"
        date_label = f"Wk of {last_date:%b %-d}"
    else:
        back = {"d": 21, "w": 4, "m": 1, "q": 1}[freq]
        span = {"d": "1m", "w": "1m", "m": "1m", "q": "1q"}[freq]
        if key in ("hy_oas", "unrate", "ism_mfg", "indpro"):
            back, span = {"d": 63, "m": 3}[freq], "3m"
        if key == "fed_funds_daily":
            back, span = 126, "6m"
        prev = float(s.iloc[-1 - back]) if len(s) > back else None
        change = f"{fmt_num(latest - prev if prev is not None else None, 2, True)} in {span}"
        date_label = last_date.strftime("%b %-d") if freq in ("d", "w") else last_date.strftime("%b")
        if freq == "q":
            date_label = f"Q{last_date.quarter} {last_date.year}"
    if key == "ism_mfg":
        expected = (pd.Period(as_of or fred_today(), "M") - 1)
        if pd.Period(last_date, "M") < expected:
            date_label += f" · {expected.strftime('%b')} due"
    thr = float(thresholds[thr_key]) if thr_key else None
    return Card(key, group, tag, spec_title, latest, units, date_label, change, pct,
                [float(x) for x in spark_src.to_numpy()], thr,
                f"Dashed line: {thr_label} {thr:.2f}" if thr is not None else None, foot, full * scale)


# ------------------------------------------------------------------ page


def _json(v):
    return json.loads(v) if isinstance(v, str) else v


def latest_monthly(con, variant: str = "primary") -> dict | None:
    df = con.execute(
        """SELECT * FROM verdicts WHERE module = 'm1' AND variant = ? AND superseded_by IS NULL
           AND run_kind IN ('monthly', 'seed') ORDER BY run_month DESC, created_at DESC LIMIT 1""",
        [variant],
    ).df()
    if df.empty:
        return None
    row = df.iloc[0].to_dict()
    for k in ("label", "confidence", "evidence"):
        row[k] = _json(row[k])
    return row


def build_page(con: duckdb.DuckDBPyConnection, today: date | None = None) -> Page:
    today = today or fred_today()
    rules_cfg = config.load_rules()
    thresholds = rules_cfg["thresholds"]
    v = latest_monthly(con)
    page = Page(has_verdict=v is not None)
    page.freshness = _freshness(con, today)
    page.checks = latest_checks(con)
    page.alerts = con.execute(
        """SELECT alert_id, rule_id, message, m5_impact, fired_at, retracted_at, retracted_reason FROM alerts
           WHERE acknowledged_at IS NULL AND delivered_at IS NOT NULL ORDER BY fired_at DESC"""
    ).df().to_dict("records")
    page.ism_due = _ism_due(con, today)
    page.cards = [_card(con, *c, thresholds, None) for c in INPUT_CARDS]
    shown = {c[0] for c in INPUT_CARDS} | {"fed_funds", "ust_2y"}
    page.other_cards = [
        _card(con, s.key, s.group, "", None, None, thresholds, None)
        for s in config.catalog().values() if s.card and s.key not in shown
    ]
    if v is None:
        return page

    label, conf = v["label"], v["confidence"] or {}
    page.as_of = pd.Timestamp(v["as_of"]).date()
    page.run_month = pd.Timestamp(v["run_month"]).date()
    page.headline_phase = PHASE_NAMES[label["phase"]]
    page.headline_regime = REGIME_NAMES.get(label["regime"], "Regime unknown")
    months = conf.get("months_in_phase")
    if conf.get("rules_total"):
        page.confidence_line = [(f"{conf['rules_met']} of {conf['rules_total']}",
                                 f"{PHASE_NAMES[label['phase']].replace(' cycle', '')} rules met")]
    elif conf.get("nearest_phase"):
        page.confidence_line = [(f"{conf['nearest_met']} of {conf['nearest_total']}",
                                 f"{PHASE_NAMES[conf['nearest_phase']].replace(' cycle', '')} rules, needs {conf['nearest_needs']}")]
    page.confidence_line.append((f"{months} month{'s' if months != 1 else ''}", "in phase"))
    nxt = (pd.Period(page.run_month, "M") + 1).start_time.date()
    page.next_run = first_friday(nxt)
    page.note = v.get("note") if isinstance(v.get("note"), str) else None
    page.provisional = bool(v["provisional"])
    page.missing_inputs = [config.catalog()[k].title if k in config.catalog() else k for k in label.get("missing_inputs", [])]

    shadow_on = "shadow" in enabled_variants(rules_cfg)
    if not shadow_on:
        page.shadow_line = "Backtested version: after Phase 2"
    else:
        sv = latest_monthly(con, "shadow")
        if sv is None:
            page.shadow_line = "Backtested version: no run yet"
        elif sv["label"]["phase"] == label["phase"]:
            page.shadow_line = "Backtested version agrees"
        else:
            page.shadow_line = f"Backtested version says {PHASE_NAMES[sv['label']['phase']]}"
            page.shadow_disagrees = True

    rd = label.get("regime_detail", {})
    page.regime = {
        "name": page.headline_regime,
        "fed_change": rd.get("fed_change"),
        "market_spread": rd.get("market_spread"),
        "band": float(thresholds["regime.market_path"]),
        "move": float(thresholds["regime.move"]),
        "window": int(thresholds["regime.window_months"]),
    }

    ev = v["evidence"]
    confirmed = label["phase"]
    tables = []
    if confirmed != "mid":
        tables.append(_table(confirmed, label, ev))
    comp = nearest_competing(label, confirmed)
    if comp:
        tables.append(_table(comp, label, ev, " · nearest competing phase"))
    page.tables = tables
    page.all_tables = [_table(p, label, ev) for p in ("recession", "early", "late") if p in label["phases"]]
    page.history, page.nber = _phase_history(con)
    page.weekly = _weekly(con, v)
    return page


def _freshness(con, today: date) -> str:
    row = con.execute(
        """SELECT finished_at FROM ingest_runs WHERE job IN ('fred_nightly', 'alfred_backfill', 'm1_fetch', 'demo_synthetic')
           AND status IN ('ok', 'partial') ORDER BY finished_at DESC LIMIT 1"""
    ).fetchone()
    if not row or not row[0]:
        return "FRED not loaded yet"
    ts: datetime = row[0]
    when = "today" if ts.date() == today else ("yesterday" if ts.date() == today - timedelta(days=1) else f"{ts:%b %-d}")
    return f"FRED updated {ts:%H:%M} {when}"


def _ism_due(con, today: date) -> str | None:
    """From ISM's release day (first business day) until the prior month is entered (design 6.2)."""
    expected = pd.Period(today, "M") - 1
    release = pd.Timestamp(today.replace(day=1)) + pd.offsets.BDay(0)
    if pd.Timestamp(today) < release:
        expected -= 1
    s = series_asof(con, "ism_mfg").dropna()
    have = {pd.Period(ts, "M") for ts in s.index}
    if expected in have:
        return None
    return expected.strftime("%B")


def _phase_history(con) -> tuple[pd.DataFrame, pd.Series]:
    hist = con.execute(
        """SELECT run_month, confirmed_phase, run_kind FROM m1_state
           WHERE variant = 'primary' AND NOT superseded ORDER BY run_month"""
    ).df()
    nber = series_asof(con, "usrec")
    return hist, nber


def _weekly(con, monthly: dict) -> dict | None:
    row = con.execute(
        """SELECT as_of, confidence, created_at FROM verdicts WHERE module = 'm1' AND run_kind = 'weekly_check'
           ORDER BY created_at DESC LIMIT 1"""
    ).fetchone()
    if not row:
        return None
    as_of, conf, created = row[0], _json(row[1]), row[2]
    lines = []
    m_asof = pd.Timestamp(monthly["as_of"]).date()
    if as_of >= m_asof:
        c_now, c_then = series_asof(con, "claims_4wk", as_of).dropna(), series_asof(con, "claims_4wk", m_asof).dropna()
        if not c_now.empty and not c_then.empty:
            d = (c_now.iloc[-1] - c_then.iloc[-1]) / 1000
            lines.append(f"Claims average {'up' if d >= 0 else 'down'} {abs(d):.0f}k since the monthly run")
        hy = series_asof(con, "hy_oas", as_of).dropna()
        if len(hy) > 5:
            d = hy.iloc[-1] - hy.iloc[-6]
            lines.append(f"HY spread {'up' if d >= 0 else 'down'} {abs(d):.2f} this week")
    n_alerts = con.execute("SELECT count(*) FROM alerts WHERE as_of >= ? AND retracted_at IS NULL", [m_asof]).fetchone()[0]
    lines.append("No alerts triggered" if not n_alerts else f"{n_alerts} alert{'s' if n_alerts > 1 else ''} since the monthly run")
    return {"as_of": as_of, "met": conf.get("recession_met"), "total": conf.get("recession_total"), "lines": lines}
