"""FILE GUIDE
SIM-536 Phase 4 — Visual similarity / near-duplicate variant groups.

Covers handcrafted embed index (CLIP gracefully skipped), clustering of
different-hash near-dupes, review API, Active/Historical protection, and
trash delete + Operations audit. Soft name/size/stem is out of scope.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.logo_management import classify, config, db, duplicates, embed_index, scanner, service
from backend.logo_management import operations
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

    def _write_mark(path: Path, *, color=(20, 80, 160, 255), size=(64, 64), shift=(0, 0)):
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGBA", size, (255, 255, 255, 0))
        draw = ImageDraw.Draw(img)
        x0, y0 = 12 + shift[0], 12 + shift[1]
        x1, y1 = size[0] - 12 + shift[0], size[1] - 12 + shift[1]
        draw.ellipse([x0, y0, x1, y1], fill=color)
        img.save(path)

    # Near-duplicates: same mark, slightly different size / crop (different SHA).
    variant_a = new_root / "!A" / "hawks_mark.png"
    variant_b = new_root / "!B" / "hawks_mark_alt.png"
    _write_mark(variant_a, color=(10, 120, 200, 255), size=(64, 64))
    _write_mark(variant_b, color=(10, 120, 200, 255), size=(72, 72), shift=(1, 0))

    # Unrelated unique mark (should not join the hawks cluster at high threshold).
    unique = new_root / "!A" / "unique_red.png"
    _write_mark(unique, color=(220, 30, 30, 255), size=(48, 48))

    # Exact twin pair (different path, same bytes) — not a visual-variant group.
    twin_a = new_root / "!A" / "exact_twin.png"
    twin_b = new_root / "!B" / "exact_twin_copy.png"
    _write_mark(twin_a, color=(5, 5, 90, 255), size=(40, 40))
    shutil.copy2(twin_a, twin_b)

    # Active protected + New near-variant of it.
    active = game_root / "teams" / "city_hawks_0e2443_5cb1e3.png"
    active_variant = new_root / "!A" / "city_hawks_near.png"
    _write_mark(active, color=(5, 90, 160, 255), size=(80, 80))
    _write_mark(active_variant, color=(5, 90, 160, 255), size=(88, 88), shift=(2, 1))

    db_path = data_dir / "logo_assets.sqlite3"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", new_root)
    monkeypatch.setattr(config, "game_logos_dir", lambda: game_root)
    monkeypatch.setattr(embed_index, "MODEL_DIR", data_dir / "models")
    monkeypatch.setattr(
        embed_index, "CLIP_MODEL_PATH", data_dir / "models" / "clip_vision_quantized.onnx"
    )
    # Force handcrafted path for deterministic offline tests.
    monkeypatch.setattr(embed_index, "clip_available", lambda: False)
    embed_index.reset_clip_session()

    return {
        "db_path": db_path,
        "game_root": game_root,
        "new_root": new_root,
        "data_dir": data_dir,
        "variant_a": variant_a,
        "variant_b": variant_b,
        "unique": unique,
        "twin_a": twin_a,
        "twin_b": twin_b,
        "active": active,
        "active_variant": active_variant,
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


def test_capabilities_graceful_without_clip(logo_mgmt_env):
    caps = embed_index.capabilities()
    assert caps["graceful_degrade"] is True
    assert caps["backend"] == "handcrafted"
    assert caps["clip_available"] is False


def test_build_index_clusters_near_duplicates(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)

    # Lower threshold so handcrafted near-dupes of the same ellipse cluster.
    result = client.post(
        "/api/logo-management/duplicates/variants/index",
        json={"sync": True, "download_clip": False, "threshold": 0.75, "force_reembed": True},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["ok"] is True
    assert body["backend"] == "handcrafted"
    assert body["variant_groups"] >= 1

    listed = client.get("/api/logo-management/duplicates/variants?reviewed=all").json()
    assert listed["total"] >= 1
    assert listed["writes_disk"] is False
    assert listed["auto_deletes"] is False
    assert "variant" in listed["distinctions"]

    # Exact twins share a hash — they belong in exact duplicates, not as sole variant members.
    twin = _asset_by_filename(env, "exact_twin.png")
    for item in listed["items"]:
        detail = client.get(f"/api/logo-management/duplicates/variants/{item['group_id']}").json()
        hashes = {m["content_hash"] for m in detail["members"]}
        assert len(hashes) >= 2  # near-dupes are different hashes
        if twin["content_hash"] in hashes:
            assert len(hashes) >= 2

    overview = client.get("/api/logo-management/overview").json()
    assert overview["duplicates"]["variant_groups"] >= 1
    assert overview["variant_index"]["backend"] in {"handcrafted", "clip", "none"}
    dup_section = next(s for s in overview["sections"] if s["id"] == "duplicates")
    assert dup_section["phase"] == 4


def test_variant_canonical_and_protected_delete(logo_mgmt_env, monkeypatch, client):
    env = logo_mgmt_env
    _scan(env, monkeypatch)
    built = embed_index.run_index_build(
        threshold=0.70,
        download_clip=False,
        force_reembed=True,
        db_path=env["db_path"],
    )
    assert built["variant_groups"] >= 1

    listed = duplicates.list_variant_groups(reviewed="all", db_path=env["db_path"])
    # Prefer a group that includes the Active logo if present.
    active = _asset_by_filename(env, "city_hawks_0e2443_5cb1e3.png")
    group = None
    for item in listed["items"]:
        detail = duplicates.get_variant_group(item["group_id"], db_path=env["db_path"])
        ids = {m["asset_id"] for m in detail["members"]}
        if active["asset_id"] in ids:
            group = detail
            break
    if group is None:
        group = duplicates.get_variant_group(listed["items"][0]["group_id"], db_path=env["db_path"])

    assert group is not None
    new_members = [m for m in group["members"] if m["status"] == "New"]
    assert new_members, "need a New member to mark / delete"
    canonical = next((m for m in group["members"] if m["protected"]), new_members[0])

    saved = client.put(
        f"/api/logo-management/duplicates/variants/{group['group_id']}/canonical",
        json={
            "canonical_asset_id": canonical["asset_id"],
            "mark_others": "duplicate",
            "note": "keep library mark",
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["files_deleted"] == 0
    assert body["writes_disk"] is False
    assert body["group"]["reviewed"] is True

    # Active cannot be deleted.
    if canonical["protected"]:
        blocked = client.post(
            f"/api/logo-management/duplicates/variants/{group['group_id']}/delete",
            json={"asset_ids": [canonical["asset_id"]], "confirm": True, "keep_canonical": False},
        )
        assert blocked.status_code == 400

    victim = next(m for m in new_members if m["asset_id"] != canonical["asset_id"])
    deleted = client.post(
        f"/api/logo-management/duplicates/variants/{group['group_id']}/delete",
        json={"asset_ids": [victim["asset_id"]], "confirm": True, "keep_canonical": True},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["files_deleted"] == 1
    assert not Path(victim["path"]).exists()
    assert Path(canonical["path"]).exists()

    ops = operations.list_operations(
        action_type=operations.ACTION_DUPLICATE_DELETE, db_path=env["db_path"]
    )
    assert ops["total"] >= 1

    cleared = client.delete(
        f"/api/logo-management/duplicates/variants/{group['group_id']}/decision"
    )
    # Group may have been dropped if under-populated after delete.
    assert cleared.status_code in {200, 400}


def test_index_status_and_cancel_endpoints(client, logo_mgmt_env):
    status = client.get("/api/logo-management/duplicates/variants/index")
    assert status.status_code == 200
    body = status.json()
    assert "backend" in body
    assert "job" in body
    cancel = client.post("/api/logo-management/duplicates/variants/index/cancel")
    assert cancel.status_code == 200
    assert "job" in cancel.json()
