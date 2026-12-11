"""
FILE GUIDE — logo_management/import_workflow.py
===============================================
SIM-407 Import Logos: select sources → scan → detect known assets (path/hash)
→ create New records → propose names/categories → queue uncertain → preview
→ apply into the managed new-library layout.

Safety:
  * Never promotes imports to Active.
  * Never rewrites Active/Historical paths or entity logo_path assignments.
  * Exact-hash matches link to existing identities (no duplicate asset IDs).
  * Physical copy only through previewed apply with collision checks.
  * Operation history via shared operations table (SIM-404/406).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import (
    config,
    db,
    naming_rules,
    operations,
    proposal_generation,
    proposals,
)

SOURCE_IMPORT = "import"

DETECT_NEW = "new"
DETECT_KNOWN_PATH = "already_known_path"
DETECT_KNOWN_HASH = "already_known_hash"
DETECT_PROTECTED_HASH = "protected_hash_match"
DETECT_ERROR = "error"
DETECT_SKIPPED = "skipped"

APPLY_PENDING = "pending"
APPLY_APPLIED = "applied"
APPLY_SKIPPED = "skipped"
APPLY_FAILED = "failed"
APPLY_BLOCKED = "blocked_collision"
APPLY_LINKED = "linked"

SESSION_PENDING = "pending"
SESSION_SCANNING = "scanning"
SESSION_QUEUING = "queuing"
SESSION_READY = "ready_to_apply"
SESSION_APPLYING = "applying"
SESSION_COMPLETED = "completed"
SESSION_CANCELLED = "cancelled"
SESSION_FAILED = "failed"

LARGE_BATCH_THRESHOLD = 25

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "cancel": False,
    "phase": "idle",
    "session_id": None,
    "operation_id": None,
    "message": None,
    "started_at": None,
    "finished_at": None,
    "files_seen": 0,
    "new_assets": 0,
    "already_known": 0,
    "protected_matches": 0,
    "proposals_created": 0,
    "uncertain_queued": 0,
    "errors": 0,
    "applied": 0,
    "skipped": 0,
    "failed": 0,
    "blocked": 0,
    "writes_disk": False,
    "assigns_entities": False,
}


class ImportWorkflowError(ValueError):
    """User-facing import validation error."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_import_job_state() -> dict[str, Any]:
    with _job_lock:
        return dict(_job_state)


def request_cancel_import() -> bool:
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["cancel"] = True
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def _update_job(**kwargs: Any) -> None:
    with _job_lock:
        _job_state.update(kwargs)


def _dump(value: Any) -> str:
    return json.dumps(value if value is not None else {}, separators=(",", ":"))


