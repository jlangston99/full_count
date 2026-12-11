"""
FILE GUIDE — logo_management/convert_png.py
==========================================
SIM-538 Convert v2 — OOTP Tools `png_service` / `image_loader` parity.

Batch convert + optional folder watch for Logo Management.

Policy (documented + enforced here):
  * rembg is **optional** and **off by default**. Convert always works with
    Pillow (+ PSD/SVG loaders). Background removal runs only when the caller
    sets remove_background=True *and* rembg is installed; otherwise the flag
    is recorded as requested-but-unavailable and pixels are left intact.
  * delete_original defaults to **False**. Originals are removed only when the
    caller explicitly opts in; every conversion (including deletes) is written
    through Operations history — no silent deletes.
  * Watch path uses the same convert + Operations path as one-shot convert.
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.logo_management import config, db, operations
from backend.logo_management.image_loader import (
    ALL_CONVERT_EXTENSIONS,
    can_enqueue_for_conversion,
    load_image,
    loader_capabilities,
)

try:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = 200_000_000
    _HAS_PIL = True
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment, misc]
    _HAS_PIL = False

_CONVERTIBLE = ALL_CONVERT_EXTENSIONS - {".png"}
CONVERT_CHUNK_SIZE = 500

REMBG_POLICY = (
    "rembg is optional and off by default. Install rembg[cpu] for optional "
    "background removal; Convert still produces transparent PNG from PSD/SVG/"
    "raster without it. Never required for watch or batch convert."
)
DELETE_ORIGINAL_POLICY = (
    "delete_original defaults to false. When true, originals are unlinked only "
    "after a successful PNG write and the deletion is recorded on the Convert "
    "Operations entry (no silent deletes)."
)


class ConvertError(ValueError):
    """User-facing convert-to-PNG error."""


def rembg_available() -> bool:
    try:
        import rembg  # noqa: F401

        return True
    except ImportError:
        return False


def _load_rgba(path: Path) -> Any:
    if not _HAS_PIL:
        raise ConvertError("Pillow is required for Convert to PNG.")
    image = load_image(path)
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    return image


def _maybe_remove_background(image: Any) -> Any:
    if not rembg_available():
        return image
    from rembg import remove

    return remove(image)


def convert_file_to_png(
    source: Path,
    *,
    output_dir: Path | None = None,
    remove_background: bool = False,
    delete_original: bool = False,
) -> dict[str, Any]:
    source = Path(source)
    if not source.is_file():
        raise ConvertError(f"File not found: {source}")
    ext = source.suffix.lower()
    if ext == ".png" and not remove_background:
        return {
            "ok": True,
            "skipped": True,
            "reason": "Already PNG.",
            "source_path": str(source),
            "output_path": str(source),
            "deleted_original": False,
        }
    if ext not in _CONVERTIBLE and ext != ".png":
        raise ConvertError(f"Unsupported extension: {ext}")

    out_dir = Path(output_dir) if output_dir else source.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{source.stem}.png"
    if out_path.exists() and out_path.resolve() != source.resolve():
        out_path = out_dir / f"{source.stem}_{uuid.uuid4().hex[:6]}.png"

    image = _load_rgba(source)
    rembg_applied = False
    if remove_background:
        if rembg_available():
            image = _maybe_remove_background(image)
            rembg_applied = True
    image.save(out_path, "PNG")

    deleted_original = False
    if (
        delete_original
        and source.resolve() != out_path.resolve()
        and source.suffix.lower() != ".png"
    ):
        try:
            source.unlink()
            deleted_original = True
        except OSError:
            deleted_original = False

    return {
        "ok": True,
        "skipped": False,
        "source_path": str(source),
        "output_path": str(out_path),
        "remove_background": rembg_applied,
        "remove_background_requested": bool(remove_background),
        "deleted_original": deleted_original,
    }


def _collect_files(paths: list[str], *, remove_background: bool) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw.strip()) if isinstance(raw, str) else Path(raw)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for entry in sorted(p.rglob("*")):
                if not entry.is_file():
                    continue
                if entry.name.lower() == "archive" or "archive" in entry.parts:
                    continue
                ext = entry.suffix.lower()
                if ext in _CONVERTIBLE or (ext == ".png" and remove_background):
                    files.append(entry)
        else:
            raise ConvertError(f"Path not found: {p}")
    return files


def _record_convert_batch(
    files: list[Path],
    *,
    remove_background: bool,
    delete_original: bool,
    output_dir: Path | None,
    db_path: Path | None,
    source_label: str,
    meta_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not _HAS_PIL:
        raise ConvertError("Pillow is required for Convert to PNG.")

    chunk_size = CONVERT_CHUNK_SIZE
    chunks = [files[i : i + chunk_size] for i in range(0, len(files), chunk_size)] or [[]]

    converted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    deleted_originals: list[str] = []
    operation_ids: list[str] = []

    conn = db.connect(db_path)
    try:
        for chunk_index, chunk in enumerate(chunks, start=1):
            chunk_label = (
                f"chunk {chunk_index}/{len(chunks)}"
                if len(chunks) > 1
                else "single batch"
            )
            op = operations.create_operation(
                conn,
                action_type=operations.ACTION_CONVERT_PNG,
                total_items=len(chunk),
                message=(
                    f"Convert images to PNG ({source_label}; rembg optional) — {chunk_label}."
                ),
                status=operations.OP_RUNNING,
                meta={
                    "reversible": False,
                    "writes_disk": True,
                    "remove_background": remove_background,
                    "rembg_available": rembg_available(),
                    "rembg_policy": REMBG_POLICY,
                    "delete_original": bool(delete_original),
                    "delete_original_policy": DELETE_ORIGINAL_POLICY,
                    "ootp_tools_parity": "toPNG/png_service/image_loader",
                    "source": source_label,
                    "chunk_index": chunk_index,
                    "chunk_total": len(chunks),
                    "chunk_size": chunk_size,
                    "files_total": len(files),
                    **(meta_extra or {}),
                },
            )
            operation_id = op["operation_id"]
            operation_ids.append(operation_id)
            operations.update_operation(
                conn,
                operation_id,
                started_at=operations.utc_now(),
                status=operations.OP_RUNNING,
            )
            conn.commit()

            chunk_converted = chunk_skipped = chunk_failed = 0
            chunk_deleted = 0
            for local_idx, path in enumerate(chunk, start=1):
                idx = (chunk_index - 1) * chunk_size + local_idx
                try:
                    result = convert_file_to_png(
                        path,
                        output_dir=output_dir,
                        remove_background=remove_background,
                        delete_original=delete_original,
                    )
                    if result.get("skipped"):
                        skipped.append(result)
                        chunk_skipped += 1
                        status = operations.ITEM_SKIPPED
                    else:
                        converted.append(result)
                        chunk_converted += 1
                        status = operations.ITEM_APPLIED
                    if result.get("deleted_original"):
                        deleted_originals.append(str(result.get("source_path") or path))
                        chunk_deleted += 1
                    note = result.get("reason")
                    if result.get("deleted_original"):
                        note = (note + "; " if note else "") + "original deleted (audited)"
                    operations.add_operation_item(
                        conn,
                        operation_id=operation_id,
                        sequence=local_idx,
                        asset_id=f"convert:{idx}",
                        status=status,
                        before_path=result.get("source_path"),
                        after_path=result.get("output_path"),
                        before_filename=Path(result.get("source_path") or path).name,
                        after_filename=Path(result.get("output_path") or path).name,
                        reversible=False,
                        error=note,
                    )
                except Exception as exc:  # noqa: BLE001
                    failed.append({"source_path": str(path), "error": str(exc)})
                    chunk_failed += 1
                    operations.add_operation_item(
                        conn,
                        operation_id=operation_id,
                        sequence=local_idx,
                        asset_id=f"convert:{idx}",
                        status=operations.ITEM_FAILED,
                        before_path=str(path),
                        before_filename=path.name,
                        error=str(exc),
                        reversible=False,
                    )

            operations.recount_operation(conn, operation_id)
            chunk_final = (
                operations.OP_FAILED
                if chunk_failed and not chunk_converted
                else operations.OP_COMPLETED
            )
            chunk_message = (
                f"Converted {chunk_converted} to PNG"
                + (f"; skipped {chunk_skipped}" if chunk_skipped else "")
                + (f"; failed {chunk_failed}" if chunk_failed else "")
                + (f"; deleted originals {chunk_deleted}" if chunk_deleted else "")
                + (f" ({chunk_label})." if len(chunks) > 1 else ".")
            )
            operations.finalize_summary_operation(
                conn,
                operation_id,
                status=chunk_final,
                message=chunk_message,
                total_items=len(chunk),
                applied_count=chunk_converted,
                failed_count=chunk_failed,
                skipped_count=chunk_skipped,
                merge_meta={
                    "deleted_original_count": chunk_deleted,
                    "deleted_original_paths": deleted_originals[-chunk_deleted:]
                    if chunk_deleted
                    else [],
                },
            )
            conn.commit()
    finally:
        conn.close()

    message = (
        f"Converted {len(converted)} to PNG"
        + (f"; skipped {len(skipped)}" if skipped else "")
        + (f"; failed {len(failed)}" if failed else "")
        + (f"; deleted originals {len(deleted_originals)}" if deleted_originals else "")
        + (
            f" across {len(chunks)} auto-chunks of ≤{chunk_size}."
            if len(chunks) > 1
            else "."
        )
    )

    return {
        "ok": True,
        "operation_id": operation_ids[-1] if operation_ids else None,
        "operation_ids": operation_ids,
        "chunks": len(chunks),
        "chunk_size": chunk_size,
        "files_total": len(files),
        "converted": len(converted),
        "skipped": len(skipped),
        "failed": len(failed),
        "deleted_originals": len(deleted_originals),
        "items_converted": converted[:50],
        "items_failed": failed[:20],
        "rembg_available": rembg_available(),
        "remove_background": remove_background,
        "delete_original": bool(delete_original),
        "message": message,
        "rembg_policy": REMBG_POLICY,
        "delete_original_policy": DELETE_ORIGINAL_POLICY,
        "ootp_tools_note": (
            "Parity with OOTP Tools logo tools png_service/image_loader — "
            "Pillow + PSD/SVG(/HTML) loaders; rembg optional; "
            "delete_original audited via Operations (default keep)."
        ),
    }


def convert_paths(
    paths: list[str],
    *,
    remove_background: bool = False,
    delete_original: bool = False,
    output_dir: str | Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Convert one or more files/folders to PNG. Records an Operations history entry.
    delete_original defaults to False and is always audited when True.
    """
    if not paths:
        raise ConvertError("Provide at least one file or folder path.")
    if delete_original is None:
        delete_original = False
    files = _collect_files(paths, remove_background=remove_background)
    out = Path(output_dir) if output_dir else None
    return _record_convert_batch(
        files,
        remove_background=remove_background,
        delete_original=bool(delete_original),
        output_dir=out,
        db_path=db_path,
        source_label="batch",
    )


