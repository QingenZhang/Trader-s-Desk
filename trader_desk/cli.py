"""`desk` command line: one command per job (spec 1, 4)."""

from __future__ import annotations

import logging
import subprocess
import sys
from datetime import date
from pathlib import Path

import click

from trader_desk.clock import fred_today
from trader_desk import config, store


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


class DeskGroup(click.Group):
    """Turns expected failures (no API key, database busy) into one-line errors."""

    def invoke(self, ctx):
        from trader_desk.ingest.jobs import MissingApiKey
        try:
            return super().invoke(ctx)
        except MissingApiKey as exc:
            raise click.ClickException(f"{exc}. To run offline, add --no-fetch where offered.")
        except store.StoreBusy as exc:
            raise click.ClickException(str(exc))
        except FileNotFoundError as exc:
            raise click.ClickException(str(exc))


@click.group(cls=DeskGroup)
@click.option("-v", "--verbose", is_flag=True)
@click.option("--debug", is_flag=True, help="Print each FRED request URL (API key masked).")
def main(verbose: bool, debug: bool) -> None:
    """Trader's desk jobs. Data lives in ./data (override with DESK_DATA_DIR)."""
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(message)s")
    from trader_desk import progress
    progress.enable()  # timestamped progress lines on stderr for long jobs
    progress.set_debug(debug)


def _print_run(run) -> None:
    click.echo(f"{run.job}: {run.status}, {run.rows_new} new rows, {run.rows_revised} revisions, "
               f"{len(run.touched)} series")
    for k, err in run.errors.items():
        click.echo(f"  {k}: {err}", err=True)


@main.group()
def ingest() -> None:
    """Pull data from a source."""


@ingest.command("fred")
@click.argument("keys", nargs=-1)
@click.option("--metadata", is_flag=True, help="Refresh titles and last-updated dates instead (weekly job).")
def ingest_fred_cmd(keys: tuple[str, ...], metadata: bool) -> None:
    """Nightly FRED pull: every new vintage for every catalog series (or KEYS)."""
    from trader_desk.ingest import jobs
    run = jobs.fred_metadata(list(keys) or None) if metadata else jobs.ingest_fred(list(keys) or None)
    _print_run(run)
    sys.exit(1 if run.status == "failed" else 0)


@main.command()
@click.argument("keys", nargs=-1)
def backfill(keys: tuple[str, ...]) -> None:
    """Load full vintage history (ALFRED) for every catalog series. Rerunnable."""
    from trader_desk.ingest import jobs
    run = jobs.ingest_fred(list(keys) or None, full=True)
    _print_run(run)
    sys.exit(1 if run.status == "failed" else 0)


@main.command()
def nightly() -> None:
    """Jobs in sequence so they never contend for the database writer (spec 5)."""
    from trader_desk.ingest import jobs
    run = jobs.ingest_fred()
    _print_run(run)
    if fred_today().weekday() == 6:
        _print_run(jobs.fred_metadata())


@main.group()
def enter() -> None:
    """Enter a value by hand."""


@enter.command("ism")
@click.argument("month")
@click.argument("value", type=float)
@click.option("--released", required=True, help="Official release date, YYYY-MM-DD.")
@click.option("--correct", is_flag=True, help="Replace a value already entered.")
@click.option("--by", default="troy")
@click.option("--no-redo", is_flag=True, help="Do not redo the latest monthly run.")
def enter_ism(month: str, value: float, released: str, correct: bool, by: str, no_redo: bool) -> None:
    """Record ISM manufacturing PMI for MONTH (YYYY-MM), e.g. `desk enter ism 2026-11 48.2 --released 2026-12-01`."""
    from trader_desk.engines.m1_macro.runner import official_state, run_m1
    from trader_desk.ingest.manual import EntryError, enter_value
    month_d = date.fromisoformat(f"{month}-01")
    try:
        with store.write() as con:
            enter_value(con, "ism_mfg", month_d, value, date.fromisoformat(released), by=by, correct=correct)
            latest = official_state(con, "primary")
    except EntryError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"ISM {month}: {value} (released {released}) stored.")
    # ISM entered after the jobs report: redo the latest month at once (design 6.2).
    if not no_redo and latest is not None:
        rep = run_m1(mode="if_needed", fetch=False)
        for line in rep.messages:
            click.echo(line)


@main.group()
def run() -> None:
    """Run an engine."""


