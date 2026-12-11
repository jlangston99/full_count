"""FILE GUIDE
SIM-404 — Safe batch rename/move apply with collision detection.

Consumes ready_to_apply proposals (SIM-398), dry-run preview, collision gate
(no silent overwrite), Active/Historical protection, FS+metadata apply,
operation history rows for SIM-406.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import (
    apply,
    categories,
    classify,
    config,
    db,
    operations,
    proposals,
    scanner,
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
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), color).save(path)

    active_png = game_root / "teams" / "test_city_hawks_0e2443_5cb1e3.png"
    new_a = new_root / "!A" / "unsorted_mark.png"
    new_b = new_root / "!A" / "Copy of unsorted mark (1).png"
    new_c = new_root / "!A" / "third_mark.png"
    _write_png(active_png)
    _write_png(new_a, (40, 160, 60, 255))
    _write_png(new_b, (40, 160, 80, 255))
    _write_png(new_c, (40, 160, 100, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(
        classify, "collect_active_logo_paths", lambda session=None: {str(active_png.resolve())}
    )

    scanner.run_scan(include_new_library=True, db_path=db_path)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "active_png": active_png,
        "new_a": new_a,
        "new_b": new_b,
        "new_c": new_c,
        "data_dir": data_dir,
    }


def _asset_by_name(db_path: Path, name: str) -> dict:
    conn = db.connect(db_path)
    row = conn.execute(
        "SELECT * FROM assets WHERE current_filename = ?", (name,)
    ).fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def _approve(db_path: Path, asset_id: str, filename: str, cat_ids: list[str] | None = None) -> dict:
    prop = proposals.upsert_proposal(
        asset_id=asset_id,
        proposed_filename=filename,
        proposed_category_ids=cat_ids or [],
        source="rule",
        db_path=db_path,
    )
    decided = proposals.decide_proposal(
        prop["proposal_id"], action="approve", allow_collision=True, db_path=db_path
    )
    assert decided["ok"] is True
    return decided["proposal"] if "proposal" in decided else proposals.get_proposal(
        prop["proposal_id"], db_path=db_path
    )


def _wait_job(timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = apply.get_apply_job_state()
        if not state.get("running"):
            return state
        time.sleep(0.05)
    return apply.get_apply_job_state()


def test_preview_then_apply_renames_and_updates_metadata(logo_mgmt_env):
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    cats = categories.list_categories(db_path=env["db_path"])["items"]
    cat_id = cats[0]["category_id"]
    prop = _approve(env["db_path"], asset["asset_id"], "clean_mark.png", [cat_id])

    preview = apply.preview_apply(
        proposal_ids=[prop["proposal_id"]], db_path=env["db_path"]
    )
    assert preview["writes_disk"] is False
    assert preview["applyable"] == 1
    assert preview["blocked_collisions"] == 0
    assert preview["can_apply"] is True

    result = apply.run_apply_job(
        proposal_ids=[prop["proposal_id"]],
        confirm_large=True,
        db_path=env["db_path"],
    )
    assert result["ok"] is True
    assert result["applied"] == 1
    assert result["writes_disk"] is True

    new_path = env["new_a"].parent / "clean_mark.png"
    assert new_path.is_file()
    assert not env["new_a"].exists()

    refreshed = _asset_by_name(env["db_path"], "clean_mark.png")
    assert refreshed["asset_id"] == asset["asset_id"]
    assert refreshed["current_path"] == str(new_path)
    assert refreshed["status"] == "Organized"

    done = proposals.get_proposal(prop["proposal_id"], db_path=env["db_path"])
    assert done["status"] == "applied"

    op = operations.get_operation(result["operation_id"], db_path=env["db_path"])
    assert op is not None
    assert op["action_type"] == operations.ACTION_ORGANIZE_APPLY
    assert op["status"] == operations.OP_COMPLETED
    items = op.get("items") or []
    assert len(items) >= 1
    assert items[0]["before_filename"] == env["new_a"].name
    assert items[0]["after_filename"] == "clean_mark.png"
    assert items[0]["status"] == "applied"


def test_collision_blocks_conflicting_item_no_overwrite(logo_mgmt_env):
    env = logo_mgmt_env
    a = _asset_by_name(env["db_path"], env["new_a"].name)
    b = _asset_by_name(env["db_path"], env["new_b"].name)
    # Both target the same new name in the same folder.
    pa = _approve(env["db_path"], a["asset_id"], "shared_name.png")
    pb = _approve(env["db_path"], b["asset_id"], "shared_name.png")

    preview = apply.preview_apply(
        proposal_ids=[pa["proposal_id"], pb["proposal_id"]],
        db_path=env["db_path"],
    )
    # Mutual ready_to_apply / intra-batch clash — conflicting rows blocked, no silent suffix.
    assert preview["blocked_collisions"] >= 1
    assert preview["applyable"] == 0
    assert preview["can_apply"] is False

    with pytest.raises(apply.ApplyError, match="Nothing applyable"):
        apply.run_apply_job(
            proposal_ids=[pa["proposal_id"], pb["proposal_id"]],
            confirm_large=True,
            db_path=env["db_path"],
        )
    assert env["new_a"].is_file()
    assert env["new_b"].is_file()
    assert not (env["new_a"].parent / "shared_name.png").exists()

    # Occupied target on disk also blocks — never overwrite.
    occupied = env["new_a"].parent / "taken.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(occupied)
    c = _asset_by_name(env["db_path"], env["new_c"].name)
    pc = _approve(env["db_path"], c["asset_id"], "taken.png")
    preview2 = apply.preview_apply(proposal_ids=[pc["proposal_id"]], db_path=env["db_path"])
    assert preview2["applyable"] == 0
    assert preview2["blocked_collisions"] == 1
    assert occupied.is_file()
    assert env["new_c"].is_file()


def test_active_historical_protected_from_apply(logo_mgmt_env):
    env = logo_mgmt_env
    active = _asset_by_name(env["db_path"], env["active_png"].name)
    assert active["status"] == "Active"
    path_before = active["current_path"]
    mtime_before = Path(path_before).stat().st_mtime

    prop = proposals.upsert_proposal(
        asset_id=active["asset_id"],
        proposed_filename="should_not_apply.png",
        proposed_category_ids=[],
        source="manual",
        db_path=env["db_path"],
        force=True,
    )
    decided = proposals.decide_proposal(
        prop["proposal_id"], action="approve", allow_collision=True, db_path=env["db_path"]
    )
    assert decided["ok"] is True

    preview = apply.preview_apply(
        proposal_ids=[prop["proposal_id"]], db_path=env["db_path"]
    )
    assert preview["applyable"] == 0
    assert preview["skipped"] >= 1
    assert preview["protected"] >= 1

    with pytest.raises(apply.ApplyError):
        apply.run_apply_job(
            proposal_ids=[prop["proposal_id"]],
            confirm_large=True,
            db_path=env["db_path"],
        )

    assert Path(path_before).is_file()
    assert Path(path_before).stat().st_mtime == mtime_before
    assert not (Path(path_before).parent / "should_not_apply.png").exists()
    still = _asset_by_name(env["db_path"], env["active_png"].name)
    assert still["status"] == "Active"
    assert still["current_path"] == path_before


def test_large_batch_requires_confirm(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(apply, "LARGE_BATCH_THRESHOLD", 1)
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    prop = _approve(env["db_path"], asset["asset_id"], "needs_confirm.png")

    preview = apply.preview_apply(
        proposal_ids=[prop["proposal_id"]], db_path=env["db_path"]
    )
    assert preview["requires_large_confirm"] is True

    started = apply.start_apply_background(
        proposal_ids=[prop["proposal_id"]],
        confirm_large=False,
        db_path=env["db_path"],
    )
    assert started["ok"] is False
    assert started.get("requires_large_confirm") is True

    started_ok = apply.start_apply_background(
        proposal_ids=[prop["proposal_id"]],
        confirm_large=True,
        db_path=env["db_path"],
    )
    assert started_ok["ok"] is True
    state = _wait_job()
    assert state.get("running") is False
    assert (env["new_a"].parent / "needs_confirm.png").is_file()


def test_api_preview_and_apply(client, logo_mgmt_env):
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_b"].name)
    prop = _approve(env["db_path"], asset["asset_id"], "api_applied.png")

    preview = client.post(
        "/api/logo-management/apply/preview",
        json={"proposal_ids": [prop["proposal_id"]]},
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["applyable"] == 1
    assert body["writes_disk"] is False

    start = client.post(
        "/api/logo-management/apply",
        json={"proposal_ids": [prop["proposal_id"]], "confirm_large": True},
    )
    assert start.status_code == 200
    assert start.json()["ok"] is True
    _wait_job()

    status = client.get("/api/logo-management/apply")
    assert status.status_code == 200
    assert status.json()["job"]["running"] is False

    assert (env["new_b"].parent / "api_applied.png").is_file()
    done = proposals.get_proposal(prop["proposal_id"], db_path=env["db_path"])
    assert done["status"] == "applied"