# ---------------------------------------------------------------------------
# Folder watch (png_service parity)
# ---------------------------------------------------------------------------

LogCallback = Callable[[str], None]


class _WatchHandler:
    """Thin adapter so tests can drive enqueue without a real Observer."""

    def __init__(self, service: "ConvertWatchService"):
        self._service = service

    def on_created(self, event: Any) -> None:
        if getattr(event, "is_directory", False):
            return
        src = getattr(event, "src_path", None)
        if src:
            self._service.enqueue_path(Path(src))


class ConvertWatchService:
    """
    Watch a folder and convert new files to PNG (OOTP Tools png_service shape).

    Defaults: rembg off, delete_original false. Each conversion writes Operations.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job_queue: queue.Queue[Path | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._observer: Any = None
        self._running = False
        self._watch_path: Path | None = None
        self._output_dir: Path | None = None
        self._remove_background = False
        self._delete_original = False
        self._db_path: Path | None = None
        self._pending = 0
        self._converting_name = ""
        self._last_message = ""
        self._last_error: str | None = None
        self._converted_count = 0
        self._failed_count = 0
        self._logs: list[str] = []

    def _log(self, message: str) -> None:
        self._last_message = message
        self._logs.append(message)
        if len(self._logs) > 100:
            self._logs = self._logs[-100:]

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "watch_path": str(self._watch_path) if self._watch_path else None,
                "output_dir": str(self._output_dir) if self._output_dir else None,
                "remove_background": self._remove_background,
                "delete_original": self._delete_original,
                "pending": self._pending,
                "converting": self._converting_name or None,
                "converted_count": self._converted_count,
                "failed_count": self._failed_count,
                "last_message": self._last_message or None,
                "last_error": self._last_error,
                "recent_logs": list(self._logs[-20:]),
                "rembg_available": rembg_available(),
                "rembg_policy": REMBG_POLICY,
                "delete_original_policy": DELETE_ORIGINAL_POLICY,
            }

    def enqueue_path(self, path: Path, *, delay: bool = True) -> None:
        path = Path(path)
        if not self._watch_path:
            return
        if not path.is_file():
            return
        try:
            if path.parent.resolve() != self._watch_path.resolve():
                return
        except OSError:
            return
        if path.name.lower() == "archive" or path.parent.name.lower() == "archive":
            return
        if delay:
            time.sleep(0.35)
        if not can_enqueue_for_conversion(path):
            self._log(f"Skipping {path.name}: not a supported image")
            return
        self._job_queue.put(path)
        with self._lock:
            self._pending += 1
        self._log(f"Queued: {path.name}")

    def _scan_existing(self) -> None:
        if not self._watch_path or not self._watch_path.is_dir():
            return
        for entry in sorted(self._watch_path.iterdir()):
            if entry.is_file() and entry.name.lower() != "archive":
                self.enqueue_path(entry, delay=False)

    def _worker_loop(self) -> None:
        while True:
            job = self._job_queue.get()
            if job is None:
                break
            with self._lock:
                self._pending = max(0, self._pending - 1)
                self._converting_name = job.name
            self._log(f"Converting: {job.name}")
            try:
                result = _record_convert_batch(
                    [job],
                    remove_background=self._remove_background,
                    delete_original=self._delete_original,
                    output_dir=self._output_dir,
                    db_path=self._db_path,
                    source_label="watch",
                    meta_extra={
                        "watch_path": str(self._watch_path) if self._watch_path else None
                    },
                )
                if result.get("failed"):
                    with self._lock:
                        self._failed_count += 1
                    err = (result.get("items_failed") or [{}])[0].get("error")
                    self._last_error = err
                    self._log(f"Failed: {job.name}" + (f" — {err}" if err else ""))
                else:
                    with self._lock:
                        self._converted_count += int(result.get("converted") or 0)
                    self._log(f"Done: {job.name}")
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._failed_count += 1
                self._last_error = str(exc)
                self._log(f"Failed: {job.name} — {exc}")
            with self._lock:
                self._converting_name = ""
            self._job_queue.task_done()

    def start(
        self,
        watch_path: str | Path,
        *,
        output_dir: str | Path | None = None,
        remove_background: bool = False,
        delete_original: bool = False,
        scan_existing: bool = True,
        db_path: Path | None = None,
    ) -> dict[str, Any]:
        watch = Path(watch_path)
        if not watch_path or not str(watch_path).strip():
            raise ConvertError("watch_path is required.")
        watch.mkdir(parents=True, exist_ok=True)
        (watch / "archive").mkdir(exist_ok=True)
        out = Path(output_dir) if output_dir else watch
        out.mkdir(parents=True, exist_ok=True)

        with self._lock:
            if self._running:
                return {"ok": True, "already_running": True, **self.status()}

            self._job_queue = queue.Queue()
            self._watch_path = watch
            self._output_dir = out
            self._remove_background = bool(remove_background)
            self._delete_original = bool(delete_original)
            self._db_path = db_path
            self._converted_count = 0
            self._failed_count = 0
            self._last_error = None
            self._running = True

        self._worker = threading.Thread(
            target=self._worker_loop, name="logo-convert-watch", daemon=True
        )
        self._worker.start()

        if scan_existing:
            self._scan_existing()

        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            handler = _WatchHandler(self)
            # Bridge to watchdog's FileSystemEventHandler interface
            class _Handler(FileSystemEventHandler):
                def on_created(self, event):  # noqa: ANN001
                    handler.on_created(event)

            observer = Observer()
            observer.schedule(_Handler(), str(watch), recursive=False)
            observer.start()
            self._observer = observer
            self._log(f"Watching {watch}")
        except ImportError:
            self._observer = None
            self._log(f"Watching {watch} (no watchdog — use scan-existing / drop then scan)")

        return {"ok": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            was_running = self._running
            self._running = False
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            self._observer = None
        self._job_queue.put(None)
        if self._worker is not None:
            self._worker.join(timeout=15)
            self._worker = None
        # Drain leftover sentinel/jobs
        while True:
            try:
                item = self._job_queue.get_nowait()
                if item is None:
                    break
            except queue.Empty:
                break
        self._log("Convert watch stopped" if was_running else "Convert watch already stopped")
        return {"ok": True, **self.status()}

    def scan_existing_now(self) -> dict[str, Any]:
        if not self._running or not self._watch_path:
            raise ConvertError("Convert watch is not running.")
        self._scan_existing()
        return {"ok": True, **self.status()}


_watch_service = ConvertWatchService()


def get_watch_service() -> ConvertWatchService:
    return _watch_service


def convert_png_capabilities(db_path: Path | None = None) -> dict[str, Any]:
    loaders = loader_capabilities()
    settings = config.load_settings(db_path)
    convert_defaults = settings.get("convert") or {}
    default_watch = convert_defaults.get("default_watch_path") or str(
        config.default_convert_watch_path()
    )
    return {
        "pillow": _HAS_PIL,
        "rembg_available": rembg_available(),
        "rembg_policy": REMBG_POLICY,
        "rembg_default": bool(convert_defaults.get("remove_background", False)),
        "delete_original_default": bool(convert_defaults.get("delete_original", False)),
        "delete_original_policy": DELETE_ORIGINAL_POLICY,
        "loaders": loaders,
        "supported_extensions": loaders.get("supported_extensions"),
        "watch": _watch_service.status(),
        "default_watch_path": str(default_watch),
        "default_output_dir": convert_defaults.get("default_output_dir") or None,
        "settings": settings,
        "ootp_tools_path": r"C:\Users\jackl\OneDrive\Documents\GitHub\OOTP Tools\logo tools",
        "note": (
            "Convert v2: Pillow + PSD/SVG/SVGZ/HTML loaders; optional folder watch; "
            "rembg optional/off by default; delete_original audited via Operations "
            "(default keep originals). Defaults come from LM Settings (SIM-541)."
        ),
    }
