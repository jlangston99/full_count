"""
================================================================================
FILE GUIDE — logo_review/index.py (stage 1: scan the library)
================================================================================

What this script does:
    Walks the OneDrive logo library once and records, for every image:
      - an MD5 hash          -> finds byte-identical copies
      - a perceptual hash    -> finds visually similar copies (resized, re-saved)
      - width, height, alpha -> lets you tell finished marks from stock art
      - a cached thumbnail   -> so the review UI loads instantly

    Thumbnails are named after the MD5, so identical copies share one file on
    disk and the cache stays small.

How to run (from repo root):
    .\\.venv\\Scripts\\python -m scripts.logo_review.index
    .\\.venv\\Scripts\\python -m scripts.logo_review.index --reset   # full rebuild
    .\\.venv\\Scripts\\python -m scripts.logo_review.index --limit 500

Re-running is cheap: files whose path, size and modified-time are unchanged
are skipped, so a second pass only picks up what you have edited since.

Nothing here modifies the library. It only reads.
================================================================================
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

if __package__ in (None, ""):  # allow `python scripts/logo_review/index.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.logo_review import config, db
else:
    from . import config, db

# Pillow refuses very large images by default as a decompression-bomb guard.
# Logo art is small; a few oversized scans are legitimate.
Image.MAX_IMAGE_PIXELS = 200_000_000

DHASH_SIZE = 8  # produces a 64-bit hash


def compute_md5(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_dhash(image: Image.Image) -> str:
    """Difference hash: 64 bits describing the image's brightness gradients.

    Two images that look alike produce hashes differing in only a few bits,
    even if one was resized or re-saved at a different quality.
    """
    small = image.convert("L").resize((DHASH_SIZE + 1, DHASH_SIZE), Image.Resampling.LANCZOS)
    # get_flattened_data() replaced getdata() in Pillow 11.3.
    reader = getattr(small, "get_flattened_data", None) or small.getdata
    pixels = list(reader())
    bits = 0
    for row in range(DHASH_SIZE):
        offset = row * (DHASH_SIZE + 1)
        for col in range(DHASH_SIZE):
            bits <<= 1
            if pixels[offset + col] > pixels[offset + col + 1]:
                bits |= 1
    return f"{bits:016x}"


def flatten_for_hash(image: Image.Image) -> Image.Image:
    """Composite transparency onto white.

    Without this, a logo with a transparent background and the same logo with a
    white background hash differently, and they are exactly the pair you most
    want the reviewer to catch.
    """
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        backdrop = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(backdrop, rgba).convert("RGB")
    return image.convert("RGB")


def probe_image(path: Path, thumb_dir: Path, md5: str) -> dict:
    """Read one image: dimensions, transparency, perceptual hash, thumbnail."""
    result: dict = {"width": None, "height": None, "has_alpha": 0, "dhash": None, "error": None}
    try:
        with Image.open(path) as img:
            img.load()
            result["width"], result["height"] = img.size
            result["has_alpha"] = int(
                img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            )
            flat = flatten_for_hash(img)
            result["dhash"] = compute_dhash(flat)

            thumb_path = thumb_dir / f"{md5}.png"
            if not thumb_path.exists():
                # Keep transparency in the thumbnail so the UI can show a
                # checkerboard and you can see which files are cut out.
                thumb = img.convert("RGBA")
                thumb.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE), Image.Resampling.LANCZOS)
                thumb.save(thumb_path, "PNG", optimize=True)
    except Exception as exc:  # noqa: BLE001 - a corrupt file must not stop the scan
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def process_file(path: Path, thumb_dir: Path) -> dict | None:
    try:
        stat = path.stat()
    except OSError as exc:
        return {"path": str(path), "error": f"stat failed: {exc}"}

    md5 = compute_md5(path)
    probe = probe_image(path, thumb_dir, md5)
    return {
        "path": str(path),
        "folder_tag": config.folder_tag(path),
        "filename": path.name,
        "stem": path.stem,
        "ext": path.suffix.lower(),
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "md5": md5,
        **probe,
    }


def load_existing(conn) -> dict[str, tuple[int, float]]:
    """Map path -> (size, mtime) for everything already indexed."""
    return {
        row["path"]: (row["size"], row["mtime"])
        for row in conn.execute("SELECT path, size, mtime FROM files")
    }


def upsert(conn, record: dict) -> None:
    conn.execute(
        """
        INSERT INTO files (path, folder_tag, filename, stem, ext, size, mtime,
                           md5, dhash, width, height, has_alpha, error, indexed_at)
        VALUES (:path, :folder_tag, :filename, :stem, :ext, :size, :mtime,
                :md5, :dhash, :width, :height, :has_alpha, :error, :indexed_at)
        ON CONFLICT(path) DO UPDATE SET
            folder_tag = excluded.folder_tag,
            filename   = excluded.filename,
            stem       = excluded.stem,
            ext        = excluded.ext,
            size       = excluded.size,
            mtime      = excluded.mtime,
            md5        = excluded.md5,
            dhash      = excluded.dhash,
            width      = excluded.width,
            height     = excluded.height,
            has_alpha  = excluded.has_alpha,
            error      = excluded.error,
            indexed_at = excluded.indexed_at
        """,
        record,
    )


def run_index(reset: bool = False, limit: int | None = None, workers: int = 8) -> int:
    if not config.LIBRARY_ROOT.is_dir():
        print(f"Library not found: {config.LIBRARY_ROOT}", file=sys.stderr)
        print("Set LOGO_LIBRARY_ROOT or edit scripts/logo_review/config.py", file=sys.stderr)
        return 1

    config.ensure_dirs()
    conn = db.connect()

    if reset:
        print("--reset: clearing previous index (thumbnails are kept)")
        conn.executescript("DELETE FROM set_members; DELETE FROM sets; DELETE FROM files;")
        conn.commit()

    print(f"Scanning {config.LIBRARY_ROOT} ...")
    started = time.time()
    all_paths = list(config.iter_library_files())
    print(f"Found {len(all_paths):,} logo-pool files in {time.time() - started:.1f}s")

    existing = load_existing(conn)
    todo = [
        path
        for path in all_paths
        if _needs_reindex(path, existing)
    ]
    skipped = len(all_paths) - len(todo)
    if limit is not None:
        todo = todo[:limit]

    print(f"Unchanged since last run: {skipped:,}")
    print(f"To index now: {len(todo):,}")
    if not todo:
        _prune_missing(conn, all_paths)
        conn.commit()
        conn.close()
        print("Index already up to date.")
        return 0

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    done = 0
    failed = 0
    started = time.time()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for record in pool.map(lambda p: process_file(p, config.THUMB_DIR), todo):
            if record is None:
                continue
            record.setdefault("folder_tag", "(unknown)")
            record.setdefault("filename", Path(record["path"]).name)
            record.setdefault("stem", Path(record["path"]).stem)
            record.setdefault("ext", Path(record["path"]).suffix.lower())
            for key in ("size", "mtime", "md5", "dhash", "width", "height", "has_alpha"):
                record.setdefault(key, None)
            record["size"] = record["size"] or 0
            record["mtime"] = record["mtime"] or 0.0
            record["has_alpha"] = record["has_alpha"] or 0
            record["indexed_at"] = stamp
            upsert(conn, record)
            if record.get("error"):
                failed += 1
            done += 1
            if done % 2000 == 0:
                conn.commit()
                rate = done / max(time.time() - started, 0.001)
                remaining = (len(todo) - done) / max(rate, 0.001)
                print(
                    f"  {done:,}/{len(todo):,}  ({rate:.0f}/s, ~{remaining/60:.1f} min left)",
                    flush=True,
                )

    conn.commit()
    _prune_missing(conn, all_paths)
    db.set_meta(conn, "last_index_at", stamp)
    conn.commit()

    total = conn.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"]
    unique_thumbs = len(list(config.THUMB_DIR.glob("*.png")))
    print(f"\nIndexed {done:,} files in {(time.time() - started)/60:.1f} min ({failed} unreadable)")
    print(f"Library rows: {total:,}   thumbnails cached: {unique_thumbs:,}")
    print("\nNext: .\\.venv\\Scripts\\python -m scripts.logo_review.grouping")
    conn.close()
    return 0


def _needs_reindex(path: Path, existing: dict[str, tuple[int, float]]) -> bool:
    previous = existing.get(str(path))
    if previous is None:
        return True
    try:
        stat = path.stat()
    except OSError:
        return True
    # Sub-second mtime jitter is common on OneDrive; compare with tolerance.
    return stat.st_size != previous[0] or abs(stat.st_mtime - previous[1]) > 1.0


def _prune_missing(conn, all_paths: list[Path]) -> None:
    """Drop rows for files that have since been deleted or moved."""
    on_disk = {str(p) for p in all_paths}
    indexed = {row["path"] for row in conn.execute("SELECT path FROM files")}
    gone = indexed - on_disk
    if gone:
        conn.executemany("DELETE FROM files WHERE path = ?", ((p,) for p in gone))
        print(f"Removed {len(gone):,} rows for files no longer on disk")


def main() -> int:
    parser = argparse.ArgumentParser(description="Index the logo library for review.")
    parser.add_argument("--reset", action="store_true", help="Rebuild the index from scratch")
    parser.add_argument("--limit", type=int, help="Only index this many new files (for testing)")
    parser.add_argument("--workers", type=int, default=8, help="Parallel readers (default 8)")
    args = parser.parse_args()
    return run_index(reset=args.reset, limit=args.limit, workers=args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
