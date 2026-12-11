"""SIM-541 — Overview staging badges + Settings config (library root / convert defaults)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.logo_management import config, db, proposals, service
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def settings_env(tmp_path, monkeypatch):
    data_dir = tmp_path / ".logo_management"
    thumbs = data_dir / "thumbs"
    data_dir.mkdir()
    thumbs.mkdir()
    library = tmp_path / "logos"
    queue = library / "zzz toBePNGed"
    queue.mkdir(parents=True)
    db_path = data_dir / "logo_assets.sqlite3"

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "THUMB_DIR", thumbs)
    monkeypatch.setattr(config, "NEW_LIBRARY_ROOT", library)
    monkeypatch.setattr(config, "DEFAULT_NEW_LIBRARY", library)
    monkeypatch.setattr(config, "env_new_library_root", lambda: library)
    monkeypatch.setattr(config, "game_logos_dir", lambda: tmp_path / "static" / "logos")

    return {
        "db_path": db_path,
        "library": library,
        "queue": queue,
        "data_dir": data_dir,
        "tmp_path": tmp_path,
    }


def _write_jpg(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (24, 24), (40, 90, 160)).save(path, format="JPEG")


def test_settings_persist_library_root_and_convert_defaults(settings_env, client, monkeypatch):
    env = settings_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])

    got = client.get("/api/logo-management/settings").json()
    assert got["ok"] is True
    assert Path(got["settings"]["new_library_root"]) == env["library"]
    assert got["settings"]["convert"]["remove_background"] is False
    assert got["settings"]["convert"]["delete_original"] is False

    new_root = env["tmp_path"] / "alt_library"
    new_root.mkdir()
    watch = new_root / "convert_inbox"
    watch.mkdir()

    saved = client.put(
        "/api/logo-management/settings",
        json={
            "new_library_root": str(new_root),
            "convert": {
                "remove_background": True,
                "delete_original": False,
                "default_watch_path": str(watch),
                "default_output_dir": "",
            },
        },
    ).json()
    assert saved["ok"] is True
    assert Path(saved["settings"]["new_library_root"]) == new_root
    assert saved["settings"]["source"] == "saved"
    assert saved["settings"]["convert"]["remove_background"] is True
    assert Path(saved["settings"]["convert"]["default_watch_path"]) == watch
    assert Path(config.NEW_LIBRARY_ROOT) == new_root

    reloaded = config.load_settings(env["db_path"])
    assert Path(reloaded["new_library_root"]) == new_root
    assert reloaded["convert"]["remove_background"] is True

    reset = client.post("/api/logo-management/settings/reset").json()
    assert reset["ok"] is True
    assert reset["settings"]["source"] == "env"
    assert Path(reset["settings"]["new_library_root"]) == env["library"]
    assert reset["settings"]["convert"]["remove_background"] is False


def test_overview_staging_badges_match_backend_counts(settings_env, client, monkeypatch):
    env = settings_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])

    # Two pending convert files (jpg) + one already-PNG (ignored).
    _write_jpg(env["queue"] / "mark_a.jpg")
    _write_jpg(env["queue"] / "mark_b.jpeg")
    Image.new("RGBA", (16, 16), (1, 2, 3, 255)).save(env["queue"] / "done.png")

    # Seed one pending proposal so pending_organize > 0.
    asset_path = env["library"] / "!A" / "x.png"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (16, 16), (9, 9, 9, 255)).save(asset_path)
    conn = db.connect(env["db_path"])
    try:
        conn.execute(
            """
            INSERT INTO assets(
              asset_id, repository, current_path, current_filename, extension,
              original_path, original_filename, content_hash, size_bytes, mtime,
              width, height, has_alpha, format, status, folder_tag, error,
              indexed_at, updated_at
            ) VALUES (?, 'new', ?, ?, '.png', ?, ?, 'hash1', 10, 1.0,
              16, 16, 1, 'PNG', 'New', '!A', NULL, 't', 't')
            """,
            (
                "asset-pending",
                str(asset_path),
                "x.png",
                str(asset_path),
                "x.png",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    proposals.upsert_proposal(
        asset_id="asset-pending",
        proposed_filename="City_Nickname.png",
        source="manual",
        confidence=0.5,
        db_path=env["db_path"],
    )

    overview = service.get_overview(db_path=env["db_path"])
    assert overview["staging"]["pending_convert"] == 2
    assert overview["pending_convert"] == 2
    assert overview["staging"]["pending_organize"] == overview["pending_review"]
    assert overview["pending_organize"] == overview["pending_review"]
    assert overview["pending_organize"] >= 1
    assert overview["unreviewed_duplicates"] == (
        overview["staging"]["unreviewed_exact"]
        + overview["staging"]["unreviewed_soft"]
        + overview["staging"]["unreviewed_variants"]
    )
    assert "settings" in overview
    assert any(row["id"] == "settings" for row in overview["sections"])

    api = client.get("/api/logo-management/overview").json()
    assert api["pending_convert"] == overview["pending_convert"]
    assert api["pending_organize"] == overview["pending_organize"]
    assert api["unreviewed_duplicates"] == overview["unreviewed_duplicates"]
    assert api["staging"]["pending_convert"] == 2


def test_convert_capabilities_reflect_saved_defaults(settings_env, client, monkeypatch):
    env = settings_env
    monkeypatch.setattr(config, "DB_PATH", env["db_path"])

    watch = env["library"] / "custom_watch"
    watch.mkdir()
    client.put(
        "/api/logo-management/settings",
        json={
            "new_library_root": str(env["library"]),
            "convert": {
                "remove_background": True,
                "delete_original": True,
                "default_watch_path": str(watch),
            },
        },
    )

    caps = client.get("/api/logo-management/convert-png").json()
    assert caps["rembg_default"] is True
    assert caps["delete_original_default"] is True
    assert Path(caps["default_watch_path"]) == watch
