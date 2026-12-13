"""
FILE GUIDE — performance instrumentation helpers
===============================================
What this file does:
    Counts SQL statements executed through a SQLAlchemy engine/session so
    benchmarks and tests can assert query-count growth stays linear.

Who calls it:
    backend.benchmark, tests/test_endpoint_performance.py, and ad-hoc profiling.
"""

from __future__ import annotations

import os
import platform
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Iterator

from sqlalchemy import event, text
from sqlalchemy.engine import Engine


@dataclass
class QueryCounter:
    """Mutable counter attached to an engine for the duration of a measurement."""

    statements: int = 0
    statement_texts: list[str] = field(default_factory=list)
    _recording: bool = False

    def reset(self) -> None:
        self.statements = 0
        self.statement_texts.clear()

    def record(self, statement: str) -> None:
        if not self._recording:
            return
        self.statements += 1
        if len(self.statement_texts) < 200:
            self.statement_texts.append(statement)


@contextmanager
def count_queries(engine: Engine, *, capture_text: bool = False) -> Iterator[QueryCounter]:
    """
    Context manager that counts SQL statements executed on ``engine``.

    Yields a QueryCounter; after the block, ``counter.statements`` holds the total.
    """
    counter = QueryCounter()
    counter._recording = True

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if capture_text:
            counter.record(str(statement))
        else:
            counter.statements += 1

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield counter
    finally:
        counter._recording = False
        event.remove(engine, "before_cursor_execute", before_cursor_execute)


@dataclass
class TimedResult:
    """Elapsed milliseconds plus optional query count and payload size."""

    elapsed_ms: float
    statements: int | None = None
    payload_bytes: int | None = None


def time_call(fn, *, engine: Engine | None = None) -> TimedResult:
    """Time a callable and optionally count SQL statements on ``engine``."""
    if engine is None:
        start = perf_counter()
        fn()
        return TimedResult(elapsed_ms=round((perf_counter() - start) * 1000, 2))

    with count_queries(engine) as counter:
        start = perf_counter()
        fn()
        elapsed_ms = round((perf_counter() - start) * 1000, 2)
    return TimedResult(elapsed_ms=elapsed_ms, statements=counter.statements)


def collect_runtime_metadata(engine: Engine | None = None) -> dict[str, Any]:
    """Capture OS, CPU, Python, SQLite, and WAL settings for a published report."""
    journal_mode = None
    synchronous = None
    wal_autocheckpoint = None
    if engine is not None:
        with engine.connect() as conn:
            journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar()
            synchronous = conn.execute(text("PRAGMA synchronous")).scalar()
            wal_autocheckpoint = conn.execute(text("PRAGMA wal_autocheckpoint")).scalar()
    return {
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "sqlite": sqlite3.sqlite_version,
        "journal_mode": journal_mode,
        "synchronous": synchronous,
        "wal_autocheckpoint": wal_autocheckpoint,
        "day_workers_env": os.environ.get("OOTP_SIM_DAY_WORKERS"),
    }
