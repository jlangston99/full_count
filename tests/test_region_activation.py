"""FILE GUIDE
SIM-496 per-save region activation / scrub rules.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_TEST_ROOT = Path(os.environ["OOTP_DATABASE_URL"].removeprefix("sqlite:///")).parent
os.environ["OOTP_SAVES_DIR"] = str(_TEST_ROOT / "saves")
os.environ["OOTP_TEMPLATES_DIR"] = str(_TEST_ROOT / "templates")

from backend.config import get_settings

get_settings.cache_clear()

from backend import world_io
from backend.database import get_active_db_path, init_db, rebind_engine
from backend.main import create_app
from backend.region_taxonomy import reset_taxonomy_to_defaults
from backend.seed_data import BUILTIN_TEMPLATES


@pytest.fixture()
def activation_client(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    world_io.ensure_world_dirs()
    empty = templates / "empty.sim"
    if not empty.exists():
        world_io._seed_database_at_path(empty, profile="empty")
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from backend.database import Base, sqlite_url_for_path
        from backend.models import WorldMeta

        engine = create_engine(sqlite_url_for_path(empty), future=True)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        with Session() as db:
            Base.metadata.create_all(bind=engine, tables=[WorldMeta.__table__])
            world_io.upsert_world_meta(
                db,
                name="Empty World",
                kind="template",
                source_template="empty",
                touch_saved=True,
            )
            db.commit()
        engine.dispose()

    import shutil

    for builtin in BUILTIN_TEMPLATES:
        path = templates / builtin["filename"]
        if not path.exists() and builtin["id"] != "empty":
            shutil.copy2(empty, path)

    rebind_engine(memory=True)
    init_db()
    world_io._write_active_pointer(path=None, dirty=False)
    reset_taxonomy_to_defaults()
    assert get_active_db_path() is not None
    assert world_io.has_active_world() is False

    app = create_app()
    with TestClient(app) as client:
        yield client, saves, templates


def _new_save(client: TestClient, name: str) -> None:
    response = client.post(
        "/api/world/new",
        json={"name": name, "template_id": "empty", "confirm_discard": True},
    )
    assert response.status_code == 200, response.text


def _play_region_names(client: TestClient) -> set[str]:
    response = client.get("/api/regions")
    assert response.status_code == 200, response.text
    return {
        row["name"]
        for row in response.json()
        if row.get("kind") in {"region", "custom_region"}
    }


def test_legacy_save_unconfigured_shows_full_catalog(activation_client):
    client, _saves, _templates = activation_client
    _new_save(client, "Legacy Alpha")

    activation = client.get("/api/regions/activation")
    assert activation.status_code == 200, activation.text
    body = activation.json()
    assert body["configured"] is False
    assert body["active_names"] is None
    assert body["taxonomy_seeds"]
    assert any(seed["kind"] == "taxonomy_leaf" for seed in body["taxonomy_seeds"])

    play_names = _play_region_names(client)
    assert "Europe" in play_names
    assert "Pacific" in play_names
    assert "World" in play_names


def test_deactivate_scrubs_selector_without_deleting_template(activation_client):
    client, _saves, _templates = activation_client
    _new_save(client, "Scrub World")

    created = client.post(
        "/api/regions/custom",
        json={"name": "North Atlantic", "nation_names": ["USA", "Canada"]},
    )
    assert created.status_code == 200, created.text
    region_id = created.json()["id"]

    deactivated = client.post(
        "/api/regions/activation/deactivate",
        json={"name": "North Atlantic"},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["configured"] is True
    assert "North Atlantic" not in (deactivated.json()["active_names"] or [])

    play_names = _play_region_names(client)
    assert "North Atlantic" not in play_names
    assert "World" in play_names

    # Full catalog / templates still available for authoring.
    all_names = {
        row["name"]
        for row in client.get("/api/regions?scope=all").json()
        if row.get("kind") in {"region", "custom_region"}
    }
    assert "North Atlantic" in all_names

    listed = client.get("/api/regions/custom")
    assert listed.status_code == 200
    by_id = {row["id"]: row for row in listed.json()}
    assert region_id in by_id
    assert by_id[region_id]["name"] == "North Atlantic"
    assert by_id[region_id]["nation_names"] == ["Canada", "USA"]
    assert by_id[region_id]["active"] is False
    assert by_id[region_id]["activation_configured"] is True


def test_two_saves_keep_independent_activation(activation_client):
    client, saves, _templates = activation_client
    _new_save(client, "Save One")
    put_one = client.put("/api/regions/activation", json={"active_names": ["Europe"]})
    assert put_one.status_code == 200, put_one.text
    assert put_one.json()["active_names"] == ["Europe"]
    assert _play_region_names(client) == {"Europe", "World"}

    _new_save(client, "Save Two")
    # New save starts unconfigured (legacy full catalog).
    assert client.get("/api/regions/activation").json()["configured"] is False
    assert "Pacific" in _play_region_names(client)

    put_two = client.put(
        "/api/regions/activation",
        json={"active_names": ["Pacific", "Africa"]},
    )
    assert put_two.status_code == 200, put_two.text
    assert set(put_two.json()["active_names"]) == {"Pacific", "Africa"}
    assert _play_region_names(client) == {"Pacific", "Africa", "World"}

    # Switch back — Save One still only Europe.
    loaded = client.post(
        "/api/world/load",
        json={"path": str(saves / "Save One.sim"), "confirm_discard": True},
    )
    assert loaded.status_code == 200, loaded.text
    activation = client.get("/api/regions/activation").json()
    assert activation["configured"] is True
    assert activation["active_names"] == ["Europe"]
    assert _play_region_names(client) == {"Europe", "World"}


def test_relevant_league_region_stays_visible_when_deactivated(activation_client):
    client, _saves, _templates = activation_client
    _new_save(client, "Relevant Keep")

    from backend.database import SessionLocal
    from backend.models import League

    with SessionLocal() as db:
        db.add(
            League(
                name="Euro Ball",
                abbreviation="EUR",
                region="Europe",
                level="Top",
                type="Club",
            )
        )
        db.commit()

    scrubbed = client.put("/api/regions/activation", json={"active_names": ["Pacific"]})
    assert scrubbed.status_code == 200, scrubbed.text
    play_names = _play_region_names(client)
    assert "Pacific" in play_names
    assert "Europe" in play_names  # relevant via existing league
    assert "Africa" not in play_names


def test_reset_restores_legacy_behavior(activation_client):
    client, _saves, _templates = activation_client
    _new_save(client, "Reset World")
    client.put("/api/regions/activation", json={"active_names": ["Europe"]})
    assert _play_region_names(client) == {"Europe", "World"}

    reset = client.post("/api/regions/activation/reset")
    assert reset.status_code == 200, reset.text
    assert reset.json()["configured"] is False
    assert reset.json()["active_names"] is None
    assert "Pacific" in _play_region_names(client)


def test_activate_after_scrub_readds_region(activation_client):
    client, _saves, _templates = activation_client
    _new_save(client, "Reactivate")
    client.post("/api/regions/activation/deactivate", json={"name": "Europe"})
    assert "Europe" not in _play_region_names(client)

    activated = client.post("/api/regions/activation/activate", json={"name": "Europe"})
    assert activated.status_code == 200, activated.text
    assert "Europe" in (activated.json()["active_names"] or [])
    assert "Europe" in _play_region_names(client)
