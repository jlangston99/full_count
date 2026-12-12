"""
FILE GUIDE — database connection and schema management
========================================================
What this file does:
    Connects to the SQLite database, hands out database sessions for each API
    request, creates tables on startup, and applies lightweight "migrations"
  (adding new columns) without wiping existing save data.

Who calls it:
    `main.py` calls `init_db()` at startup. API routers use `get_db()` as a
    FastAPI dependency. `models.py` inherits from `Base` to define tables.

Key concepts:
    - SQLAlchemy: the library that maps Python classes to database tables.
    - WAL mode: SQLite setting that lets readers and writers overlap safely.
    - Schema lock: prevents two processes from migrating the database at once.
    - Session: a short-lived workspace for reading/writing rows in one request.
"""

import gc
import os
import tempfile
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import TypeVar

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, close_all_sessions, sessionmaker
from sqlalchemy.orm.session import _sessions
from sqlalchemy.pool import NullPool

from backend.config import get_settings

T = TypeVar("T")


# --- Section: ORM base class ---

class Base(DeclarativeBase):
    """Parent class for all database table models defined in models.py."""

    pass


# --- Section: Engine and session factory ---

settings = get_settings()
IS_SQLITE = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False, "timeout": 60} if IS_SQLITE else {}
engine_kwargs: dict = {
    "future": True,
    "connect_args": connect_args,
    "pool_pre_ping": True,
}
if IS_SQLITE:
    engine_kwargs["poolclass"] = NullPool

# Mutable active DB URL/path — retargeted when the user loads a different .sim save.
_active_database_url: str = settings.database_url
_active_db_path: Path | None = (
    Path(settings.database_url.removeprefix("sqlite:///"))
    if IS_SQLITE and settings.database_url.startswith("sqlite:///") and ":memory:" not in settings.database_url
    else None
)

