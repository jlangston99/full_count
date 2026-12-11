"""FILE GUIDE
SIM-405 Phase 3 — Exact duplicate detection and review (no auto-delete).

Covers hash-group indexing, Duplicates API, canonical persistence, Excluded
metadata for non-protected extras, Active/Historical protection, and clear
separation from filename collisions. Never deletes files.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import classify, config, db, duplicates, scanner, service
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
    (new_root / "!B").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color=(20, 80, 160, 255), size=(32, 32)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size, color).save(path)

    # Identical bytes in two New paths (exact duplicate group).
    twin_a = new_root / "!A" / "same_mark.png"
    twin_b = new_root / "!B" / "same_mark_copy.png"
    _write_png(twin_a, (10, 120, 200, 255))
    shutil.copy2(twin_a, twin_b)

    # Unique New asset (not a duplicate).
    unique = new_root / "!A" / "unique_mark.png"
    _write_png(unique, (200, 40, 40, 255))

    # Active + New sharing identical bytes (protected extra).
    active = game_root / "teams" / "city_hawks_0e2443_5cb1e3.png"
    active_twin = new_root / "!A" / "city_hawks_dup.png"
    _write_png(active, (5, 5, 90, 255))
    shutil.copy2(active, active_twin)

    # Filename collision: same name, different content (NOT an exact duplicate).
    collision_a = new_root / "!A" / "shared_name.png"
    collision_b = new_root / "!B" / "shared_name.png"
    _write_png(collision_a, (1, 2, 3, 255), size=(16, 16))
    _write_png(collision_b, (4, 5, 6, 255), size=(24, 24))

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
        "unique": unique,
        "active": active,
        "active_twin": active_twin,
        "collision_a": collision_a,
        "collision_b": collision_b,
        "data_dir": data_dir,
    }


def _scan(env, monkeypatch, *, active_paths: set[str] | None = None):
    paths = active_paths if active_paths is not None else {str(env["active"].resolve())}
    monkeypatch.setattr(
        classify,
        "collect_active_logo_paths",
        lambda session=None: paths,
    )
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def _asset_by_filename(env, name: str) -> dict:
    items = service.search_assets(q=name, db_path=env["db_path"])["items"]
    return next(i for i in items if i["filename"] == name)


def test_exact_hash_groups_and_overview_counts(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    counts = duplicates.duplicate_counts(db_path=env["db_path"])
    # twin_a/twin_b + active/active_twin = 2 exact groups
    assert counts["duplicate_groups"] == 2
    assert counts["duplicate_extras"] == 2
    assert counts["duplicate_groups_unreviewed"] == 2
    assert counts["filename_collision_groups"] >= 1

    overview = client.get("/api/logo-management/overview").json()
    assert overview["duplicate_groups"] == 2
    assert overview["duplicates"]["duplicate_groups"] == 2
    assert overview["filename_collision_groups"] >= 1
    dup_section = next(s for s in overview["sections"] if s["id"] == "duplicates")
    assert dup_section["ready"] is True

    listed = client.get("/api/logo-management/duplicates?reviewed=all").json()
    assert listed["total"] == 2
    assert listed["writes_disk"] is False
    assert listed["auto_deletes"] is False
    assert "exact_duplicate" in listed["distinctions"]
    assert "filename_collision" in listed["distinctions"]
    hashes = {item["content_hash"] for item in listed["items"]}
    assert len(hashes) == 2


def test_filename_collision_not_listed_as_exact_duplicate(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    a = _asset_by_filename(env, "shared_name.png")
    # There are two shared_name.png with different hashes — neither alone forms an exact group.
    listed = client.get("/api/logo-management/duplicates?q=shared_name").json()
    for item in listed["items"]:
        detail = client.get(f"/api/logo-management/duplicates/{item['content_hash']}").json()
        names = {m["filename"] for m in detail["members"]}
        # If this hash somehow matched, members must still be byte-identical — collision pair is not.
        if "shared_name.png" in names:
            assert len({m["content_hash"] for m in detail["members"]}) == 1
            assert len(detail["members"]) >= 2

    # Direct: collision assets have distinct hashes, so no group for either alone.
    assert a["content_hash"]
    missing = client.get(f"/api/logo-management/duplicates/{a['content_hash']}")
    # May 404 if unique hash, or 200 only if another file shares that hash (not collision partner).
    if missing.status_code == 200:
        members = missing.json()["members"]
        assert all(m["content_hash"] == a["content_hash"] for m in members)


def test_set_canonical_persists_without_deleting_files(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch, active_paths=set())

    twin_a = _asset_by_filename(env, "same_mark.png")
    twin_b = _asset_by_filename(env, "same_mark_copy.png")
    assert twin_a["content_hash"] == twin_b["content_hash"]
    digest = twin_a["content_hash"]

    before_paths = {env["twin_a"].is_file(), env["twin_b"].is_file()}
    assert before_paths == {True}

    result = client.put(
        f"/api/logo-management/duplicates/{digest}/canonical",
        json={
            "canonical_asset_id": twin_a["asset_id"],
            "mark_others": "duplicate",
            "note": "keep A copy",
        },
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["ok"] is True
    assert body["files_deleted"] == 0
    assert body["writes_disk"] is False
    assert body["group"]["canonical_asset_id"] == twin_a["asset_id"]
    assert body["group"]["reviewed"] is True

    roles = {m["asset_id"]: m["role"] for m in body["group"]["members"]}
    assert roles[twin_a["asset_id"]] == "canonical"
    assert roles[twin_b["asset_id"]] == "duplicate"

    assert env["twin_a"].is_file()
    assert env["twin_b"].is_file()

    overview = service.get_overview(db_path=env["db_path"])
    assert overview["duplicates"]["duplicate_groups_reviewed"] == 1
    assert overview["duplicates"]["duplicate_groups_unreviewed"] == 1


def test_excluded_mark_skips_protected_active_historical(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    active = _asset_by_filename(env, "city_hawks_0e2443_5cb1e3.png")
    twin = _asset_by_filename(env, "city_hawks_dup.png")
    assert active["status"] == "Active"
    assert twin["status"] == "New"
    digest = active["content_hash"]

    # Canonical = New twin; Active is an "extra" that must stay Active.
    result = client.put(
        f"/api/logo-management/duplicates/{digest}/canonical",
        json={
            "canonical_asset_id": twin["asset_id"],
            "mark_others": "excluded",
        },
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["files_deleted"] == 0
    assert body["protected_warning"] is True
    assert active["asset_id"] in body["protected_extras"]

    refreshed_active = service.get_asset(active["asset_id"], db_path=env["db_path"])
    refreshed_twin = service.get_asset(twin["asset_id"], db_path=env["db_path"])
    assert refreshed_active["status"] == "Active"
    assert refreshed_twin["status"] == "New"  # canonical itself not excluded
    assert env["active"].is_file()
    assert env["active_twin"].is_file()

    # Reverse: Active canonical, mark New as excluded → New becomes Excluded.
    result2 = client.put(
        f"/api/logo-management/duplicates/{digest}/canonical",
        json={
            "canonical_asset_id": active["asset_id"],
            "mark_others": "excluded",
        },
    )
    assert result2.status_code == 200
    refreshed_twin = service.get_asset(twin["asset_id"], db_path=env["db_path"])
    refreshed_active = service.get_asset(active["asset_id"], db_path=env["db_path"])
    assert refreshed_active["status"] == "Active"
    assert refreshed_twin["status"] == "Excluded"
    assert env["active_twin"].is_file()


def test_clear_decision_and_invalid_canonical(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch, active_paths=set())
    twin_a = _asset_by_filename(env, "same_mark.png")
    unique = _asset_by_filename(env, "unique_mark.png")
    digest = twin_a["content_hash"]

    bad = client.put(
        f"/api/logo-management/duplicates/{digest}/canonical",
        json={"canonical_asset_id": unique["asset_id"], "mark_others": "duplicate"},
    )
    assert bad.status_code == 400

    ok = client.put(
        f"/api/logo-management/duplicates/{digest}/canonical",
        json={"canonical_asset_id": twin_a["asset_id"]},
    )
    assert ok.status_code == 200

    cleared = client.delete(f"/api/logo-management/duplicates/{digest}/decision")
    assert cleared.status_code == 200
    assert cleared.json()["group"]["reviewed"] is False
    assert cleared.json()["files_deleted"] == 0
    assert env["twin_a"].is_file()


def test_scan_does_not_delete_duplicates(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    paths = [env["twin_a"], env["twin_b"], env["active"], env["active_twin"]]
    for path in paths:
        assert path.is_file()

    twin_a = _asset_by_filename(env, "same_mark.png")
    duplicates.set_canonical(
        twin_a["content_hash"],
        canonical_asset_id=twin_a["asset_id"],
        mark_others="excluded",
        db_path=env["db_path"],
    )
    _scan(env, monkeypatch)
    for path in paths:
        assert path.is_file()

    # DB still has both twin rows.
    conn = db.connect(env["db_path"])
    try:
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM assets WHERE content_hash = ?",
            (twin_a["content_hash"],),
        ).fetchone()["c"]
        assert count >= 2
    finally:
        conn.close()
