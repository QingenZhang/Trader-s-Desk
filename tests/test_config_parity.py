"""Config parity (spec 11): the YAML thresholds equal the classifier doc's table."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from trader_desk import config
from trader_desk.engines.m1_macro.rules import referenced_keys, series_used

DOCS = Path(__file__).parent.parent / "docs"


def doc_thresholds() -> dict[str, float]:
    text = (DOCS / "macro-cycle-classifier.md").read_text()
    section = text.split("## Thresholds", 1)[1].split("\n## ", 1)[0]
    out = {}
    for line in section.splitlines():
        m = re.match(r"\|\s*`([^`]+)`\s*\|.*\|\s*([-\d.]+)\s*\|\s*$", line)
        if m:
            out[m.group(1)] = float(m.group(2))
    return out


def test_thresholds_match_doc_key_for_key(rules):
    doc = doc_thresholds()
    yaml_map = {k: float(v) for k, v in rules["thresholds"].items()}
    assert len(doc) > 25
    assert yaml_map == doc


def test_every_named_key_exists_and_every_key_is_named(rules):
    named = referenced_keys({k: v for k, v in rules.items() if k not in ("thresholds", "variants")})
    keys = set(rules["thresholds"])
    assert named - keys == set()
    assert keys - named == set()


def test_no_literal_numbers_in_rules(rules):
    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("order", "needs_with_missing"):
                    continue
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for v in node:
                walk(v, path)
        else:
            assert not isinstance(node, (int, float)) or isinstance(node, bool), f"literal {node!r} at {path}"
    walk(rules["phases"])
    walk(rules["regime"])
    walk(rules["alerts"])
    walk(rules["persistence"])


def test_rule_series_are_in_the_catalog(rules):
    assert series_used(rules) <= set(config.catalog())


def test_cycle_response_matches_profile_doc():
    text = (DOCS / "investor-profile-weights.md").read_text()
    section = text.split("## Response to the macro cycle", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0] in ("Early", "Mid", "Late", "Recession"):
            rows[cells[0].lower()] = dict(zip(("Aggressive growth", "Balanced", "Conservative"), cells[1:]))
    cfg = yaml.safe_load((config.CONFIG_DIR / "profiles" / "cycle_response.yaml").read_text())
    assert cfg == rows