engine = create_engine(_active_database_url, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

# SIM-334: parallel-day snapshots skip init_db / schema repair when this process
# already migrated the live save. Cleared on rebind because the new file may be older.
_SCHEMA_READY_FOR_WORKERS = False


def get_active_database_url() -> str:
    """Return the SQLAlchemy URL currently bound to the live engine."""
    return _active_database_url


def get_active_db_path() -> Path | None:
    """Filesystem path of the active SQLite .sim/save, or None for memory/non-file URLs."""
    return _active_db_path


def sqlite_url_for_path(db_path: Path) -> str:
    """Build a sqlite:/// URL for an absolute filesystem path."""
    return f"sqlite:///{Path(db_path).resolve().as_posix()}"


def sqlite_readonly_url_for_path(db_path: Path) -> str:
    """
    Build a read-only sqlite URI so shared snapshots never open WAL.

    ``uri=true`` must appear in the SQLAlchemy URL query string — putting
    ``uri=True`` only in connect_args is not enough (Windows then raises
    ``unable to open database file``). Path is percent-encoded so spaces and
    other reserved characters survive the URI parse.
    """
    from urllib.parse import quote

    # Keep drive letters and path separators; encode spaces etc.
    path = quote(Path(db_path).resolve().as_posix(), safe="/:")
    return f"sqlite:///file:{path}?mode=ro&uri=true"


def _attach_sqlite_pragmas(target_engine, *, readonly: bool = False) -> None:
    """Register SQLite pragmas on connect (WAL for writable; busy_timeout always)."""

    @event.listens_for(target_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        if not readonly:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _dispose_engine_only() -> None:
    """Drop connections without WAL checkpoint (safe when leaving a shared read snapshot)."""
    close_all_sessions()
    try:
        engine.dispose()
    except Exception:
        pass
    gc.collect()


def _engine_refers_to_path(bind, path: Path) -> bool:
    """True if a SQLAlchemy Engine/Connection bind points at ``path``."""
    if bind is None:
        return False
    url = getattr(bind, "url", None)
    if url is None:
        return False
    database = getattr(url, "database", None)
    if not database or database == ":memory:":
        return False
    # Readonly URI form: file:C:/path/to.db?mode=ro
    raw = str(database)
    if raw.startswith("file:"):
        raw = raw[5:]
        if "?" in raw:
            raw = raw.split("?", 1)[0]
    try:
        from urllib.parse import unquote

        return Path(unquote(raw)).resolve() == Path(path).resolve()
    except OSError:
        return False


def _retarget_live_sessions(new_engine) -> None:
    """
    Point every live Session at ``new_engine``.

    ``close_all_sessions()`` only resets connections; Session.bind still points at
    the previous Engine. Reusing that Session (common with in-flight FastAPI
    requests) reopens the old .sim and leaves it locked on Windows (WinError 32).
    """
    for sess in list(_sessions.values()):
        try:
            sess.close()
        except Exception:
            pass
        try:
            sess.bind = new_engine
        except Exception:
            pass
    gc.collect()


def _checkpoint_and_release_sqlite() -> None:
    """Flush WAL and drop live connections so the previous .sim can be unlinked on Windows."""
    # Persist list-meta before dispose so World Gate never needs to reopen this .sim.
    try:
        from backend.world_io import write_sim_meta_cache_for_active

        write_sim_meta_cache_for_active()
    except Exception:
        pass
    close_all_sessions()
    if IS_SQLITE:
        try:
            with engine.connect() as conn:
                conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                conn.execute(text("PRAGMA journal_mode=DELETE"))
                conn.commit()
        except Exception:
            # Best-effort: dispose below still releases pooled/NullPool handles.
            pass
    engine.dispose()
    gc.collect()


def dispose_active_engine() -> None:
    """Checkpoint + dispose the live engine (app shutdown / forced release)."""
    _checkpoint_and_release_sqlite()
    try:
        from backend.tournament_detail_cache import clear_tournament_detail_cache

        clear_tournament_detail_cache()
    except Exception:
        pass


def _force_wal_release(target: Path, *, timeout: float = 30.0) -> None:
    """Checkpoint + switch off WAL so Windows can unlink ``target`` and sidecars."""
    if not target.is_file():
        return
    try:
        import sqlite3

        # Busy timeout: AV / Explorer may briefly hold the handle.
        # Callers cleaning a still-open snapshot should pass a short timeout.
        busy_ms = max(1, int(timeout * 1000))
        with sqlite3.connect(str(target), timeout=timeout) as conn:
            conn.execute(f"PRAGMA busy_timeout={busy_ms}")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.commit()
            # Second pass: ensure WAL is fully drained after journal_mode flip.
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.commit()
    except Exception:
        pass


def release_sim_path(path: Path) -> None:
    """
    Ensure this process is not holding ``path`` open via a stale Session.bind.

    Call before unlink/rename of a non-active .sim. Retargets any live sessions
    still bound to that path onto the current engine, force-checkpoints WAL, then GC.

    Important: do **not** call ``close_all_sessions()`` here. Parallel-day cleanup
    unlinks temp VACUUM snapshots while the parent still holds the active save
    session with uncommitted day outcomes; a blanket close detaches that session
    and bulk sim appears to run (job progress moves) while the calendar never
    advances.
    """
    target = Path(path).resolve()
    for sess in list(_sessions.values()):
        bind = getattr(sess, "bind", None)
        if not _engine_refers_to_path(bind, target):
            continue
        try:
            sess.close()
        except Exception:
            pass
        try:
            sess.bind = engine
        except Exception:
            pass
    # Never dispose the live engine here — delete/rename targets are non-active.
    # Force-checkpoint the file itself so WAL/SHM release for Windows unlink.
    if not _engine_refers_to_path(engine, target):
        _force_wal_release(target)
    gc.collect()


def rebind_engine(
    db_path: Path | None = None,
    *,
    memory: bool = False,
    readonly: bool = False,
    checkpoint: bool = True,
) -> None:
    """
    Dispose the current engine and bind SessionLocal to a new SQLite database.

    Pass ``memory=True`` (or omit a path) for an unbound file stub when no
    world is loaded. Pass ``db_path`` to activate a .sim save file.

    Note: a real file is used for the unbound stub (not ``:memory:``) because
    NullPool + ``:memory:`` gives each connection a separate empty database.

    By default checkpoints WAL and disposes before retargeting so the previous
    .sim is not left locked (Windows WinError 32 on delete/rename). Also
    retargets live Session objects so they cannot reopen the disposed file.

    Parallel-day workers should open the shared VACUUM snapshot with
    ``readonly=True`` and leave it with ``checkpoint=False`` so one worker
    never WAL-checkpoints / journal_mode-flips a file peers still read.
    """
    global engine, SessionLocal, _active_database_url, _active_db_path, IS_SQLITE
    global _SCHEMA_READY_FOR_WORKERS
    _SCHEMA_READY_FOR_WORKERS = False

    if checkpoint:
        _checkpoint_and_release_sqlite()
    else:
        _dispose_engine_only()
    try:
        from backend.tournament_detail_cache import clear_tournament_detail_cache

        clear_tournament_detail_cache()
    except Exception:
        pass

    use_readonly = bool(readonly) and not memory and db_path is not None
    if memory or db_path is None:
        stub = Path(get_settings().saves_dir) / ".unbound.sqlite3"
        stub.parent.mkdir(parents=True, exist_ok=True)
        _active_database_url = sqlite_url_for_path(stub)
        _active_db_path = stub.resolve()
    elif use_readonly:
        resolved = Path(db_path).resolve()
        _active_database_url = sqlite_readonly_url_for_path(resolved)
        _active_db_path = resolved
    else:
        resolved = Path(db_path).resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        _active_database_url = sqlite_url_for_path(resolved)
        _active_db_path = resolved

    IS_SQLITE = _active_database_url.startswith("sqlite")
    local_kwargs: dict = {
        "future": True,
        "pool_pre_ping": True,
    }
    if IS_SQLITE:
        # uri=true for readonly is already on the URL (required by pysqlite dialect).
        connect_args: dict = {"check_same_thread": False, "timeout": 30}
        local_kwargs["connect_args"] = connect_args
        local_kwargs["poolclass"] = NullPool

    engine = create_engine(_active_database_url, **local_kwargs)
    if IS_SQLITE:
        _attach_sqlite_pragmas(engine, readonly=use_readonly)
    SessionLocal.configure(bind=engine)
    _retarget_live_sessions(engine)


# --- Section: Schema migration locking (SQLite) ---

def _schema_lock_path() -> Path:
    """Path to a lock file beside the database, used during schema upgrades."""
    if _active_db_path is not None:
        return _active_db_path.with_suffix(_active_db_path.suffix + ".schema.lock")
    db_path = _active_database_url.removeprefix("sqlite:///")
    if not db_path or db_path == ":memory:":
        return Path(tempfile.gettempdir()) / "ootp_memory.schema.lock"
    return Path(db_path).with_suffix(".schema.lock")


def _pid_appears_alive(pid: int | None) -> bool:
    """Best-effort liveness check for schema-lock owners (Windows-safe)."""
    if not pid:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) == 0:
                    return False
                return int(exit_code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            pass
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, SystemError):
        return False
    except Exception:
        return False
    return True


def _process_create_time(pid: int) -> float | None:
    """
    Return process start time as Unix epoch seconds, or None if unknown.

    Used to detect Windows PID reuse: a live PID whose create time is *after*
    the lock file mtime cannot be the original lock owner.
    """
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            # PROCESS_QUERY_LIMITED_INFORMATION
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return None
            try:
                creation = wintypes.FILETIME()
                exit_time = wintypes.FILETIME()
                kernel_time = wintypes.FILETIME()
                user_time = wintypes.FILETIME()
                if (
                    kernel32.GetProcessTimes(
                        handle,
                        ctypes.byref(creation),
                        ctypes.byref(exit_time),
                        ctypes.byref(kernel_time),
                        ctypes.byref(user_time),
                    )
                    == 0
                ):
                    return None
                # FILETIME: 100-ns intervals since 1601-01-01 UTC
                ticks = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
                return ticks / 10_000_000.0 - 11644473600.0
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return None
    try:
        # Linux: /proc/<pid>/stat field 22 is starttime in clock ticks after boot.
        # Prefer /proc/<pid> birth via st_ctime of the directory as a coarse proxy,
        # or read starttime relative to boot — enough for reuse detection vs lock mtime.
        stat = Path(f"/proc/{int(pid)}")
        if not stat.exists():
            return None
        return float(stat.stat().st_ctime)
    except Exception:
        return None


def _read_schema_lock_meta(lock_path: Path) -> tuple[int | None, float | None]:
    """Parse owner PID and optional started= unix timestamp from a schema lock file."""
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None, None
    if not raw:
        return None, None
    owner: int | None = None
    started: float | None = None
    for line in raw.splitlines():
        token = line.strip()
        if not token:
            continue
        lower = token.lower()
        if lower.startswith("pid="):
            token = token.split("=", 1)[1].strip()
            try:
                owner = int(token)
            except ValueError:
                pass
            continue
        if lower.startswith("started="):
            try:
                started = float(token.split("=", 1)[1].strip())
            except ValueError:
                pass
            continue
        # Legacy bare PID on first line.
        if owner is None:
            try:
                owner = int(token)
            except ValueError:
                pass
    return owner, started


def _read_schema_lock_pid(lock_path: Path) -> int | None:
    """Parse the owner PID written into a schema lock file (if present)."""
    owner, _started = _read_schema_lock_meta(lock_path)
    return owner


def _schema_lock_owner_is_current(lock_path: Path, owner: int) -> bool:
    """
    True when ``owner`` still looks like the process that wrote the lock.

    Detects Windows PID reuse: a new process reusing the PID will have a create
    time after the lock was written (and after ``started=`` when present).
    """
    if not _pid_appears_alive(owner):
        return False
    try:
        lock_mtime = lock_path.stat().st_mtime
    except OSError:
        return False
    _, started = _read_schema_lock_meta(lock_path)
    reference = started if started is not None else lock_mtime
    create_time = _process_create_time(owner)
    if create_time is None:
        # Unknown create time — fall back to alive + age checks in caller.
        return True
    # Allow small clock skew; create time clearly after the lock → PID reuse.
    if create_time > reference + 2.0:
        return False
    return True


_SCHEMA_LOCK_TIMEOUT_HINT = (
    "Schema migration lock timed out. Another API may still be starting, or a killed "
    "uvicorn left a stale *.schema.lock. Fix: stop listeners on :8000, run "
    ".\\scripts\\restart-dev.ps1 (clears saves/*.schema.lock), or delete the orphan "
    "*.schema.lock beside the active .sim and retry. See logs/dev-last-crash.txt."
)


def _remove_stale_schema_lock(lock_path: Path, *, force: bool = False, max_age_seconds: float = 600.0) -> bool:
    """
    Delete a schema lock when its owner PID is gone (or the file is empty/unreadable).

    Killed uvicorn/init_db processes often leave ``*.schema.lock`` behind; treating
    those as live holders blocks the next boot for 30s then fails hard.

    Windows PID reuse can make a dead owner's PID look alive again — locks older
    than ``max_age_seconds`` are also treated as stale, and owners whose process
    create time is after the lock write are treated as reused PIDs. ``force=True``
    always removes (safe at single-instance API bootstrap / restart scripts).
    """
    if not lock_path.exists():
        return False
    if not force:
        owner = _read_schema_lock_pid(lock_path)
        age_ok_to_keep = False
        try:
            age = time.time() - lock_path.stat().st_mtime
            age_ok_to_keep = age < max_age_seconds
        except OSError:
            age_ok_to_keep = False
        if (
            owner is not None
            and _schema_lock_owner_is_current(lock_path, owner)
            and age_ok_to_keep
        ):
            return False
    try:
        lock_path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def clear_stale_schema_locks(*dirs: Path | str | None, force: bool = False) -> int:
    """
    Remove orphaned ``*.schema.lock`` / ``*.sim.schema.lock`` files under ``dirs``.

    Used by bootstrap and the Windows start/restart scripts after force-killing
    API processes. Returns the number of lock files removed.
    Pass ``force=True`` at process start when this API instance is taking ownership.
    """
    removed = 0
    seen: set[Path] = set()
    candidates: list[Path] = []
    for raw in dirs:
        if raw is None:
            continue
        root = Path(raw)
        if not root.is_dir():
            continue
        try:
            candidates.extend(root.glob("*.schema.lock"))
            candidates.extend(root.glob("*.sim.schema.lock"))
        except OSError:
            continue
    # Also clear the currently bound path's lock when it is stale.
    try:
        candidates.append(_schema_lock_path())
    except Exception:
        pass
    for lock_path in candidates:
        try:
            resolved = lock_path.resolve()
        except OSError:
            resolved = lock_path
        if resolved in seen:
            continue
        seen.add(resolved)
        if _remove_stale_schema_lock(lock_path, force=force):
            removed += 1
    return removed


def _wait_for_schema_lock_release(timeout_seconds: float = 30.0) -> bool:
    """
    Poll until the schema lock is gone or becomes stale.

    Returns True when the lock is clear; False if still held after ``timeout_seconds``.
    Does not raise — callers decide fail-fast messaging once their outer deadline ends.
    Short poll windows (e.g. 1s) let acquire re-check stale/PID-reuse often without
    aborting the full 30s outer wait early.
    """
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    lock_path = _schema_lock_path()
    while True:
        if not lock_path.exists():
            return True
        # Owner died mid-migrate / PID reuse / aged — do not wait out the timeout.
        if _remove_stale_schema_lock(lock_path):
            return True
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    # Final stale sweep before reporting still-held.
    if _remove_stale_schema_lock(lock_path):
        return True
    return False


def _acquire_schema_lock(timeout_seconds: float = 30.0) -> bool:
    """Try to create the schema lock file; wait and retry if another process holds it."""
    deadline = time.monotonic() + timeout_seconds
    lock_path = _schema_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = f"pid={os.getpid()}\nstarted={time.time():.3f}\n".encode("utf-8")

    def _try_create() -> bool:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            return False

    while time.monotonic() < deadline:
        if _try_create():
            return True
        _remove_stale_schema_lock(lock_path)
        if _try_create():
            return True
        # Short polls so dead/reused owners are cleared without burning the full budget
        # in one blocking wait; raise only when the outer deadline elapses.
        _wait_for_schema_lock_release(min(1.0, max(0.0, deadline - time.monotonic())))
        time.sleep(0.05)
    # Last chance: clear if owner is gone / reused / aged — never steal from a
    # still-current migrate. Then one more create attempt before failing.
    if _remove_stale_schema_lock(lock_path) and _try_create():
        return True
    raise RuntimeError(
        "Timed out acquiring database schema migration lock. "
        + _SCHEMA_LOCK_TIMEOUT_HINT
    )


def _release_schema_lock() -> None:
    """Remove the schema lock file when migration is done."""
    try:
        _schema_lock_path().unlink()
    except FileNotFoundError:
        pass


# --- Section: SQLite retry helpers ---

def _is_sqlite_locked(exc: OperationalError) -> bool:
    """Return True when SQLite reports a transient lock/busy error."""
    message = str(getattr(exc, "orig", exc)).lower()
    return "database is locked" in message or "database is busy" in message


def _run_sqlite_with_retry(action: Callable[[], T], *, attempts: int = 12, base_delay: float = 0.05) -> T:
    """Run a database action, backing off and retrying if SQLite is temporarily locked."""
    last_error: OperationalError | None = None
    for attempt in range(attempts):
        try:
            return action()
        except OperationalError as exc:
            if not _is_sqlite_locked(exc):
                raise
            last_error = exc
            time.sleep(base_delay * (2 ** min(attempt, 6)))
    if last_error is not None:
        raise last_error
    raise RuntimeError("SQLite retry loop exited without result.")


if IS_SQLITE:
    _attach_sqlite_pragmas(engine)


# --- Section: Public API ---

def get_db() -> Generator[Session, None, None]:
    """Yield a database session for one API request; always closes it afterward.

    Logo auto-heal (empty logo_path filled from disk during serialization) sets
    ``session.info["pending_logo_heals"]``; commit those once at request end.
    """
    db = SessionLocal()
    try:
        yield db
        if (
            db.info.get("pending_logo_heals")
            or db.info.get("pending_almanac_backfill")
            or db.info.get("pending_record_book_backfill")
            or db.info.get("pending_year_in_review_backfill")
            or db.info.get("pending_yearbook_backfill")
            or db.info.get("pending_yearly_report_backfill")
            or db.info.get("pending_pool_game_repair")
            or db.info.get("pending_bracket_repair")
            or db.info.get("pending_fa_preferences_backfill")
            or db.info.get("pending_free_agent_offers")
        ):
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """Create all tables and run incremental schema upgrades on application startup."""
    from backend import models  # noqa: F401

    if not IS_SQLITE:
        Base.metadata.create_all(bind=engine)
        _ensure_schema_upgrades()
        mark_schema_ready_for_workers()
        return

    _acquire_schema_lock()
    try:
        _run_sqlite_with_retry(_init_db_once)
    finally:
        _release_schema_lock()
    mark_schema_ready_for_workers()


def schema_ready_for_workers() -> bool:
    """True when this process already ran init_db on the currently bound save."""
    return _SCHEMA_READY_FOR_WORKERS


def mark_schema_ready_for_workers() -> None:
    """Record that the live schema matches the ORM (skip per-slate repair)."""
    global _SCHEMA_READY_FOR_WORKERS
    _SCHEMA_READY_FOR_WORKERS = True


def _init_db_once() -> None:
    """Create tables and apply upgrades (called inside the SQLite lock)."""
    Base.metadata.create_all(bind=engine)
    _ensure_schema_upgrades()


# --- Section: Incremental schema upgrades ---

# SIM-245+ counting stats (and earlier additive cols). Shared by live init_db and
# parallel-day VACUUM snapshot repair so ORM SELECTs never hit missing columns.
PLAYER_SEASON_STATS_COLUMN_ADDITIONS: dict[str, str] = {
    "runs": "INTEGER DEFAULT 0",
    "runs_allowed": "INTEGER DEFAULT 0",
    "hr_allowed": "INTEGER DEFAULT 0",
    "hbp": "INTEGER DEFAULT 0",
    "sf": "INTEGER DEFAULT 0",
    "gdp": "INTEGER DEFAULT 0",
    "errors": "INTEGER DEFAULT 0",
    "hld": "INTEGER DEFAULT 0",
    "bs": "INTEGER DEFAULT 0",
    "cg": "INTEGER DEFAULT 0",
    "sho": "INTEGER DEFAULT 0",
    "qs": "INTEGER DEFAULT 0",
    "gf": "INTEGER DEFAULT 0",
    "irs": "INTEGER DEFAULT 0",
    "ph": "INTEGER DEFAULT 0",
    "pr": "INTEGER DEFAULT 0",
    # SIM-294 fielding. No DEFAULT so older rows stay NULL (not recorded).
    "putouts": "INTEGER",
    "assists": "INTEGER",
    "double_plays": "INTEGER",
}
BOX_SCORE_LINE_PLAYERS_COLUMN_ADDITIONS: dict[str, str] = {
    "doubles": "INTEGER DEFAULT 0",
    "triples": "INTEGER DEFAULT 0",
    "hr": "INTEGER DEFAULT 0",
    "hr_allowed": "INTEGER DEFAULT 0",
    "gs": "INTEGER DEFAULT 0",
    "cs": "INTEGER DEFAULT 0",
    "hbp": "INTEGER DEFAULT 0",
    "sf": "INTEGER DEFAULT 0",
    "gdp": "INTEGER DEFAULT 0",
    "errors": "INTEGER DEFAULT 0",
    "w": "INTEGER DEFAULT 0",
    "l": "INTEGER DEFAULT 0",
    "sv": "INTEGER DEFAULT 0",
    "hld": "INTEGER DEFAULT 0",
    "bs": "INTEGER DEFAULT 0",
    "cg": "INTEGER DEFAULT 0",
    "sho": "INTEGER DEFAULT 0",
    "qs": "INTEGER DEFAULT 0",
    "gf": "INTEGER DEFAULT 0",
    "irs": "INTEGER DEFAULT 0",
    "ph": "INTEGER DEFAULT 0",
    "pr": "INTEGER DEFAULT 0",
    # SIM-250 lineup / pitching-change box fields
    "batting_order": "INTEGER DEFAULT 0",
    "defensive_position": "VARCHAR(8) DEFAULT ''",
    "entered_inning": "INTEGER DEFAULT 0",
    "putouts": "INTEGER",
    "assists": "INTEGER",
    "double_plays": "INTEGER",
}
PLAYER_TOURNAMENT_STATS_COLUMN_ADDITIONS: dict[str, str] = {
    "hbp": "INTEGER DEFAULT 0",
    "sf": "INTEGER DEFAULT 0",
    "gdp": "INTEGER DEFAULT 0",
    "errors": "INTEGER DEFAULT 0",
    "hld": "INTEGER DEFAULT 0",
    "bs": "INTEGER DEFAULT 0",
    "cg": "INTEGER DEFAULT 0",
    "sho": "INTEGER DEFAULT 0",
    "qs": "INTEGER DEFAULT 0",
    "gf": "INTEGER DEFAULT 0",
    "irs": "INTEGER DEFAULT 0",
    "ph": "INTEGER DEFAULT 0",
    "pr": "INTEGER DEFAULT 0",
    "putouts": "INTEGER",
    "assists": "INTEGER",
    "double_plays": "INTEGER",
}


def _add_missing_sqlite_columns(conn, table: str, additions: dict[str, str]) -> None:
    """ALTER TABLE ADD COLUMN for names missing per live PRAGMA (not inspector cache).

    ``conn`` is a stdlib ``sqlite3.Connection`` (snapshot repair) or any object
    whose ``execute`` accepts raw SQL strings the same way.
    """
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for column, ddl in additions.items():
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _sqlite_literal(value: object) -> str:
    """Render a Python scalar as a SQLite DEFAULT literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        import json

        return "'" + json.dumps(value, separators=(",", ":")).replace("'", "''") + "'"
    text_value = str(value).replace("'", "''")
    return f"'{text_value}'"


def _sqlite_fallback_default_for_type(column) -> str:
    """SQLite-safe DEFAULT when adding a NOT NULL column with no scalar default.

    SQLite forbids non-constant defaults on ALTER ADD COLUMN (CURRENT_TIMESTAMP,
    expressions). Use fixed literals only.
    """
    from sqlalchemy import Boolean, Date, DateTime, Float, Integer, JSON, Numeric, String, Text

    col_type = column.type
    if isinstance(col_type, Boolean):
        return "0"
    if isinstance(col_type, Integer):
        return "0"
    if isinstance(col_type, (Float, Numeric)):
        return "0"
    if isinstance(col_type, JSON):
        return "'{}'"
    if isinstance(col_type, DateTime):
        return "'1970-01-01 00:00:00'"
    if isinstance(col_type, Date):
        return "'1970-01-01'"
    if isinstance(col_type, (String, Text)):
        return "''"
    # Unknown / dialect-specific — empty string is the least-bad additive default.
    return "''"


def _normalize_alter_default_sql(default_sql: str) -> str:
    """Rewrite non-constant defaults so SQLite ALTER ADD COLUMN accepts them."""
    stripped = default_sql.strip()
    upper = stripped.upper()
    if upper == "CURRENT_TIMESTAMP":
        return "'1970-01-01 00:00:00'"
    if upper == "CURRENT_TIME":
        return "'00:00:00'"
    if upper == "CURRENT_DATE":
        return "'1970-01-01'"
    if upper.startswith("(") and upper.endswith(")"):
        # Parenthesized expressions are illegal on ALTER ADD COLUMN.
        return "''"
    return stripped


def _sqlite_add_column_ddl(column) -> str | None:
    """Return ``TYPE [NOT NULL] [DEFAULT …]`` for ALTER ADD, or None to skip.

    Skips primary keys (SQLite cannot ADD a PK column meaningfully on old saves).
    Unique constraints stay out of ADD COLUMN — callers create indexes after any
    required backfill (e.g. season_awards.slot_key).
    """
    if column.primary_key:
        return None

    from sqlalchemy.dialects import sqlite

    type_sql = column.type.compile(dialect=sqlite.dialect())
    default_sql: str | None = None

    if column.server_default is not None:
        arg = getattr(column.server_default, "arg", None)
        if arg is not None:
            default_sql = str(arg)
    elif column.default is not None and getattr(column.default, "is_scalar", False):
        default_sql = _sqlite_literal(column.default.arg)

    parts = [str(type_sql)]
    if not column.nullable:
        if default_sql is None:
            default_sql = _sqlite_fallback_default_for_type(column)
        parts.append("NOT NULL")
    elif default_sql is None and column.default is not None and not getattr(
        column.default, "is_scalar", False
    ):
        # Callable Python default (e.g. datetime.now) — omit DEFAULT; column stays NULL-able.
        pass

    if default_sql is not None:
        if default_sql.upper().startswith("DEFAULT "):
            default_sql = default_sql[8:].strip()
        default_sql = _normalize_alter_default_sql(default_sql)
        parts.append(f"DEFAULT {default_sql}")
    return " ".join(parts)


def orm_sqlite_column_additions(table) -> dict[str, str]:
    """Map column name → ADD COLUMN DDL fragment for every non-PK mapped column."""
    additions: dict[str, str] = {}
    for column in table.columns:
        ddl = _sqlite_add_column_ddl(column)
        if ddl is not None:
            additions[column.name] = ddl
    return additions


def ensure_free_agent_offer_indexes(conn) -> None:
    """SIM-515: create the offer table's standalone indexes if missing.

    Generic ORM table creation adds columns/tables but not every mapped index.
    Safe to call repeatedly for live saves and parallel-day snapshot repair.
    """
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "free_agent_offers" not in tables:
        return
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_free_agent_offers_team_id "
        "ON free_agent_offers (team_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_free_agent_offers_player_id "
        "ON free_agent_offers (player_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_free_agent_offers_season "
        "ON free_agent_offers (season)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_free_agent_offers_team_season "
        "ON free_agent_offers (team_id, season)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_free_agent_offers_player_season "
        "ON free_agent_offers (player_id, season)"
    )


def sync_sqlite_schema_from_orm(conn) -> None:
    """SIM-276: create missing ORM tables and ALTER ADD any missing mapped columns.

    Uses live ``PRAGMA table_info`` / ``sqlite_master`` (not inspector cache).
    Does **not** DROP or rebuild tables. Unique-index backfills (slot_key, etc.)
    remain in dedicated helpers.
    """
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateTable

    from backend import models  # noqa: F401 — register metadata

    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    # Create missing tables. Ignore FK cycle sort (leagues/teams); SQLite does not
    # enforce FKs unless PRAGMA foreign_keys=ON, and create_all already ran on live DBs.
    for table in Base.metadata.tables.values():
        if table.name in tables or table.name.startswith("sqlite_"):
            continue
        ddl = str(CreateTable(table).compile(dialect=sqlite.dialect()))
        conn.execute(ddl)
        tables.add(table.name)

    for table in Base.metadata.tables.values():
        if table.name not in tables:
            continue
        _add_missing_sqlite_columns(conn, table.name, orm_sqlite_column_additions(table))

    # SIM-515: standalone indexes are not reliably created by generic table sync.
    ensure_free_agent_offer_indexes(conn)


def repair_orm_schema_sqlite(conn) -> None:
    """Ensure an open sqlite3 DB matches ORM tables/columns (parallel snapshot repair)."""
    sync_sqlite_schema_from_orm(conn)


def sync_sqlite_schema_on_engine(target_engine=None) -> None:
    """SIM-276 pass on ``target_engine`` (default: the live engine).

    Used by ``init_db`` and by world I/O when a copied .sim is opened on a
    side engine (new-from-template) before ``activate_sim``.
    """
    eng = engine if target_engine is None else target_engine
    if not str(eng.url).startswith("sqlite"):
        return
    from backend import models  # noqa: F401

    with eng.begin() as conn:
        sync_sqlite_schema_from_orm(conn.connection.dbapi_connection)


def _migrate_orm_schema_from_metadata() -> None:
    """Engine-backed SIM-276 pass: add any ORM column/table missing on the live save."""
    sync_sqlite_schema_on_engine(engine)


def repair_stats_schema_sqlite(conn) -> None:
    """Ensure SIM-245+ stats columns exist on an open sqlite3 connection."""
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "player_season_stats" in tables:
        _add_missing_sqlite_columns(conn, "player_season_stats", PLAYER_SEASON_STATS_COLUMN_ADDITIONS)
    if "box_score_line_players" in tables:
        _add_missing_sqlite_columns(
            conn, "box_score_line_players", BOX_SCORE_LINE_PLAYERS_COLUMN_ADDITIONS
        )
    if "player_tournament_stats" in tables:
        _add_missing_sqlite_columns(
            conn, "player_tournament_stats", PLAYER_TOURNAMENT_STATS_COLUMN_ADDITIONS
        )


def _migrate_player_stats_columns(table_names: set[str]) -> None:
    """Add missing counting-stat columns using live PRAGMA (SIM-270 / inspector-cache safe)."""
    from sqlalchemy import inspect, text

    live_tables = set(inspect(engine).get_table_names()) | set(table_names)
    specs: list[tuple[str, dict[str, str]]] = []
    if "player_season_stats" in live_tables:
        specs.append(("player_season_stats", PLAYER_SEASON_STATS_COLUMN_ADDITIONS))
    if "box_score_line_players" in live_tables:
        specs.append(("box_score_line_players", BOX_SCORE_LINE_PLAYERS_COLUMN_ADDITIONS))
    if "player_tournament_stats" in live_tables:
        specs.append(("player_tournament_stats", PLAYER_TOURNAMENT_STATS_COLUMN_ADDITIONS))
    if not specs:
        return

    with engine.begin() as conn:
        for table, additions in specs:
            columns = _sqlite_table_columns(conn, table)
            for column, ddl in additions.items():
                if column not in columns:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


# SIM-234 awards columns that older season_awards tables may lack (SIM-272).
SEASON_AWARDS_COLUMN_ADDITIONS: dict[str, str] = {
    "slot_key": "VARCHAR(96) NOT NULL DEFAULT ''",
    "tournament_id": "INTEGER",
    "position": "VARCHAR(8) DEFAULT ''",
    "formula_snapshot": "JSON",
    "league_id": "INTEGER",
    "team_id": "INTEGER",
    "created_at": "DATETIME",
}


def _backfill_season_award_slot_keys_sqlite(conn, *, use_text: bool = False) -> None:
    """Fill empty slot_key values to match awards._slot_key(); uniquify collisions."""
    from sqlalchemy import text as sa_text

    select_sql = (
        "SELECT id, league_id, tournament_id, season, award_type, "
        "COALESCE(position, '') AS position, slot_key FROM season_awards"
    )
    if use_text:
        rows = conn.execute(sa_text(select_sql)).fetchall()
    else:
        rows = conn.execute(select_sql).fetchall()
    if not rows:
        return

    used: set[str] = set()
    for row in rows:
        rid = row[0]
        league_id = row[1]
        tournament_id = row[2]
        season = row[3]
        award_type = row[4] or ""
        position = row[5] or ""
        existing = (row[6] or "").strip()
        if existing:
            key = existing
        elif tournament_id is not None:
            key = f"tournament:{tournament_id}:{season}:{award_type}:{position}"
        else:
            key = f"league:{league_id}:{season}:{award_type}:{position}"
        if key in used or not key:
            key = f"{key}:{rid}" if key else f"legacy:{rid}"
        used.add(key)
        if key != existing:
            if use_text:
                conn.execute(
                    sa_text("UPDATE season_awards SET slot_key = :key WHERE id = :id"),
                    {"key": key, "id": rid},
                )
            else:
                conn.execute(
                    "UPDATE season_awards SET slot_key = ? WHERE id = ?",
                    (key, rid),
                )


def repair_season_awards_schema_sqlite(conn) -> None:
    """Ensure season_awards matches current ORM on an open sqlite3 connection."""
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "season_awards" not in tables:
        return
    _add_missing_sqlite_columns(conn, "season_awards", SEASON_AWARDS_COLUMN_ADDITIONS)
    _backfill_season_award_slot_keys_sqlite(conn, use_text=False)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_season_award_slot_key ON season_awards (slot_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_season_awards_tournament ON season_awards (tournament_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_season_awards_slot_key ON season_awards (slot_key)"
    )


def _migrate_season_awards_columns(table_names: set[str]) -> None:
    """Add missing SeasonAward columns + backfill slot_key (SIM-272 / live PRAGMA)."""
    from sqlalchemy import inspect, text

    live_tables = set(inspect(engine).get_table_names()) | set(table_names)
    if "season_awards" not in live_tables:
        return

    with engine.begin() as conn:
        columns = _sqlite_table_columns(conn, "season_awards")
        for column, ddl in SEASON_AWARDS_COLUMN_ADDITIONS.items():
            if column not in columns:
                conn.execute(text(f"ALTER TABLE season_awards ADD COLUMN {column} {ddl}"))
        _backfill_season_award_slot_keys_sqlite(conn, use_text=True)
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_season_award_slot_key "
                "ON season_awards (slot_key)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_season_awards_tournament "
                "ON season_awards (tournament_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_season_awards_slot_key "
                "ON season_awards (slot_key)"
            )
        )


def _ensure_schema_upgrades() -> None:
    """Add columns and tables introduced after initial schema without requiring a full re-seed."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    # SIM-276: generic ORM↔disk column sync (PRAGMA-based) before handwritten backfills.
    _migrate_orm_schema_from_metadata()
    # Refresh after generic create/ALTER — create_all + sync may have added tables.
    table_names = set(inspect(engine).get_table_names()) | table_names

    _migrate_player_stats_columns(table_names)
    _migrate_season_awards_columns(table_names)

    if "tournaments" in table_names:
        tournament_columns = {column["name"] for column in inspector.get_columns("tournaments")}
        with engine.begin() as conn:
            if "league_id" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN league_id INTEGER REFERENCES leagues(id)"))
            if "entry_config" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN entry_config JSON"))
            if "team_source" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN team_source VARCHAR(16) NOT NULL DEFAULT 'club'"))
                conn.execute(text("UPDATE tournaments SET team_source = 'national' WHERE type = 'national'"))
            if "abbreviation" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN abbreviation VARCHAR(16)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tournaments_abbreviation ON tournaments (abbreviation)"))
            needs_wbc_type_fix = conn.execute(
                text(
                    "SELECT 1 FROM tournaments "
                    "WHERE name = 'World Baseball Classic' AND type = 'national' LIMIT 1"
                )
            ).first()
            if needs_wbc_type_fix:
                conn.execute(
                    text(
                        "UPDATE tournaments SET type = 'international', team_source = 'national' "
                        "WHERE name = 'World Baseball Classic' AND type = 'national'"
                    )
                )

    if "nations" in table_names:
        nation_columns = {column["name"] for column in inspector.get_columns("nations")}
        with engine.begin() as conn:
            if "population" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN population INTEGER NOT NULL DEFAULT 0"))
            if "gdp_per_capita" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN gdp_per_capita INTEGER NOT NULL DEFAULT 0"))
            if "ai_update_bq" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN ai_update_bq BOOLEAN NOT NULL DEFAULT 1"))
            if "bq_score" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN bq_score FLOAT NOT NULL DEFAULT 0"))
            if "bq_last_adjusted_season" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN bq_last_adjusted_season INTEGER"))
            if "bq_partial" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN bq_partial FLOAT NOT NULL DEFAULT 0"))
            if "bq_leaked_rungs" not in nation_columns:
                conn.execute(text("ALTER TABLE nations ADD COLUMN bq_leaked_rungs JSON"))
        _backfill_nation_gdp_per_capita()

    if "players" in table_names:
        player_columns = {column["name"] for column in inspector.get_columns("players")}
        with engine.begin() as conn:
            if "max_pot" not in player_columns:
                conn.execute(text("ALTER TABLE players ADD COLUMN max_pot INTEGER NOT NULL DEFAULT 80"))
                # Backfill from nation quality when available (0 → 20).
                conn.execute(
                    text(
                        """
                        UPDATE players
                        SET max_pot = 20 + 10 * COALESCE(
                            (SELECT baseball_quality FROM nations WHERE nations.id = players.nation_id),
                            0
                        )
                        """
                    )
                )
            if "secondary_nation_id" not in player_columns:
                # Dual citizenship / diaspora: optional secondary nation (no mass backfill).
                conn.execute(
                    text(
                        "ALTER TABLE players ADD COLUMN secondary_nation_id INTEGER "
                        "REFERENCES nations(id)"
                    )
                )
            if "nt_locked_nation_id" not in player_columns:
                # First NT call-up lock; NULL means still eligible for any listed nationality.
                conn.execute(
                    text(
                        "ALTER TABLE players ADD COLUMN nt_locked_nation_id INTEGER "
                        "REFERENCES nations(id)"
                    )
                )
            if "retirement_postponed_until_season" not in player_columns:
                # SIM-232: commissioner one-year retirement postpone.
                conn.execute(
                    text("ALTER TABLE players ADD COLUMN retirement_postponed_until_season INTEGER")
                )
            if "is_two_way" not in player_columns:
                # SIM-231: two-way hitters/pitchers (dual skill columns).
                conn.execute(
                    text("ALTER TABLE players ADD COLUMN is_two_way BOOLEAN NOT NULL DEFAULT 0")
                )
            if "injury_days_remaining" not in player_columns:
                # SIM-40: optional IL days (ignored when world injuries_enabled is off).
                conn.execute(
                    text("ALTER TABLE players ADD COLUMN injury_days_remaining INTEGER NOT NULL DEFAULT 0")
                )
            if "injury_status" not in player_columns:
                conn.execute(text("ALTER TABLE players ADD COLUMN injury_status VARCHAR(64)"))
            if "nt_duty_nation_id" not in player_columns:
                # SIM-310: club hold while the player is on a national-team roster.
                conn.execute(
                    text(
                        "ALTER TABLE players ADD COLUMN nt_duty_nation_id INTEGER "
                        "REFERENCES nations(id)"
                    )
                )
            if "nt_duty_tournament_id" not in player_columns:
                conn.execute(text("ALTER TABLE players ADD COLUMN nt_duty_tournament_id INTEGER"))
            if "nt_duty_status" not in player_columns:
                conn.execute(text("ALTER TABLE players ADD COLUMN nt_duty_status VARCHAR(64)"))
            if "player_status" not in player_columns:
                # SIM-224: existing pros stay pros. Free agents are opted in later.
                conn.execute(
                    text(
                        "ALTER TABLE players ADD COLUMN player_status VARCHAR(16) "
                        "NOT NULL DEFAULT 'pro'"
                    )
                )
            if "fa_preferences" not in player_columns:
                # SIM-514: preference profile; null means legacy/not rolled yet.
                conn.execute(text("ALTER TABLE players ADD COLUMN fa_preferences JSON"))

    # SIM-296: range / arm / glove. Fresh inspect so the SQLite ORM sync above is visible.
    live_tables = set(inspect(engine).get_table_names())
    if "player_skills" in live_tables:
        skill_columns = {column["name"] for column in inspect(engine).get_columns("player_skills")}
        with engine.begin() as conn:
            for column in ("field_range", "arm", "glove"):
                if column not in skill_columns:
                    conn.execute(text(f"ALTER TABLE player_skills ADD COLUMN {column} INTEGER"))

    if "world_meta" in table_names:
        world_meta_columns = {column["name"] for column in inspector.get_columns("world_meta")}
        with engine.begin() as conn:
            if "injuries_enabled" not in world_meta_columns:
                # SIM-40: commissioner injuries toggle (default off).
                conn.execute(
                    text(
                        "ALTER TABLE world_meta ADD COLUMN injuries_enabled BOOLEAN NOT NULL DEFAULT 0"
                    )
                )
            if "bq_spread_mode" not in world_meta_columns:
                conn.execute(
                    text(
                        "ALTER TABLE world_meta ADD COLUMN bq_spread_mode VARCHAR(16) NOT NULL DEFAULT 'historic_slow'"
                    )
                )
            if "bq_growth" not in world_meta_columns:
                conn.execute(text("ALTER TABLE world_meta ADD COLUMN bq_growth JSON"))
            if "bq_ladder" not in world_meta_columns:
                conn.execute(text("ALTER TABLE world_meta ADD COLUMN bq_ladder JSON"))

    if "leagues" in table_names:
        league_columns = {column["name"] for column in inspector.get_columns("leagues")}
        with engine.begin() as conn:
            if "prestige" not in league_columns:
                conn.execute(text("ALTER TABLE leagues ADD COLUMN prestige INTEGER NOT NULL DEFAULT 5"))
            # SIM-247: league on-field rules (ghost runner + mercy). Defaults keep old saves unchanged.
            if "extra_inning_ghost_runner" not in league_columns:
                conn.execute(
                    text("ALTER TABLE leagues ADD COLUMN extra_inning_ghost_runner BOOLEAN NOT NULL DEFAULT 0")
                )
            if "ghost_runner_from_inning" not in league_columns:
                conn.execute(
                    text("ALTER TABLE leagues ADD COLUMN ghost_runner_from_inning INTEGER NOT NULL DEFAULT 10")
                )
            if "mercy_rule_enabled" not in league_columns:
                conn.execute(
                    text("ALTER TABLE leagues ADD COLUMN mercy_rule_enabled BOOLEAN NOT NULL DEFAULT 0")
                )
            if "mercy_rule_after_inning" not in league_columns:
                conn.execute(
                    text("ALTER TABLE leagues ADD COLUMN mercy_rule_after_inning INTEGER NOT NULL DEFAULT 7")
                )
            if "mercy_rule_run_diff" not in league_columns:
                conn.execute(
                    text("ALTER TABLE leagues ADD COLUMN mercy_rule_run_diff INTEGER NOT NULL DEFAULT 10")
                )

    if "tournaments" in table_names:
        tournament_columns = {column["name"] for column in inspector.get_columns("tournaments")}
        with engine.begin() as conn:
            if "prestige" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN prestige INTEGER NOT NULL DEFAULT 5"))
            if "legacy_awarded" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN legacy_awarded BOOLEAN NOT NULL DEFAULT 0"))

    if "nation_ratings" in table_names:
        rating_columns = {column["name"] for column in inspector.get_columns("nation_ratings")}
        with engine.begin() as conn:
            if "legacy_points" not in rating_columns:
                conn.execute(text("ALTER TABLE nation_ratings ADD COLUMN legacy_points INTEGER NOT NULL DEFAULT 0"))

    if "tournament_entries" in table_names:
        entry_columns = {column["name"] for column in inspector.get_columns("tournament_entries")}
        with engine.begin() as conn:
            if "elo_rank" not in entry_columns:
                conn.execute(text("ALTER TABLE tournament_entries ADD COLUMN elo_rank INTEGER"))
            if "elo_rating" not in entry_columns:
                conn.execute(text("ALTER TABLE tournament_entries ADD COLUMN elo_rating FLOAT"))

    if "tournament_stages" in table_names:
        with engine.begin() as conn:
            conn.execute(text("UPDATE tournament_stages SET format = 'pool_play' WHERE format = 'round_robin'"))

    if "relegation_rules" in table_names:
        rule_columns = {column["name"] for column in inspector.get_columns("relegation_rules")}
        with engine.begin() as conn:
            if "tournament_id" not in rule_columns:
                conn.execute(
                    text(
                        "ALTER TABLE relegation_rules ADD COLUMN tournament_id "
                        "INTEGER REFERENCES tournaments(id)"
                    )
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_relegation_rules_tournament_id "
                        "ON relegation_rules (tournament_id)"
                    )
                )
            if "tiebreakers" not in rule_columns:
                conn.execute(text("ALTER TABLE relegation_rules ADD COLUMN tiebreakers JSON"))
            if "start_season" not in rule_columns:
                conn.execute(text("ALTER TABLE relegation_rules ADD COLUMN start_season INTEGER"))
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_relegation_rules_start_season "
                        "ON relegation_rules (start_season)"
                    )
                )

    if "relegation_playoffs" in table_names:
        playoff_columns = {column["name"] for column in inspector.get_columns("relegation_playoffs")}
        with engine.begin() as conn:
            if "tournament_id" not in playoff_columns:
                conn.execute(
                    text(
                        "ALTER TABLE relegation_playoffs ADD COLUMN tournament_id "
                        "INTEGER REFERENCES tournaments(id)"
                    )
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_relegation_playoffs_tournament_id "
                        "ON relegation_playoffs (tournament_id)"
                    )
                )

    _migrate_qualifier_spots_table(inspector, table_names)
    _migrate_postseason_i_phase(table_names)
    _migrate_nation_ratings_table(table_names)
    _migrate_club_power_ratings_table(table_names)
    _migrate_custom_regions_tables(table_names)
    _migrate_leagues_region_column_width(table_names)
    _migrate_teams_city_column(table_names)
    _migrate_games_home_venue_city(table_names)
    _migrate_ballparks_and_venue_country(table_names)
    _migrate_team_ballpark_binding(table_names)
    _migrate_team_home_venue_and_debut(table_names)
    _migrate_ballpark_slot_tables(table_names)
    _migrate_performance_indexes(table_names)
    _migrate_simulation_jobs_table(table_names)
    _migrate_transaction_log_table(table_names)
    _migrate_offseason_applied_season(table_names)
    # Re-run awards repair after create_all may have added season_awards mid-upgrade.
    _migrate_season_awards_columns(table_names)
    _purge_showcase_surfaces(table_names)
    _backfill_player_tournament_stats_if_needed()
    _backfill_player_birth_dates()
    _repair_player_runs_if_needed()
    _backfill_tournament_entry_official_elo_if_needed()
    _repair_postseason_i_yearly_recurrence_if_needed()


