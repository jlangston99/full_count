"""
FILE GUIDE — logo_management/embed_index.py
==========================================
SIM-536 visual similarity index (Phase 4).

Embeds library assets by content_hash using CLIP ViT-B/32 ONNX when available,
falling back to handcrafted spatial features if the model/runtime is missing.
Clusters near-duplicate (different-hash) groups for Duplicates review.
"""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.logo_management import config, db

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageFilter, ImageOps

    Image.MAX_IMAGE_PIXELS = 200_000_000
    _HAS_PIL = True
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment, misc]
    ImageFilter = None  # type: ignore[assignment, misc]
    ImageOps = None  # type: ignore[assignment, misc]
    _HAS_PIL = False

ProgressCallback = Callable[[str, float], None]

MODEL_DIR = config.DATA_DIR / "models"
CLIP_MODEL_PATH = MODEL_DIR / "clip_vision_quantized.onnx"
CLIP_MODEL_URL = (
    "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/"
    "vision_model_quantized.onnx"
)

CLIP_DIM = 512
HANDCRAFTED_DIM = 488
CLIP_SIZE = 224
CLIP_MEAN = None if np is None else np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = None if np is None else np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)

DEFAULT_CLIP_THRESHOLD = 0.90
DEFAULT_HANDCRAFTED_THRESHOLD = 0.88
MAX_CLUSTER = 40
DEFAULT_MAX_EMBED = 8_000

_clip_session = None
_clip_lock = threading.Lock()

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "cancel": False,
    "phase": "idle",
    "message": None,
    "progress": 0.0,
    "embedded": 0,
    "total": 0,
    "groups": 0,
    "backend": "none",
    "started_at": None,
    "finished_at": None,
}


