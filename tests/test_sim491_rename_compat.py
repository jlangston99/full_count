"""SIM-491 — Full Count package/DB/env rename keeps legacy paths readable."""

from __future__ import annotations

import os

import pytest

from backend.config import (
    apply_env_prefix_aliases,
    default_database_url,
    get_settings,
)


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_default_database_url_prefers_modern_then_legacy(tmp_path, monkeypatch):
    import backend.config as config

    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    modern = tmp_path / config.DEFAULT_DB_FILENAME
    legacy = tmp_path / config.LEGACY_DB_FILENAME

    assert default_database_url().endswith(config.DEFAULT_DB_FILENAME)

    legacy.write_bytes(b"legacy")
    assert default_database_url().endswith(config.LEGACY_DB_FILENAME)

    modern.write_bytes(b"modern")
    assert default_database_url().endswith(config.DEFAULT_DB_FILENAME)


def test_full_count_env_aliases_into_ootp_when_legacy_unset(monkeypatch):
    monkeypatch.delenv("OOTP_SIM_SYNC", raising=False)
    monkeypatch.setenv("FULL_COUNT_SIM_SYNC", "1")
    apply_env_prefix_aliases()
    assert os.environ.get("OOTP_SIM_SYNC") == "1"


def test_ootp_env_aliases_into_full_count_when_modern_unset(monkeypatch):
    monkeypatch.delenv("FULL_COUNT_SEED_PROFILE", raising=False)
    monkeypatch.setenv("OOTP_SEED_PROFILE", "commissioner")
    apply_env_prefix_aliases()
    assert os.environ.get("FULL_COUNT_SEED_PROFILE") == "commissioner"


def test_settings_honor_full_count_database_url_via_alias(monkeypatch, tmp_path):
    db_path = tmp_path / "alias.sqlite3"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.delenv("OOTP_DATABASE_URL", raising=False)
    monkeypatch.setenv("FULL_COUNT_DATABASE_URL", url)
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.database_url == url