def _backfill_player_birth_dates() -> None:
    """Give every player a 1 January birthday that matches their integer age (SIM-228)."""
    from sqlalchemy import inspect, text

    if not IS_SQLITE or "players" not in set(inspect(engine).get_table_names()):
        return
    with engine.begin() as conn:
        columns = _sqlite_table_columns(conn, "players")
        if "birth_date" not in columns:
            return
        season = conn.execute(text("SELECT season FROM current_season_state WHERE id = 1")).scalar()
        if season is None:
            season = 2000
        conn.execute(
            text(
                "UPDATE players SET birth_date = printf('%04d-01-01', :season - age) "
                "WHERE birth_date IS NULL AND age IS NOT NULL"
            ),
            {"season": int(season)},
        )


def _backfill_tournament_entry_official_elo_if_needed() -> None:
    """One-shot stamp of phase-start Elo onto national entries missing a snapshot."""
    from sqlalchemy import func, select

    from backend.models import Tournament, TournamentEntry
    from backend.nation_ratings import backfill_tournament_entry_official_elo

    with SessionLocal() as db:
        missing = db.scalar(
            select(func.count())
            .select_from(TournamentEntry)
            .join(Tournament, Tournament.id == TournamentEntry.tournament_id)
            .where(
                Tournament.team_source == "national",
                (TournamentEntry.elo_rank.is_(None) | TournamentEntry.elo_rating.is_(None)),
            )
        )
        if not missing:
            return
        updated = backfill_tournament_entry_official_elo(db)
        if updated:
            db.commit()


