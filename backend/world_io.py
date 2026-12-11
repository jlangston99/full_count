"""
FILE GUIDE — world save / load / template I/O
=============================================
What this file does:
    Manages .sim save files under saves/ and templates/, the .active.json pointer,
    dirty tracking, built-in template generation, and activating a world for play.

Who calls it:
    backend.routers.world, main.py lifespan, sim reset-world, season state.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import DEFAULT_DB_FILENAME, LEGACY_DB_FILENAME, ROOT_DIR, get_settings
from backend.database import (
    SessionLocal,
    get_active_db_path,
    init_db,
    rebind_engine,
    release_sim_path,
    sqlite_url_for_path,
    sync_sqlite_schema_on_engine,
)
from backend.models import CurrentSeasonState, WorldMeta
from backend.seed_data import BUILTIN_TEMPLATES, temporary_seed_profile

ACTIVE_POINTER_NAME = ".active.json"
SIM_SUFFIX = ".sim"
GEOGRAPHY_STAMP_NAME = ".geography_stamp"
# Bump when builtin seed layout changes independently of geography.xml (e.g. WC gate).
BUILTIN_SEED_LAYOUT_VERSION = "2"


# --- Section: Paths and pointer ---


def saves_dir() -> Path:
    path = Path(get_settings().saves_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def templates_dir() -> Path:
    path = Path(get_settings().templates_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def active_pointer_path() -> Path:
    return saves_dir() / ACTIVE_POINTER_NAME


def ensure_world_dirs() -> None:
    saves_dir()
    templates_dir()


def _read_active_pointer() -> dict[str, Any]:
    path = active_pointer_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_active_pointer(*, path: Path | None, dirty: bool = False) -> None:
    payload = {
        "path": str(path.resolve()) if path is not None else None,
        "dirty": bool(dirty),
    }
    active_pointer_path().write_text(json.dumps(payload, indent=2), encoding="utf-8")


def is_dirty() -> bool:
    return bool(_read_active_pointer().get("dirty"))


def mark_dirty() -> None:
    pointer = _read_active_pointer()
    active_path = pointer.get("path")
    if not active_path:
        current = get_active_db_path()
        if current is None:
            return
        active_path = str(current)
    _write_active_pointer(path=Path(active_path), dirty=True)


def clear_dirty() -> None:
    pointer = _read_active_pointer()
    active_path = pointer.get("path") or (str(get_active_db_path()) if get_active_db_path() else None)
    if not active_path:
        return
    _write_active_pointer(path=Path(active_path), dirty=False)


def has_active_world() -> bool:
    path = get_active_db_path()
    if path is None or not path.is_file():
        return False
    if path.name == ".unbound.sqlite3":
        return False
    with SessionLocal() as db:
        return db.get(CurrentSeasonState, 1) is not None


# --- Section: Filename helpers ---


def safe_sim_stem(name: str) -> str:
    cleaned = re.sub(r"[^\w\s\-'.()]+", "", name, flags=re.UNICODE).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "Untitled World"
    return cleaned[:100]


def save_path_for_name(name: str) -> Path:
    return saves_dir() / f"{safe_sim_stem(name)}{SIM_SUFFIX}"


def template_path_for_name(name: str) -> Path:
    return templates_dir() / f"{safe_sim_stem(name)}{SIM_SUFFIX}"


def resolve_managed_path(
    relative_or_absolute: str,
    *,
    allow_templates: bool = True,
    must_exist: bool = True,
) -> Path:
    """Resolve a user-selected path and require it under saves/ or templates/."""
    raw = Path(relative_or_absolute)
    candidate = raw if raw.is_absolute() else (ROOT_DIR / raw)
    candidate = candidate.resolve()
    saves = saves_dir().resolve()
    templates = templates_dir().resolve()
    under_saves = saves in candidate.parents or candidate.parent == saves
    under_templates = templates in candidate.parents or candidate.parent == templates
    if under_saves or (allow_templates and under_templates):
        if candidate.suffix.lower() != SIM_SUFFIX:
            raise ValueError("World files must use the .sim extension.")
        if must_exist and not candidate.is_file():
            raise FileNotFoundError(f"World file not found: {candidate}")
        return candidate
    raise ValueError("World path must be inside the managed saves/ or templates/ folder.")


def is_builtin_template_path(path: Path) -> bool:
    resolved = Path(path).resolve()
    return any(
        (templates_dir() / builtin["filename"]).resolve() == resolved for builtin in BUILTIN_TEMPLATES
    )


SAVE_IN_USE_MESSAGE = (
    "Save is in use — close other game or server instances that might have this "
    "file open, then retry."
)


class SimFileInUseError(OSError):
    """Raised when a .sim (or WAL/SHM sidecar) remains locked after retries."""

    def __init__(self, path: Path, *, cause: BaseException | None = None) -> None:
        self.path = Path(path)
        self.cause = cause
        super().__init__(SAVE_IN_USE_MESSAGE)


def _prepare_for_world_checkpoint() -> None:
    """Stop parallel sim workers before checkpoint/copy so snapshots do not hold locks."""
    try:
        from backend.sim.parallel_day import shutdown_day_worker_pool

        shutdown_day_worker_pool(wait=True)
    except Exception:
        pass
    __import__("gc").collect()


def _is_file_in_use_error(exc: BaseException) -> bool:
    """True for Windows WinError 32 / equivalent lock errors."""
    if getattr(exc, "winerror", None) == 32:
        return True
    message = str(exc).lower()
    return (
        "winerror 32" in message
        or "being used by another process" in message
        or "resource busy" in message
        or "text file busy" in message
    )


def _unlink_with_retry(path: Path, *, attempts: int = 24, base_delay: float = 0.1) -> None:
    """Unlink a path, retrying when Windows reports the file is in use.

    Default budget is long enough for brief AV / Explorer / WAL settle races
    (~30s cumulative) without hanging forever.
    """
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if not _is_file_in_use_error(exc):
                raise
            last_error = exc
            # Re-attempt WAL release between unlinks — lock may clear mid-retry.
            if attempt > 0 and attempt % 3 == 0:
                raw = str(path)
                base = Path(raw[: -len("-wal")]) if raw.endswith("-wal") else (
                    Path(raw[: -len("-shm")]) if raw.endswith("-shm") else path
                )
                try:
                    release_sim_path(base)
                except Exception:
                    pass
                __import__("gc").collect()
            time.sleep(base_delay * (2 ** min(attempt, 5)))
    raise SimFileInUseError(path, cause=last_error) from last_error


def _unlink_sim_sidecar(path: Path) -> None:
    """Remove a .sim and its WAL/SHM sidecars, with retry on file-in-use."""
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(path) + suffix) if suffix else path
        if side.exists():
            _unlink_with_retry(side)
    _unlink_meta_cache(path)
    from backend.sim.undo import discard_sim_checkpoint

    discard_sim_checkpoint(path)


# Module flag: calendar requests a post-commit overwrite of the active .sim.
_pending_year_end_quicksave = False


def request_year_end_quicksave() -> None:
    global _pending_year_end_quicksave
    _pending_year_end_quicksave = True


def flush_year_end_quicksave_if_pending() -> None:
    """After DB commit, overwrite the active save file when a year just ended."""
    global _pending_year_end_quicksave
    if not _pending_year_end_quicksave:
        return
    _pending_year_end_quicksave = False
    try:
        quicksave_active()
    except Exception:
        # Never fail the sim step because quicksave failed.
        pass


# --- Section: Metadata read/write ---


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _meta_cache_path(sim_path: Path) -> Path:
    """Sidecar JSON next to a .sim so listing never needs to open the database."""
    return Path(str(Path(sim_path).resolve()) + ".meta.json")


def _unlink_meta_cache(sim_path: Path) -> None:
    side = _meta_cache_path(sim_path)
    try:
        side.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _is_under_templates(sim_path: Path) -> bool:
    resolved = Path(sim_path).resolve()
    templates = templates_dir().resolve()
    return templates in resolved.parents or resolved.parent == templates


def _filesystem_sim_meta(sim_path: Path) -> dict[str, Any]:
    """List-safe meta from path alone — never opens the .sim."""
    resolved = Path(sim_path).resolve()
    under_templates = _is_under_templates(resolved)
    return {
        "name": resolved.stem,
        "kind": "template" if under_templates else "save",
        "source_template": None,
        "created_at": None,
        "saved_at": None,
        "season": None,
        "current_date": None,
        "path": str(resolved),
        "filename": resolved.name,
    }


def write_sim_meta_cache(sim_path: Path, meta: dict[str, Any]) -> None:
    """Persist list metadata beside ``sim_path`` (safe to call frequently)."""
    resolved = Path(sim_path).resolve()
    if not resolved.is_file() or resolved.name == ".unbound.sqlite3":
        return
    under_templates = _is_under_templates(resolved)
    payload = {
        "name": meta.get("name") or resolved.stem,
        "kind": meta.get("kind") or ("template" if under_templates else "save"),
        "source_template": meta.get("source_template"),
        "created_at": meta.get("created_at"),
        "saved_at": meta.get("saved_at"),
        "season": meta.get("season"),
        "current_date": meta.get("current_date"),
        "path": str(resolved),
        "filename": resolved.name,
    }
    side = _meta_cache_path(resolved)
    try:
        side.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except OSError:
        pass


def write_sim_meta_cache_for_active() -> None:
    """Snapshot active-world list meta before rebind/dispose (Windows lock safety)."""
    path = get_active_db_path()
    if path is None or not path.is_file() or path.name == ".unbound.sqlite3":
        return
    try:
        with SessionLocal() as db:
            meta_row = db.get(WorldMeta, 1)
            state = db.get(CurrentSeasonState, 1)
            payload = _filesystem_sim_meta(path)
            if meta_row is not None:
                payload["name"] = meta_row.name or payload["name"]
                payload["kind"] = meta_row.kind or payload["kind"]
                payload["source_template"] = meta_row.source_template
                payload["created_at"] = meta_row.created_at
                payload["saved_at"] = meta_row.saved_at
            if state is not None:
                payload["season"] = state.season
                payload["current_date"] = state.current_date
            write_sim_meta_cache(path, payload)
    except Exception:
        pass


def _read_meta_cache(sim_path: Path) -> dict[str, Any] | None:
    side = _meta_cache_path(sim_path)
    if not side.is_file():
        return None
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    base = _filesystem_sim_meta(sim_path)
    for key in ("name", "kind", "source_template", "created_at", "saved_at", "season", "current_date"):
        if key in data and data[key] is not None:
            base[key] = data[key]
    # Sidecars copied from saves carry kind=save; templates/ identity always wins for lists.
    if _is_under_templates(sim_path):
        base["kind"] = "template"
    return base


def read_sim_meta(sim_path: Path, *, open_database: bool = True) -> dict[str, Any]:
    """Read world_meta + season clock for a .sim.

    Prefer the sidecar cache. When ``open_database`` is False (World Gate list),
    never open inactive .sim files — that was locking Olympics on Windows while
    another save was active.
    """
    meta = _filesystem_sim_meta(sim_path)
    if not sim_path.is_file():
        return meta

    cached = _read_meta_cache(sim_path)
    if cached is not None:
        meta = cached

    active = get_active_db_path()
    try:
        is_active = active is not None and active.resolve() == Path(sim_path).resolve()
    except OSError:
        is_active = False

    if is_active:
        try:
            with SessionLocal() as db:
                row = db.get(WorldMeta, 1)
                state = db.get(CurrentSeasonState, 1)
                if row is not None:
                    meta["name"] = row.name or meta["name"]
                    meta["kind"] = row.kind or meta["kind"]
                    meta["source_template"] = row.source_template
                    meta["created_at"] = row.created_at
                    meta["saved_at"] = row.saved_at
                if state is not None:
                    meta["season"] = state.season
                    meta["current_date"] = state.current_date
            write_sim_meta_cache(sim_path, meta)
        except Exception:
            pass
        return meta

    if not open_database:
        return meta

    # Explicit open (rare): templates bootstrap / diagnostics only.
    try:
        with sqlite3.connect(f"file:{sim_path.resolve().as_posix()}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "world_meta" in tables:
                row = conn.execute(
                    "SELECT name, kind, source_template, created_at, saved_at FROM world_meta WHERE id = 1"
                ).fetchone()
                if row:
                    meta["name"] = row["name"] or meta["name"]
                    meta["kind"] = row["kind"] or meta["kind"]
                    meta["source_template"] = row["source_template"]
                    meta["created_at"] = row["created_at"]
                    meta["saved_at"] = row["saved_at"]
            if "current_season_state" in tables:
                row = conn.execute(
                    "SELECT season, current_date FROM current_season_state WHERE id = 1"
                ).fetchone()
                if row:
                    meta["season"] = row["season"]
                    meta["current_date"] = row["current_date"]
        write_sim_meta_cache(sim_path, meta)
    except sqlite3.Error:
        pass
    return meta


def upsert_world_meta(
    db: Session,
    *,
    name: str,
    kind: str = "save",
    source_template: str | None = None,
    touch_saved: bool = False,
) -> WorldMeta:
    row = db.get(WorldMeta, 1)
    now = _utc_now()
    if row is None:
        row = WorldMeta(
            id=1,
            name=name,
            kind=kind,
            source_template=source_template,
            created_at=now,
            saved_at=now if touch_saved else None,
        )
        db.add(row)
    else:
        row.name = name
        row.kind = kind
        if source_template is not None:
            row.source_template = source_template
        if touch_saved:
            row.saved_at = now
    db.flush()
    return row


def get_active_world_meta(db: Session | None = None) -> WorldMeta | None:
    if db is not None:
        return db.get(WorldMeta, 1)
    if not has_active_world():
        return None
    with SessionLocal() as session:
        return session.get(WorldMeta, 1)


def get_active_save_name(db: Session | None = None) -> str:
    meta = get_active_world_meta(db)
    if meta and meta.name:
        return meta.name
    return get_settings().save_name


# --- Section: Checkpoint / copy ---


def _is_sqlite_locked_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return "database is locked" in message or "database table is locked" in message


def checkpoint_active_db() -> None:
    """Flush WAL so the active .sim file is self-contained on disk."""
    _prepare_for_world_checkpoint()
    path = get_active_db_path()
    if path is None:
        return
    last_error: BaseException | None = None
    for attempt in range(24):
        try:
            with SessionLocal() as db:
                db.execute(text("PRAGMA wal_checkpoint(FULL)"))
                db.commit()
            return
        except Exception as exc:
            if not _is_sqlite_locked_error(exc):
                raise
            last_error = exc
            if attempt > 0 and attempt % 3 == 0:
                try:
                    release_sim_path(path)
                except Exception:
                    pass
                __import__("gc").collect()
            time.sleep(0.1 * (2 ** min(attempt, 5)))
    raise SimFileInUseError(path, cause=last_error) from last_error


def _copy2_with_retry(src: Path, dest: Path, *, attempts: int = 24, base_delay: float = 0.1) -> None:
    """Copy a file, retrying when Windows reports WinError 32 / file in use."""
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            shutil.copy2(src, dest)
            return
        except OSError as exc:
            if not _is_file_in_use_error(exc):
                raise
            last_error = exc
            if attempt > 0 and attempt % 3 == 0:
                try:
                    release_sim_path(src)
                except Exception:
                    pass
                __import__("gc").collect()
            time.sleep(base_delay * (2 ** min(attempt, 5)))
    raise SimFileInUseError(dest, cause=last_error) from last_error


@contextmanager
def _open_copied_sim(db_path: Path) -> Iterator[Session]:
    """Open a copied .sim with SIM-276 schema sync before any ORM SELECT.

    ``create_all`` does not ALTER existing tables. Templates saved before
    world_meta.verbose_pbp / rule_pack / … crash ``db.get(WorldMeta, 1)``
    if we stamp identity on a side engine before ``activate_sim``.
    """
    engine = create_engine(sqlite_url_for_path(db_path), future=True)
    try:
        sync_sqlite_schema_on_engine(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        with Session() as db:
            yield db
    finally:
        engine.dispose()


def _copy_sim(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    _unlink_sim_sidecar(dest)
    _copy2_with_retry(src, dest)
    for suffix in ("-wal", "-shm"):
        side_src = Path(str(src) + suffix)
        if side_src.exists():
            _copy2_with_retry(side_src, Path(str(dest) + suffix))
    src_meta = _meta_cache_path(src)
    if src_meta.is_file():
        try:
            payload = json.loads(src_meta.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                payload["path"] = str(dest.resolve())
                payload["filename"] = dest.name
                write_sim_meta_cache(dest, payload)
        except (OSError, json.JSONDecodeError):
            pass


def cleanup_orphaned_world_files() -> None:
    """Remove leftover .tmp-*.sim and orphaned -wal/-shm beside templates/saves.

    Does **not** open non-active ``.sim`` databases. Opening them to checkpoint
    re-locked inactive saves (e.g. Olympics) on Windows while another world was
    loaded. WAL for an inactive save is drained on next activate / release_sim_path.
    """
    for folder in (templates_dir(), saves_dir()):
        for tmp in folder.glob(f".tmp-*{SIM_SUFFIX}*"):
            try:
                tmp.unlink()
            except OSError:
                pass
        for path in folder.glob(f"*{SIM_SUFFIX}-wal"):
            base = Path(str(path)[: -len("-wal")])
            if not base.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass
        for path in folder.glob(f"*{SIM_SUFFIX}-shm"):
            base = Path(str(path)[: -len("-shm")])
            if not base.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass


# --- Section: Activate / status ---


def activate_sim(sim_path: Path, *, dirty: bool = False, run_repair: bool = False) -> dict[str, Any]:
    """Bind the live engine to ``sim_path`` and run schema init (optional data repair).

    Defaults to ``run_repair=False`` so mid-session load/switch and API boot stay
    fast. Schema migration still runs via ``init_db()``. Full ``repair_database``
    is opt-in (pass ``run_repair=True``, or set ``OOTP_BOOT_REPAIR=1`` for
    bootstrap) because on large v3 saves it can hang for minutes and spawn
    heavy workers before uvicorn reaches "Application startup complete".
    """
    resolved = Path(sim_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"World file not found: {resolved}")

    rebind_engine(resolved)
    init_db()
    from backend.seed import ensure_seeded

    ensure_seeded(run_repair=run_repair)
    _write_active_pointer(path=resolved, dirty=dirty)
    write_sim_meta_cache_for_active()
    return world_status()


def world_status() -> dict[str, Any]:
    pointer = _read_active_pointer()
    pointer_path = pointer.get("path")
    active = None
    if has_active_world():
        path = get_active_db_path()
        with SessionLocal() as db:
            meta = db.get(WorldMeta, 1)
            state = db.get(CurrentSeasonState, 1)
            nt_status = _nt_switch_status(meta)
            active = {
                "name": meta.name if meta else get_settings().save_name,
                "path": str(path) if path else None,
                "filename": path.name if path else None,
                "kind": meta.kind if meta else "save",
                "source_template": meta.source_template if meta else None,
                "season": state.season if state else None,
                "current_date": state.current_date.isoformat() if state and state.current_date else None,
                "created_at": meta.created_at.isoformat() if meta and meta.created_at else None,
                "saved_at": meta.saved_at.isoformat() if meta and meta.saved_at else None,
                # SIM-40: optional injuries (default off). Documented commissioner toggle.
                "injuries_enabled": bool(getattr(meta, "injuries_enabled", False)) if meta else False,
                # SIM-298: full play-by-play rows during bulk sim (default off).
                "verbose_pbp": bool(getattr(meta, "verbose_pbp", False)) if meta else False,
                **_bq_growth_status(meta),
                **nt_status,
                "rule_pack": _world_rule_pack_dict(meta),
                **_wbl_status(db),
            }
    return {
        "has_active": active is not None,
        "dirty": bool(pointer.get("dirty")),
        "active": active,
        "last_save_path": pointer_path,
        "can_continue": bool(
            pointer_path and Path(pointer_path).is_file() and Path(pointer_path).suffix.lower() == SIM_SUFFIX
        ),
        "saves_dir": str(saves_dir()),
        "templates_dir": str(templates_dir()),
    }




def _bq_growth_status(meta) -> dict:
    """Growth knobs and the milestone ladder for the commissioner panel."""
    from backend.bq_auto_adjust import (
        empty_world_ladder,
        growth_from_mapping,
        growth_to_dict,
        ladder_field_rows,
        ladder_kind_catalog,
        preset_growth,
        use_builtins_enabled,
    )

    if meta is None:
        growth = preset_growth("historic_slow")
        raw_ladder = None
        rows = ladder_field_rows(empty_world_ladder())
    else:
        stored = getattr(meta, "bq_growth", None)
        fallback = str(getattr(meta, "bq_spread_mode", None) or "historic_slow")
        if isinstance(stored, dict) and stored:
            growth = growth_from_mapping(stored, fallback=fallback)
        else:
            try:
                growth = preset_growth(fallback)
            except ValueError:
                growth = preset_growth("historic_slow")
        raw_ladder = getattr(meta, "bq_ladder", None)
        rows = ladder_field_rows(
            raw_ladder if isinstance(raw_ladder, dict) else empty_world_ladder()
        )
    return {
        "bq_spread_mode": growth.preset,
        "bq_spread_label": growth.label,
        "bq_growth": growth_to_dict(growth),
        "bq_ladder": rows,
        "bq_ladder_kinds": ladder_kind_catalog(),
        "bq_use_builtins": use_builtins_enabled(raw_ladder if isinstance(raw_ladder, dict) else None),
    }


def _nt_switch_status(meta) -> dict:
    """Derived year-lock boolean plus the SIM-303 switch mode for old and new saves."""
    from backend.nt_switch import policy_from_meta

    mode, param = policy_from_meta(meta)
    return {
        "one_nt_per_year": mode == "season",
        "nt_switch_mode": mode,
        "nt_switch_param": param,
    }


def _wbl_status(db) -> dict:
    """SIM-318: Big XII checkbox, and whether a ladder already exists for the nav."""
    from backend.wbl import wbl_status_payload

    payload = wbl_status_payload(db)
    db.commit()
    return payload


def _world_rule_pack_dict(meta) -> dict:
    from backend.rule_pack import pack_from_world, pack_to_dict

    return pack_to_dict(pack_from_world(meta))


def read_world_rule_pack() -> dict:
    """Current world pack plus built-in and saved presets. Safe when no world row exists yet."""
    from backend.rule_pack import list_presets, saved_presets_from_meta

    with SessionLocal() as db:
        meta = db.get(WorldMeta, 1)
        return {
            "pack": _world_rule_pack_dict(meta),
            "presets": list_presets(saved_presets_from_meta(meta)),
        }


def save_rule_preset(label: str, pack: dict) -> dict:
    """Store a named pack on the world so league, tournament, and world editors can reuse it."""
    from backend.rule_pack import (
        RulePackError,
        list_presets,
        new_saved_preset,
        overlay_pack,
        saved_presets_from_meta,
    )

    if not has_active_world():
        raise RuntimeError("No active world.")
    with SessionLocal() as db:
        meta = db.get(WorldMeta, 1)
        if meta is None:
            meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
            db.add(meta)
            db.flush()
        try:
            validated = overlay_pack(default_pack(), pack)
            existing = saved_presets_from_meta(meta)
            row = new_saved_preset(label, validated, existing)
        except RulePackError as exc:
            raise ValueError(str(exc)) from exc
        meta.saved_rule_presets = [*existing, row]
        db.commit()
        meta = db.get(WorldMeta, 1)
        return {
            "preset": {**row, "custom": True},
            "presets": list_presets(saved_presets_from_meta(meta)),
        }


def delete_rule_preset(preset_id: str) -> dict:
    """Remove a commissioner-saved preset. Built-in presets stay."""
    from backend.rule_pack import list_presets, saved_presets_from_meta

    if not has_active_world():
        raise RuntimeError("No active world.")
    key = str(preset_id or "").strip()
    if not key.startswith("custom_"):
        raise ValueError("Only saved presets can be deleted.")
    with SessionLocal() as db:
        meta = db.get(WorldMeta, 1)
        existing = saved_presets_from_meta(meta)
        kept = [item for item in existing if str(item.get("id") or "") != key]
        if len(kept) == len(existing):
            raise ValueError("Saved preset not found.")
        if meta is None:
            raise ValueError("Saved preset not found.")
        meta.saved_rule_presets = kept
        db.commit()
        return {"presets": list_presets(kept)}


def default_pack():
    from backend.rule_pack import default_rule_pack

    return default_rule_pack()


def update_world_settings(
    *,
    injuries_enabled: bool | None = None,
    verbose_pbp: bool | None = None,
    bq_spread_mode: str | None = None,
    bq_growth_preset: str | None = None,
    bq_growth: dict | None = None,
    bq_ladder: dict | None = None,
    one_nt_per_year: bool | None = None,
    nt_switch_mode: str | None = None,
    nt_switch_param: int | None = None,
    nt_switch_mode_set: bool = False,
    nt_switch_param_set: bool = False,
    rule_pack: dict | None = None,
    rule_pack_preset: str | None = None,
    rule_pack_set: bool = False,
    wbl_enabled: bool | None = None,
) -> dict:
    """Update commissioner world settings on the active save (SIM-40 / SIM-298 / SIM-292 / SIM-293)."""
    if not has_active_world():
        raise RuntimeError("No active world.")
    with SessionLocal() as db:
        from backend.bq_auto_adjust import set_bq_growth_preset, update_bq_growth, update_bq_ladder
        from backend.rule_pack import (
            RulePackError,
            overlay_pack,
            pack_from_world,
            pack_to_dict,
            preset_pack,
            saved_presets_from_meta,
        )
        from backend.sim.injuries import set_injuries_enabled, injuries_enabled as _inj_on
        from backend.sim.play_archive import set_verbose_pbp, verbose_pbp_enabled
        from backend.nt_switch import set_nt_switch_policy
        from backend.roster_utils import set_one_nt_per_year

        if injuries_enabled is not None:
            set_injuries_enabled(db, bool(injuries_enabled))
        if verbose_pbp is not None:
            set_verbose_pbp(db, bool(verbose_pbp))
        if bq_spread_mode is not None:
            set_bq_growth_preset(db, bq_spread_mode)
        if bq_growth_preset is not None:
            set_bq_growth_preset(db, bq_growth_preset)
        if bq_growth is not None:
            update_bq_growth(db, bq_growth)
        if bq_ladder is not None:
            update_bq_ladder(db, bq_ladder)
        if nt_switch_mode_set or nt_switch_param_set:
            set_nt_switch_policy(
                db,
                nt_switch_mode if nt_switch_mode_set else None,
                nt_switch_param,
                param_set=nt_switch_param_set,
            )
        elif one_nt_per_year is not None:
            set_one_nt_per_year(db, bool(one_nt_per_year))
        if rule_pack_set or rule_pack_preset:
            meta = db.get(WorldMeta, 1)
            if meta is None:
                meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
                db.add(meta)
                db.flush()
            try:
                if rule_pack_preset:
                    pack = preset_pack(rule_pack_preset, saved=saved_presets_from_meta(meta))
                    if isinstance(rule_pack, dict) and rule_pack:
                        pack = overlay_pack(pack, rule_pack)
                elif rule_pack is None:
                    meta.rule_pack = None
                    pack = None
                else:
                    pack = overlay_pack(pack_from_world(meta), rule_pack)
                if pack is not None:
                    meta.rule_pack = pack_to_dict(pack)
            except RulePackError as exc:
                raise ValueError(str(exc)) from exc
        if wbl_enabled is not None:
            from backend.wbl import apply_wbl_settings

            apply_wbl_settings(db, enabled=wbl_enabled)
        db.commit()
        meta = db.get(WorldMeta, 1)
        from backend.wbl import wbl_status_payload

        return {
            "injuries_enabled": _inj_on(db),
            "verbose_pbp": verbose_pbp_enabled(db),
            **_bq_growth_status(meta),
            **_nt_switch_status(meta),
            "rule_pack": _world_rule_pack_dict(meta),
            **wbl_status_payload(db),
        }


def list_saves() -> list[dict[str, Any]]:
    """List managed saves without opening inactive .sim databases."""
    items = []
    for path in sorted(saves_dir().glob(f"*{SIM_SUFFIX}")):
        items.append(read_sim_meta(path, open_database=False))
    return items


def list_templates() -> list[dict[str, Any]]:
    """List templates; prefer cache / builtins — avoid locking inactive files."""
    items = []
    for path in sorted(templates_dir().glob(f"*{SIM_SUFFIX}")):
        meta = read_sim_meta(path, open_database=False)
        builtin = next((b for b in BUILTIN_TEMPLATES if b["filename"] == path.name), None)
        if builtin:
            meta["id"] = builtin["id"]
            meta["description"] = builtin["description"]
            meta["builtin"] = True
            meta["name"] = builtin.get("name") or meta.get("name") or path.stem
            meta["kind"] = "template"
        else:
            meta["id"] = path.stem
            meta["description"] = None
            meta["builtin"] = False
        items.append(meta)
    return items


# --- Section: Save / load / new ---


def require_discard_or_clean(*, confirm_discard: bool) -> None:
    if is_dirty() and not confirm_discard:
        raise DirtyWorldError("Current world has unsaved changes.")


class DirtyWorldError(RuntimeError):
    """Raised when a destructive world switch needs confirm_discard=True."""


def save_world(name: str | None = None) -> dict[str, Any]:
    if not has_active_world():
        raise RuntimeError("No active world to save.")
    current = get_active_db_path()
    if current is None:
        raise RuntimeError("Active world has no filesystem path.")

    with SessionLocal() as db:
        meta = db.get(WorldMeta, 1)
        display_name = (name or (meta.name if meta else None) or get_settings().save_name).strip()
        upsert_world_meta(
            db,
            name=display_name,
            kind="save",
            source_template=meta.source_template if meta else None,
            touch_saved=True,
        )
        db.commit()

    checkpoint_active_db()
    target = save_path_for_name(display_name)
    if target.resolve() != current.resolve():
        _copy_sim(current, target)
        from backend.sim.undo import relocate_sim_checkpoint

        relocate_sim_checkpoint(current, target)
        activate_sim(target, dirty=False)
    else:
        clear_dirty()
    return world_status()


def save_as_template(name: str) -> dict[str, Any]:
    if not has_active_world():
        raise RuntimeError("No active world to save as a template.")
    current = get_active_db_path()
    if current is None:
        raise RuntimeError("Active world has no filesystem path.")

    display_name = name.strip()
    if not display_name:
        raise ValueError("Template name is required.")

    checkpoint_active_db()
    target = template_path_for_name(display_name)
    _copy_sim(current, target)

    # Patch meta on the template copy without disturbing the active engine.
    # _copy_sim also copies the source .meta.json (save name/kind); rewrite the
    # dest sidecar so list APIs (open_database=False) show the template identity.
    with _open_copied_sim(target) as db:
        row = upsert_world_meta(db, name=display_name, kind="template", touch_saved=True)
        db.commit()
        payload = _filesystem_sim_meta(target)
        payload["name"] = display_name
        payload["kind"] = "template"
        payload["source_template"] = row.source_template
        payload["created_at"] = row.created_at
        payload["saved_at"] = row.saved_at
        state = db.get(CurrentSeasonState, 1)
        if state is not None:
            payload["season"] = state.season
            payload["current_date"] = state.current_date
        write_sim_meta_cache(target, payload)

    return {"success": True, "path": str(target), "name": display_name}


def new_world(
    name: str,
    template_id: str,
    *,
    confirm_discard: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    require_discard_or_clean(confirm_discard=confirm_discard)
    display_name = name.strip()
    if not display_name:
        raise ValueError("World name is required.")

    template = next((b for b in BUILTIN_TEMPLATES if b["id"] == template_id), None)
    if template is None and template_id.endswith(SIM_SUFFIX):
        template = next((b for b in BUILTIN_TEMPLATES if b["filename"] == template_id), None)
    if template:
        source = templates_dir() / template["filename"]
        source_template_id = template["id"]
    else:
        # User template by id/stem/filename under templates/
        stem_name = template_id[:-4] if template_id.endswith(SIM_SUFFIX) else template_id
        candidate = templates_dir() / f"{safe_sim_stem(stem_name)}{SIM_SUFFIX}"
        if not candidate.is_file() and template_id.endswith(SIM_SUFFIX):
            candidate = templates_dir() / Path(template_id).name
        if not candidate.is_file():
            try:
                candidate = resolve_managed_path(
                    template_id if template_id.endswith(SIM_SUFFIX) else f"{safe_sim_stem(template_id)}{SIM_SUFFIX}",
                    allow_templates=True,
                )
            except (ValueError, FileNotFoundError) as exc:
                raise FileNotFoundError(f"Unknown template: {template_id}") from exc
        source = candidate
        source_template_id = source.stem

    if not source.is_file():
        raise FileNotFoundError(f"Template file missing: {source}")

    dest = save_path_for_name(display_name)
    if dest.exists() and not overwrite:
        raise FileExistsError(f"A save named '{display_name}' already exists.")

    _copy_sim(source, dest)

    with _open_copied_sim(dest) as db:
        upsert_world_meta(
            db,
            name=display_name,
            kind="save",
            source_template=source_template_id,
            touch_saved=True,
        )
        db.commit()

    return activate_sim(dest, dirty=False)


def load_world(
    path: str,
    *,
    new_name: str | None = None,
    confirm_discard: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    require_discard_or_clean(confirm_discard=confirm_discard)
    source = resolve_managed_path(path, allow_templates=True)
    under_templates = templates_dir().resolve() in source.parents or source.parent.resolve() == templates_dir().resolve()

    if under_templates:
        display_name = (new_name or "").strip()
        if not display_name:
            raise ValueError("Loading a template requires a new world name.")
        return new_world(
            display_name,
            source.name,
            confirm_discard=True,
            overwrite=overwrite,
        )

    return activate_sim(source, dirty=False)


def continue_world() -> dict[str, Any]:
    pointer = _read_active_pointer()
    path_str = pointer.get("path")
    if not path_str:
        raise FileNotFoundError("No previous world to continue.")
    path = Path(path_str)
    if not path.is_file():
        raise FileNotFoundError(f"Previous world file missing: {path}")
    return activate_sim(path, dirty=bool(pointer.get("dirty")))


def quicksave_active() -> dict[str, Any]:
    """Overwrite the current active .sim in place (year-end / explicit quicksave)."""
    return save_world(None)


def delete_world(path: str) -> dict[str, Any]:
    target = resolve_managed_path(path, allow_templates=True)
    if is_builtin_template_path(target):
        raise ValueError("Built-in templates cannot be deleted.")
    active = get_active_db_path()
    if active is not None and active.resolve() == target.resolve():
        raise ValueError("Cannot delete the currently active world. Load another save first.")
    # Stale Session.bind after load/switch can still reopen this .sim on Windows.
    release_sim_path(target)
    _unlink_sim_sidecar(target)
    return {"success": True, "deleted": str(target)}


def rename_world(path: str, new_name: str) -> dict[str, Any]:
    target = resolve_managed_path(path, allow_templates=True)
    if is_builtin_template_path(target):
        raise ValueError("Built-in templates cannot be renamed.")
    display_name = new_name.strip()
    if not display_name:
        raise ValueError("New name is required.")

    under_templates = (
        templates_dir().resolve() in target.parents
        or target.parent.resolve() == templates_dir().resolve()
    )
    dest = template_path_for_name(display_name) if under_templates else save_path_for_name(display_name)
    if dest.resolve() == target.resolve():
        # Same file path — still refresh display meta inside the DB.
        pass
    elif dest.exists():
        raise FileExistsError(f"A world named '{display_name}' already exists.")

    active = get_active_db_path()
    was_active = active is not None and active.resolve() == target.resolve()
    if was_active:
        checkpoint_active_db()

    moving = dest.resolve() != target.resolve()
    if moving:
        _copy_sim(target, dest)
        from backend.sim.undo import relocate_sim_checkpoint

        relocate_sim_checkpoint(target, dest)
    else:
        dest = target

    with _open_copied_sim(dest) as db:
        upsert_world_meta(
            db,
            name=display_name,
            kind="template" if under_templates else "save",
            touch_saved=True,
        )
        db.commit()

    if moving:
        # Release this process's lock on the old path before unlink (Windows WinError 32).
        if was_active:
            rebind_engine(dest)
        else:
            release_sim_path(target)
        _unlink_sim_sidecar(target)

    if was_active:
        activate_sim(dest, dirty=False)
    return {
        "success": True,
        "path": str(dest.resolve()),
        "name": display_name,
        "status": world_status() if was_active else None,
    }


MAX_IMPORT_BYTES = 512 * 1024 * 1024  # 512 MiB


def import_world(
    *,
    filename: str,
    data: bytes,
    dest: str = "saves",
    name: str | None = None,
    overwrite: bool = False,
    confirm_discard: bool = False,
    load_immediately: bool = False,
) -> dict[str, Any]:
    """Import a .sim (or zip containing one .sim) into managed saves/ or templates/."""
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError(f"Import exceeds maximum size of {MAX_IMPORT_BYTES // (1024 * 1024)} MiB.")

    dest_kind = (dest or "saves").strip().lower()
    if dest_kind not in {"saves", "templates"}:
        raise ValueError("dest must be 'saves' or 'templates'.")

    raw_name = Path(filename or "import.sim").name
    lower = raw_name.lower()
    temp_dir = saves_dir() / ".import-tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    extracted: Path | None = None
    try:
        if lower.endswith(".zip"):
            import zipfile
            from io import BytesIO

            with zipfile.ZipFile(BytesIO(data)) as zf:
                members = [
                    info
                    for info in zf.infolist()
                    if not info.is_dir() and info.filename.lower().endswith(SIM_SUFFIX)
                ]
                if len(members) != 1:
                    raise ValueError("Zip import must contain exactly one .sim file.")
                member = members[0]
                member_path = Path(member.filename)
                if member_path.name != member_path.as_posix().split("/")[-1] or ".." in member_path.parts:
                    raise ValueError("Invalid zip entry path.")
                extracted = temp_dir / member_path.name
                with zf.open(member) as src, extracted.open("wb") as out:
                    shutil.copyfileobj(src, out)
            source_stem = extracted.stem
        elif lower.endswith(SIM_SUFFIX):
            source_stem = Path(raw_name).stem
            extracted = temp_dir / f"{safe_sim_stem(source_stem)}{SIM_SUFFIX}"
            extracted.write_bytes(data)
        else:
            raise ValueError("Import must be a .sim file or a .zip containing one .sim.")

        # Basic SQLite header check
        header = extracted.read_bytes()[:16]
        if not header.startswith(b"SQLite format 3"):
            raise ValueError("Imported file is not a valid SQLite .sim database.")

        display_name = (name or source_stem or "Imported World").strip()
        target = (
            template_path_for_name(display_name)
            if dest_kind == "templates"
            else save_path_for_name(display_name)
        )
        if target.exists() and not overwrite:
            raise FileExistsError(f"A world named '{display_name}' already exists.")
        if is_builtin_template_path(target):
            raise ValueError("Cannot overwrite a built-in template.")

        _copy_sim(extracted, target)

        with _open_copied_sim(target) as db:
            upsert_world_meta(
                db,
                name=display_name,
                kind="template" if dest_kind == "templates" else "save",
                touch_saved=True,
            )
            db.commit()

        result: dict[str, Any] = {
            "success": True,
            "path": str(target.resolve()),
            "name": display_name,
            "dest": dest_kind,
            "loaded": False,
            "status": None,
        }
        if load_immediately:
            if dest_kind == "templates":
                raise ValueError("Cannot load a template import directly; import to saves or create a new game.")
            require_discard_or_clean(confirm_discard=confirm_discard)
            result["status"] = activate_sim(target, dirty=False)
            result["loaded"] = True
        return result
    finally:
        if extracted is not None and extracted.exists():
            try:
                extracted.unlink()
            except OSError:
                pass
        try:
            if temp_dir.is_dir() and not any(temp_dir.iterdir()):
                temp_dir.rmdir()
        except OSError:
            pass


def export_world_path(path: str) -> Path:
    """Resolve a managed .sim for download; checkpoint first if it is the active world."""
    target = resolve_managed_path(path, allow_templates=True)
    active = get_active_db_path()
    if active is not None and active.resolve() == target.resolve():
        checkpoint_active_db()
    return target


def reset_active_world(*, confirm_discard: bool = False) -> dict[str, Any]:
    require_discard_or_clean(confirm_discard=confirm_discard)
    if not has_active_world():
        raise RuntimeError("No active world to reset.")

    with SessionLocal() as db:
        meta = db.get(WorldMeta, 1)
        name = meta.name if meta else get_settings().save_name
        source_template = meta.source_template if meta else None
        kind = meta.kind if meta else "save"

    profile = source_template or "empty"
    # Map builtin ids to seed profiles
    builtin = next((b for b in BUILTIN_TEMPLATES if b["id"] == profile), None)
    seed_profile = builtin["profile"] if builtin else (
        profile if profile in {"empty", "commissioner", "full"} else "empty"
    )

    from backend.seed import reset_database

    reset_database(seed_profile=seed_profile)

    with SessionLocal() as db:
        upsert_world_meta(
            db,
            name=name,
            kind=kind if kind == "save" else "save",
            source_template=source_template,
            touch_saved=False,
        )
        db.commit()

    mark_dirty()
    return world_status()


# --- Section: Built-in templates + legacy migrate ---


def geography_xml_path() -> Path:
    primary = ROOT_DIR / "data" / "geography.xml"
    if primary.is_file():
        return primary
    return ROOT_DIR / "geography.xml"


def current_geography_stamp() -> str:
    """Versioned hash of geography.xml used to invalidate built-in templates."""
    path = geography_xml_path()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:20] if path.is_file() else "missing"
    return f"{BUILTIN_SEED_LAYOUT_VERSION}:{digest}"


def _write_builtin_geography_stamp() -> None:
    stamp_path = templates_dir() / GEOGRAPHY_STAMP_NAME
    stamp_path.write_text(current_geography_stamp() + "\n", encoding="utf-8")


def _builtin_templates_stale() -> bool:
    stamp_path = templates_dir() / GEOGRAPHY_STAMP_NAME
    if not stamp_path.is_file():
        return True
    try:
        stored = stamp_path.read_text(encoding="utf-8").strip()
    except OSError:
        return True
    return stored != current_geography_stamp()


def _seed_database_at_path(db_path: Path, *, profile: str) -> None:
    """Seed a fresh .sim at ``db_path`` using ``profile``, then restore prior binding."""
    previous = get_active_db_path()
    previous_was_memory = previous is None
    try:
        rebind_engine(db_path)
        init_db()
        from backend.seed import seed_database

        with temporary_seed_profile(profile):
            seed_database(force=True)
    finally:
        if previous_was_memory:
            rebind_engine(memory=True)
        else:
            rebind_engine(previous)


def ensure_builtin_templates() -> None:
    """Generate or refresh built-in template .sim files when missing or geography-stale.

    Entries may set ``clone_from`` to another builtin id (e.g. Super Test ← eight-league).
    When that sibling ``.sim`` already exists, we copy it and rewrite world identity
    instead of reseeding the same profile (SIM-388 hybrid shell).
    """
    ensure_world_dirs()
    force_refresh = _builtin_templates_stale()
    by_id = {b["id"]: b for b in BUILTIN_TEMPLATES}
    for builtin in BUILTIN_TEMPLATES:
        dest = templates_dir() / builtin["filename"]
        if dest.is_file() and not force_refresh:
            continue
        tmp = templates_dir() / f".tmp-{builtin['id']}{SIM_SUFFIX}"
        if tmp.exists():
            _unlink_with_retry(tmp)
        _unlink_sim_sidecar(dest)
        if dest.exists():
            _unlink_with_retry(dest)

        clone_id = (builtin.get("clone_from") or "").strip()
        clone_src: Path | None = None
        if clone_id and clone_id in by_id:
            sibling = templates_dir() / by_id[clone_id]["filename"]
            if sibling.is_file():
                clone_src = sibling

        if clone_src is not None:
            _copy_sim(clone_src, tmp)
        else:
            _seed_database_at_path(tmp, profile=builtin["profile"])

        with _open_copied_sim(tmp) as db:
            upsert_world_meta(
                db,
                name=builtin["name"],
                kind="template",
                source_template=builtin["id"],
                touch_saved=True,
            )
            # SIM-391: GAC recipe matrix + forced-backfill cups on Super Test shell.
            if builtin["id"] in {"super-test", "super_test"}:
                from backend.super_test_gac import apply_super_test_gac_matrix

                apply_super_test_gac_matrix(db)
            db.commit()
        _copy_sim(tmp, dest)
        read_sim_meta(dest, open_database=True)
        for suffix in ("", "-wal", "-shm"):
            side = Path(str(tmp) + suffix) if suffix else tmp
            if side.exists():
                side.unlink()
    _write_builtin_geography_stamp()


def repair_stale_template_sidecars() -> None:
    """Rewrite template sidecars that still carry save identity (kind=save).

    Runs at startup before any world is activated so listing never needs to open
    inactive .sim files during play (SIM-156).
    """
    for path in sorted(templates_dir().glob(f"*{SIM_SUFFIX}")):
        if is_builtin_template_path(path):
            continue
        side = _meta_cache_path(path)
        if not side.is_file():
            continue
        try:
            data = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or data.get("kind") != "save":
            continue
        read_sim_meta(path, open_database=True)

def migrate_legacy_sqlite_if_needed() -> bool:
    """
    One-time: if no active pointer and a root-level raw SQLite DB exists, import it as a save.

    Prefers ``full_count.sqlite3`` (SIM-491 default), then legacy ``ootp_sim.sqlite3``.
    Never renames the on-disk file; copies into ``saves/*.sim`` instead.
    Returns True when a legacy save was imported and activated.
    """
    pointer = _read_active_pointer()
    if pointer.get("path") and Path(pointer["path"]).is_file():
        return False

    candidates = [ROOT_DIR / DEFAULT_DB_FILENAME, ROOT_DIR / LEGACY_DB_FILENAME]
    legacy = next((path for path in candidates if path.is_file()), None)
    if legacy is None:
        return False

    # Skip empty / unseeded legacy files
    try:
        with sqlite3.connect(f"file:{legacy.resolve().as_posix()}?mode=ro", uri=True) as conn:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='current_season_state'"
            ).fetchone()
            if row is None:
                return False
            seeded = conn.execute("SELECT 1 FROM current_season_state WHERE id = 1").fetchone()
            if seeded is None:
                return False
    except sqlite3.Error:
        return False

    settings = get_settings()
    dest = save_path_for_name(settings.save_name)
    if not dest.exists():
        _copy_sim(legacy, dest)

    with _open_copied_sim(dest) as db:
        upsert_world_meta(
            db,
            name=settings.save_name,
            kind="save",
            source_template="empty",
            touch_saved=True,
        )
        db.commit()

    activate_sim(dest, dirty=False)
    return True


def _boot_run_repair_requested() -> bool:
    """True when env explicitly opts into full legacy repair during API bootstrap."""
    import os

    return os.environ.get("OOTP_BOOT_REPAIR", "").strip().lower() in {"1", "true", "yes"}


def bootstrap_world_system() -> dict[str, Any]:
    """
    Startup entry: folders, built-in templates, legacy import, activate last save if present.
    Does not invent a new world when nothing is active — the frontend gate owns that.

    Boot deliberately skips full ``repair_database`` unless ``OOTP_BOOT_REPAIR=1``.
    Schema upgrades still run via ``init_db`` inside ``activate_sim``. Light
    always-on load repairs (nation geography, ballpark bind, STPC GAC matrix)
    still run from ``ensure_seeded(run_repair=False)``.
    """
    from backend.database import clear_stale_schema_locks

    ensure_world_dirs()
    # Killed uvicorn leaves saves/*.schema.lock; this process is taking ownership.
    settings = get_settings()
    clear_stale_schema_locks(settings.saves_dir, settings.templates_dir, force=True)
    ensure_builtin_templates()
    repair_stale_template_sidecars()
    cleanup_orphaned_world_files()

    if migrate_legacy_sqlite_if_needed():
        return world_status()

    pointer = _read_active_pointer()
    path_str = pointer.get("path")
    if path_str and Path(path_str).is_file():
        activate_sim(
            Path(path_str),
            dirty=bool(pointer.get("dirty")),
            run_repair=_boot_run_repair_requested(),
        )
        return world_status()

    # No world loaded — bind a file stub so the API process is healthy.
    rebind_engine(memory=True)
    init_db()
    return world_status()
