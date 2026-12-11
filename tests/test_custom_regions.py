"""FILE GUIDE
Custom league regions: CRUD API, picker catalog merge, and nation source pools.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app
from backend.region_data import (
    DEFAULT_EDITABLE_REGION_VALUES,
    canonicalize_league_region,
    resolve_nation_source_ids,
)
from backend.seed import seed_database


def test_custom_region_crud_and_picker_merge():
    seed_database()
    client = TestClient(app)

    create = client.post(
        "/api/regions/custom",
        json={"name": "North Atlantic Test", "nation_names": ["USA", "Canada", "England"]},
    )
    assert create.status_code == 200, create.text
    body = create.json()
    assert body["name"] == "North Atlantic Test"
    assert body["kind"] == "custom_region"
    assert body["nation_names"] == ["Canada", "England", "USA"]
    region_id = body["id"]

    catalog = client.get("/api/regions")
    assert catalog.status_code == 200
    rows = catalog.json()
    custom = next(row for row in rows if row["name"] == "North Atlantic Test")
    assert custom["kind"] == "custom_region"

    assert canonicalize_league_region("North Atlantic Test") == "North Atlantic Test"
    source_ids = resolve_nation_source_ids("North Atlantic Test")
    assert len(source_ids) == 3

    patched = client.patch(
        f"/api/regions/custom/{region_id}",
        json={"nation_names": ["USA", "Japan"]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["nation_names"] == ["Japan", "USA"]

    conflict = client.post("/api/regions/custom", json={"name": "Pacific", "nation_names": ["USA"]})
    assert conflict.status_code == 409

    deleted = client.delete(f"/api/regions/custom/{region_id}")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True

    gone = client.get(f"/api/regions/custom/{region_id}")
    assert gone.status_code == 404


def test_custom_region_rejects_unknown_nation():
    seed_database()
    client = TestClient(app)
    response = client.post(
        "/api/regions/custom",
        json={"name": "Bad Membership", "nation_names": ["Not A Real Country"]},
    )
    assert response.status_code == 400


def test_custom_regions_appear_in_regions_catalog_for_seeding():
    """Custom regions must be first-class peers of built-ins in GET /api/regions."""
    seed_database()
    client = TestClient(app)

    create = client.post(
        "/api/regions/custom",
        json={"name": "Seed Source Region", "nation_names": ["USA", "Canada"]},
    )
    assert create.status_code == 200, create.text

    catalog = client.get("/api/regions")
    assert catalog.status_code == 200
    rows = catalog.json()
    custom = next(row for row in rows if row["name"] == "Seed Source Region")
    assert custom["kind"] == "custom_region"

    listed = client.get("/api/regions/custom")
    assert listed.status_code == 200
    detail = next(row for row in listed.json() if row["name"] == "Seed Source Region")
    assert detail["nation_names"] == ["Canada", "USA"]


def test_default_eight_regions_appear_in_existing_list():
    """OG 8 are seeded as editable regions and show under GET /api/regions/custom."""
    seed_database()
    client = TestClient(app)

    listed = client.get("/api/regions/custom")
    assert listed.status_code == 200
    rows = listed.json()
    names = {row["name"] for row in rows}
    assert DEFAULT_EDITABLE_REGION_VALUES <= names
    pacific = next(row for row in rows if row["name"] == "Pacific")
    assert pacific["is_default"] is True
    assert len(pacific["nation_names"]) > 0

    # Catalog still lists Pacific once as kind region (not duplicated as custom_region).
    catalog = client.get("/api/regions")
    pacific_rows = [row for row in catalog.json() if row["name"] == "Pacific"]
    assert len(pacific_rows) == 1
    assert pacific_rows[0]["kind"] == "region"


def test_editing_default_region_overrides_source_pool():
    seed_database()
    client = TestClient(app)

    listed = client.get("/api/regions/custom")
    pacific = next(row for row in listed.json() if row["name"] == "Pacific")
    before = resolve_nation_source_ids("Pacific")
    assert len(before) > 1

    patched = client.patch(
        f"/api/regions/custom/{pacific['id']}",
        json={"nation_names": ["Japan"]},
    )
    assert patched.status_code == 200, patched.text
    after = resolve_nation_source_ids("Pacific")
    assert len(after) == 1


def test_custom_regions_persist_across_save_switch(tmp_path, monkeypatch):
    """SIM-210: create region → switch save → still listed (global store)."""
    import os
    from pathlib import Path

    from backend.config import get_settings
    from backend.database import init_db, rebind_engine
    from backend.main import create_app
    from backend import world_io
    from backend.seed_data import BUILTIN_TEMPLATES

    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    world_io.ensure_world_dirs()
    empty = templates / "empty.sim"
    world_io._seed_database_at_path(empty, profile="empty")
    import shutil

    for builtin in BUILTIN_TEMPLATES:
        path = templates / builtin["filename"]
        if not path.exists() and builtin["id"] != "empty":
            shutil.copy2(empty, path)

    rebind_engine(memory=True)
    init_db()
    world_io._write_active_pointer(path=None, dirty=False)
    app_local = create_app()
    with TestClient(app_local) as client:
        created = client.post(
            "/api/world/new",
            json={"name": "RegionSaveA", "template_id": "empty", "confirm_discard": True},
        )
        assert created.status_code == 200, created.text

        region = client.post(
            "/api/regions/custom",
            json={"name": "Persist Across Saves", "nation_names": ["USA", "Canada"]},
        )
        assert region.status_code == 200, region.text
        assert (saves / "regions.json").is_file()

        created_b = client.post(
            "/api/world/new",
            json={
                "name": "RegionSaveB",
                "template_id": "empty",
                "confirm_discard": True,
                "overwrite": True,
            },
        )
        assert created_b.status_code == 200, created_b.text

        listed = client.get("/api/regions/custom")
        assert listed.status_code == 200
        names = {row["name"] for row in listed.json()}
        assert "Persist Across Saves" in names

        catalog = client.get("/api/regions")
        assert catalog.status_code == 200
        assert any(row["name"] == "Persist Across Saves" for row in catalog.json())


def test_custom_regions_present_on_new_template_save(tmp_path, monkeypatch):
    """SIM-210: new save from template still lists install-global regions."""
    from backend.config import get_settings
    from backend.database import init_db, rebind_engine
    from backend.main import create_app
    from backend import world_io
    from backend.seed_data import BUILTIN_TEMPLATES

    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    world_io.ensure_world_dirs()
    empty = templates / "empty.sim"
    world_io._seed_database_at_path(empty, profile="empty")
    import shutil

    for builtin in BUILTIN_TEMPLATES:
        path = templates / builtin["filename"]
        if not path.exists() and builtin["id"] != "empty":
            shutil.copy2(empty, path)

    # Pre-seed global regions without an active world.
    from backend.global_regions_store import create_stored_region, ensure_store_ready

    ensure_store_ready(None)
    create_stored_region(
        name="Template Survives",
        nation_names=["Japan", "South Korea"],
        sort_order=50,
    )

    rebind_engine(memory=True)
    init_db()
    world_io._write_active_pointer(path=None, dirty=False)
    app_local = create_app()
    with TestClient(app_local) as client:
        created = client.post(
            "/api/world/new",
            json={"name": "FromTemplate", "template_id": "empty", "confirm_discard": True},
        )
        assert created.status_code == 200, created.text

        listed = client.get("/api/regions/custom")
        assert listed.status_code == 200
        names = {row["name"] for row in listed.json()}
        assert "Template Survives" in names
        assert DEFAULT_EDITABLE_REGION_VALUES <= names


def test_region_gets_survive_global_store_write_failure(monkeypatch):
    """SIM-212: GET /api/regions* must not 500 when saves/regions.json cannot be written."""
    from backend import global_regions_store as store
    from backend.region_data import DEFAULT_EDITABLE_REGION_VALUES

    seed_database()
    monkeypatch.setattr(
        store,
        "_read_store_unlocked",
        lambda: store._empty_store(),
    )
    monkeypatch.setattr(
        store,
        "_write_store_unlocked",
        lambda _payload: (_ for _ in ()).throw(OSError("disk full")),
    )

    client = TestClient(app, raise_server_exceptions=False)
    catalog = client.get("/api/regions")
    assert catalog.status_code == 200, catalog.text
    catalog_names = {row["name"] for row in catalog.json() if row.get("kind") == "region"}
    assert DEFAULT_EDITABLE_REGION_VALUES <= catalog_names

    listed = client.get("/api/regions/custom")
    assert listed.status_code == 200, listed.text
    listed_names = {row["name"] for row in listed.json()}
    assert DEFAULT_EDITABLE_REGION_VALUES <= listed_names