def _backfill_nation_gdp_per_capita() -> None:
    """Fill gdp_per_capita for nations still at 0 after schema upgrade."""
    from sqlalchemy import select

    from backend.models import Nation
    from backend.nation_gdp import resolve_gdp_per_capita

    with SessionLocal() as db:
        updated = 0
        for nation in db.scalars(select(Nation)).all():
            if int(getattr(nation, "gdp_per_capita", 0) or 0) > 0:
                continue
            nation.gdp_per_capita = resolve_gdp_per_capita(
                abbreviation=nation.abbreviation,
                continent=nation.continent,
            )
            updated += 1
        if updated:
            db.commit()


def _backfill_player_tournament_stats_if_needed() -> None:
    """Create PlayerTournamentStats from historical tournament box scores when empty."""
    from backend.tournament_player_stats import backfill_player_tournament_stats_if_empty

    with SessionLocal() as db:
        written = backfill_player_tournament_stats_if_empty(db)
        if written:
            db.commit()


def _repair_player_runs_if_needed() -> None:
    """Backfill season/tournament runs from box scores when live sim never credited R."""
    from backend.sim.engine import repair_player_runs_if_needed

    with SessionLocal() as db:
        updated = repair_player_runs_if_needed(db)
        if updated:
            db.commit()


def _repair_postseason_i_yearly_recurrence_if_needed() -> None:
    """Ensure Postseason I tournaments are recurring yearly when cadence was never set."""
    from backend.tournament_recurrence import repair_postseason_i_yearly_recurrence

    with SessionLocal() as db:
        updated = repair_postseason_i_yearly_recurrence(db)
        if updated:
            db.commit()


