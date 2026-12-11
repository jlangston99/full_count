"""
================================================================================
FILE GUIDE — logo_review/grouping.py (stage 2: build the review queues)
================================================================================

What this script does:
    Turns the flat index into the sets you actually review, and sorts them into
    three queues by how much judgement each one needs:

      Queue A — same-folder exact duplicates
                Identical bytes, all in one folder. Pure redundancy, usually a
                stray " - Copy". No tagging value, safe to clear quickly.

      Queue B — cross-folder exact duplicates
                Identical bytes filed under different tags. Usually DELIBERATE:
                the Dodgers mark belongs under both !L and !A. Defaults to
                keep-all; you only prune what you consider genuine waste.

      Queue C — near-duplicates
                Visually similar but NOT identical — resized, re-saved,
                recoloured, background removed. This is the queue where seeing
                the images side by side actually decides the answer.

How to run (from repo root):
    .\\.venv\\Scripts\\python -m scripts.logo_review.grouping
    .\\.venv\\Scripts\\python -m scripts.logo_review.grouping --threshold 4

Re-running is safe: sets you already marked reviewed stay marked.

Nothing here modifies the library. It only reads the index.
================================================================================
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.logo_review import db
else:
    from . import db

# Bits (out of 64) that may differ before two images stop counting as similar.
# 6 is tolerant enough to catch a resize plus a re-save; raise it and unrelated
# round badges start colliding.
DEFAULT_THRESHOLD = 6

BAND_COUNT = 4
BAND_BITS = 16

# A band value shared by more than this many images is not discriminating
# (usually flat or near-blank art). Comparing everything inside it would cost
# far more than it finds.
MAX_BAND_BUCKET = 800

# Perceptual hashes of blank or near-blank images. They match everything and
# would collapse the whole library into one useless cluster.
DEGENERATE_HASHES = {"0000000000000000", "ffffffffffffffff"}

# A genuine near-duplicate cluster is small. Anything larger means the
# threshold caught a generic shape rather than one logo.
MAX_CLUSTER = 40


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:  # path compression
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, left: str, right: str) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def hamming(left: str, right: str) -> int:
    return bin(int(left, 16) ^ int(right, 16)).count("1")


def build_exact_sets(conn) -> tuple[int, int]:
    """One set per MD5 that appears more than once."""
    rows = conn.execute(
        """
        SELECT md5, GROUP_CONCAT(id) AS ids
        FROM files
        WHERE md5 IS NOT NULL AND error IS NULL
        GROUP BY md5
        HAVING COUNT(*) > 1
        """
    ).fetchall()

    queue_a = queue_b = 0
    for row in rows:
        file_ids = [int(value) for value in row["ids"].split(",")]
        folders = {
            record["folder_tag"]
            for record in conn.execute(
                f"SELECT folder_tag FROM files WHERE id IN ({','.join('?' * len(file_ids))})",
                file_ids,
            )
        }
        # Same tag folder means the copies carry no extra filing information.
        queue = "A" if len(folders) == 1 else "B"
        if queue == "A":
            queue_a += 1
        else:
            queue_b += 1
        set_id = _upsert_set(conn, "exact", row["md5"], queue)
        conn.execute("DELETE FROM set_members WHERE set_id = ?", (set_id,))
        conn.executemany(
            "INSERT INTO set_members (set_id, file_id, distance) VALUES (?, ?, 0)",
            ((set_id, file_id) for file_id in file_ids),
        )
    return queue_a, queue_b


def build_near_sets(conn, threshold: int) -> tuple[int, int]:
    """Cluster visually similar images that are NOT byte-identical.

    Clustering runs over distinct MD5s, not over files, so a logo filed under
    six tags contributes one entry rather than six identical-looking tiles.
    """
    rows = conn.execute(
        """
        SELECT md5, MIN(id) AS rep_id, dhash
        FROM files
        WHERE dhash IS NOT NULL AND error IS NULL
        GROUP BY md5
        """
    ).fetchall()

    by_md5 = {row["md5"]: (row["rep_id"], row["dhash"]) for row in rows}
    usable = {md5: dhash for md5, (_, dhash) in by_md5.items() if dhash not in DEGENERATE_HASHES}
    print(f"  clustering {len(usable):,} distinct images (skipped {len(by_md5) - len(usable)} blank)")

    # Locality-sensitive bucketing: two hashes within 6 bits of each other must
    # agree exactly on at least one 16-bit band, so only band-mates get compared.
    buckets: dict[tuple[int, int], list[str]] = defaultdict(list)
    for md5, dhash in usable.items():
        value = int(dhash, 16)
        for band in range(BAND_COUNT):
            chunk = (value >> (band * BAND_BITS)) & 0xFFFF
            buckets[(band, chunk)].append(md5)

    union = UnionFind()
    pairs = 0
    skipped_buckets = 0
    for members in buckets.values():
        if len(members) < 2:
            continue
        if len(members) > MAX_BAND_BUCKET:
            skipped_buckets += 1
            continue
        for i in range(len(members)):
            left = members[i]
            for j in range(i + 1, len(members)):
                right = members[j]
                pairs += 1
                if hamming(usable[left], usable[right]) <= threshold:
                    union.union(left, right)

    clusters: dict[str, list[str]] = defaultdict(list)
    for md5 in usable:
        clusters[union.find(md5)].append(md5)

    created = 0
    oversized = 0
    for members in clusters.values():
        if len(members) < 2:
            continue
        if len(members) > MAX_CLUSTER:
            oversized += 1
            continue
        members.sort()
        key = members[0]
        reference = usable[key]
        set_id = _upsert_set(conn, "near", key, "C")
        conn.execute("DELETE FROM set_members WHERE set_id = ?", (set_id,))
        conn.executemany(
            "INSERT INTO set_members (set_id, file_id, distance) VALUES (?, ?, ?)",
            (
                (set_id, by_md5[md5][0], hamming(reference, usable[md5]))
                for md5 in members
            ),
        )
        created += 1

    print(f"  compared {pairs:,} candidate pairs")
    if skipped_buckets:
        print(f"  skipped {skipped_buckets} oversized band buckets (blank/flat art)")
    if oversized:
        print(f"  dropped {oversized} clusters larger than {MAX_CLUSTER} (too generic to be useful)")
    return created, len(usable)


def _upsert_set(conn, kind: str, key: str, queue: str) -> int:
    """Insert or fetch a set, preserving any 'done' status from a previous run."""
    conn.execute(
        "INSERT INTO sets (kind, key, queue) VALUES (?, ?, ?) "
        "ON CONFLICT(kind, key) DO UPDATE SET queue = excluded.queue",
        (kind, key, queue),
    )
    return conn.execute("SELECT id FROM sets WHERE kind = ? AND key = ?", (kind, key)).fetchone()["id"]


def _prune_stale_sets(conn) -> None:
    """Remove sets that no longer have at least two surviving members."""
    conn.execute(
        """
        DELETE FROM sets
        WHERE id IN (
            SELECT s.id FROM sets s
            LEFT JOIN set_members m ON m.set_id = s.id
            GROUP BY s.id
            HAVING COUNT(m.file_id) < 2
        )
        """
    )


def run_grouping(threshold: int = DEFAULT_THRESHOLD) -> int:
    conn = db.connect()
    indexed = conn.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"]
    if indexed == 0:
        print("Index is empty. Run: python -m scripts.logo_review.index", file=sys.stderr)
        return 1

    print(f"Grouping {indexed:,} indexed files ...\n")

    print("Exact duplicates (identical bytes):")
    queue_a, queue_b = build_exact_sets(conn)
    conn.commit()
    print(f"  Queue A  same-folder   {queue_a:,} sets")
    print(f"  Queue B  cross-folder  {queue_b:,} sets")

    print(f"\nNear-duplicates (perceptual, threshold {threshold} bits):")
    queue_c, distinct = build_near_sets(conn, threshold)
    print(f"  Queue C  near-dupes    {queue_c:,} sets")

    _prune_stale_sets(conn)
    db.set_meta(conn, "near_threshold", str(threshold))
    conn.commit()

    exact_files = conn.execute(
        "SELECT COUNT(DISTINCT m.file_id) AS n FROM set_members m "
        "JOIN sets s ON s.id = m.set_id WHERE s.kind = 'exact'"
    ).fetchone()["n"]
    wasted = conn.execute(
        """
        SELECT COALESCE(SUM(f.size), 0) AS bytes FROM files f
        WHERE f.id NOT IN (SELECT MIN(id) FROM files WHERE md5 IS NOT NULL GROUP BY md5)
          AND f.md5 IN (SELECT md5 FROM files GROUP BY md5 HAVING COUNT(*) > 1)
        """
    ).fetchone()["bytes"]

    print("\n--- totals ---")
    print(f"exact duplicate sets   : {queue_a + queue_b:,}")
    print(f"files in exact sets    : {exact_files:,}")
    print(f"redundant copies       : {exact_files - (queue_a + queue_b):,}")
    print(f"reclaimable            : {wasted / 1024 / 1024:.1f} MB")
    print(f"distinct images        : {distinct:,}")
    print("\nNext: .\\.venv\\Scripts\\python -m scripts.logo_review.server")
    conn.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build duplicate review queues.")
    parser.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_THRESHOLD,
        help=f"Perceptual hash bit distance for near-duplicates (default {DEFAULT_THRESHOLD})",
    )
    args = parser.parse_args()
    return run_grouping(threshold=args.threshold)


if __name__ == "__main__":
    raise SystemExit(main())
