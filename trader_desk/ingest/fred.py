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
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from typing import Iterable, Protocol

from trader_desk import config
from trader_desk.clock import fred_today
from trader_desk.ingest.http import HttpError, RateLimiter, get_json
from trader_desk.progress import debug_enabled, say
from trader_desk.store.pit import OPEN_END, Version, last_vintage, upsert_versions

EARLIEST_REALTIME = date(1776, 7, 4)  # FRED's documented minimum real-time date
PAGE = 100_000
VINTAGE_CHUNK = 1_900  # FRED allows 2,000 vintage dates per real-time request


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
        self.timeout = (cfg["connect_timeout_seconds"], cfg["read_timeout_seconds"])
        self.retries = cfg["retries"]
        self.limiter = limiter or RateLimiter(cfg["requests_per_minute"])
        self.raw_dir = raw_dir
        self.session = session
        self._n = 0

    def _get(self, endpoint: str, label: str, **params) -> dict:
        params = {**params, "api_key": self.api_key, "file_type": "json"}
        self._n += 1
        if debug_enabled():
            shown = {**params, "api_key": "***"}
            say("    GET %s/%s?%s", self.base, endpoint, urlencode(shown))
        t0 = time.monotonic()
        doc = get_json(f"{self.base}/{endpoint}", params, limiter=self.limiter, retries=self.retries,
                       timeout=self.timeout, session=self.session, label=f"{endpoint} {label}")
        say("    request %d: %s %s, %.1fs", self._n, endpoint, label, time.monotonic() - t0)
        self._land(label, doc)
        return doc

    def _land(self, label: str, doc: dict) -> None:
        if self.raw_dir is None:
            return
        folder = self.raw_dir / "fred" / date.today().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S")
        with gzip.open(folder / f"{label}_{stamp}_{self._n:04d}.json.gz", "wt") as fh:
            json.dump(doc, fh)

    def vintage_dates(self, series_id: str, realtime_start: date) -> list[date]:
        if realtime_start > fred_today():
            return []  # FRED rejects a real-time date in its future; nothing can be there yet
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
        """Every value version from `realtime_start` on.

        FRED answers 400 when a real-time range spans more than 2,000 vintage
        dates, which daily market series do (one vintage per day). So the range
        is split at vintage dates into windows of at most VINTAGE_CHUNK
        vintages. Windows touch (each ends the day before the next starts), so
        a value FRED clips at a window edge is re-joined by the upsert.
        """
        realtime_start = min(realtime_start, fred_today())
        try:
            vintages = [d for d in self.vintage_dates(series_id, realtime_start) if d >= realtime_start]
        except HttpError as exc:
            if not _server_side(exc):
                raise
            # The vintage list is only needed to split long ranges. A nightly
            # range is short, so ask for it in one go.
            say("    %s: vintage list unavailable (%s), fetching in one window", series_id, exc)
            vintages = []
        if len(vintages) <= VINTAGE_CHUNK:
            return self._observations_window(series_id, realtime_start, OPEN_END)
        starts = [realtime_start] + vintages[VINTAGE_CHUNK::VINTAGE_CHUNK]
        ends = [s - timedelta(days=1) for s in starts[1:]] + [OPEN_END]
        say("    %s: %d vintages, fetching in %d windows", series_id, len(vintages), len(starts))
        out: list[dict] = []
        for i, (a, b) in enumerate(zip(starts, ends), 1):
            rows = self._observations_window(series_id, a, b)
            say("    %s: window %d/%d (%s to %s): %d rows", series_id, i, len(starts), a, b, len(rows))
            out += rows
        return out

    def _observations_window(self, series_id: str, start: date, end: date) -> list[dict]:
        out: list[dict] = []
        offset = 0
        while True:
            try:
                doc = self._get("series/observations", f"{series_id}_obs", series_id=series_id,
                                realtime_start=start.isoformat(), realtime_end=end.isoformat(),
                                output_type=1, limit=PAGE, offset=offset)
            except HttpError as exc:
                if exc.status == 400 and "ALFRED" in exc.body and offset == 0:
                    # Series without vintage history: fall back to the current
                    # values, stamped with today's date (conservative).
                    doc = self._get("series/observations", f"{series_id}_obs_current", series_id=series_id,
                                    limit=PAGE)
                    for o in doc.get("observations", []):
                        o["realtime_start"] = fred_today().isoformat()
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


def _server_side(exc: HttpError) -> bool:
    return exc.status is None or exc.status >= 500


def plan_start(con, source: FredSource, series_key: str, source_id: str, full: bool,
               today: date | None = None) -> date | None:
    """Where to start fetching, or None when FRED has no new vintage (spec 3 step 1).

    `today` is FRED's (US Eastern) date. A series already holding today's
    vintage can't have a newer one, so FRED isn't asked: asking with a
    real-time start of tomorrow is an error on FRED's side. If the vintage
    list itself fails on FRED's side (5xx), fetch from the day after the last
    stored vintage instead of skipping the series.
    """
    if full:
        return EARLIEST_REALTIME
    last = last_vintage(con, series_key)
    if last is None:
        return EARLIEST_REALTIME
    today = today or fred_today()
    nxt = last + timedelta(days=1)
    if nxt > today:
        return None
    try:
        # Ask from the last stored vintage, not the day after: FRED answers
        # series/vintagedates with HTTP 500 (not an empty list) when the range
        # holds no vintage, which is the usual nightly case.
        new = [d for d in source.vintage_dates(source_id, last) if d > last]
    except HttpError as exc:
        if not _server_side(exc):
            raise
        say("    %s: vintage check unavailable (%s), fetching from %s instead", source_id, exc, nxt)
        return nxt
    return min(new) if new else None


def store_series(con, series_key: str, rows: list[dict], run_id: str, entered_by: str = "fred") -> tuple[int, int]:
    return upsert_versions(con, series_key, to_versions(rows), entered_by=entered_by, run_id=run_id)
