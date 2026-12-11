"""
FILE GUIDE — logo_management/config.py
======================================
Paths and constants for Logo Management metadata (SIM-354 Phase 1).

Separate from the game save DB: logo inventory lives under `.logo_management/`
so world saves stay lean and inventory survives save switches.

SIM-541: persisted Settings (library root + convert defaults) live in the
metadata DB so operators can change them without editing env only. Env still
wins as the bootstrap default when nothing is saved.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from backend.config import ROOT_DIR, get_settings

DATA_DIR = ROOT_DIR / ".logo_management"
DB_PATH = DATA_DIR / "logo_assets.sqlite3"
THUMB_DIR = DATA_DIR / "thumbs"

SETTINGS_META_KEY = "lm_settings_v1"
DEFAULT_CONVERT_QUEUE_FOLDER = "zzz toBePNGed"


def game_logos_dir() -> Path:
    """Shipped / static game logo repository root."""
    return get_settings().static_dir / "logos"


# Unsorted / new logos (often a OneDrive archive). Override with env.
DEFAULT_NEW_LIBRARY = Path(
    r"C:\Users\jackl\OneDrive\Documents\Out of the Park Developments\logos"
)


def env_new_library_root() -> Path:
    """Bootstrap library root from env (or hard-coded default)."""
    return Path(
        os.environ.get("OOTP_LOGO_LIBRARY_ROOT")
        or os.environ.get("LOGO_LIBRARY_ROOT")
        or DEFAULT_NEW_LIBRARY
    )


# Mutable process default — updated when Settings are saved (SIM-541).
NEW_LIBRARY_ROOT = env_new_library_root()

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".jfif"})

# Uniform art mixed into the OneDrive tree — same exclusions as scripts/logo_review.
EXCLUDED_TOP_FOLDERS = frozenset(
    {
        "! custom uniforms",
        "! jerseys",
        "! ballcaps",
        "! pants",
        "! socks",
        "! jersey_fonts",
    }
)
EXCLUDED_FILENAME_PREFIXES = ("jersey", "jerseys", "socks", "caps", "ballcap", "pants", "uniform")

THUMB_SIZE = 160


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# SIM-542: optional vision LLM refine (feature flag default OFF).
# Core Organize never requires a cloud key; refine only when flag + key present.
LLM_REFINE_ENABLED = _env_bool("OOTP_LOGO_LLM_REFINE", False)
LLM_API_KEY = (
    os.environ.get("OOTP_LOGO_LLM_API_KEY")
    or os.environ.get("OPENAI_API_KEY")
    or ""
)
LLM_MODEL = os.environ.get("OOTP_LOGO_LLM_MODEL") or "gpt-4o-mini"
LLM_BASE_URL = (
    os.environ.get("OOTP_LOGO_LLM_BASE_URL") or "https://api.openai.com/v1"
)

# Spec §4 statuses. Phase 1 actively assigns Active / Historical / New / Error.
STATUS_ACTIVE = "Active"
STATUS_HISTORICAL = "Historical"
STATUS_NEW = "New"
STATUS_IN_REVIEW = "In Review"
STATUS_ORGANIZED = "Organized"
STATUS_EXCLUDED = "Excluded"
STATUS_ERROR = "Error"

PROTECTED_STATUSES = frozenset({STATUS_ACTIVE, STATUS_HISTORICAL})

REPO_GAME = "game"
REPO_NEW = "new"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)


def new_library_available() -> bool:
    return NEW_LIBRARY_ROOT.is_dir()


def is_image_candidate(path: Path, *, library_root: Path | None = None) -> bool:
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return False
    if path.name.lower().startswith(EXCLUDED_FILENAME_PREFIXES):
        return False
    if library_root is None:
        return True
    try:
        top = path.relative_to(library_root).parts[0]
    except ValueError:
        return True
    return top not in EXCLUDED_TOP_FOLDERS


def default_convert_watch_path(library_root: Path | None = None) -> Path:
    root = Path(library_root) if library_root else NEW_LIBRARY_ROOT
    return root / DEFAULT_CONVERT_QUEUE_FOLDER


def default_settings() -> dict[str, Any]:
    """Env-backed defaults for LM Settings (SIM-541 / SIM-542)."""
    root = env_new_library_root()
    watch = default_convert_watch_path(root)
    return {
        "new_library_root": str(root),
        "new_library_available": root.is_dir(),
        "game_logos_dir": str(game_logos_dir()),
        "env_new_library_root": str(root),
        "source": "env",
        "convert": {
            "remove_background": False,
            "delete_original": False,
            "default_watch_path": str(watch),
            "default_output_dir": "",
        },
        # SIM-542: feature flag default OFF. API key stays env-only (never saved).
        "llm_refine": {
            "enabled": bool(LLM_REFINE_ENABLED),
            "model": LLM_MODEL,
            "base_url": LLM_BASE_URL,
            "api_key_configured": bool((LLM_API_KEY or "").strip()),
        },
    }


def _normalize_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = default_settings()
    if not raw:
        return base
    root_raw = raw.get("new_library_root")
    if isinstance(root_raw, str) and root_raw.strip():
        root = Path(root_raw.strip())
    else:
        root = Path(base["new_library_root"])
    convert_in = raw.get("convert") if isinstance(raw.get("convert"), dict) else {}
    watch_raw = convert_in.get("default_watch_path")
    if isinstance(watch_raw, str) and watch_raw.strip():
        watch = str(Path(watch_raw.strip()))
    else:
        watch = str(default_convert_watch_path(root))
    out_raw = convert_in.get("default_output_dir")
    output_dir = ""
    if isinstance(out_raw, str) and out_raw.strip():
        output_dir = str(Path(out_raw.strip()))
    llm_in = raw.get("llm_refine") if isinstance(raw.get("llm_refine"), dict) else {}
    llm_enabled = bool(llm_in.get("enabled", base["llm_refine"]["enabled"]))
    llm_model = str(llm_in.get("model") or base["llm_refine"]["model"] or LLM_MODEL).strip()
    llm_base = str(llm_in.get("base_url") or base["llm_refine"]["base_url"] or LLM_BASE_URL).strip()
    return {
        "new_library_root": str(root),
        "new_library_available": root.is_dir(),
        "game_logos_dir": str(game_logos_dir()),
        "env_new_library_root": str(env_new_library_root()),
        "source": "saved" if raw.get("source") == "saved" or raw.get("_saved") else base["source"],
        "convert": {
            "remove_background": bool(convert_in.get("remove_background", False)),
            "delete_original": bool(convert_in.get("delete_original", False)),
            "default_watch_path": watch,
            "default_output_dir": output_dir,
        },
        "llm_refine": {
            "enabled": llm_enabled,
            "model": llm_model or LLM_MODEL,
            "base_url": llm_base or LLM_BASE_URL,
            "api_key_configured": bool((LLM_API_KEY or "").strip()),
        },
    }


def apply_runtime_settings(settings: dict[str, Any]) -> None:
    """Push library root + LLM refine flag into process-wide config."""
    global NEW_LIBRARY_ROOT, LLM_REFINE_ENABLED, LLM_MODEL, LLM_BASE_URL
    root = Path(settings.get("new_library_root") or env_new_library_root())
    NEW_LIBRARY_ROOT = root
    llm = settings.get("llm_refine") if isinstance(settings.get("llm_refine"), dict) else {}
    if "enabled" in llm:
        LLM_REFINE_ENABLED = bool(llm.get("enabled"))
    if llm.get("model"):
        LLM_MODEL = str(llm["model"]).strip() or LLM_MODEL
    if llm.get("base_url"):
        LLM_BASE_URL = str(llm["base_url"]).strip() or LLM_BASE_URL


def load_settings(db_path: Path | None = None) -> dict[str, Any]:
    """Load LM Settings from meta DB, falling back to env defaults."""
    from backend.logo_management import db

    conn = db.connect(db_path)
    try:
        raw = db.get_meta(conn, SETTINGS_META_KEY)
        if not raw:
            settings = default_settings()
            apply_runtime_settings(settings)
            return settings
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            settings = default_settings()
            apply_runtime_settings(settings)
            return settings
        if isinstance(parsed, dict):
            parsed = {**parsed, "_saved": True, "source": "saved"}
        settings = _normalize_settings(parsed if isinstance(parsed, dict) else None)
        apply_runtime_settings(settings)
        return settings
    finally:
        conn.close()


def save_settings(payload: dict[str, Any] | None, db_path: Path | None = None) -> dict[str, Any]:
    """Persist LM Settings and apply library root for this process."""
    from backend.logo_management import db

    body = dict(payload or {})
    body["source"] = "saved"
    body["_saved"] = True
    settings = _normalize_settings(body)
    to_store = {
        "new_library_root": settings["new_library_root"],
        "convert": settings["convert"],
        # Persist flag/model/url only — never store API keys.
        "llm_refine": {
            "enabled": bool(settings["llm_refine"]["enabled"]),
            "model": settings["llm_refine"]["model"],
            "base_url": settings["llm_refine"]["base_url"],
        },
        "source": "saved",
    }
    conn = db.connect(db_path)
    try:
        db.set_meta(conn, SETTINGS_META_KEY, json.dumps(to_store, sort_keys=True))
        conn.commit()
    finally:
        conn.close()
    apply_runtime_settings(settings)
    return load_settings(db_path)


def reset_settings(db_path: Path | None = None) -> dict[str, Any]:
    """Clear saved Settings and restore env-backed defaults."""
    from backend.logo_management import db

    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM meta WHERE key = ?", (SETTINGS_META_KEY,))
        conn.commit()
    finally:
        conn.close()
    settings = default_settings()
    apply_runtime_settings(settings)
    return settings


def count_pending_convert_files(
    *,
    watch_path: Path | str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Count convertible non-PNG files in the convert queue folder (SIM-541 staging).

    Matches Convert watch enqueue rules: supported extensions / PIL-readable,
    skip archive names, skip files already PNG (queue is "needs convert").
    """
    settings = load_settings(db_path)
    if watch_path:
        path = Path(watch_path)
    else:
        path = Path(settings["convert"]["default_watch_path"])
    pending = 0
    scanned = 0
    if path.is_dir():
        try:
            from backend.logo_management.image_loader import can_enqueue_for_conversion
        except Exception:  # noqa: BLE001
            can_enqueue_for_conversion = None  # type: ignore[assignment]
        for entry in path.iterdir():
            if not entry.is_file():
                continue
            if entry.name.lower() == "archive":
                continue
            scanned += 1
            if entry.suffix.lower() == ".png":
                continue
            if can_enqueue_for_conversion is None:
                # Fallback: treat known non-png image extensions as pending
                if entry.suffix.lower() in IMAGE_EXTENSIONS | {
                    ".psd",
                    ".svg",
                    ".svgz",
                    ".html",
                    ".htm",
                    ".tif",
                    ".tiff",
                }:
                    pending += 1
                continue
            if can_enqueue_for_conversion(entry):
                pending += 1
    return {
        "pending_convert": pending,
        "convert_queue_path": str(path),
        "convert_queue_exists": path.is_dir(),
        "convert_queue_scanned": scanned,
    }
