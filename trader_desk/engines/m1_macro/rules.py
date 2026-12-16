"""Rule evaluation with three-valued logic (design 6.3.1).

A condition is met, not met or no data. `all`: not met if any part is not
met, else no data if any part has no data, else met. `any`: met if any part
is met, else no data if any part has no data, else not met.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from trader_desk.engines.m1_macro import transforms as tf
from trader_desk.engines.m1_macro.inputs import SeriesInput

MET, NOT_MET, NO_DATA = "met", "not_met", "no_data"

OPS = {
    "gt": lambda v, t: v > t,
    "gte": lambda v, t: v >= t,
    "lt": lambda v, t: v < t,
    "lte": lambda v, t: v <= t,
    "eq": lambda v, t: v == t,
    "ne": lambda v, t: v != t,
    "is_true": lambda v, t: v is True,
}


class RulesConfigError(ValueError):
    pass


@dataclass
class ConditionResult:
    series_key: str
    transform: str
    month: str | None
    value: Any
    threshold_key: str | None
    threshold: Any
    op: str
    status: str

    def to_json(self) -> dict:
        d = asdict(self)
        if isinstance(d["value"], float):
            d["value"] = round(d["value"], 6)
        return d


@dataclass
class RuleResult:
    rule_id: str
    phase: str
    status: str
    conditions: list[ConditionResult] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"rule_id": self.rule_id, "phase": self.phase, "status": self.status,
                "conditions": [c.to_json() for c in self.conditions]}


def resolve(thresholds: dict, key: Any) -> Any:
    if isinstance(key, str) and key in thresholds:
        return thresholds[key]
    if isinstance(key, str):
        raise RulesConfigError(f"threshold key {key!r} is not in the thresholds map")
    raise RulesConfigError(f"rules must name a threshold key, not a literal ({key!r})")


def evaluate_condition(cond: dict, inputs: dict[str, SeriesInput], thresholds: dict) -> ConditionResult:
    series = cond["series"]
    transform = cond["transform"]
    op = cond["op"]
    params: dict[str, Any] = {"thresholds": thresholds}
    if "window" in cond:
        params["window"] = int(resolve(thresholds, cond["window"]))
    threshold_key = cond.get("threshold")
    if threshold_key is not None:
        threshold = resolve(thresholds, threshold_key)
    else:
        threshold = cond.get("value")  # categorical comparisons (fed_action)
    inp = inputs.get(series)
    if inp is None:
        raise RulesConfigError(f"no input series {series!r}")
    value = tf.apply(transform, inp, **params)
    if value is tf.NO_DATA:
        status, value = NO_DATA, None
    else:
        if isinstance(value, float):
            value = round(value, 9)  # so 100 * (120 / 100 - 1) meets a threshold of 20
        status = MET if OPS[op](value, threshold) else NOT_MET
    return ConditionResult(series, transform, inp.label(), value, threshold_key, threshold, op, status)


def combine(kind: str, statuses: list[str]) -> str:
    if kind == "all":
        if NOT_MET in statuses:
            return NOT_MET
        return NO_DATA if NO_DATA in statuses else MET
    if kind == "any":
        if MET in statuses:
            return MET
        return NO_DATA if NO_DATA in statuses else NOT_MET
    raise RulesConfigError(f"unknown combinator {kind}")


def evaluate_node(node: dict, inputs, thresholds, out: list[ConditionResult]) -> str:
    for kind in ("all", "any"):
        if kind in node:
            return combine(kind, [evaluate_node(child, inputs, thresholds, out) for child in node[kind]])
    result = evaluate_condition(node, inputs, thresholds)
    out.append(result)
    return result.status


def evaluate_rule(rule_id: str, phase: str, node: dict, inputs, thresholds) -> RuleResult:
    conds: list[ConditionResult] = []
    status = evaluate_node(node, inputs, thresholds, conds)
    return RuleResult(rule_id, phase, status, conds)


def referenced_keys(node: Any) -> set[str]:
    """Every threshold key a config subtree names (for the parity test)."""
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("value",):
                continue
            if isinstance(v, str) and "." in v and k not in ("proxy", "series", "transform", "op", "frequency"):
                found.add(v)
            else:
                found |= referenced_keys(v)
    elif isinstance(node, list):
        for v in node:
            found |= referenced_keys(v)
    return found


def series_used(rules_cfg: dict) -> set[str]:
    out: set[str] = set()

    def walk(n):
        if isinstance(n, dict):
            if "series" in n and isinstance(n["series"], str):
                out.add(n["series"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(rules_cfg.get("phases", {}))
    return out
