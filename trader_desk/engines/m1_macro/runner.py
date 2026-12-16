"""`desk run m1`: monthly run, first-run seed, catch-up, redo and the weekly check.

Design 6.4 to 6.7 and 6.9; schedule and fetch-first rule in spec 5.
Every run fetches its inputs first (unless told not to), then evaluates in one
short write connection, then asks Claude for the note with no connection
held, then stores the note.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date

import duckdb

from trader_desk.clock import fred_today
from trader_desk import config, store
from trader_desk.engines.m1_macro import alerts as al
from trader_desk.engines.m1_macro import calendar as cal
from trader_desk.engines.m1_macro import classifier as clf
from trader_desk.engines.m1_macro import note as notes
from trader_desk.engines.m1_macro.persistence import State, early_eligible, month_add, step
from trader_desk.engines.m1_macro.rules import MET
from trader_desk.store.ids import new_id
from trader_desk.progress import say as progress

log = logging.getLogger(__name__)


@dataclass
class RunReport:
    mode: str
    as_of: date
    messages: list[str] = field(default_factory=list)
    verdict_ids: list[str] = field(default_factory=list)
    seeded: int = 0
    caught_up: int = 0
    alerts_fired: list[str] = field(default_factory=list)
    alerts_retracted: list[str] = field(default_factory=list)
    pending_notes: list[tuple[str, dict, dict | None]] = field(default_factory=list)
    summary: str | None = None

    def say(self, text: str) -> None:
        self.messages.append(text)
        progress(text)


# ------------------------------------------------------------------ state io


def enabled_variants(rules_cfg: dict) -> list[str]:
    out = ["primary"]
    for name, v in (rules_cfg.get("variants") or {}).items():
        if name != "primary" and (v or {}).get("enabled"):
            out.append(name)
    return out


def official_state(con: duckdb.DuckDBPyConnection, variant: str, before: date | None = None) -> State | None:
    sql = """SELECT run_month, raw_phase, candidate_phase, candidate_count, confirmed_phase, confirmed_since,
                    regime, regime_since FROM m1_state WHERE variant = ? AND NOT superseded"""
    args: list = [variant]
    if before is not None:
        sql += " AND run_month < ?"
        args.append(before)
    row = con.execute(sql + " ORDER BY run_month DESC LIMIT 1", args).fetchone()
    return State(*row) if row else None


def last_recession_month(con: duckdb.DuckDBPyConnection, variant: str, before: date) -> date | None:
    row = con.execute(
        """SELECT max(run_month) FROM m1_state WHERE variant = ? AND NOT superseded
           AND confirmed_phase = 'recession' AND run_month < ?""",
        [variant, before],
    ).fetchone()
    return row[0] if row and row[0] else None


def official_verdict(con: duckdb.DuckDBPyConnection, run_month: date, variant: str = "primary") -> dict | None:
    row = con.execute(
        """SELECT verdict_id, as_of, run_kind, run_month, headline, label, confidence, provisional, evidence, note
           FROM verdicts WHERE module = 'm1' AND variant = ? AND run_month = ? AND superseded_by IS NULL
             AND run_kind IN ('monthly', 'seed') ORDER BY created_at DESC LIMIT 1""",
        [variant, run_month],
    ).fetchone()
    if not row:
        return None
    keys = ["verdict_id", "as_of", "run_kind", "run_month", "headline", "label", "confidence", "provisional",
            "evidence", "note"]
    d = dict(zip(keys, row))
    for k in ("label", "confidence", "evidence"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


# ------------------------------------------------------------------ one monthly evaluation


def _verdict_row(ev: clf.Evaluation, st: State, *, run_kind: str, catch_up: bool, cfg_hash: str) -> dict:
    conf = clf.confidence(ev, st.confirmed_phase, st.months_in_phase(), catch_up=catch_up)
    label = {
        "phase": st.confirmed_phase,
        "regime": st.regime,
        "raw_phase": ev.raw_phase,
        "candidate_phase": st.candidate_phase,
        "candidate_count": st.candidate_count,
        "phases": {k: v.to_json() for k, v in ev.phases.items()},
        "regime_detail": ev.regime.to_json(),
        "missing_inputs": ev.missing_inputs,
    }
    return {
        "verdict_id": new_id(),
        "as_of": ev.as_of,
        "run_kind": run_kind,
        "run_month": st.run_month,
        "variant": ev.variant,
        "headline": clf.headline(st.confirmed_phase, st.regime),
        "label": label,
        "confidence": conf,
        "provisional": ev.provisional,
        "evidence": clf.evidence(ev),
        "config_hash": cfg_hash,
    }


def _insert_verdict(con, v: dict, module: str = "m1") -> None:
    con.execute(
        """INSERT INTO verdicts (verdict_id, module, as_of, run_kind, run_month, variant, headline, label, confidence,
                                 provisional, evidence, config_hash)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [v["verdict_id"], module, v["as_of"], v["run_kind"], v.get("run_month"), v["variant"], v["headline"],
         json.dumps(v["label"], default=str), json.dumps(v["confidence"], default=str), v["provisional"],
         json.dumps(v["evidence"], default=str), v["config_hash"]],
    )


