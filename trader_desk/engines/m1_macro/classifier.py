"""Raw phase selection and rate regime (design 6.4 steps 1-5, 6.6).

The classifier is a pure function of (as_of, store, rules config, previous
state), so the Phase 2 backtest can loop over it (design 7).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date

import duckdb
import pandas as pd

from trader_desk.engines.m1_macro import transforms as tf
from trader_desk.engines.m1_macro.inputs import SeriesInput, build_inputs
from trader_desk.engines.m1_macro.rules import MET, NO_DATA, RuleResult, RulesConfigError, evaluate_rule, series_used

PHASE_NAMES = {"recession": "Recession", "early": "Early cycle", "late": "Late cycle", "mid": "Mid cycle"}
REGIME_NAMES = {"easing": "Easing", "on_hold": "On hold", "tightening": "Tightening", None: "Regime unknown"}
UNKNOWN = "unknown"


@dataclass
class PhaseEval:
    phase: str
    eligible: bool
    met: int
    no_data: int
    total: int
    needs_full: int
    needs: int | str | None     # threshold used: an int, "unknown", or None when not eligible
    qualifies: bool
    rules: list[RuleResult] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"phase": self.phase, "eligible": self.eligible, "met": self.met, "no_data": self.no_data,
                "total": self.total, "needs_full": self.needs_full, "needs": self.needs, "qualifies": self.qualifies}


@dataclass
class Regime:
    regime: str | None
    fed_action: str | None
    fed_change: float | None
    market_path: str | None
    market_spread: float | None
    month: str | None

    def to_json(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Evaluation:
    as_of: date
    variant: str
    raw_phase: str
    provisional: bool
    missing_inputs: list[str]
    phases: dict[str, PhaseEval]
    regime: Regime
    inputs: dict[str, SeriesInput]

    def rule(self, rule_id: str) -> RuleResult | None:
        for pe in self.phases.values():
            for r in pe.rules:
                if r.rule_id == rule_id:
                    return r
        return None

    def all_rules(self) -> list[RuleResult]:
        return [r for pe in self.phases.values() for r in pe.rules]


def variant_config(rules_cfg: dict, variant: str) -> tuple[dict, dict[str, str]]:
    """Rules config and the input map (rule name -> stored series) for a variant (design 6.9)."""
    cfg = copy.deepcopy(rules_cfg)
    names = series_used(cfg) | {"fed_funds", "ust_2y", "sahm", "curve_10y3m", "hy_oas"}
    input_map = {n: n for n in names}
    if variant == "primary":
        return cfg, input_map
    vcfg = cfg.get("variants", {}).get(variant)
    if vcfg is None:
        raise RulesConfigError(f"unknown variant {variant!r}")
    overrides = vcfg.get("thresholds", {})
    for name, swap in (vcfg.get("swap") or {}).items():
        if swap.get("before"):
            continue  # pre-1982 history swap: backtest only (design 7)
        input_map[name] = swap["series"]
        if swap.get("thresholds") == "rescaled":
            needed = {k for k in cfg["thresholds"] if any(k.startswith(p) for p in _rules_reading(cfg, name))}
            missing = sorted(k for k in needed if k not in overrides)
            if missing:
                raise RulesConfigError(
                    f"variant {variant}: swapped input {name} needs rescaled thresholds for {missing} (Phase 2)")
    cfg["thresholds"] = {**cfg["thresholds"], **overrides}
    return cfg, input_map


def _rules_reading(cfg: dict, series: str) -> set[str]:
    """Rule id prefixes (e.g. 'R3.') whose conditions read `series`."""
    out = set()
    for phase in cfg["phases"].values():
        for rule_id, node in (phase.get("rules") or {}).items():
            if series in _series_in(node):
                out.add(f"{rule_id}.")
    return out


def _series_in(node) -> set[str]:
    if isinstance(node, dict):
        s = {node["series"]} if isinstance(node.get("series"), str) else set()
        for v in node.values():
            s |= _series_in(v)
        return s
    if isinstance(node, list):
        return set().union(*[_series_in(v) for v in node]) if node else set()
    return set()


def _needs(thresholds: dict, phase_cfg: dict, n_missing: int) -> int | str:
    if n_missing == 0:
        return int(thresholds[phase_cfg["needs"]])
    table = phase_cfg.get("needs_with_missing") or {}
    value = table.get(n_missing, table.get(str(n_missing), UNKNOWN))
    return UNKNOWN if value == UNKNOWN else int(value)


def select_phase(cfg: dict, inputs: dict[str, SeriesInput], early_eligible: bool) -> tuple[str, bool, dict[str, PhaseEval]]:
    thresholds = cfg["thresholds"]
    ordered = sorted(cfg["phases"].items(), key=lambda kv: kv[1]["order"])
    evals: dict[str, PhaseEval] = {}
    raw = None
    provisional = False
    default_phase = None
    for name, pcfg in ordered:
        if pcfg.get("default"):
            default_phase = name
            continue
        rules = [evaluate_rule(rid, name, node, inputs, thresholds) for rid, node in pcfg["rules"].items()]
        met = sum(r.status == MET for r in rules)
        missing = sum(r.status == NO_DATA for r in rules)
        needs_full = int(thresholds[pcfg["needs"]])
        eligible = early_eligible if "eligible_after_recession_months" in pcfg else True
        needs = _needs(thresholds, pcfg, missing) if eligible else None
        qualifies = eligible and needs != UNKNOWN and met >= needs
        evals[name] = PhaseEval(name, eligible, met, missing, len(rules), needs_full, needs, qualifies, rules)
        if raw is not None or not eligible:
            continue
        if needs == UNKNOWN:
            provisional = True  # cannot be confirmed or ruled out; keep testing down the order
            continue
        if qualifies:
            raw = name
            # Won on a reduced threshold: full data might have said otherwise.
            if missing and met < needs_full:
                provisional = True
            continue
        if missing and met + missing >= needs_full:
            provisional = True  # fell short only because of missing rules
    return raw or default_phase or "mid", provisional, evals


def regime_of(cfg: dict, inputs: dict[str, SeriesInput]) -> Regime:
    t = cfg["thresholds"]
    ff = inputs["fed_funds"]
    action = tf.fed_action(ff, thresholds=t)
    change = tf.fed_change(ff, thresholds=t)
    action = None if action is tf.NO_DATA else action
    change = None if change is tf.NO_DATA else change
    path = spread = None
    two = inputs.get("ust_2y")
    if two is not None and two.m is not None:
        y2 = two.values.get(two.m)
        ff_vals = ff.values.dropna()
        ff_vals = ff_vals[ff_vals.index <= two.m]
        if y2 is not None and not pd.isna(y2) and not ff_vals.empty:
            spread = float(y2) - float(ff_vals.iloc[-1])
            limit = float(t["regime.market_path"])
            path = "tightening" if spread > limit else "easing" if spread < -limit else "on_hold"
    # Market path wins whenever it signals a move (classifier doc: it leads the Fed).
    if path in ("easing", "tightening"):
        regime = path
    else:
        regime = action if action is not None else path
    return Regime(regime, action, change, path, spread, ff.label())


def evaluate(con: duckdb.DuckDBPyConnection, as_of: date, rules_cfg: dict, *, variant: str = "primary",
             early_eligible: bool = False) -> Evaluation:
    cfg, input_map = variant_config(rules_cfg, variant)
    inputs = build_inputs(con, input_map, as_of)
    raw, provisional, evals = select_phase(cfg, inputs, early_eligible)
    missing = sorted({c.series_key for pe in evals.values() for r in pe.rules if r.status == NO_DATA
                      for c in r.conditions if c.status == NO_DATA})
    return Evaluation(as_of, variant, raw, provisional, missing, evals, regime_of(cfg, inputs), inputs)


def confidence(ev: Evaluation, confirmed_phase: str, months_in_phase: int, catch_up: bool = False) -> dict:
    """Design 6.4 step 8. Mid has no rules, so it reports the nearest other phase."""
    out: dict = {"months_in_phase": months_in_phase}
    if confirmed_phase in ev.phases:
        pe = ev.phases[confirmed_phase]
        out |= {"rules_met": pe.met, "rules_total": pe.total, "rules_no_data": pe.no_data,
                "needs": pe.needs if pe.needs is not None else pe.needs_full}
    else:
        candidates = [pe for pe in ev.phases.values() if pe.eligible]
        if candidates:
            nearest = min(candidates, key=lambda pe: (pe.needs_full - pe.met, -pe.met))
            out |= {"rules_met": None, "rules_total": None, "rules_no_data": None,
                    "nearest_phase": nearest.phase, "nearest_met": nearest.met,
                    "nearest_total": nearest.total, "nearest_needs": nearest.needs_full}
    if catch_up:
        out["catch_up"] = True
    return out


def headline(confirmed_phase: str, regime: str | None) -> str:
    return f"{PHASE_NAMES[confirmed_phase]}, {REGIME_NAMES.get(regime, regime)}"


def evidence(ev: Evaluation) -> list[dict]:
    return [r.to_json() for r in ev.all_rules()]
