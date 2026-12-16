"""Job entry points shared by the CLI, cron and tests (spec 4).

Each FRED job runs in three steps so the database is never held open during
network calls (design 4.1): read what is stored, fetch, then write.
"""

from __future__ import annotations

from datetime import date, datetime

from trader_desk import config, store
from trader_desk.ingest import checks
from trader_desk.ingest.fred import FredClient, FredSource, plan_start, store_series
from trader_desk.ingest.http import HttpError
from trader_desk.ingest.runs import RunRecord


class MissingApiKey(RuntimeError):
    pass


def default_source() -> FredClient:
    key = store.env_secret("fred_api_key_env")
    if not key:
        env = config.settings()["secrets"]["fred_api_key_env"]
        raise MissingApiKey(f"Set {env} to your FRED API key (free at https://fred.stlouisfed.org/docs/api/api_key.html)")
    raw = config.data_dir() / config.settings()["paths"]["raw_dir"]
    return FredClient(key, raw_dir=raw)


def sync_catalog(con) -> None:
    for spec in config.catalog().values():
        con.execute(
            """INSERT INTO series (series_key, source, source_id, title, units, frequency, seasonal_adj, module,
                                   history_start, stale_after_days, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (series_key) DO UPDATE SET source = excluded.source, source_id = excluded.source_id,
                   frequency = excluded.frequency, seasonal_adj = excluded.seasonal_adj, module = excluded.module,
                   history_start = excluded.history_start, stale_after_days = excluded.stale_after_days,
                   notes = excluded.notes,
                   title = coalesce(series.title, excluded.title), units = coalesce(series.units, excluded.units)""",
            [spec.key, spec.source, spec.source_id, spec.title, spec.units, spec.frequency, spec.seasonal_adj,
             spec.module, spec.history_start, spec.stale_after_days, spec.notes],
        )


def fred_keys(keys: list[str] | None = None) -> list[str]:
    cat = config.catalog()
    chosen = keys or list(cat)
    unknown = [k for k in chosen if k not in cat]
    if unknown:
        raise KeyError(f"unknown series keys: {unknown}")
    return [k for k in chosen if cat[k].source == "fred"]


def ingest_fred(keys: list[str] | None = None, *, full: bool = False, source: FredSource | None = None,
                job: str | None = None, today: date | None = None) -> RunRecord:
    """Nightly pull (`full=False`) or ALFRED backfill (`full=True`); same code path."""
    cat = config.catalog()
    keys = fred_keys(keys)
    source = source or default_source()
    run = RunRecord(job=job or ("alfred_backfill" if full else "fred_nightly"))

    with store.write() as con:  # 1. read what is stored
        sync_catalog(con)
        plans: dict[str, date | None] = {}
        for k in keys:
            try:
                plans[k] = plan_start(con, source, k, cat[k].source_id, full)
            except HttpError as exc:
                run.errors[k] = str(exc)

    fetched: dict[str, list[dict]] = {}  # 2. fetch, no connection held
    for k, start in plans.items():
        if start is None:
            continue
        try:
            fetched[k] = source.observations(cat[k].source_id, start)
        except HttpError as exc:
            run.errors[k] = str(exc)

    with store.write() as con:  # 3. write, check, record
        for k, rows in fetched.items():
            new, revised = store_series(con, k, rows, run.run_id, entered_by="alfred" if full else "fred")
            run.rows_new += new
            run.rows_revised += revised
            run.touched.append(k)
        checks.run_checks(con, run.run_id, today)
        run.save(con)
    return run


def fred_metadata(keys: list[str] | None = None, *, source: FredSource | None = None) -> RunRecord:
    """Weekly: refresh titles, units and last-updated dates; unknown IDs fail loudly."""
    cat = config.catalog()
    keys = fred_keys(keys)
    source = source or default_source()
    run = RunRecord(job="fred_metadata")
    metas: dict[str, dict] = {}
    for k in keys:
        try:
            metas[k] = source.series_meta(cat[k].source_id)
        except HttpError as exc:
            run.errors[k] = str(exc)
    with store.write() as con:
        sync_catalog(con)
        for k, m in metas.items():
            last_updated = m.get("last_updated")
            con.execute(
                """UPDATE series SET title = ?, units = ?, last_updated = ?, observation_end = ?, ingest_run_id = ?
                   WHERE series_key = ?""",
                [m.get("title"), m.get("units_short") or m.get("units"),
                 datetime.fromisoformat(last_updated[:19].replace(" ", "T")) if last_updated else None,
                 m.get("observation_end"), run.run_id, k],
            )
            run.touched.append(k)
        checks.run_checks(con, run.run_id)
        run.save(con)
    return run