def _migrate_ballparks_and_venue_country(table_names: set[str]) -> None:
    """Create or extend ballparks table and add venue_country to games/tournaments."""
    from sqlalchemy import inspect, text

    if "ballparks" not in table_names:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE ballparks (
                        id INTEGER PRIMARY KEY,
                        name VARCHAR(160) NOT NULL,
                        city VARCHAR(120) NOT NULL,
                        country VARCHAR(80) NOT NULL,
                        hr_factor INTEGER NOT NULL DEFAULT 100,
                        double_factor INTEGER NOT NULL DEFAULT 100,
                        triple_factor INTEGER NOT NULL DEFAULT 100,
                        single_factor INTEGER NOT NULL DEFAULT 100,
                        contact_factor INTEGER NOT NULL DEFAULT 100,
                        altitude_ft INTEGER NOT NULL DEFAULT 0,
                        capacity INTEGER,
                        logo_path VARCHAR(255),
                        UNIQUE (city, country)
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_ballparks_city ON ballparks (city)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_ballparks_country ON ballparks (country)"))
    else:
        inspector = inspect(engine)
        ballpark_columns = {column["name"] for column in inspector.get_columns("ballparks")}
        additions = {
            "hr_factor_lhb": "INTEGER NOT NULL DEFAULT 100",
            "hr_factor_rhb": "INTEGER NOT NULL DEFAULT 100",
            "double_factor_lhb": "INTEGER NOT NULL DEFAULT 100",
            "double_factor_rhb": "INTEGER NOT NULL DEFAULT 100",
            "triple_factor_lhb": "INTEGER NOT NULL DEFAULT 100",
            "triple_factor_rhb": "INTEGER NOT NULL DEFAULT 100",
            "single_factor_lhb": "INTEGER NOT NULL DEFAULT 100",
            "single_factor_rhb": "INTEGER NOT NULL DEFAULT 100",
            "contact_factor_lhb": "INTEGER NOT NULL DEFAULT 100",
            "contact_factor_rhb": "INTEGER NOT NULL DEFAULT 100",
            "lf_pole_ft": "INTEGER NOT NULL DEFAULT 330",
            "lf_ft": "INTEGER NOT NULL DEFAULT 330",
            "lcf_gap_ft": "INTEGER NOT NULL DEFAULT 375",
            "cf_ft": "INTEGER NOT NULL DEFAULT 400",
            "rcf_gap_ft": "INTEGER NOT NULL DEFAULT 375",
            "rf_ft": "INTEGER NOT NULL DEFAULT 330",
            "rf_pole_ft": "INTEGER NOT NULL DEFAULT 330",
            "altitude_ft": "INTEGER NOT NULL DEFAULT 0",
            "capacity": "INTEGER",
            "logo_path": "VARCHAR(255)",
        }
        with engine.begin() as conn:
            for column, ddl in additions.items():
                if column not in ballpark_columns:
                    conn.execute(text(f"ALTER TABLE ballparks ADD COLUMN {column} {ddl}"))

    if "games" in table_names:
        inspector = inspect(engine)
        game_columns = {column["name"] for column in inspector.get_columns("games")}
        with engine.begin() as conn:
            if "venue_country" not in game_columns:
                conn.execute(text("ALTER TABLE games ADD COLUMN venue_country VARCHAR(80)"))

    if "tournaments" in table_names:
        inspector = inspect(engine)
        tournament_columns = {column["name"] for column in inspector.get_columns("tournaments")}
        with engine.begin() as conn:
            if "host_cities" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_cities JSON"))
            if "host_city_rotation" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_city_rotation VARCHAR(32)"))
            if "host_sites" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_sites JSON"))
            if "host_recurrence" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_recurrence VARCHAR(16)"))
            if "host_nation_id" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_nation_id INTEGER"))
            if "host_ballpark_id" not in tournament_columns:
                conn.execute(text("ALTER TABLE tournaments ADD COLUMN host_ballpark_id INTEGER"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tournaments_host_nation_id "
                    "ON tournaments (host_nation_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tournaments_host_ballpark_id "
                    "ON tournaments (host_ballpark_id)"
                )
            )


def _migrate_games_home_venue_city(table_names: set[str]) -> None:
    """Add home_venue_city column to games if missing."""
    from sqlalchemy import inspect, text

    if "games" not in table_names:
        return

    inspector = inspect(engine)
    game_columns = {column["name"] for column in inspector.get_columns("games")}
    with engine.begin() as conn:
        if "home_venue_city" not in game_columns:
            conn.execute(text("ALTER TABLE games ADD COLUMN home_venue_city VARCHAR(120)"))


def _sqlite_table_columns(conn, table: str) -> set[str]:
    """Return column names for a SQLite table via PRAGMA (fresh, no inspector cache)."""
    rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {row[1] for row in rows}


def _migrate_team_ballpark_binding(table_names: set[str]) -> None:
    """Add teams.ballpark_id and team_ballpark_history; backfill club bindings.

    Runs on every init_db / world activate so older .sim saves gain the column
    before any ORM Team SELECT (which always projects ballpark_id).
    """
    from sqlalchemy import inspect, text

    # Re-read live table list — create_all / prior migrators may have added tables
    # after the snapshot taken at the start of _ensure_schema_upgrades.
    inspector = inspect(engine)
    live_tables = set(inspector.get_table_names()) | set(table_names)

    if "teams" in live_tables:
        with engine.begin() as conn:
            team_columns = _sqlite_table_columns(conn, "teams")
            if "ballpark_id" not in team_columns:
                # Plain: nullable FK; unbound clubs use neutral 100 park factors.
                conn.execute(text("ALTER TABLE teams ADD COLUMN ballpark_id INTEGER"))
        with engine.begin() as conn:
            team_columns = _sqlite_table_columns(conn, "teams")
            if "ballpark_id" in team_columns:
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_teams_ballpark_id "
                        "ON teams (ballpark_id)"
                    )
                )
        _migrate_team_home_venue_and_debut(live_tables)

    live_tables = set(inspect(engine).get_table_names())
    if "team_ballpark_history" not in live_tables:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE team_ballpark_history (
                        id INTEGER PRIMARY KEY,
                        team_id INTEGER NOT NULL REFERENCES teams(id),
                        ballpark_id INTEGER NOT NULL REFERENCES ballparks(id),
                        start_season INTEGER NOT NULL,
                        end_season INTEGER
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_history_team_id "
                    "ON team_ballpark_history (team_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_history_ballpark_id "
                    "ON team_ballpark_history (ballpark_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_history_team_active "
                    "ON team_ballpark_history (team_id, end_season)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_history_ballpark "
                    "ON team_ballpark_history (ballpark_id)"
                )
            )

    # Backfill club → park bindings for existing worlds after schema upgrade.
    try:
        from backend.team_ballpark import bind_club_team_ballparks

        with SessionLocal() as db:
            if bind_club_team_ballparks(db):
                db.commit()
    except Exception:
        # Plain: ballparks may not be seeded yet on first boot; seed repair fills later.
        pass


