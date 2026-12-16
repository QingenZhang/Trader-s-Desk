"""ingest_runs bookkeeping (spec 3 step 6)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

import duckdb

from trader_desk.store.ids import new_id


@dataclass
class RunRecord:
    job: str
    run_id: str = field(default_factory=new_id)
    started_at: datetime = field(default_factory=datetime.now)
    rows_new: int = 0
    rows_revised: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    touched: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if not self.errors:
            return "ok"
        return "failed" if not self.touched else "partial"

    def save(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(
            """INSERT INTO ingest_runs (ingest_run_id, job, started_at, finished_at, status, rows_new, rows_revised, errors)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [self.run_id, self.job, self.started_at, datetime.now(), self.status,
             self.rows_new, self.rows_revised, json.dumps(self.errors) if self.errors else None],
        )
