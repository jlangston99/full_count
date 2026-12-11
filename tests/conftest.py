"""FILE GUIDE
This file sets up a safe, isolated test database so automated checks never
write into a developer's real game save. Every other test file in this folder
inherits that protection automatically when it runs.

Isolation strategy (SIM-521)
----------------------------
* One throwaway SQLite file per **pytest process** (session scope).
* ``pytest-xdist`` workers each import this module in their own process, so
  each worker gets a unique temp dir/DB — do **not** override
  ``FULL_COUNT_DATABASE_URL`` / ``OOTP_DATABASE_URL`` to a shared path when using ``-n``.
* Within a process, pytest runs tests serially. Sim endpoints stay synchronous
  via ``FULL_COUNT_SIM_SYNC=1`` (legacy ``OOTP_SIM_SYNC``) so background workers
  do not hold the test DB.
* Prefer ``reset_database()`` / ``seed_database(force=True)`` when a test needs
  a known calendar/phase; bare ``seed_database()`` only repairs an already-
  seeded world and can inherit leftover rows from earlier tests.
* Marker ``serial`` documents suites that must stay process-serial (shared
  SessionLocal / drop+reseed). It does not change execution by itself.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from sqlalchemy.orm import close_all_sessions

# ---------------------------------------------------------------------------
# Isolated database — keeps tests away from the real save file
# ---------------------------------------------------------------------------

# Point tests at an isolated SQLite file before backend.database is imported.
# Without this, pytest uses the developer's full_count/ootp_sim.sqlite3 and every
# seed/sim test writes real game results into that file.
_WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix=f"full_count_pytest_{_WORKER}_"))
_TEST_DB_PATH = _TEST_DB_DIR / "test.sqlite3"
_TEST_DB_URL = f"sqlite:///{_TEST_DB_PATH.as_posix()}"
# Plain: prefer FULL_COUNT_* (SIM-491); also set OOTP_* so direct readers and
# Settings (env_prefix=OOTP_) both see the throwaway paths without relying on
# import-order aliasing alone.
for _prefix in ("FULL_COUNT_", "OOTP_"):
    os.environ[f"{_prefix}DATABASE_URL"] = _TEST_DB_URL
    os.environ[f"{_prefix}SAVES_DIR"] = str(_TEST_DB_DIR / "saves")
    os.environ[f"{_prefix}TEMPLATES_DIR"] = str(_TEST_DB_DIR / "templates")
    os.environ[f"{_prefix}SIM_SYNC"] = "1"
    os.environ[f"{_prefix}SEED_PROFILE"] = "full"
    os.environ[f"{_prefix}SKIP_WORLD_BOOTSTRAP"] = "1"
    # SIM-229 youth pools are huge; unit tests call intake directly.
    os.environ[f"{_prefix}SKIP_YOUTH_POOL"] = "1"

from backend.config import get_settings

get_settings.cache_clear()

from backend.database import init_db  # noqa: E402


def _cleanup_test_database() -> None:
    """Remove the temporary database folder when the test run ends."""
    close_all_sessions()
    shutil.rmtree(_TEST_DB_DIR, ignore_errors=True)


atexit.register(_cleanup_test_database)


def pytest_configure(config: pytest.Config) -> None:
    """Register markers used by DB-heavy suites."""
    config.addinivalue_line(
        "markers",
        "serial: process-serial DB suite (shared SessionLocal / drop+reseed); "
        "safe under xdist only because each worker has its own temp DB",
    )


# ---------------------------------------------------------------------------
# Session-wide database fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _isolated_test_database() -> None:
    """Create the test database once per run, then delete it when finished."""
    init_db()
    yield
    _cleanup_test_database()


@pytest.fixture(autouse=True)
def _release_db_handles_after_test() -> None:
    """Close ORM sessions so the next test's drop/reseed is not locked out."""
    yield
    close_all_sessions()