@run.command("m1")
@click.option("--as-of", "as_of", help="Data cut-off date (default today).")
@click.option("--weekly", is_flag=True, help="Weekly early-warning check (Thursday).")
@click.option("--redo", is_flag=True, help="Redo the latest month (design 6.5.2).")
@click.option("--if-needed", "if_needed", is_flag=True, help="Monday rerun: only if Friday was provisional or data changed.")
@click.option("--no-fetch", is_flag=True, help="Skip the fetch-first step (offline).")
@click.option("--no-note", is_flag=True, help="Skip the Claude note.")
def run_m1_cmd(as_of, weekly, redo, if_needed, no_fetch, no_note) -> None:
    """Classify the cycle: prints phase, regime, n of m rules, months in phase (milestone M1.2)."""
    from trader_desk.engines.m1_macro.runner import run_m1
    mode = "weekly" if weekly else "redo" if redo else "if_needed" if if_needed else "monthly"
    rep = run_m1(_date(as_of), mode=mode, fetch=not no_fetch, write_notes=not no_note)
    for line in rep.messages:
        click.echo(line)
    if rep.alerts_fired:
        click.echo(f"Alerts fired: {len(rep.alerts_fired)} (see the dashboard banner)")
    if rep.alerts_retracted:
        click.echo(f"Alerts retracted: {len(rep.alerts_retracted)}")
    if rep.summary:
        click.echo(rep.summary)


@main.group()
def seed() -> None:
    """Seed engine state."""


@seed.command("m1")
@click.option("--as-of", "as_of")
def seed_m1(as_of) -> None:
    """Replay the past 24 months into an empty m1_state (also done by the first `desk run m1`)."""
    from trader_desk.engines.m1_macro.runner import run_m1
    rep = run_m1(_date(as_of), fetch=False)
    for line in rep.messages:
        click.echo(line)


@main.command()
@click.option("--live", is_flag=True, help="One real FRED call and one metadata check.")
def check(live: bool) -> None:
    """Show the latest data-check results, or test the live FRED connection."""
    if live:
        from trader_desk.ingest.jobs import default_source
        src = default_source()
        click.echo("Calling FRED (series UNRATE) ...", err=True)
        meta = src.series_meta("UNRATE")
        click.echo(f"FRED ok: {meta['id']} '{meta['title']}', last updated {meta['last_updated']}")
        vint = src.vintage_dates("UNRATE", fred_today().replace(day=1))
        click.echo(f"Vintages this month: {len(vint)}")
        return
    from trader_desk.ingest.checks import latest_checks
    with store.read() as con:
        df = latest_checks(con)
    if df.empty:
        click.echo("No open data-check warnings.")
    for r in df.itertuples():
        click.echo(f"[{r.severity}] {r.check_name} {r.series_key or ''}: {r.message}")


@main.command()
@click.option("--out", "out", type=click.Path(dir_okay=False), default=None,
              help="Output file (default data/exports/m1_<date>.<format>).")
@click.option("--format", "fmt", type=click.Choice(["csv", "parquet"]), default="csv")
@click.option("--latest", is_flag=True, help="Input values at their latest vintage instead of as known at each run.")
def export(out, fmt, latest) -> None:
    """One row per month of official M1 verdicts: phase, rules, input values. Safe with the dashboard open."""
    from trader_desk.export import export_m1
    path, n = export_m1(Path(out) if out else None, fmt, latest)
    click.echo(f"Wrote {n} months to {path}")


@main.command()
def schedule() -> None:
    """Print a crontab for the schedule in settings.toml (US Eastern)."""
    s = config.settings()["schedule"]
    desk = Path(sys.executable).parent / "desk"
    click.echo(f"CRON_TZ={s['timezone']}")
    click.echo(f"{s['nightly']} {desk} nightly")
    click.echo(f"{s['weekly_check']} {desk} run m1 --weekly")
    click.echo(f"{s['monthly_friday']} {desk} run m1")
    click.echo(f"{s['monthly_monday']} {desk} run m1 --if-needed")


@main.command()
@click.option("--port", default=8501)
def dashboard(port: int) -> None:
    """Open the Streamlit dashboard."""
    app = Path(__file__).parent / "dashboard" / "app.py"
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(port)], check=False)


@main.command("demo-db")
@click.option("--as-of", "as_of", default=None)
def demo_db(as_of) -> None:
    """Build a database of synthetic data (no network) to try the page. Uses DESK_DATA_DIR."""
    from trader_desk.demo import build_demo
    end = _date(as_of) or fred_today()
    path = build_demo(end)
    click.echo(f"Synthetic demo database written to {path}. Run `desk dashboard`.")


if __name__ == "__main__":
    main()