def _migrate_ballpark_slot_tables(table_names: set[str]) -> None:
    """Create many-to-many ballpark slot tables for team/tournament rotation."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    live_tables = set(inspector.get_table_names()) | set(table_names)

    if "team_ballpark_slots" not in live_tables:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE team_ballpark_slots (
                        id INTEGER PRIMARY KEY,
                        team_id INTEGER NOT NULL REFERENCES teams(id),
                        ballpark_id INTEGER NOT NULL REFERENCES ballparks(id),
                        slot_order INTEGER NOT NULL DEFAULT 0,
                        UNIQUE (team_id, ballpark_id),
                        UNIQUE (team_id, slot_order)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_slots_team_id "
                    "ON team_ballpark_slots (team_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_team_ballpark_slots_ballpark_id "
                    "ON team_ballpark_slots (ballpark_id)"
                )
            )

    if "tournament_ballpark_slots" not in live_tables:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE tournament_ballpark_slots (
                        id INTEGER PRIMARY KEY,
                        tournament_id INTEGER NOT NULL REFERENCES tournaments(id),
                        ballpark_id INTEGER NOT NULL REFERENCES ballparks(id),
                        slot_order INTEGER NOT NULL DEFAULT 0,
                        UNIQUE (tournament_id, ballpark_id),
                        UNIQUE (tournament_id, slot_order)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tournament_ballpark_slots_tournament_id "
                    "ON tournament_ballpark_slots (tournament_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tournament_ballpark_slots_ballpark_id "
                    "ON tournament_ballpark_slots (ballpark_id)"
                )
            )


def _migrate_team_home_venue_and_debut(table_names: set[str]) -> None:
    """Add home-venue policy and expansion debut season; drop 0-0 history before debut."""
    from sqlalchemy import inspect, text

    if "teams" not in table_names and "teams" not in set(inspect(engine).get_table_names()):
        return

    with engine.begin() as conn:
        team_columns = _sqlite_table_columns(conn, "teams")
        if "home_venue_policy" not in team_columns:
            conn.execute(
                text(
                    "ALTER TABLE teams ADD COLUMN home_venue_policy VARCHAR(16) "
                    "NOT NULL DEFAULT 'own'"
                )
            )
        if "debut_season" not in team_columns:
            conn.execute(text("ALTER TABLE teams ADD COLUMN debut_season INTEGER"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_teams_debut_season ON teams (debut_season)"
                )
            )
        if "ties" not in team_columns:
            # Team ORM always selects ties. Legacy files predate that column.
            conn.execute(text("ALTER TABLE teams ADD COLUMN ties INTEGER NOT NULL DEFAULT 0"))

    _backfill_expansion_debuts()


def _backfill_expansion_debuts() -> None:
    """Stamp debut_season from expansion events and remove pre-debut 0-0 archive rows."""
    from sqlalchemy import inspect, select

    from backend.models import FranchiseEvent, Team, TeamSeasonHistory

    if "franchise_events" not in set(inspect(engine).get_table_names()):
        return
    with SessionLocal() as db:
        events = db.scalars(
            select(FranchiseEvent).where(FranchiseEvent.event_type == "expansion")
        ).all()
        for event in events:
            if event.team_id is None:
                continue
            team = db.get(Team, event.team_id)
            if team is None:
                continue
            debut = int(event.effective_season)
            if team.debut_season is None or int(team.debut_season) > debut:
                team.debut_season = debut
        db.flush()
        debutants = db.scalars(select(Team).where(Team.debut_season.is_not(None))).all()
        for team in debutants:
            rows = db.scalars(
                select(TeamSeasonHistory).where(
                    TeamSeasonHistory.team_id == team.id,
                    TeamSeasonHistory.season < int(team.debut_season),
                )
            ).all()
            for row in rows:
                if int(row.wins or 0) == 0 and int(row.losses or 0) == 0:
                    db.delete(row)
        db.commit()


def _migrate_teams_city_column(table_names: set[str]) -> None:
    """Add city column to teams and backfill from team name."""
    from sqlalchemy import inspect, text

    if "teams" not in table_names:
        return

    inspector = inspect(engine)
    team_columns = {column["name"] for column in inspector.get_columns("teams")}
    with engine.begin() as conn:
        if "city" not in team_columns:
            conn.execute(text("ALTER TABLE teams ADD COLUMN city VARCHAR(120)"))
            conn.execute(text("UPDATE teams SET city = name WHERE city IS NULL"))


def _migrate_nation_ratings_table(table_names: set[str]) -> None:
    """Create nation_ratings table for Elo-style international rankings."""
    from sqlalchemy import text

    if "nation_ratings" in table_names:
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE nation_ratings (
                    nation_id INTEGER PRIMARY KEY REFERENCES nations(id),
                    rating FLOAT NOT NULL DEFAULT 1500.0,
                    games_played INTEGER NOT NULL DEFAULT 0,
                    legacy_points INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )



def _migrate_club_power_ratings_table(table_names: set[str]) -> None:
    """Create club_power_ratings table for Elo-style club power rankings (SIM-248)."""
    from sqlalchemy import text

    if "club_power_ratings" in table_names:
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE club_power_ratings (
                    team_id INTEGER PRIMARY KEY REFERENCES teams(id),
                    rating FLOAT NOT NULL DEFAULT 1500.0,
                    games_played INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )


def _migrate_custom_regions_tables(table_names: set[str]) -> None:
    """Create custom_regions + membership tables for user-defined league regions."""
    from sqlalchemy import inspect, text

    if "custom_regions" not in table_names:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE custom_regions (
                        id INTEGER PRIMARY KEY,
                        name VARCHAR(120) NOT NULL UNIQUE,
                        sort_order INTEGER NOT NULL DEFAULT 100
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_custom_regions_name ON custom_regions (name)"))

    # Re-inspect in case we just created custom_regions
    inspector = inspect(engine)
    current_tables = set(inspector.get_table_names())
    if "custom_region_nations" not in current_tables:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE custom_region_nations (
                        id INTEGER PRIMARY KEY,
                        region_id INTEGER NOT NULL REFERENCES custom_regions(id) ON DELETE CASCADE,
                        nation_name VARCHAR(120) NOT NULL,
                        CONSTRAINT uq_custom_region_nation UNIQUE (region_id, nation_name)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_custom_region_nations_region_id "
                    "ON custom_region_nations (region_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_custom_region_nations_nation_name "
                    "ON custom_region_nations (nation_name)"
                )
            )


def _migrate_leagues_region_column_width(table_names: set[str]) -> None:
    """Widen leagues.region for custom names (SQLite ignores VARCHAR length; no-op there)."""
    from sqlalchemy import inspect, text

    if "leagues" not in table_names or IS_SQLITE:
        return
    inspector = inspect(engine)
    columns = {column["name"]: column for column in inspector.get_columns("leagues")}
    region_col = columns.get("region")
    if region_col is None:
        return
    col_type = str(region_col.get("type") or "").upper()
    if "120" in col_type or "TEXT" in col_type:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE leagues ALTER COLUMN region TYPE VARCHAR(120)"))


def _migrate_qualifier_spots_table(inspector, table_names: set[str]) -> None:
    """Create qualifier_spots table, migrating data from legacy gac_qualifier_spots if present."""
    from sqlalchemy import text

    if "qualifier_spots" not in table_names:
        with engine.begin() as conn:
            if "gac_qualifier_spots" in table_names:
                conn.execute(
                    text(
                        """
                        CREATE TABLE qualifier_spots (
                            id INTEGER PRIMARY KEY,
                            target_season INTEGER NOT NULL,
                            target_tournament_id INTEGER REFERENCES tournaments(id),
                            source_tournament_id INTEGER REFERENCES tournaments(id),
                            source_league_id INTEGER REFERENCES leagues(id),
                            qualifier_type VARCHAR(32) NOT NULL,
                            spots INTEGER NOT NULL DEFAULT 1,
                            notes TEXT,
                            assigned_team_id INTEGER REFERENCES teams(id),
                            status VARCHAR(32) NOT NULL DEFAULT 'pending'
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO qualifier_spots (
                            id, target_season, target_tournament_id, source_tournament_id,
                            source_league_id, qualifier_type, spots, notes, assigned_team_id, status
                        )
                        SELECT
                            g.id,
                            g.gac_season,
                            (
                                SELECT t.id FROM tournaments t
                                WHERE t.season = g.gac_season AND t.phase = 'gac'
                                ORDER BY t.id LIMIT 1
                            ),
                            g.source_tournament_id,
                            g.source_league_id,
                            g.qualifier_type,
                            g.spots,
                            g.notes,
                            g.assigned_team_id,
                            g.status
                        FROM gac_qualifier_spots g
                        """
                    )
                )
            else:
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS qualifier_spots (
                            id INTEGER PRIMARY KEY,
                            target_season INTEGER NOT NULL,
                            target_tournament_id INTEGER REFERENCES tournaments(id),
                            source_tournament_id INTEGER REFERENCES tournaments(id),
                            source_league_id INTEGER REFERENCES leagues(id),
                            qualifier_type VARCHAR(32) NOT NULL,
                            spots INTEGER NOT NULL DEFAULT 1,
                            notes TEXT,
                            assigned_team_id INTEGER REFERENCES teams(id),
                            status VARCHAR(32) NOT NULL DEFAULT 'pending'
                        )
                        """
                    )
                )

    # Always ensure indexes exist (including DBs migrated from legacy GAC table).
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_qualifier_spots_season_status ON qualifier_spots (target_season, status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_qualifier_spots_target_tournament ON qualifier_spots (target_tournament_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_qualifier_spots_source_tournament ON qualifier_spots (source_tournament_id)"))

    from sqlalchemy import inspect as inspect_engine

    fresh = inspect_engine(engine)
    if "qualifier_spots" in set(fresh.get_table_names()):
        columns = {column["name"] for column in fresh.get_columns("qualifier_spots")}
        if "target_series_key" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE qualifier_spots ADD COLUMN target_series_key VARCHAR(80)"))
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_qualifier_spots_series_key "
                        "ON qualifier_spots (target_series_key)"
                    )
                )