class EmbedError(ValueError):
    """User-facing embed / variant index error."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def numpy_available() -> bool:
    return np is not None


def pillow_available() -> bool:
    return _HAS_PIL


def clip_model_present() -> bool:
    return CLIP_MODEL_PATH.exists() and CLIP_MODEL_PATH.stat().st_size > 1_000_000


def onnx_available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        return True
    except ImportError:
        return False


def clip_available() -> bool:
    return bool(numpy_available() and pillow_available() and clip_model_present() and onnx_available())


def active_feature_dim() -> int:
    return CLIP_DIM if clip_available() else HANDCRAFTED_DIM


def active_backend_name() -> str:
    if clip_available():
        return "clip"
    if numpy_available() and pillow_available():
        return "handcrafted"
    return "none"


def default_threshold(backend: str | None = None) -> float:
    name = (backend or active_backend_name()).lower()
    if name == "clip":
        return DEFAULT_CLIP_THRESHOLD
    return DEFAULT_HANDCRAFTED_THRESHOLD


def capabilities() -> dict[str, Any]:
    return {
        "numpy_available": numpy_available(),
        "pillow_available": pillow_available(),
        "onnx_available": onnx_available(),
        "clip_model_present": clip_model_present(),
        "clip_available": clip_available(),
        "backend": active_backend_name(),
        "feature_dim": active_feature_dim() if active_backend_name() != "none" else 0,
        "model_path": str(CLIP_MODEL_PATH),
        "threshold_default": default_threshold(),
        "download_url": CLIP_MODEL_URL,
        "graceful_degrade": True,
        "message": (
            "CLIP ViT-B/32 ONNX ready."
            if clip_available()
            else (
                "Using handcrafted visual features (CLIP model/runtime unavailable)."
                if active_backend_name() == "handcrafted"
                else "Visual index unavailable — need Pillow + NumPy."
            )
        ),
    }


def ensure_clip_model(
    *,
    progress: ProgressCallback | None = None,
    download: bool = True,
) -> Path | None:
    """Download CLIP ONNX weights once into `.logo_management/models/`."""
    if clip_model_present():
        return CLIP_MODEL_PATH
    if not download:
        return None
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CLIP_MODEL_PATH.with_suffix(".download")
    if progress:
        progress("Downloading CLIP vision model…", 0.02)

    def _hook(block_num: int, block_size: int, total: int) -> None:
        if not progress or total <= 0:
            return
        done = min(1.0, block_num * block_size / total)
        progress(f"Downloading CLIP… {done:.0%}", 0.02 + 0.08 * done)

    try:
        urllib.request.urlretrieve(CLIP_MODEL_URL, tmp, reporthook=_hook)
        tmp.replace(CLIP_MODEL_PATH)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    if progress:
        progress("CLIP model ready", 0.12)
    return CLIP_MODEL_PATH


def _get_clip_session():
    global _clip_session
    with _clip_lock:
        if _clip_session is not None:
            return _clip_session
        if not clip_model_present():
            return None
        import onnxruntime as ort

        _clip_session = ort.InferenceSession(
            str(CLIP_MODEL_PATH),
            providers=["CPUExecutionProvider"],
        )
        return _clip_session


def reset_clip_session() -> None:
    """Test helper — drop cached ONNX session."""
    global _clip_session
    with _clip_lock:
        _clip_session = None


def _composite_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    return img.convert("RGB")


def _preprocess_clip(rgb: Image.Image):
    w, h = rgb.size
    if w < h:
        new_w = CLIP_SIZE
        new_h = int(round(h * CLIP_SIZE / w))
    else:
        new_h = CLIP_SIZE
        new_w = int(round(w * CLIP_SIZE / h))
    resized = rgb.resize((new_w, new_h), Image.Resampling.BICUBIC)
    left = max(0, (new_w - CLIP_SIZE) // 2)
    top = max(0, (new_h - CLIP_SIZE) // 2)
    cropped = resized.crop((left, top, left + CLIP_SIZE, top + CLIP_SIZE))
    arr = np.asarray(cropped, dtype=np.float32) / 255.0
    arr = (arr - CLIP_MEAN) / CLIP_STD
    return arr.transpose(2, 0, 1)[None, ...].astype(np.float32)


def _extract_clip(path: str | Path):
    session = _get_clip_session()
    if session is None or np is None:
        return None
    try:
        with Image.open(path) as raw:
            rgb = _composite_rgb(raw)
        pixels = _preprocess_clip(rgb)
        out = session.run(None, {"pixel_values": pixels})[0]
        vec = np.asarray(out[0], dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-8:
            return None
        return vec / norm
    except Exception:
        return None


def _grid_means(arr, grid: int):
    h, w = arr.shape[:2]
    channels = 1 if arr.ndim == 2 else arr.shape[2]
    out = np.zeros((grid, grid, channels), dtype=np.float32)
    for gy in range(grid):
        y0 = gy * h // grid
        y1 = (gy + 1) * h // grid
        for gx in range(grid):
            x0 = gx * w // grid
            x1 = (gx + 1) * w // grid
            cell = arr[y0:y1, x0:x1]
            if cell.size == 0:
                continue
            if channels == 1:
                out[gy, gx, 0] = float(cell.mean())
            else:
                out[gy, gx] = cell.reshape(-1, channels).mean(axis=0)
    return out.ravel()


def _hog_like(gray, cells: int = 4, bins: int = 8):
    gy, gx = np.gradient(gray)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.arctan2(gy, gx) + np.pi) / (2 * np.pi)
    h, w = gray.shape
    out = np.zeros((cells, cells, bins), dtype=np.float32)
    for cy in range(cells):
        y0 = cy * h // cells
        y1 = (cy + 1) * h // cells
        for cx in range(cells):
            x0 = cx * w // cells
            x1 = (cx + 1) * w // cells
            m = mag[y0:y1, x0:x1].ravel()
            a = ang[y0:y1, x0:x1].ravel()
            if m.size == 0:
                continue
            hist, _ = np.histogram(a, bins=bins, range=(0.0, 1.0), weights=m, density=False)
            total = float(hist.sum()) + 1e-8
            out[cy, cx] = (hist / total).astype(np.float32)
    return out.ravel()


def _extract_handcrafted(path: str | Path):
    if np is None or not _HAS_PIL:
        return None
    try:
        with Image.open(path) as raw:
            rgb = _composite_rgb(raw)
            rgb = ImageOps.pad(rgb, (128, 128), color=(255, 255, 255), centering=(0.5, 0.5))
    except Exception:
        return None

    arr = np.asarray(rgb, dtype=np.float32) / 255.0
    lab = np.asarray(rgb.convert("LAB"), dtype=np.float32) / 255.0
    gray = np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0
    blur = (
        np.asarray(
            rgb.filter(ImageFilter.GaussianBlur(radius=1.2)).convert("L"),
            dtype=np.float32,
        )
        / 255.0
    )
    edge = np.abs(gray - blur)
    hsv = np.asarray(rgb.convert("HSV"), dtype=np.float32)
    h_hist, _ = np.histogram(hsv[:, :, 0].ravel(), bins=32, range=(0, 255), density=True)
    s_hist, _ = np.histogram(hsv[:, :, 1].ravel(), bins=32, range=(0, 255), density=True)
    v_hist, _ = np.histogram(hsv[:, :, 2].ravel(), bins=32, range=(0, 255), density=True)
    extras = np.array(
        [
            arr.mean(),
            arr.std(),
            float(edge.mean()),
            float((edge > 0.08).mean()),
            float(lab[:, :, 1].mean()),
            float(lab[:, :, 2].mean()),
            float(gray.min()),
            float(gray.max()),
        ],
        dtype=np.float32,
    )
    vec = np.concatenate(
        [
            _grid_means(lab, 8).astype(np.float32),
            _grid_means(edge, 8).astype(np.float32),
            _hog_like(gray).astype(np.float32),
            h_hist.astype(np.float32),
            s_hist.astype(np.float32),
            v_hist.astype(np.float32),
            extras,
        ]
    )
    if vec.shape[0] < HANDCRAFTED_DIM:
        vec = np.pad(vec, (0, HANDCRAFTED_DIM - vec.shape[0]))
    else:
        vec = vec[:HANDCRAFTED_DIM]
    norm = float(np.linalg.norm(vec))
    if norm < 1e-8:
        return None
    return (vec / norm).astype(np.float32)


def extract_features(path: str | Path, *, prefer_clip: bool = True):
    """Return L2-normalized embedding (CLIP if available, else handcrafted)."""
    if prefer_clip and clip_available():
        vec = _extract_clip(path)
        if vec is not None:
            return vec
    return _extract_handcrafted(path)


def _blob(vec) -> bytes:
    return vec.astype(np.float32).tobytes()


def _from_blob(data: bytes):
    return np.frombuffer(data, dtype=np.float32).copy()


def group_id_for_hashes(hashes: list[str]) -> str:
    key = "|".join(sorted(h.lower() for h in hashes))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, left: str, right: str) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


@dataclass
class HashEmbedding:
    content_hash: str
    vector: Any
    sample_path: str
    asset_count: int


def get_index_job_state() -> dict[str, Any]:
    with _job_lock:
        return dict(_job_state)


def request_cancel_index() -> bool:
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["cancel"] = True
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def _update_job(**kwargs) -> None:
    with _job_lock:
        _job_state.update(kwargs)


def index_status(db_path: Path | None = None) -> dict[str, Any]:
    caps = capabilities()
    conn = db.connect(db_path)
    try:
        emb_count = conn.execute("SELECT COUNT(*) AS c FROM asset_embeddings").fetchone()["c"]
        group_count = conn.execute("SELECT COUNT(*) AS c FROM variant_groups").fetchone()["c"]
        reviewed = conn.execute(
            """
            SELECT COUNT(*) AS c FROM variant_decisions d
            WHERE d.canonical_asset_id IS NOT NULL
              AND EXISTS (SELECT 1 FROM variant_groups g WHERE g.group_id = d.group_id)
            """
        ).fetchone()["c"]
        meta_backend = db.get_meta(conn, "embed_backend")
        meta_built = db.get_meta(conn, "embed_built_at")
        meta_threshold = db.get_meta(conn, "embed_threshold")
        meta_hashes = db.get_meta(conn, "embed_hash_count")
    finally:
        conn.close()
    job = get_index_job_state()
    return {
        **caps,
        "embedded_hashes": int(emb_count or 0),
        "variant_groups": int(group_count or 0),
        "variant_groups_reviewed": int(reviewed or 0),
        "variant_groups_unreviewed": max(0, int(group_count or 0) - int(reviewed or 0)),
        "index_backend": meta_backend,
        "built_at": meta_built,
        "threshold": float(meta_threshold) if meta_threshold else default_threshold(meta_backend),
        "indexed_hash_count": int(meta_hashes) if meta_hashes else int(emb_count or 0),
        "job": job,
        "ready": int(group_count or 0) > 0 or int(emb_count or 0) > 0,
    }


def _representative_paths(conn) -> list[tuple[str, str, int]]:
    """One path per content_hash (prefer Active, then Historical, then New)."""
    rows = conn.execute(
        """
        SELECT content_hash, current_path, asset_count FROM (
            SELECT content_hash,
                   current_path,
                   COUNT(*) OVER (PARTITION BY content_hash) AS asset_count,
                   ROW_NUMBER() OVER (
                     PARTITION BY content_hash
                     ORDER BY
                       CASE status
                         WHEN 'Active' THEN 0
                         WHEN 'Historical' THEN 1
                         WHEN 'New' THEN 2
                         ELSE 3
                       END,
                       size_bytes DESC,
                       current_filename COLLATE NOCASE
                   ) AS rn
            FROM assets
            WHERE content_hash IS NOT NULL AND content_hash != '' AND error IS NULL
        )
        WHERE rn = 1
        ORDER BY content_hash
        """
    ).fetchall()
    return [(row["content_hash"], row["current_path"], int(row["asset_count"])) for row in rows]


def _persist_embedding(
    conn,
    *,
    content_hash: str,
    backend: str,
    feature_dim: int,
    vector,
    sample_path: str,
) -> None:
    conn.execute(
        """
        INSERT INTO asset_embeddings(
            content_hash, backend, feature_dim, embedding, sample_path, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(content_hash) DO UPDATE SET
            backend = excluded.backend,
            feature_dim = excluded.feature_dim,
            embedding = excluded.embedding,
            sample_path = excluded.sample_path,
            updated_at = excluded.updated_at
        """,
        (content_hash, backend, feature_dim, _blob(vector), sample_path, _now()),
    )


def _load_embeddings(conn, *, backend: str, feature_dim: int) -> list[HashEmbedding]:
    rows = conn.execute(
        """
        SELECT content_hash, embedding, sample_path, backend, feature_dim
        FROM asset_embeddings
        WHERE backend = ? AND feature_dim = ?
        ORDER BY content_hash
        """,
        (backend, feature_dim),
    ).fetchall()
    counts = {
        row["content_hash"]: int(row["c"])
        for row in conn.execute(
            """
            SELECT content_hash, COUNT(*) AS c FROM assets
            WHERE content_hash IS NOT NULL AND content_hash != '' AND error IS NULL
            GROUP BY content_hash
            """
        )
    }
    out: list[HashEmbedding] = []
    for row in rows:
        vec = _from_blob(row["embedding"])
        if vec.shape[0] != feature_dim:
            continue
        out.append(
            HashEmbedding(
                content_hash=row["content_hash"],
                vector=vec,
                sample_path=row["sample_path"] or "",
                asset_count=counts.get(row["content_hash"], 1),
            )
        )
    return out


def cluster_embeddings(
    embeddings: list[HashEmbedding],
    *,
    threshold: float,
    max_cluster: int = MAX_CLUSTER,
) -> list[dict[str, Any]]:
    """Union-find near-duplicate clusters over distinct content hashes."""
    if np is None or len(embeddings) < 2:
        return []

    hashes = [e.content_hash for e in embeddings]
    mat = np.stack([e.vector for e in embeddings], axis=0)
    union = UnionFind()
    pair_sims: dict[tuple[str, str], float] = {}

    n = len(embeddings)
    # Full pairwise is fine for typical review libraries; cap work for huge indexes.
    for i in range(n):
        sims = mat[i + 1 :] @ mat[i]
        for offset, sim in enumerate(sims):
            j = i + 1 + offset
            score = float(sim)
            if score >= threshold:
                left, right = hashes[i], hashes[j]
                union.union(left, right)
                key = (left, right) if left < right else (right, left)
                pair_sims[key] = score

    buckets: dict[str, list[str]] = {}
    for h in hashes:
        buckets.setdefault(union.find(h), []).append(h)

    groups: list[dict[str, Any]] = []
    for members in buckets.values():
        if len(members) < 2:
            continue
        if len(members) > max_cluster:
            continue
        members = sorted(members)
        max_sim = 0.0
        for i, left in enumerate(members):
            for right in members[i + 1 :]:
                key = (left, right) if left < right else (right, left)
                max_sim = max(max_sim, pair_sims.get(key, 0.0))
        groups.append(
            {
                "group_id": group_id_for_hashes(members),
                "member_hashes": members,
                "member_hash_count": len(members),
                "max_similarity": round(max_sim, 4),
            }
        )
    groups.sort(key=lambda g: (-g["member_hash_count"], -g["max_similarity"], g["group_id"]))
    return groups


def _replace_variant_groups(conn, groups: list[dict[str, Any]]) -> int:
    now = _now()
    existing_decisions = {
        row["group_id"]: dict(row)
        for row in conn.execute("SELECT * FROM variant_decisions").fetchall()
    }
    conn.execute("DELETE FROM variant_groups")
    for group in groups:
        conn.execute(
            """
            INSERT INTO variant_groups(
                group_id, member_hashes, member_hash_count, max_similarity, built_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                group["group_id"],
                json.dumps(group["member_hashes"]),
                group["member_hash_count"],
                group["max_similarity"],
                now,
            ),
        )
    # Drop decisions for groups that no longer exist.
    keep = {g["group_id"] for g in groups}
    for group_id in list(existing_decisions.keys()):
        if group_id not in keep:
            conn.execute("DELETE FROM variant_member_roles WHERE group_id = ?", (group_id,))
            conn.execute("DELETE FROM variant_decisions WHERE group_id = ?", (group_id,))
    return len(groups)


