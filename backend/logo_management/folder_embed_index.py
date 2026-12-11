"""
FILE GUIDE — logo_management/folder_embed_index.py
=================================================
SIM-537: folder-prototype embed index for Organize assist.

Ranks logos against tagged library folders (birds, themes, …). Reuses
SIM-536 `embed_index.extract_features` when available so CLIP/handcrafted
backends stay shared. Separate SQLite from the near-dupe hash index.

Graceful degrade: empty rankings when features/index unavailable.
"""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from backend.logo_management import config

ProgressCallback = Callable[[str, float], None]

CACHE_DIR = config.DATA_DIR / "embed_cache"
INDEX_PATH = CACHE_DIR / "folder_embed_index.sqlite"
DEFAULT_SAMPLES_PER_FOLDER = 40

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


@dataclass
class FolderPrototype:
    name: str
    path: str
    centroid: object
    exemplars: object
    sample_count: int


class FolderEmbedIndex:
    """SQLite-backed folder prototypes for logo auto-suggest."""

    def __init__(
        self,
        tags_root: str | Path | None = None,
        index_path: Path | None = None,
    ) -> None:
        root = tags_root if tags_root is not None else config.NEW_LIBRARY_ROOT
        self.tags_root = str(root) if root else ""
        self.index_path = index_path or INDEX_PATH
        self.prototypes: dict[str, FolderPrototype] = {}
        self.backend: str = "none"
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _reset_cancel(self) -> None:
        self._cancel = threading.Event()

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
        return conn

    def load(self) -> bool:
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            self.prototypes.clear()
            self.backend = "none"
            return False
        np = emb.np
        self.prototypes.clear()
        self.backend = "none"
        if not self.index_path.exists():
            return False
        conn = self._connect()
        try:
            meta_backend = conn.execute(
                "SELECT value FROM meta WHERE key='backend'"
            ).fetchone()
            meta_dim = conn.execute(
                "SELECT value FROM meta WHERE key='feature_dim'"
            ).fetchone()
            expected = emb.active_feature_dim()
            if meta_dim and int(meta_dim[0]) != expected:
                return False
            if meta_backend:
                self.backend = meta_backend[0]
                if self.backend == "clip" and not emb.clip_available():
                    return False
            rows = conn.execute(
                "SELECT folder, path, sample_count, centroid, exemplars, exemplar_count "
                "FROM folder_proto"
            ).fetchall()
            for folder, path, sample_count, centroid_b, exemplars_b, exemplar_count in rows:
                centroid = np.frombuffer(centroid_b, dtype=np.float32).copy()
                exemplars = np.frombuffer(exemplars_b, dtype=np.float32).copy().reshape(
                    exemplar_count, -1
                )
                if centroid.shape[0] != expected or exemplars.shape[1] != expected:
                    self.prototypes.clear()
                    return False
                self.prototypes[folder] = FolderPrototype(
                    name=folder,
                    path=path,
                    centroid=centroid,
                    exemplars=exemplars,
                    sample_count=sample_count,
                )
        finally:
            conn.close()
        return bool(self.prototypes)

    def status_summary(self) -> str:
        if not self.prototypes:
            return "Folder index: not built"
        samples = sum(p.sample_count for p in self.prototypes.values())
        return (
            f"Folder index ({self.backend}): "
            f"{len(self.prototypes)} folders, {samples:,} samples"
        )

    def build(
        self,
        *,
        samples_per_folder: int = DEFAULT_SAMPLES_PER_FOLDER,
        progress: ProgressCallback | None = None,
        seed: int = 42,
        download_clip: bool = False,
    ) -> int:
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            if progress:
                progress("numpy unavailable — cannot build folder embed index", 1.0)
            return 0
        np = emb.np
        self._reset_cancel()
        rng = random.Random(seed)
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

        folders = [
            entry
            for entry in sorted(tags_root.iterdir(), key=lambda p: p.name.lower())
            if entry.is_dir() and is_theme_folder(entry.name)
        ]

        built: dict[str, FolderPrototype] = {}
        total = max(1, len(folders))
        for i, folder in enumerate(folders):
            if self._cancel.is_set():
                break
            if progress:
                progress(f"Indexing {folder.name}…", 0.12 + 0.85 * (i / total))

            pngs = [
                p
                for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() == ".png"
            ]
            if not pngs:
                continue
            if len(pngs) > samples_per_folder:
                pngs = rng.sample(pngs, samples_per_folder)

            vectors = []
            for png in pngs:
                if self._cancel.is_set():
                    break
                vec = emb.extract_features(png)
                if vec is not None and getattr(vec, "shape", [0])[0] == feature_dim:
                    vectors.append(vec)
            if not vectors:
                continue

            mat = np.stack(vectors, axis=0)
            centroid = mat.mean(axis=0)
            cnorm = float(np.linalg.norm(centroid))
            if cnorm > 1e-8:
                centroid = centroid / cnorm
            # Keep up to 16 exemplars (simple subsample).
            if mat.shape[0] <= 16:
                exemplars = mat
            else:
                idxs = rng.sample(range(mat.shape[0]), 16)
                exemplars = mat[idxs]
            built[folder.name] = FolderPrototype(
                name=folder.name,
                path=str(folder),
                centroid=centroid.astype(np.float32),
                exemplars=exemplars.astype(np.float32),
                sample_count=len(vectors),
            )

        if progress:
            progress("Saving folder index…", 0.98)

        conn = self._connect()
        try:
            conn.execute("DELETE FROM folder_proto")
            for proto in built.values():
                conn.execute(
                    """
                    INSERT INTO folder_proto
                    (folder, path, sample_count, centroid, exemplars, exemplar_count)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        proto.name,
                        proto.path,
                        proto.sample_count,
                        proto.centroid.astype(np.float32).tobytes(),
                        proto.exemplars.reshape(-1).astype(np.float32).tobytes(),
                        int(proto.exemplars.shape[0]),
                    ),
                )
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
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('built_folders', ?)",
                (json.dumps(sorted(built.keys())),),
            )
            conn.commit()
        finally:
            conn.close()

        self.prototypes = built
        self.backend = backend
        if progress:
            progress(self.status_summary(), 1.0)
        return len(built)

    def rank(
        self,
        image_path: str | Path,
        *,
        top_k: int = 8,
        temperature: float = 0.05,
    ) -> list[tuple[str, float]]:
        emb = _feature_helpers()
        if emb is None or not emb.numpy_available():
            return []
        np = emb.np
        if not self.prototypes:
            if not self.load():
                return []
        vec = emb.extract_features(image_path)
        if vec is None:
            return []

        names: list[str] = []
        raw: list[float] = []
        for name, proto in self.prototypes.items():
            if proto.exemplars.shape[1] != vec.shape[0]:
                continue
            exemplar_sims = proto.exemplars @ vec
            max_ex = float(exemplar_sims.max()) if exemplar_sims.size else float(
                np.dot(vec, proto.centroid)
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
        scored.sort(key=lambda t: (t[1], t[2]), reverse=True)
        out: list[tuple[str, float]] = []
        for name, weight, cosine in scored[:top_k]:
            abs_score = max(0.0, min(1.0, (cosine + 1.0) * 0.5))
            score = float(0.7 * weight + 0.3 * abs_score)
            out.append((name, score))
        return out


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
        "index_path": str(INDEX_PATH),
    }
