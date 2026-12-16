"""The one way to reach the DuckDB file (design 4.1).

No long-lived connections: every unit of work opens a connection with
`read()` or `write()` and closes it. Writers hold a lock file and wait up to
`writer_wait_seconds` for readers to let go, then fail with a clear message.
"""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from typing import Iterator

import duckdb

from trader_desk import config
from trader_desk.store.ids import new_id  # noqa: F401  (re-export)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
OPEN_END = "9999-12-31"


class StoreBusy(RuntimeError):
    """The database stayed locked by another process past the wait limit."""


def db_path() -> Path:
    return config.data_dir() / config.settings()["paths"]["db_file"]


def lock_path() -> Path:
    return config.data_dir() / config.settings()["paths"]["lock_file"]


def _is_lock_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "lock" in text or "conflicting" in text or "being used" in text


def _connect(read_only: bool, wait_seconds: float) -> duckdb.DuckDBPyConnection:
    deadline = time.monotonic() + wait_seconds
    delay = 0.1
    while True:
        try:
            return duckdb.connect(str(db_path()), read_only=read_only)
        except (duckdb.IOException, duckdb.ConnectionException) as exc:
            if not _is_lock_error(exc) or time.monotonic() >= deadline:
                if _is_lock_error(exc):
                    raise StoreBusy(
                        f"{db_path()} is held by another process (a dashboard read or a job) "
                        f"for more than {wait_seconds:.0f}s; try again shortly"
                    ) from exc
                raise
            time.sleep(delay)
            delay = min(delay * 2, 2.0)


@contextlib.contextmanager
def _file_lock(wait_seconds: float) -> Iterator[None]:
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+")
    try:
        try:
            import fcntl
        except ImportError:  # Windows: rely on DuckDB's own file lock
            yield
            return
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise StoreBusy(f"another desk job holds {path}")
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        fh.close()


@contextlib.contextmanager
def write(wait_seconds: float | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    """Read-write connection for one unit of work. Runs migrations on open."""
    wait = config.settings()["store"]["writer_wait_seconds"] if wait_seconds is None else wait_seconds
    with _file_lock(wait):
        con = _connect(read_only=False, wait_seconds=wait)
        try:
            migrate(con)
            yield con
        finally:
            con.close()


@contextlib.contextmanager
def read(wait_seconds: float = 10.0) -> Iterator[duckdb.DuckDBPyConnection]:
    """Read-only connection for one unit of work."""
    if not db_path().exists():
        raise FileNotFoundError(f"No desk database at {db_path()}. Run `desk backfill` first.")
    con = _connect(read_only=True, wait_seconds=wait_seconds)
    try:
        yield con
    finally:
        con.close()


def migrate(con: duckdb.DuckDBPyConnection) -> list[str]:
    con.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (name VARCHAR PRIMARY KEY, applied_at TIMESTAMP DEFAULT current_timestamp)"
    )
    done = {r[0] for r in con.execute("SELECT name FROM schema_migrations").fetchall()}
    applied = []
    for file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if file.name in done:
            continue
        con.execute(file.read_text())
        con.execute("INSERT INTO schema_migrations (name) VALUES (?)", [file.name])
        applied.append(file.name)
    return applied


def latest_ingest_run(con: duckdb.DuckDBPyConnection) -> str | None:
    row = con.execute(
        "SELECT ingest_run_id FROM ingest_runs ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def env_secret(name_key: str) -> str | None:
    env_name = config.settings()["secrets"][name_key]
    return os.environ.get(env_name) or None
