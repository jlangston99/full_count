"""FILE GUIDE
SIM-398 — Organize Logos human review queue.

Persisted proposals, single/batch approve→ready_to_apply (no disk writes),
collision blocking, manual name/category edits, paginated list.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import categories, classify, config, db, proposals, scanner, service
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
    _write_png(active_png)
    _write_png(new_a, (40, 160, 60, 255))
    _write_png(new_b, (40, 160, 80, 255))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: {str(active_png.resolve())})

    scanner.run_scan(include_new_library=True, db_path=db_path)

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "active_png": active_png,
        "new_a": new_a,
        "new_b": new_b,
        "data_dir": data_dir,
        "thumbs": thumbs,
    }


def _asset_by_name(db_path: Path, name: str) -> dict:
    conn = db.connect(db_path)
    row = conn.execute(
        "SELECT * FROM assets WHERE current_filename = ?", (name,)
    ).fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def test_approve_sets_ready_to_apply_without_disk_mutation(logo_mgmt_env):
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    path_before = asset["current_path"]
    status_before = asset["status"]
    mtime_before = Path(path_before).stat().st_mtime

    cats = categories.list_categories(db_path=env["db_path"])["items"]
    cat_id = cats[0]["category_id"]

    prop = proposals.upsert_proposal(
        asset_id=asset["asset_id"],
        proposed_filename="clean_mark.png",
        proposed_category_ids=[cat_id],
        source="rule",
        db_path=env["db_path"],
    )
    assert prop["status"] == "pending"
    assert prop["writes_disk"] is False

    decided = proposals.decide_proposal(
        prop["proposal_id"], action="approve", db_path=env["db_path"]
    )
    assert decided["ok"] is True
    assert decided["status"] == "ready_to_apply"
    assert decided["writes_disk"] is False
    assert decided["asset_unchanged"]["path"] == path_before
    assert decided["asset_unchanged"]["status"] == status_before
    assert decided["asset_unchanged"]["filename"] == env["new_a"].name

    assert Path(path_before).is_file()
    assert Path(path_before).stat().st_mtime == mtime_before
    assert not (Path(path_before).parent / "clean_mark.png").exists()

    refreshed = proposals.get_proposal(prop["proposal_id"], db_path=env["db_path"])
    assert refreshed["status"] == "ready_to_apply"
    assert refreshed["proposed_category_ids"] == [cat_id]


def test_batch_approve_blocks_unresolved_collisions(logo_mgmt_env):
    env = logo_mgmt_env
    a = _asset_by_name(env["db_path"], env["new_a"].name)
    b = _asset_by_name(env["db_path"], env["new_b"].name)

    p1 = proposals.upsert_proposal(
        asset_id=a["asset_id"],
        proposed_filename="same_name.png",
        source="manual",
        db_path=env["db_path"],
    )
    p2 = proposals.upsert_proposal(
        asset_id=b["asset_id"],
        proposed_filename="same_name.png",
        source="manual",
        db_path=env["db_path"],
    )
    assert p1["collision"] or p2["collision"]

    batch = proposals.batch_decide(
        proposal_ids=[p1["proposal_id"], p2["proposal_id"]],
        action="approve",
        db_path=env["db_path"],
    )
    assert batch["fully_approved"] is False
    assert batch["blocked_collisions"] == 2
    assert batch["approved"] == 0
    assert batch["writes_disk"] is False

    # Resolve one name — that row can approve; the other still collides with assets/proposals until edited.
    proposals.update_proposal(
        p1["proposal_id"],
        proposed_filename="unique_alpha.png",
        db_path=env["db_path"],
    )
    proposals.update_proposal(
        p2["proposal_id"],
        proposed_filename="unique_beta.png",
        db_path=env["db_path"],
    )
    batch2 = proposals.batch_decide(
        proposal_ids=[p1["proposal_id"], p2["proposal_id"]],
        action="approve",
        db_path=env["db_path"],
    )
    assert batch2["fully_approved"] is True
    assert batch2["approved"] == 2


def test_manual_edit_and_reject_defer_persist(logo_mgmt_env):
    env = logo_mgmt_env
    asset = _asset_by_name(env["db_path"], env["new_a"].name)
    cats = categories.list_categories(db_path=env["db_path"])["items"]
    prop = proposals.upsert_proposal(
        asset_id=asset["asset_id"],
        proposed_filename="draft.png",
        proposed_category_ids=[],
        db_path=env["db_path"],
    )
    edited = proposals.update_proposal(
        prop["proposal_id"],
        proposed_filename="edited_name.png",
        proposed_category_ids=[cats[0]["category_id"], cats[1]["category_id"]],
        reviewer_note="looks good after rename",
        db_path=env["db_path"],
    )
    assert edited["proposed_filename"] == "edited_name.png"
    assert len(edited["proposed_category_ids"]) == 2
    assert edited["reviewer_note"] == "looks good after rename"

    rejected = proposals.decide_proposal(
        prop["proposal_id"], action="reject", reviewer_note="nope", db_path=env["db_path"]
    )
    assert rejected["status"] == "rejected"

    # Re-seed / force edit returns to pending for re-review.
    revived = proposals.update_proposal(
        prop["proposal_id"],
        proposed_filename="again.png",
        db_path=env["db_path"],
    )
    assert revived["status"] == "pending"
    deferred = proposals.decide_proposal(
        prop["proposal_id"], action="defer", db_path=env["db_path"]
    )
    assert deferred["status"] == "deferred"


def test_list_proposals_paginated_and_overview_counts(logo_mgmt_env):
    env = logo_mgmt_env
    a = _asset_by_name(env["db_path"], env["new_a"].name)
    b = _asset_by_name(env["db_path"], env["new_b"].name)
    proposals.upsert_proposal(
        asset_id=a["asset_id"], proposed_filename="one.png", db_path=env["db_path"]
    )
    proposals.upsert_proposal(
        asset_id=b["asset_id"], proposed_filename="two.png", uncertain=True, db_path=env["db_path"]
    )
    page = proposals.list_proposals(
        status="pending_review", limit=1, offset=0, db_path=env["db_path"]
    )
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["writes_disk"] is False
    assert "protection" in page["messages"]

    overview = service.get_overview(db_path=env["db_path"])
    assert overview["pending_review"] == 2
    assert overview["ready_to_apply"] == 0
    organize = next(s for s in overview["sections"] if s["id"] == "organize")
    assert organize["ready"] is True


def test_api_organize_flow(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    monkeypatch.setattr(config, "DATA_DIR", env["data_dir"])
    monkeypatch.setattr(config, "THUMB_DIR", env["thumbs"])
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr(config, "game_logos_dir", lambda: env["game_root"])

    seed = client.post(
        "/api/logo-management/proposals/seed",
        json={"repository": "new", "asset_status": "New", "limit": 50},
    )
    assert seed.status_code == 200
    body = seed.json()
    assert body["writes_disk"] is False
    assert body["created"] + body["refreshed"] >= 2

    listed = client.get(
        "/api/logo-management/proposals",
        params={"status": "pending_review", "limit": 10},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert items
    assert items[0]["asset"]["has_thumbnail"] in (True, False)
    assert "current_filename" in items[0]
    assert "proposed_filename" in items[0]

    pid = items[0]["proposal_id"]
    patched = client.patch(
        f"/api/logo-management/proposals/{pid}",
        json={"proposed_filename": "manual_review_name.png", "reviewer_note": "ok"},
    )
    assert patched.status_code == 200
    assert patched.json()["proposed_filename"] == "manual_review_name.png"

    decided = client.post(
        f"/api/logo-management/proposals/{pid}/decide",
        json={"action": "approve"},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "ready_to_apply"
    assert decided.json()["writes_disk"] is False

    # File on disk unchanged
    assert env["new_a"].is_file()
    assert env["new_b"].is_file()
    assert not (env["new_a"].parent / "manual_review_name.png").exists()

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    assert overview.json()["ready_to_apply"] >= 1
