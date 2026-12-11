"""FILE GUIDE
SIM-539 — Soft-match duplicate queue (exact_name / same_size / size_stem).

New assets vs Active/Historical library; hash must differ from exact-dupe path.
Same protect / confirm-delete → trash + Operations gates as SHA-256 flow.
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
def soft_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    game_root = tmp_path / "static" / "logos"
    new_root = tmp_path / "new_library"
    (game_root / "teams").mkdir(parents=True)
    (new_root / "!A").mkdir(parents=True)
    thumbs.mkdir(parents=True)

    def _write_png(path: Path, color, size=(32, 32)):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size, color).save(path)

    # exact_name: same filename, different bytes (Active library vs New)
    active_named = game_root / "teams" / "city_hawks.png"
    new_named = new_root / "!A" / "city_hawks.png"
    _write_png(active_named, (10, 20, 30, 255), size=(32, 32))
    _write_png(new_named, (200, 10, 10, 255), size=(40, 40))

    def _equalize_file_sizes(path_a: Path, path_b: Path) -> None:
        """Pad the shorter file so size_bytes match (soft match uses on-disk length)."""
        a_bytes = path_a.read_bytes()
        b_bytes = path_b.read_bytes()
        if len(a_bytes) < len(b_bytes):
            path_a.write_bytes(a_bytes + b"\x00" * (len(b_bytes) - len(a_bytes)))
        elif len(b_bytes) < len(a_bytes):
            path_b.write_bytes(b_bytes + b"\x00" * (len(a_bytes) - len(b_bytes)))

    # size_stem: same size_bytes + stem after stripping _small / jerseys_
    active_stem = game_root / "teams" / "river_cats.png"
    new_stem = new_root / "!A" / "river_cats_small.png"
    _write_png(active_stem, (1, 2, 3, 255), size=(48, 48))
    _write_png(new_stem, (4, 5, 6, 255), size=(48, 48))
    _equalize_file_sizes(active_stem, new_stem)

    # same_size only: different names/stems, identical byte length, few library at size
    active_size = game_root / "teams" / "alpha_mark.png"
    new_size = new_root / "!A" / "beta_mark.png"
    _write_png(active_size, (7, 8, 9, 255), size=(20, 20))
    _write_png(new_size, (70, 80, 90, 255), size=(20, 20))
    _equalize_file_sizes(active_size, new_size)

    # Exact-hash twin (should NOT appear as soft match)
    twin_a = new_root / "!A" / "exact_twin_a.png"
    twin_b = new_root / "!A" / "exact_twin_b.png"
    _write_png(twin_a, (50, 50, 50, 255), size=(16, 16))
    shutil.copy2(twin_a, twin_b)

    # Unique New with no library collision
    unique = new_root / "!A" / "unique_only.png"
    _write_png(unique, (11, 22, 33, 255), size=(64, 64))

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
        "active_named": active_named,
        "new_named": new_named,
        "active_stem": active_stem,
        "new_stem": new_stem,
        "active_size": active_size,
        "new_size": new_size,
        "twin_a": twin_a,
        "data_dir": data_dir,
    }


def _scan(env, monkeypatch):
    paths = {
        str(env["active_named"].resolve()),
        str(env["active_stem"].resolve()),
        str(env["active_size"].resolve()),
    }
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: paths)
    return scanner.run_scan(include_new_library=True, db_path=env["db_path"])


def _asset_by_filename(env, name: str) -> dict:
    items = service.search_assets(q=name, db_path=env["db_path"])["items"]
    return next(i for i in items if i["filename"] == name)


def test_normalize_stem_strips_variants():
    assert duplicates.normalize_stem("river_cats_small") == "river_cats"
    assert duplicates.normalize_stem("jerseys_river_cats") == "river_cats"
    assert duplicates.normalize_stem("River Cats") == "river_cats"


def test_soft_matches_appear_by_type(soft_env, monkeypatch, client):
    env = soft_env
    _scan(env, monkeypatch)

    listed = client.get("/api/logo-management/duplicates/soft?reviewed=all").json()
    assert listed["total"] >= 3
    assert listed["writes_disk"] is False
    assert listed["auto_deletes"] is False
    types = {item["match_type"] for item in listed["items"]}
    assert "exact_name" in types
    assert "size_stem" in types
    assert "same_size" in types

    # Exact-hash twins must not form a soft group (no library side / same hash).
    for item in listed["items"]:
        detail = client.get(f"/api/logo-management/duplicates/soft/{item['group_id']}").json()
        hashes = {m["content_hash"] for m in detail["members"] if m.get("content_hash")}
        assert len(hashes) >= 2
        assert any(m["status"] == "New" for m in detail["members"])
        assert any(m["status"] in ("Active", "Historical") for m in detail["members"])

    overview = client.get("/api/logo-management/overview").json()
    assert overview["duplicates"]["soft_match_groups"] >= 3
    assert overview["duplicates"]["soft_match_groups_unreviewed"] >= 3


def test_soft_exact_name_group_and_canonical(soft_env, monkeypatch, client):
    env = soft_env
    _scan(env, monkeypatch)

    listed = client.get(
        "/api/logo-management/duplicates/soft?reviewed=all&match_type=exact_name&q=city_hawks"
    ).json()
    assert listed["total"] >= 1
    group_id = listed["items"][0]["group_id"]

    active = _asset_by_filename(env, "city_hawks.png")
    # Prefer the Active copy (may share filename with New — pick Active status)
    items = service.search_assets(q="city_hawks.png", db_path=env["db_path"])["items"]
    active = next(i for i in items if i["status"] == "Active")
    new = next(i for i in items if i["status"] == "New")

    result = client.put(
        f"/api/logo-management/duplicates/soft/{group_id}/canonical",
        json={
            "canonical_asset_id": active["asset_id"],
            "mark_others": "duplicate",
            "note": "keep library",
        },
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["ok"] is True
    assert body["files_deleted"] == 0
    assert body["writes_disk"] is False
    assert body["group"]["reviewed"] is True
    roles = {m["asset_id"]: m["role"] for m in body["group"]["members"]}
    assert roles[active["asset_id"]] == "canonical"
    assert roles[new["asset_id"]] == "duplicate"
    assert env["active_named"].is_file()
    assert env["new_named"].is_file()


def test_soft_cannot_delete_protected(soft_env, monkeypatch, client):
    env = soft_env
    _scan(env, monkeypatch)

    listed = client.get(
        "/api/logo-management/duplicates/soft?reviewed=all&match_type=exact_name&q=city_hawks"
    ).json()
    group_id = listed["items"][0]["group_id"]
    detail = client.get(f"/api/logo-management/duplicates/soft/{group_id}").json()
    active = next(m for m in detail["members"] if m["status"] == "Active")

    blocked = client.post(
        f"/api/logo-management/duplicates/soft/{group_id}/delete",
        json={"asset_ids": [active["asset_id"]], "confirm": True},
    )
    assert blocked.status_code == 400
    assert env["active_named"].is_file()


def test_soft_confirm_delete_new_to_trash(soft_env, monkeypatch, client):
    env = soft_env
    _scan(env, monkeypatch)

    listed = client.get(
        "/api/logo-management/duplicates/soft?reviewed=all&match_type=exact_name&q=city_hawks"
    ).json()
    group_id = listed["items"][0]["group_id"]
    detail = client.get(f"/api/logo-management/duplicates/soft/{group_id}").json()
    active = next(m for m in detail["members"] if m["status"] == "Active")
    new = next(m for m in detail["members"] if m["status"] == "New")

    client.put(
        f"/api/logo-management/duplicates/soft/{group_id}/canonical",
        json={"canonical_asset_id": active["asset_id"], "mark_others": "duplicate"},
    )

    no_confirm = client.post(
        f"/api/logo-management/duplicates/soft/{group_id}/delete",
        json={"asset_ids": [new["asset_id"]], "confirm": False},
    )
    assert no_confirm.status_code == 400

    deleted = client.post(
        f"/api/logo-management/duplicates/soft/{group_id}/delete",
        json={"asset_ids": [new["asset_id"]], "confirm": True, "keep_canonical": True},
    )
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["files_deleted"] == 1
    assert body["writes_disk"] is True
    assert body["operation_id"]
    assert not env["new_named"].is_file()
    assert env["active_named"].is_file()
    trash = Path(body["trash_root"])
    assert trash.is_dir()
    assert any(trash.iterdir())


def test_soft_excluded_skips_active(soft_env, monkeypatch, client):
    env = soft_env
    _scan(env, monkeypatch)

    listed = client.get(
        "/api/logo-management/duplicates/soft?reviewed=all&match_type=size_stem&q=river_cats"
    ).json()
    assert listed["total"] >= 1
    group_id = listed["items"][0]["group_id"]
    detail = client.get(f"/api/logo-management/duplicates/soft/{group_id}").json()
    new = next(m for m in detail["members"] if m["status"] == "New")
    active = next(m for m in detail["members"] if m["status"] == "Active")

    # Canonical = New; Active extra must stay Active when mark_others=excluded
    result = client.put(
        f"/api/logo-management/duplicates/soft/{group_id}/canonical",
        json={"canonical_asset_id": new["asset_id"], "mark_others": "excluded"},
    )
    assert result.status_code == 200
    assert result.json()["protected_warning"] is True
    refreshed_active = service.get_asset(active["asset_id"], db_path=env["db_path"])
    assert refreshed_active["status"] == "Active"
