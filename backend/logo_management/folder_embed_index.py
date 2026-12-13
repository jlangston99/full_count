"""
FILE GUIDE — logo_management/folder_embed_index.py
=================================================
SIM-537 / SIM-562: labeled-library embed index for Organize assist.

SIM-562 ranks a new logo by k-nearest-neighbour vote over every labeled
PNG in theme folders, not by folder-average centroids. Vectors are keyed
by SHA-256 so a logo copied into several folders is embedded once and
votes for each. Reuses SIM-536 per-hash embeddings when present.
CLIP ViT-B/32 when available; handcrafted features otherwise.

Graceful degrade: empty rankings when features/index unavailable.
"""

from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.logo_management import config

ProgressCallback = Callable[[str, float], None]

CACHE_DIR = config.DATA_DIR / "embed_cache"
INDEX_PATH = CACHE_DIR / "folder_embed_index.sqlite"
# Kept for callers/docs that still mention the SIM-537 sample cap.
DEFAULT_SAMPLES_PER_FOLDER = 40
DEFAULT_KNN_K = 15
NEIGHBOUR_PREVIEW = 3
INDEX_KIND = "knn-v1"

EXCLUDED_THEME_FOLDERS = {
    "zzz tobereviewed",
    "zzz tobepnged",
    "zzz todo",
    "! ballcaps",
    "! custom uniforms",
    "! jersey_fonts",
    "! jerseys",
    "! pants",
    "! socks",
    "!! leagues",
    "!! location",
    "!! location nickname",
    "!! nickname",
    "!@#$",
}

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "cancel": False,
    "phase": "idle",
    "message": None,
    "progress": 0.0,
    "embedded": 0,
    "reused": 0,
    "total": 0,
    "backend": "none",
    "started_at": None,
    "finished_at": None,
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def default_cache_dir() -> Path:
    return Path(config.DATA_DIR) / "embed_cache"


def default_index_path() -> Path:
    return default_cache_dir() / "folder_embed_index.sqlite"


def is_letter_folder(name: str) -> bool:
    return len(name) == 2 and name[0] == "!" and name[1].isupper()


def is_text_special_folder(name: str) -> bool:
    return name.upper() in {
        "!! LOCATION",
        "!! LOCATION NICKNAME",
        "!! NICKNAME",
        "!! LEAGUES",
    }


def is_theme_folder(name: str) -> bool:
    if name.lower() in {n.lower() for n in EXCLUDED_THEME_FOLDERS}:
        return False
    if is_letter_folder(name) or is_text_special_folder(name):
        return False
    if name.lower() in config.EXCLUDED_TOP_FOLDERS:
        return False
    return True


def _feature_helpers():
    """Late-bind SIM-536 embed helpers; tolerate partial installs."""
    try:
        from backend.logo_management import embed_index as emb

        return emb
    except Exception:
        return None


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reuse_asset_embedding(content_hash: str, backend: str, feature_dim: int):
    """Return a SIM-536 per-hash vector when backend/dim match."""
    emb = _feature_helpers()
    if emb is None or not emb.numpy_available():
        return None
    try:
        from backend.logo_management import db

        conn = db.connect()
    except Exception:
        return None
    try:
        row = conn.execute(
            """
            SELECT embedding, backend, feature_dim
            FROM asset_embeddings
            WHERE lower(content_hash) = ?
            """,
            (content_hash.lower(),),
        ).fetchone()
        if not row:
            return None
        if str(row["backend"]) != backend or int(row["feature_dim"]) != feature_dim:
            return None
        vec = emb._from_blob(row["embedding"])
        if int(getattr(vec, "shape", [0])[0]) != feature_dim:
            return None
        return vec
    except Exception:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


@dataclass
class FolderPrototype:
    """Per-folder summary. Ranking uses the kNN library, not the centroid."""

    name: str
    path: str
    centroid: object = None
    exemplars: object = None
    sample_count: int = 0


@dataclass
class LibraryLogo:
    content_hash: str
    path: str
    filename: str
    folders: list[str] = field(default_factory=list)


@dataclass
class RankedFolder:
    folder: str
    score: float
    neighbours: list[dict[str, Any]] = field(default_factory=list)

    def as_tuple(self) -> tuple[str, float]:
        return (self.folder, self.score)


def get_folder_index_job_state() -> dict[str, Any]:
    with _job_lock:
        return dict(_job_state)


def request_cancel_folder_index() -> bool:
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["cancel"] = True
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def _update_job(**kwargs: Any) -> None:
    with _job_lock:
        _job_state.update(kwargs)


