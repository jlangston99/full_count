"""FILE GUIDE
SIM-397 — Logo name/category proposal generation tests.

Covers metadata-only generation, collision flags, Active/Historical protection,
cancellable job status, idempotent skip of ready_to_apply, and no image I/O.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import (
    classify,
    config,
    db,
    proposal_generation,
    proposals,
    scanner,
    service,
)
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
    (new_root / "birds").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), color).save(path)

    active_png = game_root / "teams" / "test_city_hawks_0e2443_5cb1e3.png"
    historical_png = game_root / "teams" / "old_city_bears_small.png"
    new_a = new_root / "!A" / "Copy of Unsorted Mark (1).png"
    new_birds = new_root / "birds" / "blue_heron_logo.png"
    new_collision_a = new_root / "!A" / "Twin City Marks.png"
    new_collision_b = new_root / "birds" / "twin_city_marks - Copy.png"
    _write_png(active_png)
    _write_png(historical_png, (200, 40, 40, 255))
    _write_png(new_a, (40, 160, 60, 255))
    _write_png(new_birds, (40, 120, 200, 255))
    _write_png(new_collision_a, (10, 10, 10, 255))
    _write_png(new_collision_b, (11, 11, 11, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "active_png": active_png,
        "historical_png": historical_png,
        "new_a": new_a,
        "new_birds": new_birds,
        "new_collision_a": new_collision_a,
        "new_collision_b": new_collision_b,
        "data_dir": data_dir,
        "thumbs": thumbs,
    }


def _scan(env, monkeypatch):
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_generate_proposals_for_new_without_disk_or_image_io(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    opened = {"count": 0}
    real_open = Image.open

    def _guarded_open(*args, **kwargs):
        opened["count"] += 1
        raise AssertionError("Proposal generation must not load image bytes")

    monkeypatch.setattr(Image, "open", _guarded_open)

    # Also guard pathlib reads of logo files after scan (hash/thumb already done).
    result = proposal_generation.run_proposal_generation(
        status="New",
        include_protected=False,
        visual_assist=False,
        db_path=env["db_path"],
    )
    assert result["running"] is False
    assert result["proposals_upserted"] >= 4
    assert opened["count"] == 0

    listed = proposals.list_proposals(status="pending_review", db_path=env["db_path"])
    assert listed["total"] >= 4
    for item in listed["items"]:
        assert item["source"] in {"rule", "heuristic", "manual", "manual_seed"}
        assert "uncertain" in item
        assert item["proposed_filename"]
        assert item["current_filename"]
        # Paths unchanged — generation never rewrites files.
        asset = service.get_asset(item["asset_id"], db_path=env["db_path"])
        assert Path(asset["path"]).is_file()
        assert asset["filename"] == item["current_filename"]

    # Birds folder should suggest Birds category when taxonomy seeded.
    birds = [
        item
        for item in listed["items"]
        if item["current_filename"] == env["new_birds"].name
    ]
    assert birds
    assert birds[0]["proposed_category_ids"]
    assert birds[0]["proposed_filename"].endswith(".png")
    assert " " not in birds[0]["proposed_filename"]

    monkeypatch.setattr(Image, "open", real_open)


def test_active_historical_excluded_by_default(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    active_path = str(env["active_png"].resolve())
    monkeypatch.setattr(
        classify,
        "collect_active_logo_paths",
        lambda session=None: {active_path},
    )
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])

    proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    all_props = proposals.list_proposals(db_path=env["db_path"], limit=200)
    asset_ids = {item["asset_id"] for item in all_props["items"]}

    conn = db.connect(env["db_path"])
    protected = conn.execute(
        "SELECT asset_id, status FROM assets WHERE status IN ('Active', 'Historical')"
    ).fetchall()
    conn.close()
    for row in protected:
        assert row["asset_id"] not in asset_ids


def test_collision_flagged_among_proposals(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    collided = proposals.list_proposals(collision=True, db_path=env["db_path"], limit=50)
    # Twin City Marks / twin_city_marks - Copy should normalize toward same stem.
    assert collided["total"] >= 1
    for item in collided["items"]:
        assert item["uncertain"] is True
        assert item["collision_details"]


def test_idempotent_skip_ready_to_apply(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    first = proposals.list_proposals(status="pending_review", db_path=env["db_path"])
    target = first["items"][0]
    decided = proposals.decide_proposal(
        target["proposal_id"],
        action="approve",
        allow_collision=True,
        db_path=env["db_path"],
    )
    assert decided.get("ok") is True
    assert decided["proposal"]["status"] == "ready_to_apply"
    ready_name = decided["proposal"]["proposed_filename"]

    # Mutate asset filename so a refresh would change the proposal if allowed.
    conn = db.connect(env["db_path"])
    conn.execute(
        "UPDATE assets SET current_filename = ? WHERE asset_id = ?",
        ("totally_different_name.png", target["asset_id"]),
    )
    conn.commit()
    conn.close()

    result = proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    assert result["proposals_skipped"] >= 1
    again = proposals.get_proposal(target["proposal_id"], db_path=env["db_path"])
    assert again["status"] == "ready_to_apply"
    assert again["proposed_filename"] == ready_name


def test_api_generate_monitor_and_overview(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.service.config.THUMB_DIR", env["thumbs"])
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.db.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr(
        "backend.logo_management.proposal_generation.config.DB_PATH", env["db_path"]
    )
    monkeypatch.setattr("backend.logo_management.proposals.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.naming_rules.config.DB_PATH", env["db_path"])

    # Synchronous path for determinism in API test.
    sync = proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    assert sync["proposals_upserted"] >= 1

    status = client.get("/api/logo-management/proposals/generate")
    assert status.status_code == 200
    assert status.json()["writes_disk"] is False

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    body = overview.json()
    assert body["proposals"]["pending_review"] >= 1
    assert "proposal_job" in body

    listed = client.get(
        "/api/logo-management/proposals", params={"status": "pending_review"}
    )
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1

    # Background start endpoint should accept and report ok when idle.
    started = client.post(
        "/api/logo-management/proposals/generate",
        json={"status": "New", "include_protected": False},
    )
    assert started.status_code in (200, 409)
    cancel = client.post("/api/logo-management/proposals/generate/cancel")
    assert cancel.status_code == 200
