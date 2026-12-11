"""
FILE GUIDE — logo_management/scanner.py
=======================================
Read-only incremental logo inventory scanner (SIM-354 Phase 1).

Walks game logos (`static/logos/`) and optionally the new-logo library.
Never renames, moves, or deletes files. Streams content hashes; opens image
bytes only for new/changed files (dimensions + thumbnail).
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from backend.logo_management import config, db

try:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = 200_000_000
    _HAS_PIL = True
except ImportError:  # pragma: no cover - Pillow normally present via logo_review tooling
    Image = None  # type: ignore[assignment, misc]
    _HAS_PIL = False


_scan_lock = threading.Lock()
_scan_state: dict = {
    "running": False,
    "cancel": False,
    "run_id": None,
    "operation_id": None,
    "phase": "idle",
    "files_seen": 0,
    "files_upserted": 0,
    "files_skipped": 0,
    "files_errored": 0,
    "message": None,
    "started_at": None,
    "finished_at": None,
    "incremental": True,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_scan_state() -> dict:
    with _scan_lock:
        return dict(_scan_state)


def request_cancel() -> bool:
    with _scan_lock:
        if not _scan_state["running"]:
            return False
        _scan_state["cancel"] = True
        _scan_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def _update_state(**kwargs) -> None:
    with _scan_lock:
        _scan_state.update(kwargs)


def _sha256(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _folder_tag(path: Path, root: Path, repository: str) -> str:
    """Top-level folder under the scan root. Resolves paths so OneDrive / junctions still match."""
    del repository  # reserved for future game-vs-new tag rules
    candidates = [(path, root)]
    try:
        candidates.append((path.resolve(), root.resolve()))
    except OSError:
        pass
    for candidate_path, candidate_root in candidates:
        try:
            rel = candidate_path.relative_to(candidate_root)
        except ValueError:
            continue
        return rel.parts[0] if len(rel.parts) > 1 else "(root)"
    return "(unknown)"


def _image_has_alpha(img) -> bool:
    """True when the source image carries an alpha / transparency channel."""
    if img.mode in ("RGBA", "LA", "PA"):
        return True
    if img.mode == "P" and "transparency" in img.info:
        return True
    return False


def _to_rgba_preserving_alpha(img):
    """
    Convert to RGBA without compositing onto an opaque backdrop.

    JPEG/RGB sources get a fully-opaque alpha plane (correct). Palette and
    true-alpha sources keep transparent pixels so UI checkerboards can show
    cut-outs — never bake black/white fills into the thumb asset.
    """
    if img.mode == "RGBA":
        return img.copy()
    return img.convert("RGBA")


def _thumb_path_for_hash(content_hash: str) -> Path:
    return config.THUMB_DIR / f"{content_hash}.png"


def _thumb_keeps_source_alpha(thumb_path: Path, source_has_alpha: bool) -> bool:
    """Cached thumb is usable: exists, and still has transparency when the source did."""
    if not thumb_path.is_file():
        return False
    if not source_has_alpha or not _HAS_PIL:
        return True
    try:
        with Image.open(thumb_path) as cached:
            if cached.mode != "RGBA":
                return False
            return cached.getchannel("A").getextrema()[0] < 255
    except Exception:  # noqa: BLE001
        return False


def _write_rgba_thumb(img, thumb_path: Path) -> None:
    """Write a PNG thumbnail that preserves alpha. Never saves JPEG."""
    config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    thumb = _to_rgba_preserving_alpha(img)
    thumb.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE), Image.Resampling.LANCZOS)
    # Explicit PNG — JPEG would flatten alpha. No backdrop composite.
    thumb.save(thumb_path, format="PNG", optimize=True)


def _probe_and_thumb(path: Path, content_hash: str) -> dict:
    result = {
        "width": None,
        "height": None,
        "has_alpha": None,
        "format": path.suffix.lower().lstrip(".") or None,
        "error": None,
    }
    if not _HAS_PIL:
        return result
    try:
        with Image.open(path) as img:
            img.load()
            result["width"], result["height"] = img.size
            source_has_alpha = _image_has_alpha(img)
            result["has_alpha"] = int(source_has_alpha)
            result["format"] = (img.format or result["format"] or "").lower() or None
            thumb_path = _thumb_path_for_hash(content_hash)
            if not _thumb_keeps_source_alpha(thumb_path, source_has_alpha):
                _write_rgba_thumb(img, thumb_path)
    except Exception as exc:  # noqa: BLE001 — corrupt files must not abort the scan
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def repair_transparent_thumbs(conn, *, limit: int | None = None) -> int:
    """
    Rebuild thumbs that are missing or that flattened alpha for transparent sources.

    Runs after incremental skips so unchanged files still get a transparency fix
    without re-hashing the whole library.
    """
    if not _HAS_PIL:
        return 0
    config.ensure_dirs()
    sql = (
        "SELECT current_path, content_hash, has_alpha FROM assets "
        "WHERE content_hash IS NOT NULL AND error IS NULL"
    )
    rows = conn.execute(sql).fetchall()
    repaired = 0
    for row in rows:
        if limit is not None and repaired >= limit:
            break
        path = Path(row["current_path"])
        content_hash = row["content_hash"]
        if not path.is_file():
            continue
        thumb_path = _thumb_path_for_hash(content_hash)
        source_has_alpha = bool(row["has_alpha"])
        if _thumb_keeps_source_alpha(thumb_path, source_has_alpha):
            continue
        try:
            with Image.open(path) as img:
                img.load()
                source_has_alpha = _image_has_alpha(img)
                if not _thumb_keeps_source_alpha(thumb_path, source_has_alpha):
                    _write_rgba_thumb(img, thumb_path)
                    repaired += 1
                    if row["has_alpha"] is None or bool(row["has_alpha"]) != source_has_alpha:
                        conn.execute(
                            "UPDATE assets SET has_alpha = ?, updated_at = ? WHERE content_hash = ?",
                            (int(source_has_alpha), utc_now(), content_hash),
                        )
        except Exception:  # noqa: BLE001
            continue
    if repaired:
        conn.commit()
    return repaired


def _process_file(path: Path, root: Path, repository: str) -> dict | None:
    try:
        stat = path.stat()
    except OSError as exc:
        return {
            "path": str(path.resolve()),
            "repository": repository,
            "error": f"stat failed: {exc}",
            "size": 0,
            "mtime": 0.0,
            "filename": path.name,
            "extension": path.suffix.lower(),
            "folder_tag": _folder_tag(path, root, repository),
        }

    content_hash = _sha256(path)
    probe = _probe_and_thumb(path, content_hash)
    return {
        "path": str(path.resolve()),
        "repository": repository,
        "filename": path.name,
        "extension": path.suffix.lower(),
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "content_hash": content_hash,
        "folder_tag": _folder_tag(path, root, repository),
        **probe,
    }


def _iter_root_files(root: Path, repository: str):
    library_root = root if repository == config.REPO_NEW else None
    if not root.is_dir():
        return
    for entry in root.rglob("*"):
        if not entry.is_file():
            continue
        if not config.is_image_candidate(entry, library_root=library_root):
            continue
        yield entry


def _load_existing(conn) -> dict[str, tuple[str, int, float, str]]:
    """path -> (asset_id, size, mtime, status)."""
    return {
        row["current_path"]: (row["asset_id"], row["size_bytes"], row["mtime"], row["status"])
        for row in conn.execute(
            "SELECT asset_id, current_path, size_bytes, mtime, status FROM assets"
        )
    }


def _upsert_asset(conn, record: dict, existing: dict[str, tuple[str, int, float, str]]) -> str:
    now = utc_now()
    path = record["path"]
    prior = existing.get(path)
    asset_id = prior[0] if prior else str(uuid.uuid4())
    prior_status = prior[3] if prior else None

    # Classification is applied in a second pass; preserve protected statuses
    # when we only refresh metadata. New files start as New or Historical by repo.
    if prior_status in config.PROTECTED_STATUSES:
        status = prior_status
    elif record.get("error") and not record.get("content_hash"):
        status = config.STATUS_ERROR
    elif record["repository"] == config.REPO_GAME:
        status = prior_status if prior_status else config.STATUS_HISTORICAL
    else:
        status = prior_status if prior_status and prior_status != config.STATUS_ERROR else config.STATUS_NEW
        if prior_status in config.PROTECTED_STATUSES:
            status = prior_status

    if record.get("error") and record.get("content_hash"):
        # Soft error (probe failed) — keep row, mark Error only if brand new
        if not prior:
            status = config.STATUS_ERROR

    conn.execute(
        """
        INSERT INTO assets (
            asset_id, repository, current_path, current_filename, extension,
            original_path, original_filename, content_hash, size_bytes, mtime,
            width, height, has_alpha, format, status, naming_status, review_status,
            folder_tag, error, indexed_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)
        ON CONFLICT(current_path) DO UPDATE SET
            repository = excluded.repository,
            current_filename = excluded.current_filename,
            extension = excluded.extension,
            content_hash = excluded.content_hash,
            size_bytes = excluded.size_bytes,
            mtime = excluded.mtime,
            width = COALESCE(excluded.width, assets.width),
            height = COALESCE(excluded.height, assets.height),
            has_alpha = COALESCE(excluded.has_alpha, assets.has_alpha),
            format = COALESCE(excluded.format, assets.format),
            status = CASE
                WHEN assets.status IN ('Active', 'Historical') THEN assets.status
                ELSE excluded.status
            END,
            folder_tag = excluded.folder_tag,
            error = excluded.error,
            updated_at = excluded.updated_at
        """,
        (
            asset_id,
            record["repository"],
            path,
            record["filename"],
            record["extension"],
            path,
            record["filename"],
            record.get("content_hash"),
            record["size"],
            record["mtime"],
            record.get("width"),
            record.get("height"),
            record.get("has_alpha"),
            record.get("format"),
            status,
            record.get("folder_tag"),
            record.get("error"),
            now,
            now,
        ),
    )
    return asset_id


def _scan_root(
    conn,
    root: Path,
    repository: str,
    existing: dict[str, tuple[str, int, float, str]],
    *,
    workers: int = 4,
) -> tuple[int, int, int, int]:
    seen = upserted = skipped = errored = 0
    to_process: list[Path] = []

    for path in _iter_root_files(root, repository):
        if get_scan_state()["cancel"]:
            break
        seen += 1
        if seen % 250 == 0:
            _update_state(message=f"Walking {repository}: {seen} files…")
        resolved = str(path.resolve())
        try:
            stat = path.stat()
        except OSError:
            errored += 1
            continue
        prior = existing.get(resolved)
        if prior and prior[1] == stat.st_size and abs(prior[2] - stat.st_mtime) < 0.001:
            # Cheap metadata repair: keep folder_tag aligned with on-disk path
            # even when content hashing is skipped.
            expected_tag = _folder_tag(path, root, repository)
            conn.execute(
                """
                UPDATE assets
                SET folder_tag = ?, updated_at = ?
                WHERE asset_id = ?
                  AND COALESCE(folder_tag, '') != ?
                """,
                (expected_tag, utc_now(), prior[0], expected_tag),
            )
            skipped += 1
            continue
        to_process.append(path)

    _update_state(
        phase=f"hashing:{repository}",
        message=f"Processing {len(to_process)} changed files in {repository}",
    )

    if not to_process:
        return seen, upserted, skipped, errored

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_process_file, path, root, repository): path for path in to_process
        }
        for future in as_completed(futures):
            if get_scan_state()["cancel"]:
                break
            record = future.result()
            if record is None:
                continue
            if record.get("error") and not record.get("content_hash"):
                errored += 1
            _upsert_asset(conn, record, existing)
            upserted += 1
            if upserted % 50 == 0:
                conn.commit()
                _update_state(message=f"Indexed {upserted}/{len(to_process)} in {repository}")
    conn.commit()
    return seen, upserted, skipped, errored


def run_scan(*, include_new_library: bool = True, db_path: Path | None = None) -> dict:
    """Run a full incremental scan. Safe to call from a background thread."""
    with _scan_lock:
        if _scan_state["running"]:
            return {"ok": False, "error": "A scan is already running.", **dict(_scan_state)}
        _scan_state.update(
            {
                "running": True,
                "cancel": False,
                "operation_id": None,
                "phase": "starting",
                "files_seen": 0,
                "files_upserted": 0,
                "files_skipped": 0,
                "files_errored": 0,
                "message": "Starting incremental scan (unchanged files skipped)…",
                "started_at": utc_now(),
                "finished_at": None,
                "incremental": True,
            }
        )

    config.ensure_dirs()
    conn = db.connect(db_path)
    run_id = None
    operation_id = None
    try:
        from backend.logo_management import operations as operations_mod

        started = utc_now()
        cur = conn.execute(
            "INSERT INTO scan_runs (started_at, status, roots_scanned) VALUES (?, ?, ?)",
            (started, "running", ""),
        )
        run_id = cur.lastrowid
        op = operations_mod.create_operation(
            conn,
            action_type=operations_mod.ACTION_SCAN,
            total_items=0,
            message="Incremental inventory scan (unchanged path/size/mtime skipped).",
            status=operations_mod.OP_RUNNING,
            meta={
                "reversible": False,
                "incremental": True,
                "writes_disk": False,
                "include_new_library": include_new_library,
            },
        )
        operation_id = op["operation_id"]
        operations_mod.update_operation(
            conn, operation_id, started_at=started, status=operations_mod.OP_RUNNING
        )
        conn.commit()
        _update_state(run_id=run_id, operation_id=operation_id)

        existing = _load_existing(conn)
        roots: list[tuple[Path, str]] = [(config.game_logos_dir(), config.REPO_GAME)]
        if include_new_library and config.new_library_available():
            roots.append((config.NEW_LIBRARY_ROOT, config.REPO_NEW))

        total_seen = total_upserted = total_skipped = total_errored = 0
        root_names: list[str] = []

        for root, repository in roots:
            if get_scan_state()["cancel"]:
                break
            root_names.append(f"{repository}:{root}")
            _update_state(phase=f"walking:{repository}", message=f"Scanning {root}")
            seen, upserted, skipped, errored = _scan_root(conn, root, repository, existing)
            total_seen += seen
            total_upserted += upserted
            total_skipped += skipped
            total_errored += errored
            # Refresh existing map so cross-root path collisions keep IDs
            existing = _load_existing(conn)
            _update_state(
                files_seen=total_seen,
                files_upserted=total_upserted,
                files_skipped=total_skipped,
                files_errored=total_errored,
            )

        # Ensure PNG thumbs keep alpha even for files skipped as unchanged.
        if not get_scan_state()["cancel"]:
            _update_state(phase="thumbs", message="Repairing transparent thumbnails…")
            repaired = repair_transparent_thumbs(conn)
            if repaired:
                _update_state(message=f"Rebuilt {repaired} transparent thumbnails")

        # Classify Active / Historical / New after inventory is current.
        if not get_scan_state()["cancel"]:
            _update_state(phase="classifying", message="Classifying Active / Historical / New")
            from backend.logo_management.classify import classify_assets

            classify_assets(conn)

        cancelled = get_scan_state()["cancel"]
        finished = utc_now()
        status = "cancelled" if cancelled else "completed"
        message = (
            "Scan cancelled."
            if cancelled
            else (
                f"Incremental scan complete: {total_upserted} changed/new, "
                f"{total_skipped} unchanged skipped, {total_seen} walked."
            )
        )
        conn.execute(
            """
            UPDATE scan_runs SET finished_at = ?, status = ?, roots_scanned = ?,
                files_seen = ?, files_upserted = ?, files_skipped = ?, files_errored = ?,
                message = ?
            WHERE id = ?
            """,
            (
                finished,
                status,
                "|".join(root_names),
                total_seen,
                total_upserted,
                total_skipped,
                total_errored,
                message,
                run_id,
            ),
        )
        db.set_meta(conn, "last_scan_at", finished)
        db.set_meta(conn, "last_scan_status", status)
        if operation_id:
            from backend.logo_management import operations as operations_mod

            op_status = (
                operations_mod.OP_CANCELLED
                if cancelled
                else (
                    operations_mod.OP_FAILED
                    if total_errored and not total_upserted
                    else operations_mod.OP_COMPLETED
                )
            )
            operations_mod.finalize_summary_operation(
                conn,
                operation_id,
                status=op_status,
                message=message,
                total_items=total_seen,
                applied_count=total_upserted,
                failed_count=total_errored,
                skipped_count=total_skipped,
                finished_at=finished,
                merge_meta={
                    "roots": root_names,
                    "incremental": True,
                    "files_seen": total_seen,
                    "files_upserted": total_upserted,
                    "files_skipped": total_skipped,
                    "files_errored": total_errored,
                },
            )
        conn.commit()
        _update_state(
            running=False,
            phase="idle",
            finished_at=finished,
            message=message,
            files_seen=total_seen,
            files_upserted=total_upserted,
            files_skipped=total_skipped,
            files_errored=total_errored,
            operation_id=operation_id,
        )
        return get_scan_state()
    except Exception as exc:  # noqa: BLE001
        finished = utc_now()
        if run_id is not None:
            conn.execute(
                "UPDATE scan_runs SET finished_at = ?, status = ?, message = ? WHERE id = ?",
                (finished, "failed", str(exc), run_id),
            )
        if operation_id:
            try:
                from backend.logo_management import operations as operations_mod

                operations_mod.finalize_summary_operation(
                    conn,
                    operation_id,
                    status=operations_mod.OP_FAILED,
                    message=f"Scan failed: {exc}",
                    finished_at=finished,
                )
            except Exception:  # noqa: BLE001
                pass
        conn.commit()
        _update_state(
            running=False,
            phase="idle",
            finished_at=finished,
            message=f"Scan failed: {exc}",
        )
        raise
    finally:
        conn.close()
        with _scan_lock:
            _scan_state["running"] = False
            _scan_state["cancel"] = False


def start_scan_background(*, include_new_library: bool = True) -> dict:
    """Kick off a scan on a daemon thread; return immediate status."""
    state = get_scan_state()
    if state["running"]:
        return {"ok": False, "error": "A scan is already running.", "scan": state}

    def _target():
        try:
            run_scan(include_new_library=include_new_library)
        except Exception:
            pass

    thread = threading.Thread(target=_target, name="logo-management-scan", daemon=True)
    thread.start()
    # Brief yield so state flips to running before response
    for _ in range(20):
        time.sleep(0.05)
        state = get_scan_state()
        if state["running"] or state.get("finished_at"):
            break
    return {"ok": True, "scan": get_scan_state()}
