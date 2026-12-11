"""
================================================================================
FILE GUIDE — logo_review/apply.py (stage 3: carry out your decisions)
================================================================================

What this script does:
    Takes the deletes, renames and moves you queued in the review UI and
    performs them on the real library — but only after showing you exactly what
    it intends to do.

How to run (from repo root):
    .\\.venv\\Scripts\\python -m scripts.logo_review.apply             # dry run
    .\\.venv\\Scripts\\python -m scripts.logo_review.apply --apply     # do it
    .\\.venv\\Scripts\\python -m scripts.logo_review.apply --undo last # reverse it

Safety, in order of importance:
    1. Dry run is the DEFAULT. --apply is required to change anything.
    2. Deletes are MOVES into .logo_review/_trash/, never unlink. Nothing is
       destroyed; you can drag files back out or run --undo.
    3. Last-copy guard. If every copy of an image is marked for deletion, the
       whole set is refused — you can lose a filing, but never the artwork.
    4. Drift check. A file whose bytes changed since indexing is skipped,
       because your decision was made about different content.
    5. Every run writes an undo manifest to .logo_review/undo/.
================================================================================
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.logo_review import config, db
else:
    from . import config, db


def quick_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unique_target(path: Path, claimed: set[Path] | None = None) -> Path:
    """Return path, or path with a numeric suffix if it is already taken.

    'Taken' means either a file is there now, or an earlier operation in this
    same run has already reserved it. A group rename puts one name on several
    copies, so two of them landing in one folder is expected, not an error.
    """
    taken = claimed or set()
    candidate = path
    counter = 2
    while candidate.exists() or candidate in taken:
        candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        counter += 1
    return candidate


def build_plan(conn) -> dict:
    """Turn pending decisions into concrete file operations, with checks."""
    rows = conn.execute(
        """
        SELECT d.id AS decision_id, d.file_id, d.action, d.payload,
               f.path, f.folder_tag, f.filename, f.stem, f.ext, f.size, f.md5
        FROM decisions d JOIN files f ON f.id = d.file_id
        WHERE d.applied_at IS NULL
        ORDER BY d.action, f.path
        """
    ).fetchall()

    # How many copies of each image exist, and how many are marked for deletion.
    total_by_md5: dict[str, int] = {
        row["md5"]: row["n"]
        for row in conn.execute("SELECT md5, COUNT(*) AS n FROM files GROUP BY md5")
    }
    doomed_by_md5: dict[str, int] = defaultdict(int)
    for row in rows:
        if row["action"] == "delete":
            doomed_by_md5[row["md5"]] += 1

    deletes: list[dict] = []
    renames: list[dict] = []
    moves: list[dict] = []
    blocked: list[dict] = []
    claimed: set[Path] = set()

    for row in rows:
        source = Path(row["path"])
        item = {
            "decision_id": row["decision_id"],
            "file_id": row["file_id"],
            "action": row["action"],
            "source": source,
            "size": row["size"],
            "md5": row["md5"],
        }

        if not source.exists():
            blocked.append({**item, "reason": "file no longer on disk"})
            continue

        if row["action"] == "delete":
            # The guard that matters: never let the last copy of an image go.
            if doomed_by_md5[row["md5"]] >= total_by_md5.get(row["md5"], 0):
                blocked.append({**item, "reason": "would erase the last copy of this image"})
                continue
            if quick_md5(source) != row["md5"]:
                blocked.append({**item, "reason": "file changed since indexing"})
                continue
            relative = source.relative_to(config.LIBRARY_ROOT)
            target = unique_target(config.TRASH_DIR / relative, claimed)
            claimed.add(target)
            item["target"] = target
            deletes.append(item)

        elif row["action"] == "rename":
            new_stem = (row["payload"] or "").strip()
            if not new_stem:
                blocked.append({**item, "reason": "empty new name"})
                continue
            if any(ch in new_stem for ch in '\\/:*?"<>|'):
                blocked.append({**item, "reason": "new name contains illegal characters"})
                continue
            target = source.with_name(f"{new_stem}{row['ext']}")
            if target == source:
                blocked.append({**item, "reason": "name unchanged"})
                continue
            target = unique_target(target, claimed)
            claimed.add(target)
            item["target"] = target
            renames.append(item)

        elif row["action"] == "move":
            destination_tag = (row["payload"] or "").strip()
            if not destination_tag:
                blocked.append({**item, "reason": "no destination folder"})
                continue
            destination_dir = config.LIBRARY_ROOT / destination_tag
            if not destination_dir.is_dir():
                blocked.append({**item, "reason": f"destination folder missing: {destination_tag}"})
                continue
            target = unique_target(destination_dir / source.name, claimed)
            claimed.add(target)
            item["target"] = target
            moves.append(item)

    return {"deletes": deletes, "renames": renames, "moves": moves, "blocked": blocked}


def relative(path: Path) -> str:
    try:
        return str(path.relative_to(config.LIBRARY_ROOT))
    except ValueError:
        return str(path)


def print_report(plan: dict, verbose: bool, limit: int = 25) -> None:
    deletes, renames, moves, blocked = (
        plan["deletes"], plan["renames"], plan["moves"], plan["blocked"]
    )
    reclaimed = sum(item["size"] for item in deletes)

    print("=" * 74)
    print(f"DELETE  {len(deletes):>6,} files   {reclaimed / 1024 / 1024:.1f} MB  -> {config.TRASH_DIR}")
    for item in (deletes if verbose else deletes[:limit]):
        print(f"    {relative(item['source'])}")
    if not verbose and len(deletes) > limit:
        print(f"    ... and {len(deletes) - limit:,} more (--verbose to list all)")

    print(f"\nRENAME  {len(renames):>6,} files")
    for item in (renames if verbose else renames[:limit]):
        print(f"    {relative(item['source'])}")
        print(f"      -> {item['target'].name}")
    if not verbose and len(renames) > limit:
        print(f"    ... and {len(renames) - limit:,} more")

    print(f"\nMOVE    {len(moves):>6,} files")
    for item in (moves if verbose else moves[:limit]):
        print(f"    {relative(item['source'])}")
        print(f"      -> {relative(item['target'])}")
    if not verbose and len(moves) > limit:
        print(f"    ... and {len(moves) - limit:,} more")

    if blocked:
        print(f"\nBLOCKED {len(blocked):>6,} (skipped, decisions left pending)")
        reasons: dict[str, int] = defaultdict(int)
        for item in blocked:
            reasons[item["reason"]] += 1
        for reason, count in sorted(reasons.items(), key=lambda pair: -pair[1]):
            print(f"    {count:>6,}  {reason}")
        if verbose:
            for item in blocked:
                print(f"    [{item['reason']}] {relative(item['source'])}")
    print("=" * 74)


def execute(conn, plan: dict) -> Path:
    """Perform the operations and write an undo manifest."""
    stamp = datetime.now(timezone.utc)
    manifest_path = config.UNDO_DIR / f"{stamp.strftime('%Y%m%d-%H%M%S')}.json"
    performed: list[dict] = []
    applied_at = stamp.isoformat(timespec="seconds")

    for kind in ("deletes", "renames", "moves"):
        for item in plan[kind]:
            source, target = item["source"], item["target"]
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
            except OSError as exc:
                print(f"  FAILED {relative(source)}: {exc}", file=sys.stderr)
                continue

            performed.append(
                {
                    "action": item["action"],
                    "file_id": item["file_id"],
                    "from": str(source),
                    "to": str(target),
                }
            )
            conn.execute(
                "UPDATE decisions SET applied_at = ? WHERE id = ?",
                (applied_at, item["decision_id"]),
            )
            # Keep the index honest: deleted files leave, others follow the move.
            if item["action"] == "delete":
                conn.execute("DELETE FROM files WHERE id = ?", (item["file_id"],))
            else:
                conn.execute(
                    "UPDATE files SET path = ?, filename = ?, stem = ?, folder_tag = ? WHERE id = ?",
                    (
                        str(target),
                        target.name,
                        target.stem,
                        config.folder_tag(target),
                        item["file_id"],
                    ),
                )

    conn.commit()
    manifest_path.write_text(
        json.dumps({"applied_at": applied_at, "operations": performed}, indent=2),
        encoding="utf-8",
    )
    return manifest_path


def undo(manifest_name: str) -> int:
    manifests = sorted(config.UNDO_DIR.glob("*.json"))
    if not manifests:
        print("No undo manifests found.", file=sys.stderr)
        return 1
    path = manifests[-1] if manifest_name in ("last", "latest") else config.UNDO_DIR / manifest_name
    if not path.exists():
        print(f"No such manifest: {path}", file=sys.stderr)
        print("Available:", ", ".join(m.name for m in manifests), file=sys.stderr)
        return 1

    data = json.loads(path.read_text(encoding="utf-8"))
    operations = data["operations"]
    print(f"Reversing {len(operations):,} operations from {path.name} ...")

    restored = failed = 0
    for operation in reversed(operations):
        source, target = Path(operation["to"]), Path(operation["from"])
        if not source.exists():
            failed += 1
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(unique_target(target)))
            restored += 1
        except OSError as exc:
            print(f"  FAILED {source}: {exc}", file=sys.stderr)
            failed += 1

    print(f"Restored {restored:,} files ({failed} could not be reversed)")
    print("Re-run the indexer to resync: python -m scripts.logo_review.index")
    return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply queued logo review decisions.")
    parser.add_argument("--apply", action="store_true", help="Actually perform the changes")
    parser.add_argument("--verbose", action="store_true", help="List every file, not a sample")
    parser.add_argument("--undo", metavar="MANIFEST", help="Reverse a previous run ('last' for most recent)")
    args = parser.parse_args()

    config.ensure_dirs()

    if args.undo:
        return undo(args.undo)

    if not config.DB_PATH.exists():
        print(f"No reviewer database at {config.DB_PATH}", file=sys.stderr)
        return 1

    conn = db.connect()
    try:
        plan = build_plan(conn)
        total = len(plan["deletes"]) + len(plan["renames"]) + len(plan["moves"])

        if not total and not plan["blocked"]:
            print("No pending decisions. Review some sets first:")
            print("  python -m scripts.logo_review.server")
            return 0

        print(f"\nLibrary: {config.LIBRARY_ROOT}")
        print(f"{'APPLYING' if args.apply else 'DRY RUN - nothing will change'}\n")
        print_report(plan, verbose=args.verbose)

        if not args.apply:
            print("\nNothing was changed. Re-run with --apply to perform these operations.")
            print("Deletions move files to the trash folder above; they are not destroyed.")
            return 0

        if not total:
            print("\nEverything was blocked. Nothing to do.")
            return 1

        manifest = execute(conn, plan)
        print(f"\nDone. Undo manifest: {manifest}")
        print(f"To reverse: python -m scripts.logo_review.apply --undo last")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
