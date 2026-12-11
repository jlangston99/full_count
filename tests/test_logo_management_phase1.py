"""FILE GUIDE
SIM-354 Phase 1 — Logo Management foundation tests.

Covers metadata DB + stable IDs, read-only scanner, Active/Historical vs New
classification, search, and API wiring. Scans use a temporary library so the
real OneDrive archive is never required.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import classify, config, db, scanner, service
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def logo_mgmt_env(tmp_path, monkeypatch):
    """Isolated game logos + new library + metadata DB for Phase 1 tests."""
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


def test_scan_assigns_stable_ids_and_statuses(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    active_path = str(env["active_png"].resolve())
    monkeypatch.setattr(
        classify,
        "collect_active_logo_paths",
        lambda session=None: {active_path},
    )

    result = scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    assert result["running"] is False
    assert result["files_seen"] >= 3

    overview = service.get_overview(db_path=env["db_path"])
    assert overview["total_assets"] == 3
    assert overview["by_status"].get("Active") == 1
    assert overview["by_status"].get("Historical") == 1
    assert overview["by_status"].get("New") == 1

    conn = db.connect(env["db_path"])
    rows = {
        row["current_filename"]: dict(row)
        for row in conn.execute("SELECT * FROM assets").fetchall()
    }
    conn.close()

    active = rows[env["active_png"].name]
    historical = rows[env["historical_png"].name]
    new_asset = rows[env["new_png"].name]
    assert active["status"] == "Active"
    assert historical["status"] == "Historical"
    assert new_asset["status"] == "New"
    assert active["asset_id"] != historical["asset_id"]
    assert active["content_hash"]
    assert (config.THUMB_DIR / f"{active['content_hash']}.png").is_file()

    # Re-scan must keep the same asset IDs and never demote Active → New.
    first_ids = {name: row["asset_id"] for name, row in rows.items()}
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    conn = db.connect(env["db_path"])
    rows2 = {
        row["current_filename"]: dict(row)
        for row in conn.execute("SELECT * FROM assets").fetchall()
    }
    conn.close()
    for name, asset_id in first_ids.items():
        assert rows2[name]["asset_id"] == asset_id
    assert rows2[env["active_png"].name]["status"] == "Active"
    assert rows2[env["historical_png"].name]["status"] == "Historical"
    assert rows2[env["new_png"].name]["status"] == "New"


def test_search_uses_metadata_index(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])

    found = service.search_assets(q="hawks", db_path=env["db_path"])
    assert found["total"] == 1
    assert found["items"][0]["filename"] == env["active_png"].name

    historical = service.search_assets(status="Historical", db_path=env["db_path"])
    assert historical["total"] == 2  # both game files are Historical when none active
    new_only = service.search_assets(status="New", repository="new", db_path=env["db_path"])
    assert new_only["total"] == 1


def test_protected_status_not_demoted_to_new(logo_mgmt_env):
    env = logo_mgmt_env
    conn = db.connect(env["db_path"])
    conn.execute(
        """
        INSERT INTO assets (
            asset_id, repository, current_path, current_filename, extension,
            original_path, original_filename, content_hash, size_bytes, mtime,
            status, folder_tag, indexed_at, updated_at
        ) VALUES (?, 'new', ?, 'keep_me.png', '.png', ?, 'keep_me.png', 'abc', 10, 1.0,
                  'Active', '!A', 't', 't')
        """,
        ("asset-protected", str(env["new_png"]), str(env["new_png"])),
    )
    conn.commit()
    counts = classify.classify_assets(conn, active_paths=set())
    row = conn.execute(
        "SELECT status FROM assets WHERE asset_id = 'asset-protected'"
    ).fetchone()
    conn.close()
    assert row["status"] == "Active"
    assert counts["unchanged_protected"] >= 1


def test_api_overview_and_assets(client, logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    # Point service module paths used by the live API to the temp env.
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
    body = overview.json()
    assert body["total_assets"] == 3
    assert any(section["id"] == "browse" and section["ready"] for section in body["sections"])

    assets = client.get("/api/logo-management/assets", params={"q": "unsorted"})
    assert assets.status_code == 200
    payload = assets.json()
    assert payload["total"] == 1
    asset_id = payload["items"][0]["asset_id"]

    detail = client.get(f"/api/logo-management/assets/{asset_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "New"

    thumb = client.get(f"/api/logo-management/assets/{asset_id}/thumbnail")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/")


def test_scan_does_not_require_loading_all_bytes_for_unchanged(logo_mgmt_env, monkeypatch):
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())
    scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    second = scanner.run_scan(include_new_library=True, db_path=env["db_path"])
    assert second["files_skipped"] >= 3
    assert second["files_upserted"] == 0


def test_thumbnail_preserves_png_transparency(logo_mgmt_env, monkeypatch):
    """SIM-385 UAT: alpha cut-outs must survive thumbnail generation (PNG, not JPEG)."""
    env = logo_mgmt_env
    monkeypatch.setattr(classify, "collect_active_logo_paths", lambda session=None: set())

    transparent = env["game_root"] / "teams" / "cutout_mark.png"
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    for x in range(16, 48):
        for y in range(16, 48):
            img.putpixel((x, y), (220, 40, 40, 255))
    img.save(transparent)

    # Deliberately poison the cache with an opaque RGB-as-PNG thumb to prove repair.
    content_hash = scanner._sha256(transparent)
    bad_thumb = config.THUMB_DIR / f"{content_hash}.png"
    Image.new("RGB", (32, 32), (0, 0, 0)).save(bad_thumb, format="PNG")
    assert Image.open(bad_thumb).mode == "RGB"

    scanner.run_scan(include_new_library=False, db_path=env["db_path"])

    assert bad_thumb.is_file()
    repaired = Image.open(bad_thumb)
    assert repaired.mode == "RGBA"
    assert repaired.getchannel("A").getextrema()[0] == 0
    # Corner stays transparent — no baked black/white matte.
    assert repaired.getpixel((0, 0))[3] == 0

    conn = db.connect(env["db_path"])
    row = conn.execute(
        "SELECT has_alpha, content_hash FROM assets WHERE current_filename = ?",
        (transparent.name,),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["has_alpha"] == 1

    # API must serve image/png (JPEG would drop alpha).
    monkeypatch.setattr("backend.logo_management.service.config.DB_PATH", env["db_path"])
    monkeypatch.setattr("backend.logo_management.service.config.THUMB_DIR", config.THUMB_DIR)
    monkeypatch.setattr("backend.logo_management.db.config.DB_PATH", env["db_path"])
    asset = service.search_assets(q="cutout_mark", db_path=env["db_path"])["items"][0]
    client = TestClient(app)
    response = client.get(f"/api/logo-management/assets/{asset['asset_id']}/thumbnail")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    served = Image.open(BytesIO(response.content))
    assert served.mode == "RGBA"
    assert served.getchannel("A").getextrema()[0] == 0
