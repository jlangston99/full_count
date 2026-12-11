"""FILE GUIDE
SIM-396 Phase 2 — Naming Rules config + live filename preview tests.

Covers docs/logos.md-aligned defaults, persistence/reset, preview (no disk
writes), refuse-to-invent identity, and collision awareness against the index.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import classify, config, naming_rules, scanner, service
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def logo_mgmt_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), color).save(path)

    active_png = game_root / "teams" / "sydney_blue_sox_0e2443_5cb1e3.png"
    messy_png = new_root / "!A" / "Copy of Tokyo Shoguns logo (1).png"
    _write_png(active_png)
    _write_png(messy_png, (40, 160, 60, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(naming_rules.config, "DATA_DIR", data_dir)
    monkeypatch.setattr(naming_rules.config, "DB_PATH", db_path)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "active_png": active_png,
        "messy_png": messy_png,
        "data_dir": data_dir,
    }


def _patch_api_paths(monkeypatch, env):
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.db.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.naming_rules.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.naming_rules.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.scanner.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.scanner.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.scanner.config.THUMB_DIR", env["data_dir"] / "thumbs")
    monkeypatch.setattr("backend.logo_management.scanner.config.NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr(
        "backend.logo_management.scanner.config.game_logos_dir",
        lambda: env["game_root"],
    )


def test_defaults_match_logos_md_conventions(logo_mgmt_env):
    rules = naming_rules.default_rules()
    assert rules["separator"] == "_"
    assert rules["case_policy"] == "lowercase"
    assert rules["lowercase_hex"] is True
    assert rules["invent_identity"] is False
    assert rules["variant_map"]["wm"] == "wordmark"
    assert rules["variant_map"]["tb"] == "throwback"
    assert rules["variant_map"]["secondary"] == "alt"


def test_preview_strips_copy_markers_and_normalizes(logo_mgmt_env):
    env = logo_mgmt_env
    result = naming_rules.build_proposed_filename(
        filename="Copy of Sydney Blue Sox (1).png",
        rules=naming_rules.default_rules(),
    )
    assert result["proposed_filename"] == "sydney_blue_sox.png"
    assert result["extension"] == ".png"
    assert "writes_disk" not in result or result.get("writes_disk") is not True

    preview = naming_rules.preview_filename(
        filename="tokyo_shoguns_WM.png",
        db_path=env["db_path"],
    )
    assert preview["ok"] is True
    assert preview["writes_disk"] is False
    assert preview["preview"]["proposed_filename"] == "tokyo_shoguns_wordmark.png"
    assert preview["preview"]["variant"] == "wordmark"


def test_preview_keeps_hex_on_main_and_skips_on_variant(logo_mgmt_env):
    main = naming_rules.build_proposed_filename(
        filename="Sydney_Blue_Sox_0E2443_5CB1E3.png",
    )
    assert main["proposed_filename"] == "sydney_blue_sox_0e2443_5cb1e3.png"
    assert main["colors"] == ["0e2443", "5cb1e3"]

    variant = naming_rules.build_proposed_filename(
        filename="sydney_blue_sox_0e2443_5cb1e3_small.png",
    )
    assert variant["proposed_filename"] == "sydney_blue_sox_small.png"
    assert variant["variant"] == "small"
    assert variant["colors"] == []


def test_refuses_to_invent_identity(logo_mgmt_env):
    result = naming_rules.build_proposed_filename(
        filename="unsorted_mark.png",
        tokens={"location": "Sydney"},  # nickname missing — do not invent
    )
    assert "unsorted_mark" in result["proposed_filename"] or result["proposed_stem"] == "unsorted_mark"
    assert any("will not invent" in w or "Incomplete identity" in w for w in result["warnings"])
    # Must not invent a nickname like hawks/sox.
    assert "hawks" not in result["proposed_filename"]
    assert "sox" not in result["proposed_filename"]


def test_rules_persist_and_reset(logo_mgmt_env):
    env = logo_mgmt_env
    defaults = naming_rules.load_rules(env["db_path"])
    assert defaults["case_policy"] == "lowercase"

    saved = naming_rules.save_rules({**defaults, "case_policy": "preserve"}, db_path=env["db_path"])
    assert saved["case_policy"] == "preserve"
    assert naming_rules.load_rules(env["db_path"])["case_policy"] == "preserve"

    reset = naming_rules.reset_rules(env["db_path"])
    assert reset["case_policy"] == "lowercase"


def test_collision_detection_against_index(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])

    preview = naming_rules.preview_filename(
        filename="other_name.png",
        tokens={"location": "sydney", "nickname": "blue_sox"},
        colors=["0e2443", "5cb1e3"],
        db_path=env["db_path"],
    )
    assert preview["ok"] is True
    assert preview["preview"]["proposed_filename"] == "sydney_blue_sox_0e2443_5cb1e3.png"
    assert preview["collision"] is True
    assert any(
        row["filename"] == env["active_png"].name for row in preview["collisions"]
    )


def test_preview_does_not_rename_files(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    before = env["messy_png"].read_bytes()
    before_name = env["messy_png"].name
    naming_rules.preview_filename(
        filename=before_name,
        db_path=env["db_path"],
    )
    assert env["messy_png"].is_file()
    assert env["messy_png"].name == before_name
    assert env["messy_png"].read_bytes() == before


def test_api_naming_rules_and_preview(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _patch_api_paths(monkeypatch, env)
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    naming_section = next(s for s in overview.json()["sections"] if s["id"] == "naming")
    assert naming_section["ready"] is True

    got = client.get("/api/logo-management/naming-rules")
    assert got.status_code == 200
    body = got.json()
    assert body["rules"]["separator"] == "_"
    assert body["is_default"] is True

    updated = client.put(
        "/api/logo-management/naming-rules",
        json={"rules": {**body["rules"], "case_policy": "title"}},
    )
    assert updated.status_code == 200
    assert updated.json()["rules"]["case_policy"] == "title"
    assert updated.json()["is_default"] is False

    preview = client.post(
        "/api/logo-management/naming-rules/preview",
        json={
            "filename": "Copy of London Rippers (2).png",
            "rules": updated.json()["rules"],
        },
    )
    assert preview.status_code == 200
    payload = preview.json()
    assert payload["writes_disk"] is False
    assert payload["preview"]["proposed_filename"] == "London_Rippers.png"

    reset = client.post("/api/logo-management/naming-rules/reset")
    assert reset.status_code == 200
    assert reset.json()["rules"]["case_policy"] == "lowercase"
    assert reset.json()["is_default"] is True

    # Confirm messy file on disk unchanged after API preview.
    assert env["messy_png"].is_file()
    assert env["messy_png"].name.startswith("Copy of")


def test_service_preview_wiring(logo_mgmt_env):
    env = logo_mgmt_env
    result = service.preview_naming(
        filename="canada_can_small.png",
        db_path=env["db_path"],
    )
    assert result["preview"]["proposed_filename"] == "canada_can_small.png"
    assert result["preview"]["variant"] == "small"
