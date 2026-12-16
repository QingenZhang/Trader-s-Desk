"""FRED / ALFRED ingest (spec 3 and 4; build-time choice in spec 12).

Request shape: `series/observations` with `output_type=1` and a real-time
range. FRED returns each value with its own `realtime_start` and
`realtime_end`, which map straight onto `observations`. This replaces the
spec's `output_type=2` plan, which returns every observation for every
vintage and is very large for daily series (spec 12, decided at build).

- Nightly: ask `series/vintagedates` for vintages after the last stored one;
  skip the series if none, else fetch observations with
  `realtime_start` = the first new vintage.
- Backfill: the same call from FRED's earliest real-time date.

FRED clips `realtime_start` to the query window, so a value known before the
window comes back stamped with the window start. The upsert treats a version
whose value matches the stored row as a no-op, so clipping never rewrites a
release date (store/pit.py).
"""

from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable, Protocol

from trader_desk import config
from trader_desk.ingest.http import HttpError, RateLimiter, get_json
from trader_desk.store.pit import OPEN_END, Version, last_vintage, upsert_versions

EARLIEST_REALTIME = date(1776, 7, 4)  # FRED's documented minimum real-time date
PAGE = 100_000


class FredSource(Protocol):
    def vintage_dates(self, series_id: str, realtime_start: date) -> list[date]: ...
    def observations(self, series_id: str, realtime_start: date) -> list[dict]: ...
    def series_meta(self, series_id: str) -> dict: ...


class FredClient:
    """Thin FRED API client. Lands every raw response under data/raw/fred/<date>/."""

    def __init__(self, api_key: str, *, limiter: RateLimiter | None = None, raw_dir: Path | None = None,
                 session=None):
        cfg = config.settings()["fred"]
        self.api_key = api_key
        self.base = cfg["base_url"]
        self.timeout = cfg["timeout_seconds"]
        self.retries = cfg["retries"]
        self.limiter = limiter or RateLimiter(cfg["requests_per_minute"])
        self.raw_dir = raw_dir
        self.session = session
        self._n = 0

    def _get(self, endpoint: str, label: str, **params) -> dict:
        params = {**params, "api_key": self.api_key, "file_type": "json"}
        doc = get_json(f"{self.base}/{endpoint}", params, limiter=self.limiter, retries=self.retries,
                       timeout=self.timeout, session=self.session)
        self._land(label, doc)
        return doc

    def _land(self, label: str, doc: dict) -> None:
        if self.raw_dir is None:
            return
        folder = self.raw_dir / "fred" / date.today().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        self._n += 1
        stamp = datetime.now().strftime("%H%M%S")
        with gzip.open(folder / f"{label}_{stamp}_{self._n:04d}.json.gz", "wt") as fh:
            json.dump(doc, fh)

    def vintage_dates(self, series_id: str, realtime_start: date) -> list[date]:
        out: list[date] = []
        offset = 0
        while True:
            doc = self._get("series/vintagedates", f"{series_id}_vintages", series_id=series_id,
                            realtime_start=realtime_start.isoformat(), realtime_end=OPEN_END.isoformat(),
                            limit=10000, offset=offset)
            batch = doc.get("vintage_dates", [])
            out += [date.fromisoformat(d) for d in batch]
            offset += len(batch)
            if not batch or offset >= int(doc.get("count", offset)):
                return out

    def observations(self, series_id: str, realtime_start: date) -> list[dict]:
        out: list[dict] = []
        offset = 0
        while True:
            try:
                doc = self._get("series/observations", f"{series_id}_obs", series_id=series_id,
                                realtime_start=realtime_start.isoformat(), realtime_end=OPEN_END.isoformat(),
                                output_type=1, limit=PAGE, offset=offset)
            except HttpError as exc:
                if exc.status == 400 and "ALFRED" in exc.body and offset == 0:
                    # Series without vintage history: fall back to the current
                    # values, stamped with today's date (conservative).
                    doc = self._get("series/observations", f"{series_id}_obs_current", series_id=series_id,
                                    limit=PAGE)
                    for o in doc.get("observations", []):
                        o["realtime_start"] = date.today().isoformat()
                        o["realtime_end"] = OPEN_END.isoformat()
                    return doc.get("observations", [])
                raise
            batch = doc.get("observations", [])
            out += batch
            offset += len(batch)
            if not batch or offset >= int(doc.get("count", offset)):
                return out

    def series_meta(self, series_id: str) -> dict:
        doc = self._get("series", f"{series_id}_meta", series_id=series_id)
        seriess = doc.get("seriess") or []
        if not seriess:
            raise HttpError(404, f"unknown FRED series {series_id}")
        return seriess[0]


def parse_value(text: str | None) -> float | None:
    if text is None or text.strip() in ("", "."):
        return None
    return float(text)


def to_versions(rows: Iterable[dict]) -> list[Version]:
    return [
        Version(
            obs_date=date.fromisoformat(r["date"]),
            value=parse_value(r.get("value")),
            realtime_start=date.fromisoformat(r["realtime_start"]),
            realtime_end=date.fromisoformat(r["realtime_end"]),
        )
        for r in rows
    ]


def plan_start(con, source: FredSource, series_key: str, source_id: str, full: bool) -> date | None:
    """Where to start fetching, or None when FRED has no new vintage (spec 3 step 1)."""
    if full:
        return EARLIEST_REALTIME
    last = last_vintage(con, series_key)
    if last is None:
        return EARLIEST_REALTIME
    new = [d for d in source.vintage_dates(source_id, last + timedelta(days=1)) if d > last]
    return min(new) if new else None


def store_series(con, series_key: str, rows: list[dict], run_id: str, entered_by: str = "fred") -> tuple[int, int]:
    return upsert_versions(con, series_key, to_versions(rows), entered_by=entered_by, run_id=run_id)
