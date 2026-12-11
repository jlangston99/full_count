"""
FILE GUIDE — application configuration
======================================
What this file does:
    Defines where data files live, the database location, and other settings
    the whole backend reads. Values can be overridden via a `.env` file or
    environment variables prefixed with `FULL_COUNT_` (preferred) or legacy
    `OOTP_` (still accepted — SIM-491 dual-read).

Who calls it:
    Nearly every backend module calls `get_settings()` to find paths and options.
    `database.py`, `main.py`, `seed.py`, and `logo_utils.py` are major consumers.

Key concepts:
    - ROOT_DIR: the project folder (parent of `backend/`).
    - Settings: typed configuration loaded once and cached.
    - seed_random_seed: fixed number so random player generation is reproducible.
    - Default DB file is `full_count.sqlite3`; existing `ootp_sim.sqlite3` is
      still opened when present so old installs keep working.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


# --- Section: Paths ---

# Plain: two levels up from this file = project root
ROOT_DIR = Path(__file__).resolve().parent.parent

# New default DB filename (SIM-491). Legacy `ootp_sim.sqlite3` remains readable.
DEFAULT_DB_FILENAME = "full_count.sqlite3"
LEGACY_DB_FILENAME = "ootp_sim.sqlite3"

_ENV_PREFIX_MODERN = "FULL_COUNT_"
_ENV_PREFIX_LEGACY = "OOTP_"


def default_database_url() -> str:
    """
    Prefer `full_count.sqlite3` for new installs; fall back to on-disk
    `ootp_sim.sqlite3` so existing local DBs open without a rename.
    Explicit FULL_COUNT_DATABASE_URL / OOTP_DATABASE_URL still win via Settings.
    """
    modern = ROOT_DIR / DEFAULT_DB_FILENAME
    legacy = ROOT_DIR / LEGACY_DB_FILENAME
    if modern.is_file():
        chosen = modern
    elif legacy.is_file():
        chosen = legacy
    else:
        chosen = modern
    return f"sqlite:///{chosen.as_posix()}"


def apply_env_prefix_aliases() -> None:
    """
    Dual-read FULL_COUNT_* and OOTP_* (SIM-491).

    - Modern key set, legacy unset → copy modern → legacy (keeps direct
      ``os.environ.get("OOTP_…")`` readers working).
    - Legacy key set, modern unset → copy legacy → modern.
    - Both set → leave both unchanged (callers that set OOTP_ in tests keep
      working because Settings still reads the OOTP_ prefix).
    """
    suffixes: set[str] = set()
    for key in list(os.environ):
        if key.startswith(_ENV_PREFIX_MODERN):
            suffixes.add(key[len(_ENV_PREFIX_MODERN) :])
        elif key.startswith(_ENV_PREFIX_LEGACY):
            suffixes.add(key[len(_ENV_PREFIX_LEGACY) :])
    for suffix in suffixes:
        modern = f"{_ENV_PREFIX_MODERN}{suffix}"
        legacy = f"{_ENV_PREFIX_LEGACY}{suffix}"
        if modern in os.environ and legacy not in os.environ:
            os.environ[legacy] = os.environ[modern]
        elif legacy in os.environ and modern not in os.environ:
            os.environ[modern] = os.environ[legacy]


# Run once at import so early OOTP_/FULL_COUNT_ readers see both prefixes.
apply_env_prefix_aliases()


# --- Section: Settings model ---

class Settings(BaseSettings):
  """All configurable paths and defaults for the baseball simulator."""

  model_config = SettingsConfigDict(
      # Canonical read prefix remains OOTP_ for test/monkeypatch compatibility.
      # FULL_COUNT_* is dual-read via apply_env_prefix_aliases() before load.
      env_prefix="OOTP_",
      env_file=".env",
      env_file_encoding="utf-8",
  )

  app_name: str = "FULL COUNT"
  # Fallback display name when a .sim has no world_meta row yet.
  save_name: str = "Worldwide Federation"
  database_url: str = default_database_url()
  saves_dir: Path = ROOT_DIR / "saves"
  templates_dir: Path = ROOT_DIR / "templates"
  data_dir: Path = ROOT_DIR / "data"
  names_xml_path: Path = ROOT_DIR / "data" / "names.xml"
  geography_xml_path: Path = ROOT_DIR / "data" / "geography.xml"
  fallback_names_xml_path: Path = ROOT_DIR / "names.xml"
  fallback_geography_xml_path: Path = ROOT_DIR / "geography.xml"
  static_dir: Path = ROOT_DIR / "static"
  generated_dir: Path = ROOT_DIR / "static" / "generated"
  frontend_dist_dir: Path = ROOT_DIR / "frontend" / "dist"
  seed_random_seed: int = 112358


# --- Section: Settings accessor ---

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the singleton Settings instance (created on first call, then cached)."""
    apply_env_prefix_aliases()
    return Settings()
