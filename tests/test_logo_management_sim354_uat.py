"""FILE GUIDE
SIM-354 UAT rebuild — duplicate delete, ops history for scan/proposals,
library-tree category seed, convert-to-png, incremental scan messaging.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import (
    categories,
    classify,
    config,
    convert_png,
    db,
    duplicates,
    operations,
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
    (new_root / "mammal bears").mkdir(parents=True)
    (new_root / "!! LOCATION").mkdir(parents=True)
    (new_root / "! jerseys").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255), size=(32, 32)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size, color).save(path)

    twin_a = new_root / "!A" / "same_mark.png"
    twin_b = new_root / "mammal bears" / "same_mark_copy.png"
    _write_png(twin_a, (10, 120, 200, 255))
    shutil.copy2(twin_a, twin_b)

    jpg = new_root / "!A" / "photo.jpg"
    Image.new("RGB", (24, 24), (200, 40, 40)).save(jpg, "JPEG")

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
        "twin_a": twin_a,
        "twin_b": twin_b,
        "jpg": jpg,
        "data_dir": data_dir,
    }


def _scan(env, monkeypatch):
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_scan_and_proposals_write_operations(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    scan_state = _scan(env, monkeypatch)
    assert scan_state.get("incremental") is True
    ops = operations.list_operations(db_path=env["db_path"])
    scan_ops = [o for o in ops["items"] if o["action_type"] == operations.ACTION_SCAN]
    assert scan_ops, "scan should create an operations row"
    assert scan_ops[0]["status"] == operations.OP_COMPLETED
    assert scan_ops[0]["meta"].get("incremental") is True

    proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    ops2 = operations.list_operations(db_path=env["db_path"])
    prop_ops = [o for o in ops2["items"] if o["action_type"] == operations.ACTION_PROPOSAL_GENERATE]
    assert prop_ops
    overview = service.get_overview(db_path=env["db_path"])
    assert overview["recent_operations"]
    assert overview["scan_incremental"] is True


def test_seed_categories_from_library_tree(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    # Nested animal folder + stale (root) tag — UAT shrimp case.
    shrimp_dir = env["new_root"] / "shrimp"
    shrimp_dir.mkdir(parents=True)
    shrimp_png = shrimp_dir / "gulfport_shrimpers.png"
    Image.new("RGBA", (20, 20), (240, 80, 40, 255)).save(shrimp_png)

    result = categories.seed_categories_from_library_tree(db_path=env["db_path"])
    assert result["ok"] is True
    assert result["inserted"] >= 3
    names = {c["name"] for c in categories.list_categories(db_path=env["db_path"])["items"]}
    assert "!A" in names or any(n.upper() == "!A" for n in names)
    assert "mammal bears" in names
    assert "!! LOCATION" in names
    assert "shrimp" in names
    # Excluded uniform folders stay out.
    assert "! jerseys" not in names
    again = categories.seed_categories_from_library_tree(db_path=env["db_path"])
    assert again["already_seeded"] is True

    # After scan, seed must assign on-disk folder files into those categories.
    _scan(env, monkeypatch)

    # Simulate stale inventory: path is under shrimp/ but folder_tag stayed "(root)".
    conn = db.connect(env["db_path"])
    try:
        conn.execute(
            """
            UPDATE assets
            SET folder_tag = '(root)'
            WHERE current_path LIKE ?
            """,
            (f"%{shrimp_png.name}",),
        )
        conn.commit()
    finally:
        conn.close()

    synced = categories.seed_categories_from_library_tree(db_path=env["db_path"])
    assert synced["ok"] is True
    assert synced["memberships_added"] >= 3
    assert synced["assets_matched"] >= 3
    assert synced.get("folder_tags_repaired", 0) >= 1
    listed = categories.list_categories(db_path=env["db_path"])["items"]
    by_name = {c["name"].lower(): c for c in listed}
    letter = by_name.get("!a")
    bears = by_name.get("mammal bears")
    shrimp = by_name.get("shrimp")
    assert letter is not None and letter["membership_count"] >= 1
    assert bears is not None and bears["membership_count"] >= 1
    assert shrimp is not None and shrimp["membership_count"] >= 1
    # Idempotent: second sync adds nothing new.
    again_sync = categories.seed_categories_from_library_tree(db_path=env["db_path"])
    assert again_sync["memberships_added"] == 0
    assert again_sync["memberships_skipped"] >= 3


def test_proposed_categories_from_stale_folder_tag(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    shrimp_dir = env["new_root"] / "shrimp"
    shrimp_dir.mkdir(parents=True)
    shrimp_png = shrimp_dir / "biloxi_shrimpers.png"
    Image.new("RGBA", (18, 18), (30, 140, 90, 255)).save(shrimp_png)

    categories.seed_categories_from_library_tree(db_path=env["db_path"])
    _scan(env, monkeypatch)

    conn = db.connect(env["db_path"])
    try:
        row = conn.execute(
            "SELECT asset_id FROM assets WHERE current_filename = ?",
            (shrimp_png.name,),
        ).fetchone()
        assert row
        conn.execute(
            "UPDATE assets SET folder_tag = '(root)' WHERE asset_id = ?",
            (row["asset_id"],),
        )
        conn.commit()
        asset_id = row["asset_id"]
    finally:
        conn.close()

    proposal_generation.run_proposal_generation(
        status="New", include_protected=False, db_path=env["db_path"]
    )
    proposal = proposals.get_proposal_for_asset(asset_id, db_path=env["db_path"])
    assert proposal is not None
    assert proposal["proposed_category_ids"], "path-based folder should propose shrimp"

    # Seed sync also backfills empty proposed categories.
    conn = db.connect(env["db_path"])
    try:
        conn.execute(
            "UPDATE proposals SET proposed_category_ids = '[]' WHERE asset_id = ?",
            (asset_id,),
        )
        conn.commit()
    finally:
        conn.close()
    backfill = categories.seed_categories_from_library_tree(db_path=env["db_path"])
    assert backfill.get("proposals_backfilled", 0) >= 1


def test_delete_duplicate_assets_moves_to_trash(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    groups = duplicates.list_duplicate_groups(db_path=env["db_path"])
    assert groups["total"] >= 1
    group = groups["items"][0]
    detail = duplicates.get_duplicate_group(group["content_hash"], db_path=env["db_path"])
    assert detail
    # Keep first as canonical conceptually; delete second non-protected.
    keep = detail["members"][0]
    victim = detail["members"][1]
    result = duplicates.delete_duplicate_assets(
        group["content_hash"],
        asset_ids=[victim["asset_id"]],
        confirm=True,
        keep_canonical=False,
        db_path=env["db_path"],
    )
    assert result["files_deleted"] == 1
    assert not Path(victim["path"]).exists()
    trash = Path(result["trash_root"])
    assert trash.is_dir()
    assert any(trash.iterdir())
    assert Path(keep["path"]).exists()
    ops = operations.list_operations(action_type=operations.ACTION_DUPLICATE_DELETE, db_path=env["db_path"])
    assert ops["total"] >= 1


def test_convert_png_writes_operation(logo_mgmt_env):
    env = logo_mgmt_env
    result = convert_png.convert_paths([str(env["jpg"])], db_path=env["db_path"])
    assert result["converted"] == 1
    out = Path(result["items_converted"][0]["output_path"])
    assert out.exists() and out.suffix.lower() == ".png"
    ops = operations.list_operations(action_type=operations.ACTION_CONVERT_PNG, db_path=env["db_path"])
    assert ops["total"] >= 1


def test_convert_png_auto_chunks_large_batches(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    batch_dir = env["new_root"] / "zzz toBePNGed"
    batch_dir.mkdir(parents=True)
    # Force tiny chunks so we don't create hundreds of real files.
    monkeypatch.setattr(convert_png, "CONVERT_CHUNK_SIZE", 3)
    for i in range(7):
        Image.new("RGB", (12, 12), (10 + i, 40, 80)).save(batch_dir / f"shot_{i}.jpg", "JPEG")

    result = convert_png.convert_paths([str(batch_dir)], db_path=env["db_path"])
    assert result["converted"] == 7
    assert result["chunks"] == 3
    assert result["files_total"] == 7
    assert len(result["operation_ids"]) == 3
    ops = operations.list_operations(action_type=operations.ACTION_CONVERT_PNG, db_path=env["db_path"])
    assert ops["total"] >= 3


def test_api_duplicate_delete_and_seed(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(config, "DATA_DIR", env["data_dir"])
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])
    monkeypatch.setattr(config, "THUMB_DIR", env["data_dir"] / "thumbs")
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr(config, "game_logos_dir", lambda: env["game_root"])
    _scan(env, monkeypatch)

    seed = client.post("/api/logo-management/categories/seed-from-library", json={"force": True})
    assert seed.status_code == 200
    assert seed.json()["ok"] is True

    groups = client.get("/api/logo-management/duplicates?reviewed=all").json()
    assert groups["total"] >= 1
    digest = groups["items"][0]["content_hash"]
    detail = client.get(f"/api/logo-management/duplicates/{digest}").json()
    victim = detail["members"][1]["asset_id"]
    deleted = client.post(
        f"/api/logo-management/duplicates/{digest}/delete",
        json={"asset_ids": [victim], "confirm": True, "keep_canonical": False},
    )
    assert deleted.status_code == 200
    assert deleted.json()["files_deleted"] == 1

    caps = client.get("/api/logo-management/convert-png")
    assert caps.status_code == 200
    assert "rembg_available" in caps.json()