class FolderEmbedIndex:
    """SQLite-backed kNN library for logo auto-suggest."""

    def __init__(
        self,
        tags_root: str | Path | None = None,
        index_path: Path | None = None,
    ) -> None:
        root = tags_root if tags_root is not None else config.NEW_LIBRARY_ROOT
        self.tags_root = str(root) if root else ""
        self.index_path = Path(index_path) if index_path is not None else default_index_path()
        self.prototypes: dict[str, FolderPrototype] = {}
        self.backend: str = "none"
        self.knn_k: int = DEFAULT_KNN_K
        self.hashes: list[str] = []
        self.matrix = None
        self.logos: dict[str, LibraryLogo] = {}
        self.rejects: list[dict[str, Any]] = []
        self.last_build_stats: dict[str, Any] = {}
        self.last_eval: dict[str, Any] = {}
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _reset_cancel(self) -> None:
        self._cancel = threading.Event()

    def is_ready(self) -> bool:
        return bool(self.hashes) and self.matrix is not None

    def _connect(self) -> sqlite3.Connection:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.index_path)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS folder_proto (
                folder TEXT PRIMARY KEY,
                path TEXT NOT NULL,
                sample_count INTEGER NOT NULL,
                centroid BLOB NOT NULL,
                exemplars BLOB NOT NULL,
                exemplar_count INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hash_embed (
                content_hash TEXT PRIMARY KEY,
                backend TEXT NOT NULL,
                feature_dim INTEGER NOT NULL,
                embedding BLOB NOT NULL,
                sample_path TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS library_file (
                path TEXT PRIMARY KEY,
                content_hash TEXT NOT NULL,
                folder TEXT NOT NULL,
                filename TEXT NOT NULL,
                mtime REAL NOT NULL,
                size_bytes INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_library_file_hash ON library_file(content_hash)"
        )
        return conn

    def load(self) -> bool:
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            self._clear_loaded()
            return False
        np = emb.np
        self._clear_loaded()
        if not self.index_path.exists():
            return False
        conn = self._connect()
        try:
            meta = {
                row[0]: row[1]
                for row in conn.execute("SELECT key, value FROM meta").fetchall()
            }
            if meta.get("index_kind") != INDEX_KIND:
                return False
            expected = emb.active_feature_dim()
            meta_dim = meta.get("feature_dim")
            if meta_dim and int(meta_dim) != expected:
                return False
            backend = meta.get("backend") or "none"
            if backend == "clip" and not emb.clip_available():
                return False
            self.backend = backend
            try:
                self.knn_k = max(1, int(meta.get("knn_k") or DEFAULT_KNN_K))
            except (TypeError, ValueError):
                self.knn_k = DEFAULT_KNN_K

            members = conn.execute(
                """
                SELECT content_hash, folder, path, filename
                FROM library_file
                ORDER BY folder COLLATE NOCASE, filename COLLATE NOCASE
                """
            ).fetchall()
            folders_by_hash: dict[str, list[str]] = {}
            sample_by_hash: dict[str, tuple[str, str]] = {}
            folder_counts: dict[str, int] = {}
            folder_paths: dict[str, str] = {}
            for content_hash, folder, path, filename in members:
                if not is_theme_folder(folder):
                    continue
                key = str(content_hash).lower()
                folders_by_hash.setdefault(key, [])
                if folder not in folders_by_hash[key]:
                    folders_by_hash[key].append(folder)
                sample_by_hash.setdefault(key, (path, filename))
                folder_counts[folder] = folder_counts.get(folder, 0) + 1
                folder_paths.setdefault(folder, str(Path(path).parent))

            rows = conn.execute(
                """
                SELECT content_hash, embedding, sample_path, feature_dim
                FROM hash_embed
                WHERE backend = ? AND feature_dim = ?
                ORDER BY content_hash
                """,
                (backend, expected),
            ).fetchall()
            hashes: list[str] = []
            vectors = []
            logos: dict[str, LibraryLogo] = {}
            for content_hash, blob, sample_path, feature_dim in rows:
                key = str(content_hash).lower()
                folders = folders_by_hash.get(key) or []
                if not folders:
                    continue
                vec = np.frombuffer(blob, dtype=np.float32).copy()
                if vec.shape[0] != expected or int(feature_dim) != expected:
                    continue
                path, filename = sample_by_hash.get(key, (sample_path or "", Path(sample_path or "").name))
                hashes.append(key)
                vectors.append(vec)
                logos[key] = LibraryLogo(
                    content_hash=key,
                    path=path or sample_path or "",
                    filename=filename or Path(path or sample_path or "").name,
                    folders=list(folders),
                )
            self._merge_learned_examples(np, hashes, vectors, logos, expected)
            if not hashes:
                return False
            self.hashes = hashes
            self.matrix = np.stack(vectors, axis=0)
            self.logos = logos
            self.prototypes = {
                name: FolderPrototype(
                    name=name,
                    path=folder_paths.get(name, ""),
                    sample_count=count,
                )
                for name, count in folder_counts.items()
            }
            stats_raw = meta.get("last_build_stats")
            if stats_raw:
                try:
                    parsed = json.loads(stats_raw)
                    if isinstance(parsed, dict):
                        self.last_build_stats = parsed
                except json.JSONDecodeError:
                    pass
            eval_raw = meta.get("last_eval")
            if eval_raw:
                try:
                    parsed_eval = json.loads(eval_raw)
                    if isinstance(parsed_eval, dict):
                        self.last_eval = parsed_eval
                except json.JSONDecodeError:
                    pass
        finally:
            conn.close()
        return self.is_ready()

    def _merge_learned_examples(self, np, hashes, vectors, logos, expected: int) -> None:
        """SIM-563: approved/edited labels vote immediately; rejects stay as negatives."""
        self.rejects = []
        try:
            from backend.logo_management import learned_examples

            examples = learned_examples.list_examples()
        except Exception:
            return
        hash_index = {key: i for i, key in enumerate(hashes)}
        for example in examples:
            blob = example.get("embedding")
            if not blob:
                continue
            vec = np.frombuffer(blob, dtype=np.float32).copy()
            if vec.shape[0] != expected:
                continue
            key = str(example.get("content_hash") or "").lower()
            folders = [str(f) for f in (example.get("folders") or []) if f]
            source = example.get("source")
            if source == "rejected":
                self.rejects.append({"content_hash": key, "folders": folders, "vector": vec})
                continue
            if source not in {"approved", "edited"}:
                continue
            if key in hash_index:
                logo = logos.get(key)
                if logo is not None:
                    for folder in folders:
                        if folder not in logo.folders:
                            logo.folders.append(folder)
                continue
            hashes.append(key or f"learned-{len(hashes)}")
            vectors.append(vec)
            hash_index[hashes[-1]] = len(hashes) - 1
            logos[hashes[-1]] = LibraryLogo(
                content_hash=hashes[-1],
                path=example.get("source_path") or "",
                filename=Path(example.get("source_path") or "").name,
                folders=folders,
            )

    def _clear_loaded(self) -> None:
        self.prototypes.clear()
        self.rejects = []
        self.backend = "none"
        self.hashes = []
        self.matrix = None
        self.logos = {}
        self.last_eval = {}

    def status_summary(self) -> str:
        if not self.is_ready():
            return "Folder vote index: not built"
        return (
            f"Folder vote index ({self.backend}): "
            f"{len(self.hashes):,} logos, {len(self.prototypes)} folders, k={self.knn_k}"
        )

    def _iter_theme_pngs(self, tags_root: Path) -> list[tuple[Path, str]]:
        found: list[tuple[Path, str]] = []
        folders = [
            entry
            for entry in sorted(tags_root.iterdir(), key=lambda p: p.name.lower())
            if entry.is_dir() and is_theme_folder(entry.name)
        ]
        for folder in folders:
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue
            for png in entries:
                if png.is_file() and png.suffix.lower() == ".png":
                    found.append((png, folder.name))
        return found

    def build(
        self,
        *,
        samples_per_folder: int = DEFAULT_SAMPLES_PER_FOLDER,
        progress: ProgressCallback | None = None,
        seed: int = 42,
        download_clip: bool = False,
        incremental: bool = True,
        force_reembed: bool = False,
        knn_k: int = DEFAULT_KNN_K,
    ) -> int:
        del samples_per_folder, seed  # SIM-537 sampling unused; full library is indexed.
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            if progress:
                progress("numpy unavailable — cannot build folder vote index", 1.0)
            return 0
        self._reset_cancel()
        started = time.perf_counter()
        tags_root = Path(self.tags_root)
        if not tags_root.is_dir():
            raise FileNotFoundError(f"Tags root not found: {self.tags_root}")

        if download_clip:
            try:
                emb.ensure_clip_model(progress=progress)
            except Exception as exc:
                if progress:
                    progress(f"CLIP download failed ({exc}); using fallback", 0.12)

        backend = "clip" if emb.clip_available() else "handcrafted"
        feature_dim = emb.active_feature_dim()
        if feature_dim <= 0:
            if progress:
                progress("No visual backend — cannot build folder vote index", 1.0)
            return 0
        knn_k = max(1, int(knn_k or DEFAULT_KNN_K))

        files = self._iter_theme_pngs(tags_root)
        conn = self._connect()
        try:
            meta = {
                row[0]: row[1]
                for row in conn.execute("SELECT key, value FROM meta").fetchall()
            }
            same_backend = (
                meta.get("index_kind") == INDEX_KIND
                and meta.get("backend") == backend
                and str(meta.get("feature_dim") or "") == str(feature_dim)
            )
            reuse_ok = bool(incremental and not force_reembed and same_backend)
            # Reuse any matching per-hash vectors already in embed_cache, even
            # when this is the first knn-v1 write (partial/interrupted builds).
            reuse_embeds = not force_reembed

            existing_files = {}
            if reuse_ok:
                for row in conn.execute(
                    "SELECT path, content_hash, folder, filename, mtime, size_bytes FROM library_file"
                ):
                    existing_files[row[0]] = {
                        "content_hash": str(row[1]).lower(),
                        "folder": row[2],
                        "filename": row[3],
                        "mtime": float(row[4]),
                        "size_bytes": int(row[5]),
                    }
            existing_embeds = {}
            if reuse_embeds:
                for row in conn.execute(
                    """
                    SELECT content_hash, embedding, sample_path
                    FROM hash_embed
                    WHERE backend = ? AND feature_dim = ?
                    """,
                    (backend, feature_dim),
                ):
                    existing_embeds[str(row[0]).lower()] = (row[1], row[2])

            library_rows: list[tuple[str, str, str, str, float, int]] = []
            hash_paths: dict[str, str] = {}
            embedded = 0
            reused = 0
            reused_asset_index = 0
            skipped_unchanged = 0
            failed = 0
            hashed = 0
            total = max(1, len(files))

            for i, (png, folder) in enumerate(files):
                if self._cancel.is_set() or get_folder_index_job_state().get("cancel"):
                    break
                if progress:
                    progress(f"Indexing {folder}/{png.name}…", 0.12 + 0.80 * (i / total))
                try:
                    stat = png.stat()
                    mtime = float(stat.st_mtime)
                    size_bytes = int(stat.st_size)
                except OSError:
                    failed += 1
                    continue

                path_key = str(png)
                prior = existing_files.get(path_key)
                content_hash = ""
                unchanged = bool(
                    reuse_ok
                    and prior
                    and prior["folder"] == folder
                    and abs(prior["mtime"] - mtime) < 1e-6
                    and prior["size_bytes"] == size_bytes
                    and prior["content_hash"] in existing_embeds
                )
                if unchanged:
                    content_hash = prior["content_hash"]
                    skipped_unchanged += 1
                    reused += 1
                else:
                    try:
                        content_hash = sha256_file(png).lower()
                        hashed += 1
                    except OSError:
                        failed += 1
                        continue
                    if reuse_embeds and content_hash in existing_embeds:
                        reused += 1
                    elif content_hash in hash_paths:
                        reused += 1
                    else:
                        reused_vec = _reuse_asset_embedding(content_hash, backend, feature_dim)
                        vec = reused_vec
                        if vec is None:
                            prefer_clip = backend == "clip"
                            vec = emb.extract_features(png, prefer_clip=prefer_clip)
                        else:
                            reused_asset_index += 1
                        if vec is None or int(getattr(vec, "shape", [0])[0]) != feature_dim:
                            failed += 1
                            continue
                        blob = vec.astype(emb.np.float32).tobytes()
                        conn.execute(
                            """
                            INSERT INTO hash_embed(
                                content_hash, backend, feature_dim, embedding, sample_path, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(content_hash) DO UPDATE SET
                                backend = excluded.backend,
                                feature_dim = excluded.feature_dim,
                                embedding = excluded.embedding,
                                sample_path = excluded.sample_path,
                                updated_at = excluded.updated_at
                            """,
                            (content_hash, backend, feature_dim, blob, path_key, _now()),
                        )
                        existing_embeds[content_hash] = (blob, path_key)
                        if reused_vec is None:
                            embedded += 1
                        else:
                            reused += 1

                hash_paths.setdefault(content_hash, path_key)
                library_rows.append(
                    (path_key, content_hash, folder, png.name, mtime, size_bytes)
                )
                if (embedded + reused) % 25 == 0:
                    conn.commit()

            if progress:
                progress("Saving folder vote index…", 0.96)

            keep_hashes = {row[1] for row in library_rows}
            conn.execute("DELETE FROM library_file")
            conn.executemany(
                """
                INSERT INTO library_file(path, content_hash, folder, filename, mtime, size_bytes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                library_rows,
            )
            if keep_hashes:
                placeholders = ",".join("?" for _ in keep_hashes)
                conn.execute(
                    f"DELETE FROM hash_embed WHERE content_hash NOT IN ({placeholders})",
                    tuple(keep_hashes),
                )
            else:
                conn.execute("DELETE FROM hash_embed")
            conn.execute(
                "DELETE FROM hash_embed WHERE backend != ? OR feature_dim != ?",
                (backend, feature_dim),
            )

            folder_names = sorted({row[2] for row in library_rows}, key=str.lower)
            stats = {
                "ok": True,
                "backend": backend,
                "feature_dim": feature_dim,
                "knn_k": knn_k,
                "files_seen": len(files),
                "files_indexed": len(library_rows),
                "unique_hashes": len(keep_hashes),
                "folders": len(folder_names),
                "embedded": embedded,
                "reused": reused,
                "reused_asset_index": reused_asset_index,
                "skipped_unchanged": skipped_unchanged,
                "hashed": hashed,
                "failed": failed,
                "incremental": bool(incremental and not force_reembed),
                "force_reembed": bool(force_reembed),
                "seconds": round(time.perf_counter() - started, 3),
                "built_at": _now(),
            }
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('tags_root', ?)",
                (self.tags_root,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('feature_dim', ?)",
                (str(feature_dim),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('backend', ?)",
                (backend,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('index_kind', ?)",
                (INDEX_KIND,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('knn_k', ?)",
                (str(knn_k),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('built_folders', ?)",
                (json.dumps(folder_names),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('last_build_stats', ?)",
                (json.dumps(stats),),
            )
            conn.commit()
        finally:
            conn.close()

        self.knn_k = knn_k
        self.last_build_stats = stats
        self.load()
        if progress:
            progress(self.status_summary(), 1.0)
        return len(self.prototypes)

    def _neighbour_payload(self, content_hash: str, similarity: float) -> dict[str, Any]:
        logo = self.logos.get(content_hash)
        folders = list(logo.folders) if logo else []
        return {
            "content_hash": content_hash,
            "filename": logo.filename if logo else "",
            "folder": folders[0] if folders else "",
            "folders": folders,
            "path": logo.path if logo else "",
            "similarity": round(float(similarity), 4),
            "thumb_url": f"/api/logo-management/library-thumb/{content_hash}",
        }

    def rank_detailed(
        self,
        image_path: str | Path | None = None,
        *,
        vector=None,
        exclude_hash: str | None = None,
        top_k: int = 8,
        knn_k: int | None = None,
        temperature: float = 0.05,
    ) -> list[RankedFolder]:
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            return []
        np = emb.np
        if not self.is_ready():
            if not self.load():
                return []
        vec = vector
        if vec is None:
            if image_path is None:
                return []
            vec = emb.extract_features(image_path)
        if vec is None or self.matrix is None:
            return []
        if int(vec.shape[0]) != int(self.matrix.shape[1]):
            return []

        sims = self.matrix @ vec
        skip = (exclude_hash or "").strip().lower()
        k = max(1, int(knn_k or self.knn_k or DEFAULT_KNN_K))
        k = min(k, int(sims.shape[0]))
        if k <= 0:
            return []
        take = min(int(sims.shape[0]), k + (1 if skip else 0))
        if take == sims.shape[0]:
            top_idx = np.argsort(-sims)
        else:
            partial = np.argpartition(-sims, take - 1)[:take]
            top_idx = partial[np.argsort(-sims[partial])]

        chosen: list[tuple[str, float]] = []
        used = 0
        for idx in top_idx.tolist():
            content_hash = self.hashes[int(idx)]
            if skip and content_hash == skip:
                continue
            if used >= k:
                break
            used += 1
            chosen.append((content_hash, float(sims[int(idx)])))
        if not chosen:
            return []

        # Softmax over neighbour cosine keeps k=15 while letting a close
        # match outweigh a larger pile of merely similar logos.
        temperature = max(float(temperature or 0.05), 1e-6)
        max_sim = max(sim for _hash, sim in chosen)
        votes: dict[str, float] = {}
        best_sim: dict[str, float] = {}
        folder_neighbours: dict[str, list[dict[str, Any]]] = {}
        total_weight = 0.0
        for content_hash, sim in chosen:
            weight = float(np.exp((sim - max_sim) / max(temperature, 1e-6)))
            payload = self._neighbour_payload(content_hash, sim)
            logo = self.logos.get(content_hash)
            folders = list(logo.folders) if logo else []
            for folder in folders:
                if not is_theme_folder(folder):
                    continue
                votes[folder] = votes.get(folder, 0.0) + weight
                best_sim[folder] = max(best_sim.get(folder, -1.0), sim)
                bucket = folder_neighbours.setdefault(folder, [])
                if len(bucket) < NEIGHBOUR_PREVIEW:
                    bucket.append(payload)
            total_weight += weight

        if not votes:
            return []
        denom = total_weight + 1e-12
        ranked: list[RankedFolder] = []
        for folder, vote in votes.items():
            share = float(vote) / denom
            cosine = best_sim.get(folder, 0.0)
            abs_score = max(0.0, min(1.0, (cosine + 1.0) * 0.5))
            score = float(0.7 * share + 0.3 * abs_score)
            ranked.append(
                RankedFolder(
                    folder=folder,
                    score=score,
                    neighbours=folder_neighbours.get(folder, [])[:NEIGHBOUR_PREVIEW],
                )
            )
        if self.rejects:
            reject_penalty: dict[str, float] = {}
            for reject in self.rejects:
                rvec = reject.get("vector")
                if rvec is None or int(rvec.shape[0]) != int(vec.shape[0]):
                    continue
                sim = float(np.dot(vec, rvec))
                weight = max(sim, 0.0)
                if weight <= 0.0:
                    continue
                for folder in reject.get("folders") or []:
                    reject_penalty[folder] = max(reject_penalty.get(folder, 0.0), weight)
            if reject_penalty:
                adjusted: list[RankedFolder] = []
                for item in ranked:
                    penalty = reject_penalty.get(item.folder, 0.0)
                    score = max(0.0, float(item.score) - 0.55 * penalty)
                    adjusted.append(
                        RankedFolder(
                            folder=item.folder,
                            score=score,
                            neighbours=item.neighbours,
                        )
                    )
                ranked = adjusted
        ranked.sort(key=lambda item: (item.score, best_sim.get(item.folder, 0.0)), reverse=True)
        return ranked[: max(1, int(top_k))]

    def _legacy_prototypes(
        self,
        *,
        exclude_hash: str | None = None,
        samples_per_folder: int = DEFAULT_SAMPLES_PER_FOLDER,
        seed: int = 42,
    ) -> dict[str, FolderPrototype]:
        """Rebuild SIM-537 folder centroids from the current labeled vectors."""
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available() or self.matrix is None:
            return {}
        np = emb.np
        rng = random.Random(seed)
        skip = (exclude_hash or "").strip().lower()
        by_folder: dict[str, list[int]] = {}
        for idx, content_hash in enumerate(self.hashes):
            if skip and content_hash == skip:
                continue
            logo = self.logos.get(content_hash)
            if logo is None:
                continue
            for folder in logo.folders:
                if is_theme_folder(folder):
                    by_folder.setdefault(folder, []).append(idx)
        built: dict[str, FolderPrototype] = {}
        for folder, idxs in by_folder.items():
            chosen = list(idxs)
            if len(chosen) > samples_per_folder:
                chosen = rng.sample(chosen, samples_per_folder)
            if not chosen:
                continue
            mat = self.matrix[chosen]
            centroid = mat.mean(axis=0)
            cnorm = float(np.linalg.norm(centroid))
            if cnorm > 1e-8:
                centroid = centroid / cnorm
            if mat.shape[0] <= 16:
                exemplars = mat
            else:
                pick = rng.sample(range(mat.shape[0]), 16)
                exemplars = mat[pick]
            proto_meta = self.prototypes.get(folder)
            built[folder] = FolderPrototype(
                name=folder,
                path=proto_meta.path if proto_meta else "",
                centroid=centroid.astype(np.float32),
                exemplars=exemplars.astype(np.float32),
                sample_count=int(mat.shape[0]),
            )
        return built

    def rank_legacy(
        self,
        image_path: str | Path | None = None,
        *,
        vector=None,
        exclude_hash: str | None = None,
        top_k: int = 8,
        temperature: float = 0.05,
        samples_per_folder: int = DEFAULT_SAMPLES_PER_FOLDER,
    ) -> list[tuple[str, float]]:
        """SIM-537 centroid/exemplar ranking, used for old-vs-new accuracy."""
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            return []
        np = emb.np
        if not self.is_ready():
            if not self.load():
                return []
        vec = vector
        if vec is None:
            if image_path is None:
                return []
            vec = emb.extract_features(image_path)
        if vec is None:
            return []
        prototypes = self._legacy_prototypes(
            exclude_hash=exclude_hash,
            samples_per_folder=samples_per_folder,
        )
        names: list[str] = []
        raw: list[float] = []
        for name, proto in prototypes.items():
            if proto.exemplars is None or proto.exemplars.shape[1] != vec.shape[0]:
                continue
            exemplar_sims = proto.exemplars @ vec
            max_ex = (
                float(exemplar_sims.max())
                if exemplar_sims.size
                else float(np.dot(vec, proto.centroid))
            )
            names.append(name)
            raw.append(max_ex)
        if not names:
            return []
        raw_arr = np.asarray(raw, dtype=np.float64)
        scaled = (raw_arr - raw_arr.max()) / max(temperature, 1e-6)
        weights = np.exp(scaled)
        weights /= weights.sum() + 1e-12
        scored = list(zip(names, weights.tolist(), raw_arr.tolist()))
        scored.sort(key=lambda item: (item[1], item[2]), reverse=True)
        out: list[tuple[str, float]] = []
        for name, weight, cosine in scored[:top_k]:
            abs_score = max(0.0, min(1.0, (cosine + 1.0) * 0.5))
            score = float(0.7 * weight + 0.3 * abs_score)
            out.append((name, score))
        return out

    def rank(
        self,
        image_path: str | Path,
        *,
        top_k: int = 8,
        temperature: float = 0.05,
    ) -> list[tuple[str, float]]:
        return [
            item.as_tuple()
            for item in self.rank_detailed(
                image_path, top_k=top_k, temperature=temperature
            )
        ]

    def sample_path_for_hash(self, content_hash: str) -> Path | None:
        key = (content_hash or "").strip().lower()
        if not key:
            return None
        logo = self.logos.get(key)
        if logo and logo.path:
            path = Path(logo.path)
            if path.is_file():
                return path
        if not self.index_path.exists():
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT sample_path FROM hash_embed WHERE lower(content_hash) = ?",
                (key,),
            ).fetchone()
            if row and row[0] and Path(row[0]).is_file():
                return Path(row[0])
            row = conn.execute(
                "SELECT path FROM library_file WHERE lower(content_hash) = ? LIMIT 1",
                (key,),
            ).fetchone()
            if row and row[0] and Path(row[0]).is_file():
                return Path(row[0])
        finally:
            conn.close()
        return None


def ensure_library_thumb(content_hash: str, *, index: FolderEmbedIndex | None = None) -> Path | None:
    """Return a cached PNG thumb for a labeled-library hash. Never writes ./static."""
    key = (content_hash or "").strip().lower()
    if len(key) != 64 or any(ch not in "0123456789abcdef" for ch in key):
        return None
    thumb_path = Path(config.THUMB_DIR) / f"{key}.png"
    if thumb_path.is_file():
        return thumb_path
    idx = index or FolderEmbedIndex()
    source = idx.sample_path_for_hash(key)
    if source is None or not source.is_file():
        return None
    try:
        from backend.logo_management.scanner import _probe_and_thumb

        _probe_and_thumb(source, key)
    except Exception:
        return None
    return thumb_path if thumb_path.is_file() else None


def folder_index_status() -> dict[str, Any]:
    index = FolderEmbedIndex()
    loaded = index.load()
    caps = capability_status()
    return {
        **caps,
        "index_loaded": loaded,
        "index_backend": index.backend if loaded else "none",
        "index_folders": len(index.prototypes) if loaded else 0,
        "index_logos": len(index.hashes) if loaded else 0,
        "index_kind": INDEX_KIND,
        "knn_k": index.knn_k if loaded else DEFAULT_KNN_K,
        "last_build": index.last_build_stats if loaded else {},
        "last_eval": index.last_eval if loaded else {},
        "job": get_folder_index_job_state(),
        "status_summary": index.status_summary() if loaded else "Folder vote index: not built",
    }


def run_folder_index_build(
    *,
    download_clip: bool = False,
    incremental: bool = True,
    force_reembed: bool = False,
    tags_root: str | Path | None = None,
    index_path: Path | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    index = FolderEmbedIndex(tags_root=tags_root, index_path=index_path)
    folders = index.build(
        download_clip=download_clip,
        incremental=incremental,
        force_reembed=force_reembed,
        progress=progress,
    )
    stats = dict(index.last_build_stats)
    stats["ok"] = True
    stats["index_folders"] = folders
    stats["status"] = folder_index_status()
    stats["message"] = (
        f"Indexed {stats.get('unique_hashes', 0)} hashes → {folders} folders "
        f"({stats.get('backend')}; embedded {stats.get('embedded', 0)}, "
        f"reused {stats.get('reused', 0)})."
    )
    return stats


def start_folder_index_build(
    *,
    download_clip: bool = False,
    incremental: bool = True,
    force_reembed: bool = False,
) -> dict[str, Any]:
    with _job_lock:
        if _job_state["running"]:
            return {"ok": False, "message": "Folder vote index build already running.", "job": dict(_job_state)}
        _job_state.update(
            {
                "running": True,
                "cancel": False,
                "phase": "starting",
                "message": "Starting folder vote index build…",
                "progress": 0.0,
                "embedded": 0,
                "reused": 0,
                "total": 0,
                "backend": "none",
                "started_at": _now(),
                "finished_at": None,
            }
        )

    def _target() -> None:
        try:

            def _progress(message: str, fraction: float) -> None:
                _update_job(message=message, progress=float(fraction), phase="building")

            result = run_folder_index_build(
                download_clip=download_clip,
                incremental=incremental,
                force_reembed=force_reembed,
                progress=_progress,
            )
            _update_job(
                phase="cancelled" if get_folder_index_job_state().get("cancel") else "completed",
                message=result.get("message"),
                progress=1.0,
                embedded=result.get("embedded", 0),
                reused=result.get("reused", 0),
                backend=result.get("backend"),
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(phase="failed", message=str(exc), progress=1.0)
        finally:
            _update_job(running=False, finished_at=_now(), cancel=False)

    thread = threading.Thread(target=_target, name="logo-management-folder-index", daemon=True)
    thread.start()
    return {"ok": True, "job": get_folder_index_job_state()}


# Alias used by suggest_assist / proposal_generation
EmbedIndex = FolderEmbedIndex


def capability_status() -> dict:
    emb = _feature_helpers()
    index = FolderEmbedIndex()
    loaded = index.load()
    caps = emb.capabilities() if emb is not None else {}
    return {
        "numpy": bool(caps.get("numpy_available")),
        "clip_model": bool(caps.get("clip_model_present")),
        "clip_runtime": bool(caps.get("clip_available")),
        "index_loaded": loaded,
        "index_backend": index.backend if loaded else "none",
        "index_folders": len(index.prototypes) if loaded else 0,
        "index_logos": len(index.hashes) if loaded else 0,
        "index_kind": INDEX_KIND,
        "knn_k": DEFAULT_KNN_K,
        "index_path": str(default_index_path()),
        "last_build": index.last_build_stats if loaded else {},
    }


def _record_labels(record: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    for item in record.get("applied_folders") or []:
        name = item.get("folder") if isinstance(item, dict) else item
        if name and is_theme_folder(str(name)):
            labels.append(str(name))
    if labels:
        return labels
    for item in record.get("folders") or []:
        name = item.get("folder") if isinstance(item, dict) else item
        if name and is_theme_folder(str(name)):
            labels.append(str(name))
    return labels


def _record_image_path(record: dict[str, Any]) -> Path | None:
    for key in ("current_path", "source_path", "path"):
        raw = record.get(key)
        if not raw:
            continue
        path = Path(str(raw))
        if path.is_file():
            return path
    return None


def _accuracy_bucket() -> dict[str, Any]:
    return {"considered": 0, "top1_hits": 0, "top3_hits": 0, "timings": []}


def _score_ranking(bucket: dict[str, Any], ranked: list[str], truth: set[str], elapsed: float) -> None:
    bucket["considered"] += 1
    bucket["timings"].append(elapsed)
    if ranked and ranked[0].lower() in truth:
        bucket["top1_hits"] += 1
    if any(name.lower() in truth for name in ranked[:3]):
        bucket["top3_hits"] += 1


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    considered = int(bucket["considered"])
    timings = list(bucket["timings"])
    mean_s = (sum(timings) / len(timings)) if timings else None
    return {
        "considered": considered,
        "top1_hits": int(bucket["top1_hits"]),
        "top3_hits": int(bucket["top3_hits"]),
        "top1": (bucket["top1_hits"] / considered) if considered else None,
        "top3": (bucket["top3_hits"] / considered) if considered else None,
        "mean_suggest_seconds": round(mean_s, 4) if mean_s is not None else None,
        "max_suggest_seconds": round(max(timings), 4) if timings else None,
    }


def _persist_eval(index: FolderEmbedIndex, payload: dict[str, Any]) -> None:
    index.last_eval = payload
    if not index.index_path.exists():
        return
    conn = index._connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('last_eval', ?)",
            (json.dumps(payload),),
        )
        conn.commit()
    finally:
        conn.close()


def evaluate_past_decisions(
    *,
    db_path: Path | None = None,
    limit: int = 200,
    tags_root: str | Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Old centroid vs new kNN top-1 / top-3 accuracy, plus suggest timings."""
    from backend.logo_management import suggestion_store

    records = suggestion_store.list_learning_records(db_path=db_path)
    index = FolderEmbedIndex(tags_root=tags_root, index_path=index_path)
    loaded = index.load()
    new_bucket = _accuracy_bucket()
    old_bucket = _accuracy_bucket()
    skipped = 0
    source = "suggestion_store"
    approved_edited = 0

    if loaded:
        for record in records:
            status = record.get("status")
            if status not in {suggestion_store.STATUS_APPROVED, suggestion_store.STATUS_EDITED}:
                continue
            approved_edited += 1
            if new_bucket["considered"] >= max(0, int(limit)):
                break
            labels = _record_labels(record)
            path = _record_image_path(record)
            if not labels or path is None:
                skipped += 1
                continue
            truth = {label.lower() for label in labels}
            t0 = time.perf_counter()
            ranked_new = [item.folder for item in index.rank_detailed(path, top_k=3)]
            _score_ranking(new_bucket, ranked_new, truth, time.perf_counter() - t0)
            t1 = time.perf_counter()
            ranked_old = [folder for folder, _score in index.rank_legacy(path, top_k=3)]
            _score_ranking(old_bucket, ranked_old, truth, time.perf_counter() - t1)

    if new_bucket["considered"] == 0 and loaded:
        source = "labeled_library_leave_one_out"
        hashes = list(index.hashes)
        rng = random.Random(42)
        if len(hashes) > int(limit):
            hashes = rng.sample(hashes, int(limit))
        hash_to_row = {content_hash: i for i, content_hash in enumerate(index.hashes)}
        for content_hash in hashes:
            logo = index.logos.get(content_hash)
            if logo is None:
                skipped += 1
                continue
            labels = [name for name in logo.folders if is_theme_folder(name)]
            row = hash_to_row.get(content_hash)
            if not labels or row is None:
                skipped += 1
                continue
            vec = index.matrix[row]
            truth = {label.lower() for label in labels}
            t0 = time.perf_counter()
            ranked_new = [
                item.folder
                for item in index.rank_detailed(
                    vector=vec, exclude_hash=content_hash, top_k=3
                )
            ]
            _score_ranking(new_bucket, ranked_new, truth, time.perf_counter() - t0)
            t1 = time.perf_counter()
            ranked_old = [
                folder
                for folder, _score in index.rank_legacy(
                    vector=vec, exclude_hash=content_hash, top_k=3
                )
            ]
            _score_ranking(old_bucket, ranked_old, truth, time.perf_counter() - t1)

    new_stats = _finalize_bucket(new_bucket)
    old_stats = _finalize_bucket(old_bucket)
    new_better = None
    if new_stats["top1"] is not None and old_stats["top1"] is not None:
        new_better = bool(
            new_stats["top1"] > old_stats["top1"]
            or (
                new_stats["top1"] == old_stats["top1"]
                and (new_stats["top3"] or 0) > (old_stats["top3"] or 0)
            )
        )
    if approved_edited == 0 and source == "labeled_library_leave_one_out":
        note = (
            "No approved/edited suggestion_store records; compared old centroid "
            "vs new kNN with leave-one-out on labeled library logos."
        )
    elif new_stats["considered"] == 0:
        note = "No approved/edited suggestion_store records with theme folders."
    else:
        note = "Old centroid vs new kNN top-1 / top-3 accuracy on past Organize decisions."
    payload = {
        "index_loaded": loaded,
        "records": len(records),
        "approved_edited": approved_edited,
        "source": source,
        "considered": new_stats["considered"],
        "skipped": skipped,
        "old": old_stats,
        "new": new_stats,
        "top1": new_stats["top1"],
        "top3": new_stats["top3"],
        "top1_hits": new_stats["top1_hits"],
        "top3_hits": new_stats["top3_hits"],
        "mean_suggest_seconds": new_stats["mean_suggest_seconds"],
        "max_suggest_seconds": new_stats["max_suggest_seconds"],
        "legacy_top1": old_stats["top1"],
        "legacy_top3": old_stats["top3"],
        "new_better": new_better,
        "index_build_seconds": (index.last_build_stats or {}).get("seconds"),
        "note": note,
        "evaluated_at": _now(),
    }
    if loaded:
        _persist_eval(index, payload)
    return payload