def build_index(
    *,
    threshold: float | None = None,
    download_clip: bool = True,
    max_embed: int = DEFAULT_MAX_EMBED,
    force_reembed: bool = False,
    db_path: Path | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """
    Embed distinct content hashes from the asset inventory and cluster variants.

    Gracefully uses handcrafted features when CLIP is unavailable.
    """
    if not numpy_available() or not pillow_available():
        raise EmbedError("Visual index requires NumPy and Pillow.")

    if download_clip:
        try:
            ensure_clip_model(progress=progress, download=True)
        except Exception as exc:  # noqa: BLE001
            if progress:
                progress(f"CLIP download failed ({exc}); using fallback", 0.12)

    backend = "clip" if clip_available() else "handcrafted"
    if backend == "clip" and _get_clip_session() is None:
        backend = "handcrafted"
    feature_dim = CLIP_DIM if backend == "clip" else HANDCRAFTED_DIM
    thresh = float(threshold if threshold is not None else default_threshold(backend))
    thresh = max(0.5, min(thresh, 0.999))

    conn = db.connect(db_path)
    try:
        reps = _representative_paths(conn)
        if len(reps) > max_embed:
            reps = reps[:max_embed]

        existing = {}
        if not force_reembed:
            for row in conn.execute(
                "SELECT content_hash, backend, feature_dim FROM asset_embeddings"
            ):
                existing[row["content_hash"]] = (row["backend"], int(row["feature_dim"]))

        total = max(1, len(reps))
        embedded = 0
        skipped = 0
        failed = 0
        embeddings: list[HashEmbedding] = []
        group_count = 0

        for i, (content_hash, path, _count) in enumerate(reps):
            if get_index_job_state().get("cancel"):
                break
            if (
                not force_reembed
                and existing.get(content_hash) == (backend, feature_dim)
            ):
                skipped += 1
                continue
            if progress:
                progress(f"Embedding {Path(path).name}…", 0.12 + 0.75 * (i / total))
            _update_job(
                phase="embedding",
                message=f"Embedding {i + 1}/{len(reps)}",
                progress=0.12 + 0.75 * (i / total),
                embedded=embedded,
                total=len(reps),
                backend=backend,
            )
            prefer_clip = backend == "clip"
            vec = extract_features(path, prefer_clip=prefer_clip)
            if vec is None or int(vec.shape[0]) != feature_dim:
                failed += 1
                continue
            _persist_embedding(
                conn,
                content_hash=content_hash,
                backend=backend,
                feature_dim=feature_dim,
                vector=vec,
                sample_path=path,
            )
            embedded += 1
            if embedded % 25 == 0:
                conn.commit()

        conn.commit()

        if progress:
            progress("Clustering near-duplicates…", 0.9)
        _update_job(phase="clustering", message="Clustering near-duplicates…", progress=0.9)

        embeddings = _load_embeddings(conn, backend=backend, feature_dim=feature_dim)
        # Drop stale backends/dims.
        conn.execute(
            "DELETE FROM asset_embeddings WHERE backend != ? OR feature_dim != ?",
            (backend, feature_dim),
        )
        groups = cluster_embeddings(embeddings, threshold=thresh)
        group_count = _replace_variant_groups(conn, groups)

        db.set_meta(conn, "embed_backend", backend)
        db.set_meta(conn, "embed_feature_dim", str(feature_dim))
        db.set_meta(conn, "embed_threshold", str(thresh))
        db.set_meta(conn, "embed_built_at", _now())
        db.set_meta(conn, "embed_hash_count", str(len(embeddings)))
        conn.commit()
    finally:
        conn.close()

    cancelled = bool(get_index_job_state().get("cancel"))
    result = {
        "ok": True,
        "cancelled": cancelled,
        "backend": backend,
        "feature_dim": feature_dim,
        "threshold": thresh,
        "hashes_considered": len(reps),
        "embedded": embedded,
        "skipped_unchanged": skipped,
        "failed": failed,
        "variant_groups": group_count,
        "message": (
            "Index build cancelled."
            if cancelled
            else f"Indexed {len(embeddings)} hashes → {group_count} variant groups ({backend})."
        ),
        "status": index_status(db_path=db_path),
    }
    if progress:
        progress(result["message"], 1.0)
    return result


def run_index_build(
    *,
    threshold: float | None = None,
    download_clip: bool = True,
    max_embed: int = DEFAULT_MAX_EMBED,
    force_reembed: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Synchronous index build (tests / foreground)."""
    return build_index(
        threshold=threshold,
        download_clip=download_clip,
        max_embed=max_embed,
        force_reembed=force_reembed,
        db_path=db_path,
    )


def start_index_build(
    *,
    threshold: float | None = None,
    download_clip: bool = True,
    max_embed: int = DEFAULT_MAX_EMBED,
    force_reembed: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Background embed + cluster job."""
    with _job_lock:
        if _job_state["running"]:
            return {"ok": False, "message": "Index build already running.", "job": dict(_job_state)}
        _job_state.update(
            {
                "running": True,
                "cancel": False,
                "phase": "starting",
                "message": "Starting visual index build…",
                "progress": 0.0,
                "embedded": 0,
                "total": 0,
                "groups": 0,
                "backend": active_backend_name(),
                "started_at": _now(),
                "finished_at": None,
            }
        )

    def _target() -> None:
        try:

            def _progress(message: str, fraction: float) -> None:
                _update_job(message=message, progress=float(fraction), phase=_job_state.get("phase") or "running")

            result = build_index(
                threshold=threshold,
                download_clip=download_clip,
                max_embed=max_embed,
                force_reembed=force_reembed,
                db_path=db_path,
                progress=_progress,
            )
            _update_job(
                phase="cancelled" if result.get("cancelled") else "completed",
                message=result.get("message"),
                progress=1.0,
                groups=result.get("variant_groups", 0),
                embedded=result.get("embedded", 0),
                backend=result.get("backend"),
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(phase="failed", message=str(exc), progress=1.0)
        finally:
            _update_job(running=False, finished_at=_now(), cancel=False)

    thread = threading.Thread(target=_target, name="logo-management-embed-index", daemon=True)
    thread.start()
    return {"ok": True, "job": get_index_job_state()}