def _dump_list(value: list | None) -> str:
    return json.dumps(list(value or []), separators=(",", ":"))


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _sha256(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name.strip() or "logo.png"
    # Block path traversal fragments while preserving normal logo names.
    return cleaned.replace("..", "_").replace("/", "_").replace("\\", "_")


def _resolve_sources(
    *,
    sources: list[str] | None,
    use_new_library: bool,
) -> list[Path]:
    roots: list[Path] = []
    for raw in sources or []:
        if not raw or not str(raw).strip():
            continue
        path = Path(str(raw).strip()).expanduser()
        if not path.exists():
            raise ImportWorkflowError(f"Source path not found: {path}")
        roots.append(path.resolve())
    if use_new_library:
        if not config.new_library_available():
            raise ImportWorkflowError(
                "Configured new-library root is not available. "
                "Set OOTP_LOGO_LIBRARY_ROOT or pass explicit source folders."
            )
        lib = config.NEW_LIBRARY_ROOT.resolve()
        if lib not in roots:
            roots.append(lib)
    if not roots:
        raise ImportWorkflowError(
            "Select at least one source folder/file, or confirm the configured new-library root."
        )
    return roots


def _iter_source_files(root: Path):
    library_root = config.NEW_LIBRARY_ROOT if _is_under(root, config.NEW_LIBRARY_ROOT) else None
    if root.is_file():
        if config.is_image_candidate(root, library_root=library_root):
            yield root
        return
    if not root.is_dir():
        return
    for entry in root.rglob("*"):
        if not entry.is_file():
            continue
        # Prefer library exclusions when walking under the new library.
        lib = config.NEW_LIBRARY_ROOT if _is_under(entry, config.NEW_LIBRARY_ROOT) else None
        if not config.is_image_candidate(entry, library_root=lib):
            continue
        yield entry


def _folder_tag_for(path: Path, roots: list[Path]) -> str:
    for root in roots:
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            continue
        return rel.parts[0] if len(rel.parts) > 1 else "(root)"
    return "(import)"


def _find_by_path(conn, path: str):
    return conn.execute(
        "SELECT * FROM assets WHERE current_path = ?", (path,)
    ).fetchone()


def _find_by_hash(conn, content_hash: str) -> list:
    if not content_hash:
        return []
    return conn.execute(
        """
        SELECT * FROM assets
        WHERE content_hash = ?
        ORDER BY CASE status
            WHEN 'Active' THEN 0
            WHEN 'Historical' THEN 1
            ELSE 2
        END, indexed_at ASC
        """,
        (content_hash,),
    ).fetchall()


def _create_new_asset(
    conn,
    *,
    path: Path,
    content_hash: str,
    roots: list[Path],
) -> dict[str, Any]:
    now = utc_now()
    try:
        stat = path.stat()
    except OSError as exc:
        raise ImportWorkflowError(f"Cannot stat {path}: {exc}") from exc

    probe = {"width": None, "height": None, "has_alpha": None, "format": None, "error": None}
    try:
        from backend.logo_management import scanner as scanner_mod

        probe = scanner_mod._probe_and_thumb(path, content_hash)  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001
        probe["error"] = f"{type(exc).__name__}: {exc}"

    asset_id = str(uuid.uuid4())
    resolved = str(path.resolve())
    filename = path.name
    folder_tag = _folder_tag_for(path, roots)
    status = config.STATUS_ERROR if (probe.get("error") and not content_hash) else config.STATUS_NEW

    conn.execute(
        """
        INSERT INTO assets (
            asset_id, repository, current_path, current_filename, extension,
            original_path, original_filename, content_hash, size_bytes, mtime,
            width, height, has_alpha, format, status, naming_status, review_status,
            folder_tag, error, indexed_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'import_pending', ?, ?, ?, ?)
        """,
        (
            asset_id,
            config.REPO_NEW,
            resolved,
            filename,
            path.suffix.lower(),
            resolved,
            filename,
            content_hash,
            stat.st_size,
            stat.st_mtime,
            probe.get("width"),
            probe.get("height"),
            probe.get("has_alpha"),
            probe.get("format"),
            status,
            folder_tag,
            probe.get("error"),
            now,
            now,
        ),
    )
    return {
        "asset_id": asset_id,
        "path": resolved,
        "filename": filename,
        "status": status,
        "content_hash": content_hash,
        "folder_tag": folder_tag,
    }


def _session_row(row) -> dict[str, Any]:
    return {
        "session_id": row["session_id"],
        "status": row["status"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "sources": _parse_json(row["sources_json"], []),
        "use_new_library": bool(row["use_new_library"]),
        "summary": _parse_json(row["summary_json"], {}),
        "message": row["message"],
        "operation_id": row["operation_id"],
    }


def _item_row(row) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "session_id": row["session_id"],
        "sequence": row["sequence"],
        "source_path": row["source_path"],
        "asset_id": row["asset_id"],
        "linked_asset_id": row["linked_asset_id"],
        "detect_status": row["detect_status"],
        "needs_copy": bool(row["needs_copy"]),
        "target_path": row["target_path"],
        "target_filename": row["target_filename"],
        "proposal_id": row["proposal_id"],
        "apply_status": row["apply_status"],
        "error": row["error"],
        "content_hash": row["content_hash"],
        "protected_match": bool(row["protected_match"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_session(session_id: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM import_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None
        payload = _session_row(row)
        items = conn.execute(
            """
            SELECT * FROM import_session_items
            WHERE session_id = ?
            ORDER BY sequence ASC
            LIMIT 500
            """,
            (session_id,),
        ).fetchall()
        payload["items"] = [_item_row(r) for r in items]
        payload["item_count"] = conn.execute(
            "SELECT COUNT(*) AS c FROM import_session_items WHERE session_id = ?",
            (session_id,),
        ).fetchone()["c"]
        return payload
    finally:
        conn.close()


def list_sessions(
    *,
    limit: int = 20,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    conn = db.connect(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) AS c FROM import_sessions").fetchone()["c"]
        rows = conn.execute(
            """
            SELECT * FROM import_sessions
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [_session_row(r) for r in rows],
        }
    finally:
        conn.close()


def import_overview_stats(db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        pending = conn.execute(
            """
            SELECT COUNT(*) AS c FROM import_session_items
            WHERE detect_status = ? AND (apply_status IS NULL OR apply_status = ?)
            """,
            (DETECT_NEW, APPLY_PENDING),
        ).fetchone()["c"]
        recently = conn.execute(
            """
            SELECT COUNT(*) AS c FROM operation_items oi
            JOIN operations o ON o.operation_id = oi.operation_id
            WHERE o.action_type = ? AND oi.status = ?
            """,
            (operations.ACTION_IMPORT_APPLY, operations.ITEM_APPLIED),
        ).fetchone()["c"]
        last = conn.execute(
            """
            SELECT * FROM import_sessions
            ORDER BY created_at DESC LIMIT 1
            """
        ).fetchone()
        return {
            "pending_imports": int(pending or 0),
            "recently_imported": int(recently or 0),
            "last_import_session": _session_row(last) if last else None,
            "last_import_at": db.get_meta(conn, "last_import_at"),
            "last_import_status": db.get_meta(conn, "last_import_status"),
        }
    finally:
        conn.close()


def _queue_proposals_for_assets(
    asset_ids: list[str],
    *,
    db_path: Path | None,
) -> dict[str, Any]:
    """Inline proposal generation for import set (metadata only)."""
    if not asset_ids:
        return {"created": 0, "uncertain": 0, "collisions": 0, "items": []}

    rules = naming_rules.load_rules(db_path)
    conn = db.connect(db_path)
    try:
        category_index = proposal_generation._load_category_index(conn)  # noqa: SLF001
        rows = []
        for asset_id in asset_ids:
            row = conn.execute(
                "SELECT asset_id, current_filename, folder_tag, status, repository "
                "FROM assets WHERE asset_id = ?",
                (asset_id,),
            ).fetchone()
            if row:
                rows.append(dict(row))
    finally:
        conn.close()

    created = uncertain = collisions = 0
    items: list[dict[str, Any]] = []
    for asset in rows:
        if get_import_job_state()["cancel"]:
            break
        if asset["status"] in config.PROTECTED_STATUSES:
            continue
        draft = proposal_generation.build_draft_for_asset(
            asset, rules=rules, category_index=category_index
        )
        # Imports always start reviewable — never auto Active.
        draft["uncertain"] = bool(draft["uncertain"])
        item = proposals.upsert_proposal(
            asset_id=draft["asset_id"],
            proposed_filename=draft["proposed_filename"],
            proposed_category_ids=draft["proposed_category_ids"],
            source=SOURCE_IMPORT,
            confidence=draft["confidence"],
            uncertain=draft["uncertain"],
            rationale=f"[Import] {draft['rationale']}",
            db_path=db_path,
        )
        created += 1
        if item.get("uncertain") or item.get("status") == proposals.STATUS_UNCERTAIN:
            uncertain += 1
        if item.get("collision"):
            collisions += 1
        items.append(
            {
                "asset_id": asset["asset_id"],
                "proposal_id": item.get("proposal_id"),
                "uncertain": bool(item.get("uncertain")),
                "collision": bool(item.get("collision")),
                "status": item.get("status"),
            }
        )
        # Mark asset in-review when a proposal exists.
        conn = db.connect(db_path)
        try:
            conn.execute(
                """
                UPDATE assets SET review_status = ?, status = CASE
                    WHEN status IN ('Active', 'Historical', 'Error', 'Excluded') THEN status
                    WHEN status = 'Organized' THEN status
                    ELSE 'In Review'
                END, updated_at = ?
                WHERE asset_id = ?
                """,
                (
                    "import_queued" if item.get("uncertain") else "import_proposed",
                    utc_now(),
                    asset["asset_id"],
                ),
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "created": created,
        "uncertain": uncertain,
        "collisions": collisions,
        "items": items,
    }


def _planned_target(session_id: str, source_path: str, filename: str) -> tuple[str, str]:
    """Destination under managed new-library imports layout."""
    safe = _safe_filename(filename)
    short = session_id.replace("-", "")[:8]
    dest_dir = config.NEW_LIBRARY_ROOT / "_imports" / short
    # Disambiguate within the session folder if needed at apply time.
    return str((dest_dir / safe).resolve()), safe


def run_import_scan(
    *,
    sources: list[str] | None = None,
    use_new_library: bool = False,
    generate_proposals: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Scan/detect/queue import sources. No physical copies yet."""
    roots = _resolve_sources(sources=sources, use_new_library=use_new_library)

    with _job_lock:
        if _job_state["running"]:
            return {
                "ok": False,
                "error": "An import job is already running.",
                **dict(_job_state),
            }
        _job_state.update(
            {
                "running": True,
                "cancel": False,
                "phase": "starting",
                "session_id": None,
                "operation_id": None,
                "message": "Starting import scan…",
                "started_at": utc_now(),
                "finished_at": None,
                "files_seen": 0,
                "new_assets": 0,
                "already_known": 0,
                "protected_matches": 0,
                "proposals_created": 0,
                "uncertain_queued": 0,
                "errors": 0,
                "applied": 0,
                "skipped": 0,
                "failed": 0,
                "blocked": 0,
                "writes_disk": False,
                "assigns_entities": False,
            }
        )

    config.ensure_dirs()
    session_id = str(uuid.uuid4())
    conn = db.connect(db_path)
    try:
        now = utc_now()
        conn.execute(
            """
            INSERT INTO import_sessions (
                session_id, status, created_at, started_at, sources_json,
                use_new_library, summary_json, message
            ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?)
            """,
            (
                session_id,
                SESSION_SCANNING,
                now,
                now,
                _dump_list([str(r) for r in roots]),
                1 if use_new_library else 0,
                "Scanning import sources…",
            ),
        )
        conn.commit()
        _update_job(session_id=session_id, phase="scanning", message="Walking sources…")

        seen = new_count = known = protected = errored = 0
        new_asset_ids: list[str] = []
        sequence = 0

        for root in roots:
            if get_import_job_state()["cancel"]:
                break
            for path in _iter_source_files(root):
                if get_import_job_state()["cancel"]:
                    break
                seen += 1
                sequence += 1
                item_id = str(uuid.uuid4())
                now = utc_now()
                resolved = str(path.resolve())
                detect_status = DETECT_ERROR
                asset_id = None
                linked_asset_id = None
                content_hash = None
                needs_copy = 0
                target_path = None
                target_filename = None
                protected_match = 0
                error = None

                try:
                    content_hash = _sha256(path)
                    by_path = _find_by_path(conn, resolved)
                    if by_path:
                        detect_status = DETECT_KNOWN_PATH
                        asset_id = by_path["asset_id"]
                        linked_asset_id = by_path["asset_id"]
                        known += 1
                        # Refresh hash/mtime without demoting protected statuses.
                        if by_path["status"] not in config.PROTECTED_STATUSES:
                            conn.execute(
                                """
                                UPDATE assets SET content_hash = ?, size_bytes = ?, mtime = ?,
                                    updated_at = ? WHERE asset_id = ?
                                """,
                                (
                                    content_hash,
                                    path.stat().st_size,
                                    path.stat().st_mtime,
                                    now,
                                    asset_id,
                                ),
                            )
                    else:
                        hash_hits = _find_by_hash(conn, content_hash)
                        if hash_hits:
                            hit = hash_hits[0]
                            linked_asset_id = hit["asset_id"]
                            if hit["status"] in config.PROTECTED_STATUSES:
                                detect_status = DETECT_PROTECTED_HASH
                                protected_match = 1
                                protected += 1
                            else:
                                detect_status = DETECT_KNOWN_HASH
                                known += 1
                            asset_id = hit["asset_id"]
                        else:
                            created = _create_new_asset(
                                conn,
                                path=path,
                                content_hash=content_hash,
                                roots=roots,
                            )
                            asset_id = created["asset_id"]
                            detect_status = DETECT_NEW
                            new_count += 1
                            new_asset_ids.append(asset_id)
                            # Copy into managed library if source is outside it.
                            if not _is_under(path, config.NEW_LIBRARY_ROOT):
                                needs_copy = 1
                                target_path, target_filename = _planned_target(
                                    session_id, resolved, path.name
                                )
                            else:
                                # Already in library — no physical copy required.
                                needs_copy = 0
                                target_path = resolved
                                target_filename = path.name
                except Exception as exc:  # noqa: BLE001
                    detect_status = DETECT_ERROR
                    error = str(exc)
                    errored += 1

                conn.execute(
                    """
                    INSERT INTO import_session_items (
                        item_id, session_id, sequence, source_path, asset_id,
                        linked_asset_id, detect_status, needs_copy, target_path,
                        target_filename, proposal_id, apply_status, error,
                        content_hash, protected_match, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        session_id,
                        sequence,
                        resolved,
                        asset_id,
                        linked_asset_id,
                        detect_status,
                        needs_copy,
                        target_path,
                        target_filename,
                        APPLY_PENDING if detect_status == DETECT_NEW else APPLY_SKIPPED,
                        error,
                        content_hash,
                        protected_match,
                        now,
                        now,
                    ),
                )

                if seen % 50 == 0:
                    conn.commit()
                    _update_job(
                        files_seen=seen,
                        new_assets=new_count,
                        already_known=known,
                        protected_matches=protected,
                        errors=errored,
                        message=f"Scanned {seen} files…",
                    )

        conn.commit()

        proposals_created = uncertain_queued = 0
        if generate_proposals and new_asset_ids and not get_import_job_state()["cancel"]:
            _update_job(phase="queuing", message="Generating proposals for new imports…")
            conn.execute(
                "UPDATE import_sessions SET status = ?, message = ? WHERE session_id = ?",
                (SESSION_QUEUING, "Queuing proposals…", session_id),
            )
            conn.commit()
            conn.close()
            conn = None

            queue_result = _queue_proposals_for_assets(new_asset_ids, db_path=db_path)
            proposals_created = queue_result["created"]
            uncertain_queued = queue_result["uncertain"]

            # Attach proposal_ids back onto session items.
            conn = db.connect(db_path)
            by_asset = {x["asset_id"]: x for x in queue_result["items"]}
            for asset_id, info in by_asset.items():
                conn.execute(
                    """
                    UPDATE import_session_items
                    SET proposal_id = ?, updated_at = ?
                    WHERE session_id = ? AND asset_id = ?
                    """,
                    (info.get("proposal_id"), utc_now(), session_id, asset_id),
                )
            conn.commit()

        cancelled = get_import_job_state()["cancel"]
        finished = utc_now()
        summary = {
            "files_seen": seen,
            "new_assets": new_count,
            "already_known": known,
            "protected_matches": protected,
            "errors": errored,
            "proposals_created": proposals_created,
            "uncertain_queued": uncertain_queued,
            "assigns_entities": False,
            "note": (
                "Import organizes library assets only — it does not assign logos "
                "to teams, leagues, or competitions."
            ),
        }
        status = SESSION_CANCELLED if cancelled else SESSION_READY
        message = (
            "Import scan cancelled."
            if cancelled
            else (
                f"Ready to preview/apply: {new_count} new, {known} already known, "
                f"{protected} protected hash matches, {uncertain_queued} uncertain in Organize queue."
            )
        )
        if conn is None:
            conn = db.connect(db_path)
        conn.execute(
            """
            UPDATE import_sessions SET
                status = ?, finished_at = ?, summary_json = ?, message = ?
            WHERE session_id = ?
            """,
            (status, finished, _dump(summary), message, session_id),
        )
        db.set_meta(conn, "last_import_at", finished)
        db.set_meta(conn, "last_import_status", status)
        conn.commit()

        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=message,
            files_seen=seen,
            new_assets=new_count,
            already_known=known,
            protected_matches=protected,
            proposals_created=proposals_created,
            uncertain_queued=uncertain_queued,
            errors=errored,
            session_id=session_id,
        )
        return {
            "ok": True,
            "session_id": session_id,
            "session": get_session(session_id, db_path=db_path),
            "job": get_import_job_state(),
            "summary": summary,
        }
    except Exception as exc:  # noqa: BLE001
        finished = utc_now()
        try:
            if conn is None:
                conn = db.connect(db_path)
            conn.execute(
                """
                UPDATE import_sessions SET status = ?, finished_at = ?, message = ?
                WHERE session_id = ?
                """,
                (SESSION_FAILED, finished, str(exc), session_id),
            )
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=f"Import scan failed: {exc}",
            session_id=session_id,
        )
        raise
    finally:
        if conn is not None:
            conn.close()
        with _job_lock:
            _job_state["running"] = False
            _job_state["cancel"] = False


def start_import_scan_background(
    *,
    sources: list[str] | None = None,
    use_new_library: bool = False,
    generate_proposals: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    state = get_import_job_state()
    if state["running"]:
        return {"ok": False, "error": "An import job is already running.", "job": state}

    # Validate sources before spinning the thread.
    _resolve_sources(sources=sources, use_new_library=use_new_library)

    def _target():
        try:
            run_import_scan(
                sources=sources,
                use_new_library=use_new_library,
                generate_proposals=generate_proposals,
                db_path=db_path,
            )
        except Exception:
            pass

    thread = threading.Thread(target=_target, name="logo-management-import", daemon=True)
    thread.start()
    for _ in range(40):
        time.sleep(0.05)
        state = get_import_job_state()
        if state["running"] or state.get("session_id") or state.get("finished_at"):
            break
    return {"ok": True, "job": get_import_job_state()}


def preview_import_apply(
    session_id: str,
    *,
    asset_ids: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Dry-run import apply plan — no filesystem mutations."""
    conn = db.connect(db_path)
    try:
        session = conn.execute(
            "SELECT * FROM import_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not session:
            raise ImportWorkflowError(f"Unknown import session: {session_id}")

        clauses = ["session_id = ?", "detect_status = ?"]
        params: list[Any] = [session_id, DETECT_NEW]
        if asset_ids:
            placeholders = ",".join("?" for _ in asset_ids)
            clauses.append(f"asset_id IN ({placeholders})")
            params.extend(asset_ids)

        rows = conn.execute(
            f"""
            SELECT * FROM import_session_items
            WHERE {' AND '.join(clauses)}
            ORDER BY sequence ASC
            """,
            params,
        ).fetchall()

        plan_items: list[dict[str, Any]] = []
        collisions = 0
        copy_count = 0
        noop_count = 0
        blocked: list[dict[str, Any]] = []

        for row in rows:
            item = _item_row(row)
            asset = None
            if item["asset_id"]:
                asset = conn.execute(
                    "SELECT * FROM assets WHERE asset_id = ?", (item["asset_id"],)
                ).fetchone()
            if asset and asset["status"] in config.PROTECTED_STATUSES:
                item["plan_status"] = APPLY_SKIPPED
                item["plan_reason"] = "Protected Active/Historical — import apply will not touch this asset."
                plan_items.append(item)
                continue

            if not item["needs_copy"]:
                item["plan_status"] = APPLY_SKIPPED
                item["plan_reason"] = "Already inside managed new-library layout — metadata/proposals only."
                noop_count += 1
                plan_items.append(item)
                continue

            dest = Path(item["target_path"] or "")
            copy_count += 1
            if dest.exists():
                try:
                    existing_hash = _sha256(dest)
                except OSError:
                    existing_hash = None
                if existing_hash and existing_hash == item["content_hash"]:
                    item["plan_status"] = APPLY_SKIPPED
                    item["plan_reason"] = "Destination already has identical content."
                else:
                    item["plan_status"] = APPLY_BLOCKED
                    item["plan_reason"] = f"Destination collision: {dest}"
                    collisions += 1
                    blocked.append(item)
            else:
                # Also block if another indexed asset already owns the dest path.
                owner = _find_by_path(conn, str(dest.resolve()) if dest else "")
                if owner and owner["asset_id"] != item["asset_id"]:
                    item["plan_status"] = APPLY_BLOCKED
                    item["plan_reason"] = (
                        f"Destination path owned by asset {owner['asset_id']} "
                        f"({owner['status']})."
                    )
                    collisions += 1
                    blocked.append(item)
                else:
                    item["plan_status"] = APPLY_PENDING
                    item["plan_reason"] = "Will copy into managed library."
            plan_items.append(item)

        requires_confirm = len(plan_items) >= LARGE_BATCH_THRESHOLD
        return {
            "ok": True,
            "session_id": session_id,
            "session_status": session["status"],
            "total": len(plan_items),
            "copy_count": copy_count,
            "noop_count": noop_count,
            "collision_count": collisions,
            "blocked": blocked[:50],
            "requires_confirm": requires_confirm,
            "large_batch_threshold": LARGE_BATCH_THRESHOLD,
            "assigns_entities": False,
            "protects_active_historical": True,
            "message": (
                "Import apply copies into the new-library layout and updates metadata. "
                "It never assigns logos to teams/leagues or rewrites Active/Historical paths."
            ),
            "items": plan_items[:200],
            "writes_disk": copy_count > 0,
        }
    finally:
        conn.close()


def run_import_apply(
    session_id: str,
    *,
    confirm: bool = False,
    asset_ids: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Apply a previewed import plan with shared operation history (SIM-406)."""
    preview = preview_import_apply(session_id, asset_ids=asset_ids, db_path=db_path)
    if preview["collision_count"]:
        raise ImportWorkflowError(
            f"Unresolved destination collisions ({preview['collision_count']}). "
            "Resolve or exclude conflicting items before apply."
        )
    if preview["requires_confirm"] and not confirm:
        raise ImportWorkflowError(
            f"Large import batch ({preview['total']} items) requires confirm=true."
        )

    with _job_lock:
        if _job_state["running"]:
            return {
                "ok": False,
                "error": "An import job is already running.",
                **dict(_job_state),
            }
        _job_state.update(
            {
                "running": True,
                "cancel": False,
                "phase": "applying",
                "session_id": session_id,
                "operation_id": None,
                "message": "Applying import…",
                "started_at": utc_now(),
                "finished_at": None,
                "applied": 0,
                "skipped": 0,
                "failed": 0,
                "blocked": 0,
                "writes_disk": True,
                "assigns_entities": False,
            }
        )

    conn = db.connect(db_path)
    operation_id = None
    try:
        if not config.new_library_available():
            raise ImportWorkflowError("New library root is not available for import apply.")

        actionable = [
            item
            for item in preview["items"]
            if item.get("plan_status") in {APPLY_PENDING, APPLY_SKIPPED}
            and item.get("detect_status") == DETECT_NEW
        ]
        op = operations.create_operation(
            conn,
            action_type=operations.ACTION_IMPORT_APPLY,
            total_items=len(actionable),
            message=f"Import apply for session {session_id}",
            confirm_large=bool(preview["requires_confirm"]),
            meta={
                "session_id": session_id,
                "assigns_entities": False,
                "protects_active_historical": True,
            },
        )
        operation_id = op["operation_id"]
        operations.update_operation(
            conn,
            operation_id,
            status=operations.OP_RUNNING,
            started_at=utc_now(),
            message="Applying import…",
        )
        conn.execute(
            """
            UPDATE import_sessions SET status = ?, operation_id = ?, message = ?
            WHERE session_id = ?
            """,
            (SESSION_APPLYING, operation_id, "Applying import…", session_id),
        )
        conn.commit()
        _update_job(operation_id=operation_id)

        applied = skipped = failed = blocked = 0
        seq = 0
        for item in actionable:
            if get_import_job_state()["cancel"]:
                break
            seq += 1
            asset_id = item["asset_id"]
            asset = conn.execute(
                "SELECT * FROM assets WHERE asset_id = ?", (asset_id,)
            ).fetchone()

            if not asset:
                failed += 1
                operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=seq,
                    asset_id=asset_id or "missing",
                    status=operations.ITEM_FAILED,
                    error="Asset missing at apply time.",
                    reversible=False,
                )
                continue

            if asset["status"] in config.PROTECTED_STATUSES:
                skipped += 1
                operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=seq,
                    asset_id=asset_id,
                    status=operations.ITEM_SKIPPED,
                    before_path=asset["current_path"],
                    after_path=asset["current_path"],
                    before_filename=asset["current_filename"],
                    after_filename=asset["current_filename"],
                    before_asset_status=asset["status"],
                    after_asset_status=asset["status"],
                    error="Protected Active/Historical — skipped.",
                    reversible=False,
                )
                conn.execute(
                    """
                    UPDATE import_session_items SET apply_status = ?, error = ?, updated_at = ?
                    WHERE item_id = ?
                    """,
                    (APPLY_SKIPPED, "Protected asset", utc_now(), item["item_id"]),
                )
                continue

            before_path = asset["current_path"]
            before_name = asset["current_filename"]
            before_status = asset["status"]

            if item.get("plan_status") == APPLY_SKIPPED or not item.get("needs_copy"):
                skipped += 1
                after_status = (
                    before_status
                    if before_status in config.PROTECTED_STATUSES
                    else config.STATUS_ORGANIZED
                )
                conn.execute(
                    """
                    UPDATE assets SET review_status = 'imported', updated_at = ?,
                        status = CASE
                            WHEN status IN ('Active', 'Historical', 'Error', 'Excluded') THEN status
                            ELSE 'Organized'
                        END
                    WHERE asset_id = ?
                    """,
                    (utc_now(), asset_id),
                )
                conn.execute(
                    """
                    UPDATE import_session_items SET apply_status = ?, updated_at = ?
                    WHERE item_id = ?
                    """,
                    (APPLY_SKIPPED, utc_now(), item["item_id"]),
                )
                operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=seq,
                    asset_id=asset_id,
                    proposal_id=item.get("proposal_id"),
                    status=operations.ITEM_SKIPPED,
                    before_path=before_path,
                    after_path=before_path,
                    before_filename=before_name,
                    after_filename=before_name,
                    before_asset_status=before_status,
                    after_asset_status=after_status,
                    reversible=False,
                )
                continue

            dest = Path(item["target_path"])
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    existing_hash = _sha256(dest)
                    if existing_hash != item["content_hash"]:
                        blocked += 1
                        operations.add_operation_item(
                            conn,
                            operation_id=operation_id,
                            sequence=seq,
                            asset_id=asset_id,
                            status=operations.ITEM_BLOCKED,
                            before_path=before_path,
                            after_path=str(dest),
                            before_filename=before_name,
                            after_filename=dest.name,
                            before_asset_status=before_status,
                            after_asset_status=before_status,
                            error=f"Destination collision at apply: {dest}",
                            reversible=False,
                        )
                        conn.execute(
                            """
                            UPDATE import_session_items
                            SET apply_status = ?, error = ?, updated_at = ?
                            WHERE item_id = ?
                            """,
                            (APPLY_BLOCKED, f"Collision: {dest}", utc_now(), item["item_id"]),
                        )
                        continue

                src = Path(item["source_path"])
                if not src.is_file():
                    raise FileNotFoundError(f"Source missing: {src}")

                shutil.copy2(src, dest)
                after_path = str(dest.resolve())
                after_name = dest.name
                if _sha256(dest) != item["content_hash"]:
                    raise RuntimeError("Post-copy hash mismatch — import aborted for this file.")

                conn.execute(
                    """
                    UPDATE assets SET
                        current_path = ?,
                        current_filename = ?,
                        folder_tag = '_imports',
                        review_status = 'imported',
                        status = CASE
                            WHEN status IN ('Active', 'Historical', 'Error', 'Excluded') THEN status
                            ELSE 'Organized'
                        END,
                        updated_at = ?
                    WHERE asset_id = ?
                    """,
                    (after_path, after_name, utc_now(), asset_id),
                )
                conn.execute(
                    """
                    UPDATE import_session_items
                    SET apply_status = ?, target_path = ?, updated_at = ?
                    WHERE item_id = ?
                    """,
                    (APPLY_APPLIED, after_path, utc_now(), item["item_id"]),
                )
                operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=seq,
                    asset_id=asset_id,
                    proposal_id=item.get("proposal_id"),
                    status=operations.ITEM_APPLIED,
                    before_path=before_path,
                    after_path=after_path,
                    before_filename=before_name,
                    after_filename=after_name,
                    before_asset_status=before_status,
                    after_asset_status=config.STATUS_ORGANIZED,
                    reversible=True,
                )
                applied += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=seq,
                    asset_id=asset_id,
                    status=operations.ITEM_FAILED,
                    before_path=before_path,
                    after_path=item.get("target_path"),
                    before_filename=before_name,
                    after_filename=item.get("target_filename"),
                    before_asset_status=before_status,
                    after_asset_status=before_status,
                    error=str(exc),
                    reversible=False,
                )
                conn.execute(
                    """
                    UPDATE import_session_items
                    SET apply_status = ?, error = ?, updated_at = ?
                    WHERE item_id = ?
                    """,
                    (APPLY_FAILED, str(exc), utc_now(), item["item_id"]),
                )

            if seq % 25 == 0:
                operations.recount_operation(conn, operation_id)
                conn.commit()
                _update_job(
                    applied=applied,
                    skipped=skipped,
                    failed=failed,
                    blocked=blocked,
                    message=f"Applied {applied}/{len(actionable)}…",
                )

        cancelled = get_import_job_state()["cancel"]
        operations.recount_operation(conn, operation_id)
        finished = utc_now()
        op_status = (
            operations.OP_CANCELLED
            if cancelled
            else (operations.OP_FAILED if failed and not applied else operations.OP_COMPLETED)
        )
        session_status = SESSION_CANCELLED if cancelled else SESSION_COMPLETED
        message = (
            "Import apply cancelled."
            if cancelled
            else (
                f"Import apply finished: {applied} copied, {skipped} skipped, "
                f"{failed} failed, {blocked} blocked. Entity assignments unchanged."
            )
        )
        operations.update_operation(
            conn,
            operation_id,
            status=op_status,
            finished_at=finished,
            message=message,
            collision_count=blocked,
        )
        conn.execute(
            """
            UPDATE import_sessions SET status = ?, finished_at = ?, message = ?
            WHERE session_id = ?
            """,
            (session_status, finished, message, session_id),
        )
        db.set_meta(conn, "last_import_at", finished)
        db.set_meta(conn, "last_import_status", session_status)
        conn.commit()

        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=message,
            applied=applied,
            skipped=skipped,
            failed=failed,
            blocked=blocked,
            operation_id=operation_id,
        )
        return {
            "ok": True,
            "session_id": session_id,
            "operation_id": operation_id,
            "applied": applied,
            "skipped": skipped,
            "failed": failed,
            "blocked": blocked,
            "assigns_entities": False,
            "job": get_import_job_state(),
            "session": get_session(session_id, db_path=db_path),
            "operation": operations.get_operation(
                operation_id, include_items=True, db_path=db_path
            ),
        }
    except Exception as exc:  # noqa: BLE001
        finished = utc_now()
        if operation_id:
            try:
                operations.update_operation(
                    conn,
                    operation_id,
                    status=operations.OP_FAILED,
                    finished_at=finished,
                    message=str(exc),
                )
                conn.commit()
            except Exception:  # noqa: BLE001
                pass
        _update_job(
            running=False,
            phase="idle",
            finished_at=finished,
            message=f"Import apply failed: {exc}",
            operation_id=operation_id,
        )
        raise
    finally:
        conn.close()
        with _job_lock:
            _job_state["running"] = False
            _job_state["cancel"] = False


def start_import_apply_background(
    session_id: str,
    *,
    confirm: bool = False,
    asset_ids: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    state = get_import_job_state()
    if state["running"]:
        return {"ok": False, "error": "An import job is already running.", "job": state}

    # Validate preview gates before backgrounding.
    preview = preview_import_apply(session_id, asset_ids=asset_ids, db_path=db_path)
    if preview["collision_count"]:
        return {
            "ok": False,
            "error": (
                f"Unresolved destination collisions ({preview['collision_count']}). "
                "Resolve before apply."
            ),
            "preview": preview,
        }
    if preview["requires_confirm"] and not confirm:
        return {
            "ok": False,
            "error": f"Large import batch ({preview['total']} items) requires confirm=true.",
            "preview": preview,
        }

    def _target():
        try:
            run_import_apply(
                session_id,
                confirm=True,
                asset_ids=asset_ids,
                db_path=db_path,
            )
        except Exception:
            pass

    thread = threading.Thread(
        target=_target, name="logo-management-import-apply", daemon=True
    )
    thread.start()
    for _ in range(40):
        time.sleep(0.05)
        state = get_import_job_state()
        if state["running"] or state.get("finished_at"):
            break
    return {"ok": True, "job": get_import_job_state(), "preview": preview}