def _migrate_postseason_i_phase(table_names: set[str]) -> None:
    """Rename legacy 'playoffs' phase labels to postseason_i / postseason_ii."""
    from sqlalchemy import text

    with engine.begin() as conn:
        if "season_calendar" in table_names:
            conn.execute(text("UPDATE season_calendar SET phase = 'postseason_i' WHERE phase = 'playoffs'"))
            conn.execute(
                text(
                    """
                    INSERT INTO season_calendar (season, phase, status, start_day, end_day, start_date, end_date)
                    SELECT season, 'postseason_ii', 'pending', 1, 31, NULL, NULL
                    FROM season_calendar
                    WHERE phase = 'gac'
                      AND NOT EXISTS (
                          SELECT 1 FROM season_calendar ps2
                          WHERE ps2.season = season_calendar.season AND ps2.phase = 'postseason_ii'
                      )
                    """
                )
            )
        if "current_season_state" in table_names:
            conn.execute(text("UPDATE current_season_state SET current_phase = 'postseason_i' WHERE current_phase = 'playoffs'"))
        if "tournaments" in table_names:
            conn.execute(text("UPDATE tournaments SET phase = 'postseason_i' WHERE phase = 'playoffs'"))
            conn.execute(text("UPDATE tournaments SET type = 'postseason_i' WHERE type = 'postseason'"))


def _migrate_performance_indexes(table_names: set[str]) -> None:
    """Create composite indexes that speed calendar, schedule, and tournament lookups."""
    from sqlalchemy import text

    index_statements: list[tuple[str, str]] = []
    if "games" in table_names:
        index_statements.extend(
            [
                (
                    "ix_games_season_status_type_date",
                    "CREATE INDEX IF NOT EXISTS ix_games_season_status_type_date ON games (season, status, game_type, date)",
                ),
                (
                    "ix_games_league_status_date_id",
                    "CREATE INDEX IF NOT EXISTS ix_games_league_status_date_id ON games (league_id, status, date, id)",
                ),
            ]
        )
    if "tournaments" in table_names:
        index_statements.append(
            (
                "ix_tournaments_season_phase_status",
                "CREATE INDEX IF NOT EXISTS ix_tournaments_season_phase_status ON tournaments (season, phase, status, id)",
            )
        )
    if "tournament_games" in table_names:
        index_statements.extend(
            [
                (
                    "ix_tournament_games_stage_group_round",
                    "CREATE INDEX IF NOT EXISTS ix_tournament_games_stage_group_round ON tournament_games (stage_id, group_id, round_number)",
                ),
                (
                    "ix_tournament_games_stage_slot",
                    "CREATE INDEX IF NOT EXISTS ix_tournament_games_stage_slot ON tournament_games (stage_id, bracket_slot)",
                ),
            ]
        )
    if "box_score_line_players" in table_names:
        index_statements.append(
            (
                "ix_box_score_team_pitcher_game",
                "CREATE INDEX IF NOT EXISTS ix_box_score_team_pitcher_game ON box_score_line_players (team_id, is_pitcher, game_id)",
            )
        )
    if "players" in table_names:
        index_statements.extend(
            [
                (
                    "ix_players_team_position_active",
                    "CREATE INDEX IF NOT EXISTS ix_players_team_position_active ON players (team_id, position, is_active)",
                ),
                (
                    "ix_players_nation_active",
                    "CREATE INDEX IF NOT EXISTS ix_players_nation_active ON players (nation_id, is_active)",
                ),
                (
                    "ix_players_secondary_nation_active",
                    "CREATE INDEX IF NOT EXISTS ix_players_secondary_nation_active "
                    "ON players (secondary_nation_id, is_active)",
                ),
                (
                    "ix_players_nt_locked_nation",
                    "CREATE INDEX IF NOT EXISTS ix_players_nt_locked_nation "
                    "ON players (nt_locked_nation_id)",
                ),
                (
                    "ix_players_nt_duty_nation",
                    "CREATE INDEX IF NOT EXISTS ix_players_nt_duty_nation "
                    "ON players (nt_duty_nation_id)",
                ),
                (
                    "ix_players_status_nation_age",
                    "CREATE INDEX IF NOT EXISTS ix_players_status_nation_age "
                    "ON players (player_status, nation_id, age)",
                ),
            ]
        )
    if "player_season_stats" in table_names:
        index_statements.extend(
            [
                (
                    "ix_player_stats_batting",
                    "CREATE INDEX IF NOT EXISTS ix_player_stats_batting ON player_season_stats (season, ops_plus, avg, hr)",
                ),
                (
                    "ix_player_stats_pitching",
                    "CREATE INDEX IF NOT EXISTS ix_player_stats_pitching ON player_season_stats (season, era_plus, whip, so)",
                ),
                (
                    "ix_player_stats_team_season",
                    "CREATE INDEX IF NOT EXISTS ix_player_stats_team_season ON player_season_stats (team_id, season)",
                ),
            ]
        )
    if "tournament_entries" in table_names:
        index_statements.append(
            (
                "ix_tournament_entries_stage_status",
                "CREATE INDEX IF NOT EXISTS ix_tournament_entries_stage_status ON tournament_entries (stage_id, status)",
            )
        )

    if not index_statements:
        return

    with engine.begin() as conn:
        for _, ddl in index_statements:
            conn.execute(text(ddl))


