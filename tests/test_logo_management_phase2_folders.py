"""FILE GUIDE
SIM-395 Phase 2 — Folder Manager + multi-category memberships.

Covers category CRUD/merge/reparent, many-to-many memberships without
duplicating asset IDs, Browse category filter, and guarantees that category
edits never change Active/Historical status. Metadata only — no disk moves.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import categories, classify, config, db, scanner, service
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
    historical_png = game_root / "teams" / "old_city_bears_small.png"
    new_png = new_root / "!A" / "unsorted_mark.png"
    _write_png(active_png)
    _write_png(historical_png, (200, 40, 40, 255))
    _write_png(new_png, (40, 160, 60, 255))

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
        "new_png": new_png,
        "data_dir": data_dir,
    }


def _scan(env, monkeypatch):
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def test_default_categories_seeded(logo_mgmt_env):
    env = logo_mgmt_env
    listed = categories.list_categories(db_path=env["db_path"])
    assert listed["total"] >= 8
    families = {f["id"] for f in listed["families"]}
    assert families == {"location", "letter", "object"}
    names = {item["name"] for item in listed["items"]}
    assert "Animals" in names
    assert "Mammals" in names
    mammals = next(i for i in listed["items"] if i["name"] == "Mammals")
    animals = next(i for i in listed["items"] if i["name"] == "Animals")
    assert mammals["parent_id"] == animals["category_id"]


def test_multi_membership_without_duplicating_asset(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    asset = service.search_assets(q="unsorted", db_path=env["db_path"])["items"][0]
    status_before = asset["status"]
    asset_id = asset["asset_id"]

    letter = categories.create_category(
        name="A", family="letter", db_path=env["db_path"]
    )
    letter_b = categories.create_category(
        name="B", family="letter", db_path=env["db_path"]
    )
    bears = categories.create_category(
        name="Bears",
        family="object",
        parent_id=next(
            c["category_id"]
            for c in categories.list_categories(family="object", db_path=env["db_path"])["items"]
            if c["name"] == "Mammals"
        ),
        db_path=env["db_path"],
    )

    result = categories.assign_memberships(
        asset_ids=[asset_id],
        category_ids=[letter["category_id"], letter_b["category_id"], bears["category_id"]],
        db_path=env["db_path"],
    )
    assert result["added"] == 3
    assert result["assets_deleted"] == 0
    assert result["status_changed"] is False

    memberships = categories.get_asset_memberships(asset_id, db_path=env["db_path"])
    # Folder Manager seed may also tag the on-disk !A folder — keep assigned three.
    member_ids = {m["category_id"] for m in memberships["memberships"]}
    assert letter["category_id"] in member_ids
    assert letter_b["category_id"] in member_ids
    assert bears["category_id"] in member_ids
    assert memberships["count"] >= 3
    assert memberships["status"] == status_before
    assert "letter" in memberships["overlaps_by_family"]
    assert len(memberships["overlaps_by_family"]["letter"]) >= 2

    # Same asset ID — only one row in assets table
    conn = db.connect(env["db_path"])
    count = conn.execute(
        "SELECT COUNT(*) AS c FROM assets WHERE asset_id = ?", (asset_id,)
    ).fetchone()["c"]
    status_after = conn.execute(
        "SELECT status FROM assets WHERE asset_id = ?", (asset_id,)
    ).fetchone()["status"]
    conn.close()
    assert count == 1
    assert status_after == status_before


def test_merge_preview_and_execute_preserves_assets(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    assets = service.search_assets(db_path=env["db_path"])["items"]
    a1, a2 = assets[0]["asset_id"], assets[1]["asset_id"]

    source = categories.create_category(name="MergeSrc", family="object", db_path=env["db_path"])
    target = categories.create_category(name="MergeTgt", family="object", db_path=env["db_path"])
    categories.assign_memberships(
        asset_ids=[a1, a2],
        category_ids=[source["category_id"]],
        db_path=env["db_path"],
    )
    categories.assign_memberships(
        asset_ids=[a1],
        category_ids=[target["category_id"]],
        db_path=env["db_path"],
    )

    preview = categories.preview_merge(
        source["category_id"], target["category_id"], db_path=env["db_path"]
    )
    assert preview["source_membership_count"] == 2
    assert preview["overlap_count"] == 1
    assert preview["memberships_to_move"] == 1

    merged = categories.merge_categories(
        source["category_id"], target["category_id"], db_path=env["db_path"]
    )
    assert merged["assets_deleted"] == 0
    assert merged["memberships_moved"] == 1
    assert merged["memberships_dropped_as_overlap"] == 1
    assert categories.get_category(source["category_id"], db_path=env["db_path"]) is None

    target_assets = categories.list_category_assets(
        target["category_id"], db_path=env["db_path"]
    )
    assert target_assets["total"] == 2
    # Asset rows still present
    assert service.get_asset(a1, db_path=env["db_path"]) is not None
    assert service.get_asset(a2, db_path=env["db_path"]) is not None


def test_category_filter_uses_index(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    asset = service.search_assets(q="hawks", db_path=env["db_path"])["items"][0]
    cat = categories.create_category(name="HawksTag", family="object", db_path=env["db_path"])
    categories.assign_memberships(
        asset_ids=[asset["asset_id"]],
        category_ids=[cat["category_id"]],
        db_path=env["db_path"],
    )

    filtered = service.search_assets(category_id=cat["category_id"], db_path=env["db_path"])
    assert filtered["total"] == 1
    assert filtered["items"][0]["asset_id"] == asset["asset_id"]
    assert any(c["name"] == "HawksTag" for c in filtered["items"][0]["categories"])

    empty = service.search_assets(
        category_id=cat["category_id"], status="New", db_path=env["db_path"]
    )
    assert empty["total"] == 0


def test_protected_status_unchanged_by_category_ops(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    active_path = str(env["active_png"].resolve())
    monkeypatch.setattr(
        classify,
        "collect_active_logo_paths",
        lambda session=None: {active_path},
    )
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    active = service.search_assets(status="Active", db_path=env["db_path"])["items"][0]
    hist = service.search_assets(status="Historical", db_path=env["db_path"])["items"][0]

    cat = categories.create_category(name="ProtectedTag", family="location", db_path=env["db_path"])
    categories.set_asset_memberships(
        active["asset_id"], [cat["category_id"]], db_path=env["db_path"]
    )
    categories.set_asset_memberships(
        hist["asset_id"], [cat["category_id"]], db_path=env["db_path"]
    )

    assert service.get_asset(active["asset_id"], db_path=env["db_path"])["status"] == "Active"
    assert service.get_asset(hist["asset_id"], db_path=env["db_path"])["status"] == "Historical"

    categories.remove_memberships(
        asset_ids=[active["asset_id"], hist["asset_id"]],
        category_ids=[cat["category_id"]],
        db_path=env["db_path"],
    )
    assert service.get_asset(active["asset_id"], db_path=env["db_path"])["status"] == "Active"
    assert service.get_asset(hist["asset_id"], db_path=env["db_path"])["status"] == "Historical"


def test_api_folder_manager_endpoints(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    for mod in (
        "backend.logo_management.service.config",
        "backend.logo_management.db.config",
        "backend.logo_management.scanner.config",
        "backend.logo_management.categories",
    ):
        pass
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.service.config.THUMB_DIR", env["data_dir"] / "thumbs")
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.db.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.scanner.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.scanner.config.DATA_DIR", env["data_dir"])
    monkeypatch.setattr("backend.logo_management.scanner.config.THUMB_DIR", env["data_dir"] / "thumbs")
    monkeypatch.setattr("backend.logo_management.scanner.config.NEW_LIBRARY_ROOT", env["new_root"])
    monkeypatch.setattr(
        "backend.logo_management.scanner.config.game_logos_dir",
        lambda: env["game_root"],
    )

    scanner.run_scan(include_new_library=True, db_path=env["db_path"])

    overview = client.get("/api/logo-management/overview")
    assert overview.status_code == 200
    assert any(
        s["id"] == "folders" and s["ready"] for s in overview.json()["sections"]
    )

    cats = client.get("/api/logo-management/categories")
    assert cats.status_code == 200
    assert cats.json()["total"] >= 8

    created = client.post(
        "/api/logo-management/categories",
        json={"name": "API Cats", "family": "object"},
    )
    assert created.status_code == 200
    cat_id = created.json()["category_id"]

    asset_id = client.get(
        "/api/logo-management/assets", params={"q": "unsorted"}
    ).json()["items"][0]["asset_id"]

    assigned = client.post(
        "/api/logo-management/memberships/assign",
        json={"asset_ids": [asset_id], "category_ids": [cat_id]},
    )
    assert assigned.status_code == 200
    assert assigned.json()["added"] == 1

    filtered = client.get(
        "/api/logo-management/assets", params={"category_id": cat_id}
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1

    members = client.get(f"/api/logo-management/assets/{asset_id}/memberships")
    assert members.status_code == 200
    member_ids = {m["category_id"] for m in members.json()["memberships"]}
    assert cat_id in member_ids
    # Seed-from-library may also attach the on-disk !A folder membership.
    assert members.json()["count"] >= 1

    other = client.post(
        "/api/logo-management/categories",
        json={"name": "API Dogs", "family": "object"},
    ).json()
    preview = client.post(
        "/api/logo-management/categories/merge/preview",
        json={"source_id": cat_id, "target_id": other["category_id"]},
    )
    assert preview.status_code == 200
    assert preview.json()["memberships_to_move"] == 1

    merged = client.post(
        "/api/logo-management/categories/merge",
        json={"source_id": cat_id, "target_id": other["category_id"]},
    )
    assert merged.status_code == 200
    assert merged.json()["assets_deleted"] == 0

    # Asset still New after category churn
    detail = client.get(f"/api/logo-management/assets/{asset_id}")
    assert detail.json()["status"] == "New"