def _insert_state(con, st: State, v: dict) -> None:
    con.execute(
        """INSERT INTO m1_state (run_month, as_of, variant, verdict_id, superseded, raw_phase, candidate_phase,
                                 candidate_count, confirmed_phase, confirmed_since, regime, regime_since, run_kind)
           VALUES (?, ?, ?, ?, false, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [st.run_month, v["as_of"], v["variant"], v["verdict_id"], st.raw_phase, st.candidate_phase,
         st.candidate_count, st.confirmed_phase, st.confirmed_since, st.regime, st.regime_since, v["run_kind"]],
    )


def run_month(con, rules_cfg: dict, *, month: date, as_of: date, run_kind: str, variant: str,
              catch_up: bool = False, deliver: bool = True, redo_of: dict | None = None,
              report: RunReport, sender: al.Sender | None = None) -> dict:
    """Evaluate one run month for one variant and store verdict, state and alerts."""
    cfg, _ = clf.variant_config(rules_cfg, variant)
    t = cfg["thresholds"]
    progress("  evaluating %s (%s, %s, data as of %s)", f"{month:%b %Y}", run_kind + (" catch-up" if catch_up else ""), variant, as_of)
    prev = official_state(con, variant, before=month)
    if prev is not None and prev.run_month != month_add(month, -1) and run_kind != "seed":
        log.warning("m1 state jumps from %s to %s", prev.run_month, month)
    last_rec = last_recession_month(con, variant, month)
    eligible = early_eligible(last_rec, month, int(t[cfg["phases"]["early"]["eligible_after_recession_months"]]))
    ev = clf.evaluate(con, as_of, rules_cfg, variant=variant, early_eligible=eligible)
    r1 = ev.rule("R1")
    r1_met = r1 is not None and r1.status == MET
    st = step(prev, run_month=month, raw_phase=ev.raw_phase, provisional=ev.provisional, r1_met=r1_met,
              regime=ev.regime.regime, confirm_runs=int(t[cfg["persistence"]["confirm_runs"]]),
              immediate_exits=tuple(cfg["persistence"].get("immediate_exits") or ()))
    v = _verdict_row(ev, st, run_kind=run_kind, catch_up=catch_up, cfg_hash=config.rules_hash())
    _insert_verdict(con, v)
    if redo_of is not None:
        con.execute("UPDATE verdicts SET superseded_by = ? WHERE verdict_id = ?", [v["verdict_id"], redo_of["verdict_id"]])
        con.execute("UPDATE m1_state SET superseded = true WHERE verdict_id = ?", [redo_of["verdict_id"]])
    _insert_state(con, st, v)
    report.verdict_ids.append(v["verdict_id"])
    if variant == "primary" and run_kind != "seed" and not catch_up:
        from trader_desk.ingest.checks import record_missing_inputs
        record_missing_inputs(con, v["verdict_id"], ev.missing_inputs, month)

    if variant == "primary" and run_kind != "seed":
        cands = [c for c in (al.phase_change(prev, st, r1_met), al.regime_change(prev, st),
                             al.sahm_trigger(con, ev, t, month)) if c is not None]
        if redo_of is not None:
            report.alerts_retracted += al.reconcile_redo(con, redo_of["verdict_id"], v["verdict_id"], cands, as_of, sender)
        report.alerts_fired += al.record(con, cands, run_month=month, verdict_id=v["verdict_id"], as_of=as_of,
                                         deliver=deliver and not catch_up, sender=sender)
        if not catch_up:
            previous = official_verdict(con, month_add(month, -1), variant)
            report.pending_notes.append((v["verdict_id"], v, previous))
    return v


# ------------------------------------------------------------------ monthly orchestration


def needs_rerun(con, rules_cfg: dict, verdict: dict, as_of: date, variant: str = "primary") -> str | None:
    """Monday rerun rule (design 6.5.2): rerun if Friday was provisional, or if an input the
    verdict used has new data since. Daily inputs get a vintage every day, so "new data"
    means a rule input (series, month, value) differs from the stored evidence."""
    if verdict["provisional"]:
        return "the verdict was provisional"
    cfg, _ = clf.variant_config(rules_cfg, variant)
    month = verdict["run_month"]
    last_rec = last_recession_month(con, variant, month)
    eligible = early_eligible(last_rec, month, int(cfg["thresholds"][cfg["phases"]["early"]["eligible_after_recession_months"]]))
    fresh = clf.evidence(clf.evaluate(con, as_of, rules_cfg, variant=variant, early_eligible=eligible))

    def inputs(evidence):
        return {(c["series_key"], c["transform"], c["month"], json.dumps(c["value"], default=str))
                for r in evidence for c in r["conditions"]}

    changed = sorted({k[0] for k in inputs(fresh) ^ inputs(verdict["evidence"] or [])})
    if changed:
        return f"new data for {', '.join(changed)}"
    return None


def monthly(con, rules_cfg: dict, as_of: date, *, mode: str = "monthly", report: RunReport | None = None,
            sender: al.Sender | None = None) -> RunReport:
    """mode: monthly (run if due), redo (redo the latest month), if_needed (Monday rerun)."""
    report = report or RunReport(mode, as_of)
    seed_months = int(config.settings()["m1"]["seed_months"])
    start = month_add(as_of.replace(day=1), -(seed_months + 3))
    cal.refresh(con, start, as_of.replace(day=1))
    due = con.execute(
        "SELECT month, as_of FROM m1_run_calendar WHERE as_of <= ? ORDER BY month", [as_of]
    ).fetchall()
    if not due:
        report.say("No monthly run is due yet: payrolls for last month are not in the store.")
        return report
    target, _ = due[-1]
    variants = enabled_variants(rules_cfg)
    for variant in variants:
        last = official_state(con, variant)
        if last is None:
            seeds = [(m, a) for m, a in due if m < target][-seed_months:]
            for m, a in seeds:
                run_month(con, rules_cfg, month=m, as_of=a, run_kind="seed", variant=variant, report=report)
            report.seeded += len(seeds) if variant == "primary" else 0
            if seeds and variant == "primary":
                report.say(f"Seeded {len(seeds)} months ({seeds[0][0]:%b %Y} to {seeds[-1][0]:%b %Y}).")
            last = official_state(con, variant)
        if last is not None and last.run_month > target:
            report.say(f"{variant}: latest run month {last.run_month} is after the due month {target}; nothing to do.")
            continue
        if last is not None:
            for m, a in due:
                if last.run_month < m < target:
                    run_month(con, rules_cfg, month=m, as_of=a, run_kind="monthly", variant=variant,
                              catch_up=True, report=report, sender=sender)
                    if variant == "primary":
                        report.caught_up += 1
                        report.say(f"Caught up missed month {m:%b %Y} at its jobs-report date {a}.")
        existing = official_verdict(con, target, variant)
        if existing is None:
            if mode == "redo" and variant == "primary":
                report.say(f"{target:%b %Y} had no run yet, so this is its first run, not a redo.")
            run_month(con, rules_cfg, month=target, as_of=as_of, run_kind="monthly", variant=variant,
                      report=report, sender=sender)
            continue
        reason = None
        if mode == "redo":
            reason = "manual redo"
        elif mode == "if_needed":
            reason = needs_rerun(con, rules_cfg, existing, as_of, variant)
        if reason is None:
            if variant == "primary":
                report.say(f"{target:%b %Y} already has its official verdict; nothing to redo.")
            continue
        run_month(con, rules_cfg, month=target, as_of=as_of, run_kind="monthly", variant=variant,
                  redo_of=existing, report=report, sender=sender)
        if variant == "primary":
            report.say(f"Redid {target:%b %Y} ({reason}).")
    final = official_verdict(con, target, "primary")
    if final:
        report.summary = summary_line(final)
    return report


def summary_line(verdict: dict) -> str:
    """Milestone M1.2: "phase, regime, n of m rules, months in phase"."""
    c = verdict["confidence"] or {}
    if c.get("rules_total"):
        rules = f"{c['rules_met']} of {c['rules_total']} rules"
    elif c.get("nearest_phase"):
        rules = f"{clf.PHASE_NAMES[c['nearest_phase']]} {c['nearest_met']} of {c['nearest_total']}, needs {c['nearest_needs']}"
    else:
        rules = "rules n/a"
    months = c.get("months_in_phase")
    prov = " (provisional)" if verdict.get("provisional") else ""
    return f"{verdict['headline']}, {rules}, {months} months in phase{prov}"


# ------------------------------------------------------------------ weekly check


def weekly(con, rules_cfg: dict, as_of: date, *, report: RunReport | None = None,
           sender: al.Sender | None = None) -> RunReport:
    """Steps 1-4 on the latest data; stores a weekly_check verdict; alerts 3-5; never touches m1_state."""
    report = report or RunReport("weekly", as_of)
    cfg, _ = clf.variant_config(rules_cfg, "primary")
    t = cfg["thresholds"]
    month = as_of.replace(day=1)
    last_rec = last_recession_month(con, "primary", month_add(month, 1))
    eligible = early_eligible(last_rec, month, int(t[cfg["phases"]["early"]["eligible_after_recession_months"]]))
    ev = clf.evaluate(con, as_of, rules_cfg, variant="primary", early_eligible=eligible)
    rec = ev.phases["recession"]
    v = {
        "verdict_id": new_id(), "as_of": as_of, "run_kind": "weekly_check", "run_month": None, "variant": "primary",
        "headline": f"Weekly check: Recession rules {rec.met} of {rec.total}",
        "label": {"raw_phase": ev.raw_phase, "phases": {k: p.to_json() for k, p in ev.phases.items()},
                  "regime_detail": ev.regime.to_json(), "missing_inputs": ev.missing_inputs},
        "confidence": {"recession_met": rec.met, "recession_total": rec.total, "recession_no_data": rec.no_data},
        "provisional": ev.provisional, "evidence": clf.evidence(ev), "config_hash": config.rules_hash(),
    }
    _insert_verdict(con, v)
    report.verdict_ids.append(v["verdict_id"])
    cands = [c for c in (al.sahm_trigger(con, ev, t, month), al.curve_uninversion(ev, t),
                         al.hy_widening(con, ev, t, as_of)) if c is not None]
    report.alerts_fired += al.record(con, cands, run_month=month, verdict_id=v["verdict_id"], as_of=as_of,
                                     deliver=True, sender=sender)
    report.summary = f"{v['headline']}; raw phase on latest data: {clf.PHASE_NAMES[ev.raw_phase]}"
    return report


# ------------------------------------------------------------------ entry point


def run_m1(as_of: date | None = None, *, mode: str = "monthly", fetch: bool = True, fred_source=None,
           note_fn: notes.NoteFn | None = None, write_notes: bool = True, sender: al.Sender | None = None) -> RunReport:
    """The `desk run m1` command. Fetches inputs first (spec 5) unless `fetch=False`."""
    as_of = as_of or fred_today()
    report = RunReport(mode, as_of)
    if fetch:
        from trader_desk.ingest.jobs import ingest_fred
        run = ingest_fred(config.m1_run_inputs(), source=fred_source, job="m1_fetch", today=as_of)
        report.say(f"Fetched inputs: {run.rows_new} new rows, {run.rows_revised} revisions, status {run.status}.")
        for k, err in run.errors.items():
            report.say(f"  fetch error {k}: {err}")
    rules_cfg = config.load_rules()
    with store.write() as con:
        if mode == "weekly":
            weekly(con, rules_cfg, as_of, report=report, sender=sender)
        else:
            monthly(con, rules_cfg, as_of, mode=mode, report=report, sender=sender)
    if write_notes and report.pending_notes:
        progress("Asking Claude for the monthly note ...")
        written = {}
        for vid, current, previous in report.pending_notes:  # no connection held during the API call
            written[vid] = notes.write_note(_note_view(current), previous, note_fn)
        with store.write() as con:
            for vid, text in written.items():
                con.execute("UPDATE verdicts SET note = ? WHERE verdict_id = ?", [text, vid])
        missing = sum(1 for t in written.values() if t is None)
        if missing:
            report.say("Claude note unavailable for this run; the page shows the rule checklist only.")
    return report


def _note_view(v: dict) -> dict:
    return {**v, "as_of": str(v["as_of"]), "run_month": str(v.get("run_month"))}