def _migrate_transaction_log_table(table_names: set[str]) -> None:
    """SIM-261: chronological transaction ledger for signings, retirements, and future moves."""
    from sqlalchemy import inspect, text

    if "transaction_log" not in table_names:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE transaction_log (
                        id INTEGER PRIMARY KEY,
                        season INTEGER NOT NULL,
                        event_type VARCHAR(32) NOT NULL,
                        headline VARCHAR(255) NOT NULL,
                        detail TEXT,
                        team_id INTEGER REFERENCES teams(id),
                        player_id INTEGER REFERENCES players(id),
                        nation_id INTEGER REFERENCES nations(id),
                        payload JSON NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_transaction_log_season_created "
                "ON transaction_log (season, created_at)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_transaction_log_team_season "
                "ON transaction_log (team_id, season)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_transaction_log_player_season "
                "ON transaction_log (player_id, season)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_transaction_log_nation_season "
                "ON transaction_log (nation_id, season)"
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_transaction_log_event_type ON transaction_log (event_type)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_transaction_log_season ON transaction_log (season)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_transaction_log_created_at ON transaction_log (created_at)")
        )


def _migrate_offseason_applied_season(table_names: set[str]) -> None:
    """SIM-45: persist which season year already confirmed offseason movement/BQ."""
    from sqlalchemy import inspect, text

    if "current_season_state" not in table_names:
        return
    columns = {column["name"] for column in inspect(engine).get_columns("current_season_state")}
    if "offseason_applied_season" in columns:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE current_season_state ADD COLUMN offseason_applied_season INTEGER"))


def _purge_showcase_surfaces(table_names: set[str]) -> None:
    """SIM-348: delete leftover showcase tournaments, exhibitions, games, and All-Star awards."""
    from sqlalchemy import inspect, text

    live_tables = set(inspect(engine).get_table_names()) | set(table_names)
    if not live_tables.intersection({"tournaments", "games", "season_awards", "showcase_exhibitions", "simulation_results", "teams"}):
        return

    def _purge_game_ids(conn, game_ids: list[int]) -> None:
        if not game_ids:
            return
        for table, column in (
            ("tournament_games", "game_id"),
            ("game_logs", "game_id"),
            ("game_play_archives", "game_id"),
            ("box_score_line_players", "game_id"),
        ):
            if table in live_tables:
                conn.execute(
                    text(f"DELETE FROM {table} WHERE {column} IN ({','.join(str(i) for i in game_ids)})")
                )
        if "player_milestones" in live_tables:
            conn.execute(
                text(
                    "UPDATE player_milestones SET game_id = NULL "
                    f"WHERE game_id IN ({','.join(str(i) for i in game_ids)})"
                )
            )
        conn.execute(text(f"DELETE FROM games WHERE id IN ({','.join(str(i) for i in game_ids)})"))

    with engine.begin() as conn:
        showcase_ids: list[int] = []
        if "tournaments" in live_tables:
            showcase_ids = [
                int(row[0])
                for row in conn.execute(text("SELECT id FROM tournaments WHERE type = 'showcase'")).all()
            ]
        for tournament_id in showcase_ids:
            stage_ids = []
            if "tournament_stages" in live_tables:
                stage_ids = [
                    int(row[0])
                    for row in conn.execute(
                        text("SELECT id FROM tournament_stages WHERE tournament_id = :tid"),
                        {"tid": tournament_id},
                    ).all()
                ]
            game_ids: list[int] = []
            if stage_ids and "tournament_games" in live_tables:
                placeholders = ",".join(str(i) for i in stage_ids)
                game_ids.extend(
                    int(row[0])
                    for row in conn.execute(
                        text(f"SELECT game_id FROM tournament_games WHERE stage_id IN ({placeholders})")
                    ).all()
                    if row[0] is not None
                )
            if "games" in live_tables:
                game_ids.extend(
                    int(row[0])
                    for row in conn.execute(
                        text("SELECT id FROM games WHERE tournament_id = :tid"),
                        {"tid": tournament_id},
                    ).all()
                )
            if "qualifier_spots" in live_tables:
                conn.execute(
                    text(
                        "DELETE FROM qualifier_spots WHERE source_tournament_id = :tid "
                        "OR target_tournament_id = :tid"
                    ),
                    {"tid": tournament_id},
                )
            if "berth_recipes" in live_tables:
                conn.execute(
                    text("DELETE FROM berth_recipes WHERE source_tournament_id = :tid"),
                    {"tid": tournament_id},
                )
            if stage_ids:
                placeholders = ",".join(str(i) for i in stage_ids)
                if "tournament_advancement_rules" in live_tables:
                    conn.execute(
                        text(
                            "DELETE FROM tournament_advancement_rules "
                            f"WHERE from_stage_id IN ({placeholders}) OR to_stage_id IN ({placeholders})"
                        )
                    )
                for table in ("tournament_games", "tournament_entries", "tournament_groups", "tournament_stages"):
                    if table in live_tables:
                        column = "stage_id" if table != "tournament_stages" else "id"
                        conn.execute(text(f"DELETE FROM {table} WHERE {column} IN ({placeholders})"))
            if "youth_roster_slots" in live_tables:
                conn.execute(
                    text("DELETE FROM youth_roster_slots WHERE tournament_id = :tid"),
                    {"tid": tournament_id},
                )
            _purge_game_ids(conn, sorted(set(game_ids)))
            if "season_schedule" in live_tables:
                conn.execute(
                    text("DELETE FROM season_schedule WHERE tournament_id = :tid"),
                    {"tid": tournament_id},
                )
            conn.execute(text("DELETE FROM tournaments WHERE id = :tid"), {"tid": tournament_id})

        if "games" in live_tables:
            game_ids = [
                int(row[0])
                for row in conn.execute(text("SELECT id FROM games WHERE game_type = 'showcase'")).all()
            ]
            _purge_game_ids(conn, game_ids)

        if "season_awards" in live_tables:
            conn.execute(
                text(
                    "DELETE FROM season_awards WHERE award_type = 'all_star' "
                    "OR slot_key LIKE 'showcase:%'"
                )
            )

        if "simulation_results" in live_tables:
            conn.execute(text("DELETE FROM simulation_results WHERE result_type = 'showcase'"))

        shell_ids: list[int] = []
        if "showcase_exhibitions" in live_tables:
            rows = conn.execute(
                text(
                    "SELECT home_shell_team_id, away_shell_team_id, game_id "
                    "FROM showcase_exhibitions"
                )
            ).all()
            leftover_games: list[int] = []
            for home_id, away_id, game_id in rows:
                if home_id is not None:
                    shell_ids.append(int(home_id))
                if away_id is not None:
                    shell_ids.append(int(away_id))
                if game_id is not None:
                    leftover_games.append(int(game_id))
            _purge_game_ids(conn, sorted(set(leftover_games)))
            conn.execute(text("DROP TABLE IF EXISTS showcase_exhibitions"))

        if "teams" in live_tables:
            ids = sorted(set(shell_ids))
            if ids:
                conn.execute(text(f"DELETE FROM teams WHERE id IN ({','.join(str(i) for i in ids)})"))
            conn.execute(text("DELETE FROM teams WHERE abbreviation LIKE 'ZXS%'"))


def _migrate_simulation_jobs_table(table_names: set[str]) -> None:
    """Create/upgrade the durable simulation_jobs table used by background bulk sim."""
    from sqlalchemy import inspect, text

    if "simulation_jobs" not in table_names:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE simulation_jobs (
                        id INTEGER PRIMARY KEY,
                        job_type VARCHAR(32) NOT NULL,
                        request_payload JSON NOT NULL,
                        status VARCHAR(32) NOT NULL DEFAULT 'queued',
                        progress_current INTEGER NOT NULL DEFAULT 0,
                        progress_total INTEGER,
                        progress_message VARCHAR(255),
                        result_payload JSON,
                        error_message TEXT,
                        cancel_requested BOOLEAN NOT NULL DEFAULT 0,
                        worker_pid INTEGER,
                        heartbeat_at DATETIME,
                        created_at DATETIME NOT NULL,
                        started_at DATETIME,
                        finished_at DATETIME
                    )
                    """
                )
            )
    else:
        inspector = inspect(engine)
        columns = {column["name"] for column in inspector.get_columns("simulation_jobs")}
        with engine.begin() as conn:
            if "worker_pid" not in columns:
                conn.execute(text("ALTER TABLE simulation_jobs ADD COLUMN worker_pid INTEGER"))
            if "heartbeat_at" not in columns:
                conn.execute(text("ALTER TABLE simulation_jobs ADD COLUMN heartbeat_at DATETIME"))

    with engine.begin() as conn:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_simulation_jobs_status_created ON simulation_jobs (status, created_at)")
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_simulation_jobs_job_type ON simulation_jobs (job_type)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_simulation_jobs_status ON simulation_jobs (status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_simulation_jobs_created_at ON simulation_jobs (created_at)"))

