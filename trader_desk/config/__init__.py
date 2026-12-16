"""Loads the committed config files: settings, series catalog, rules."""

from __future__ import annotations

import hashlib
import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).parent
REPO_ROOT = CONFIG_DIR.parent.parent
RULES_FILE = CONFIG_DIR / "rules" / "m1_classifier.yaml"
CATALOG_FILE = CONFIG_DIR / "sources" / "fred.yaml"


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    with open(CONFIG_DIR / "settings.toml", "rb") as fh:
        return tomllib.load(fh)


def data_dir() -> Path:
    override = os.environ.get("DESK_DATA_DIR")
    path = Path(override) if override else Path(settings()["paths"]["data_dir"])
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path


@dataclass(frozen=True)
class SeriesSpec:
    key: str
    source: str
    source_id: str | None
    frequency: str
    title: str
    units: str = ""
    seasonal_adj: str | None = None
    module: str = "m1"
    group: str = "Other"
    rules: tuple[str, ...] = ()
    history_start: str | None = None
    stale_after_days: int | None = None
    notes: str | None = None
    verified: bool = False
    card: bool = True
    card_transform: str | None = None
    card_title: str | None = None
    scale: float = 1.0
    extra: dict = field(default_factory=dict)


def load_catalog(path: Path = CATALOG_FILE) -> dict[str, SeriesSpec]:
    raw = yaml.safe_load(path.read_text())
    defaults = raw.get("defaults", {})
    out: dict[str, SeriesSpec] = {}
    known = set(SeriesSpec.__dataclass_fields__)
    for entry in raw["series"]:
        merged = {**defaults, **entry}
        merged["rules"] = tuple(merged.get("rules") or ())
        if merged.get("history_start") is not None:
            merged["history_start"] = str(merged["history_start"])
        extra = {k: v for k, v in merged.items() if k not in known}
        kwargs = {k: v for k, v in merged.items() if k in known}
        out[merged["key"]] = SeriesSpec(**kwargs, extra=extra)
    return out


@lru_cache(maxsize=1)
def catalog() -> dict[str, SeriesSpec]:
    return load_catalog()


def m1_run_inputs() -> list[str]:
    raw = yaml.safe_load(CATALOG_FILE.read_text())
    return list(raw["m1_run_inputs"])


def load_rules(path: Path = RULES_FILE) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def rules_hash(path: Path = RULES_FILE) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
