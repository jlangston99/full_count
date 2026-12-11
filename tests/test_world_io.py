"""API tests for world save / load / templates."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Isolate world folders under the pytest temp DB dir before importing the app.
_TEST_ROOT = Path(os.environ["OOTP_DATABASE_URL"].removeprefix("sqlite:///")).parent
os.environ["OOTP_SAVES_DIR"] = str(_TEST_ROOT / "saves")
os.environ["OOTP_TEMPLATES_DIR"] = str(_TEST_ROOT / "templates")

from backend.config import get_settings

get_settings.cache_clear()

from backend.main import create_app
from backend import world_io
from backend.seed_data import BUILTIN_TEMPLATES
from backend.database import get_active_db_path, init_db, rebind_engine


@pytest.fixture()
def world_client(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    # Fresh settings pick up monkeypatched dirs
    settings = get_settings()
    assert Path(settings.saves_dir) == saves

    world_io.ensure_world_dirs()
    # Generate only the empty template for speed in this suite.
    empty = templates / "empty.sim"
    if not empty.exists():
        world_io._seed_database_at_path(empty, profile="empty")
        from backend.database import sqlite_url_for_path, Base
        from backend.models import WorldMeta
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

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

    # Stub other builtin filenames so list_templates stays useful without full seed cost.
    import shutil

    for builtin in BUILTIN_TEMPLATES:
        path = templates / builtin["filename"]
        if not path.exists() and builtin["id"] != "empty":
            shutil.copy2(empty, path)

    rebind_engine(memory=True)
    init_db()
    # Clear any leftover continue pointer from prior runs / seeds.
    world_io._write_active_pointer(path=None, dirty=False)
    assert get_active_db_path() is not None
    assert get_active_db_path().name == ".unbound.sqlite3"
    assert world_io.has_active_world() is False
    app = create_app()
    with TestClient(app) as client:
        yield client, saves, templates


def test_status_without_active_world(world_client):
    client, _saves, _templates = world_client
    response = client.get("/api/world/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["has_active"] is False


def test_new_world_from_empty_template(world_client):
    client, saves, _templates = world_client
    response = client.post(
        "/api/world/new",
        json={"name": "Test Empty", "template_id": "empty", "confirm_discard": True},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["has_active"] is True
    assert payload["active"]["name"] == "Test Empty"
    assert (saves / "Test Empty.sim").is_file()


def _strip_world_meta_to_pre_v2(sim_path: Path) -> None:
    """Rebuild world_meta without SIM-292/293/297/298 columns (pre-verbose_pbp)."""
    with sqlite3.connect(sim_path) as conn:
        conn.execute("DROP TABLE IF EXISTS world_meta_legacy")
        conn.execute(
            """
            CREATE TABLE world_meta_legacy (
                id INTEGER PRIMARY KEY,
                name VARCHAR(120) NOT NULL,
                kind VARCHAR(16) NOT NULL,
                source_template VARCHAR(64),
                created_at DATETIME,
                saved_at DATETIME,
                injuries_enabled BOOLEAN NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            INSERT INTO world_meta_legacy
            (id, name, kind, source_template, created_at, saved_at, injuries_enabled)
            SELECT id, name, kind, source_template, created_at, saved_at, injuries_enabled
            FROM world_meta
            """
        )
        conn.execute("DROP TABLE world_meta")
        conn.execute("ALTER TABLE world_meta_legacy RENAME TO world_meta")
        conn.commit()
        remaining = {row[1] for row in conn.execute("PRAGMA table_info(world_meta)")}
    assert "verbose_pbp" not in remaining
    assert "rule_pack" not in remaining


def test_new_and_load_legacy_template_missing_world_meta_columns(world_client):
    """SIM-302: World Gate new/load from an old template must sync world_meta first."""
    client, saves, templates = world_client
    legacy = templates / "LegacyCup.sim"
    shutil.copy2(templates / "empty.sim", legacy)
    _strip_world_meta_to_pre_v2(legacy)

    created = client.post(
        "/api/world/new",
        json={"name": "From Legacy", "template_id": "LegacyCup", "confirm_discard": True},
    )
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["has_active"] is True
    assert payload["active"]["name"] == "From Legacy"
    assert payload["active"]["verbose_pbp"] is False
    assert payload["active"]["one_nt_per_year"] is True
    assert (saves / "From Legacy.sim").is_file()

    loaded = client.post(
        "/api/world/load",
        json={
            "path": str(legacy),
            "new_name": "From Load UI",
            "confirm_discard": True,
        },
    )
    assert loaded.status_code == 200, loaded.text
    load_payload = loaded.json()
    assert load_payload["active"]["name"] == "From Load UI"
    assert load_payload["active"]["verbose_pbp"] is False
    assert (saves / "From Load UI.sim").is_file()


def test_save_load_round_trip(world_client):
    client, saves, _templates = world_client
    created = client.post(
        "/api/world/new",
        json={"name": "Alpha", "template_id": "empty", "confirm_discard": True},
    )
    assert created.status_code == 200

    saved = client.post("/api/world/save", json={"name": "Alpha"})
    assert saved.status_code == 200
    assert saved.json()["dirty"] is False

    created2 = client.post(
        "/api/world/new",
        json={"name": "Beta", "template_id": "empty", "confirm_discard": True, "overwrite": True},
    )
    assert created2.status_code == 200

    loaded = client.post(
        "/api/world/load",
        json={"path": str(saves / "Alpha.sim"), "confirm_discard": True},
    )
    assert loaded.status_code == 200
    assert loaded.json()["active"]["name"] == "Alpha"


def test_dirty_blocks_new_without_confirm(world_client):
    client, _saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Gamma", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    # Mark dirty via pointer
    world_io.mark_dirty()
    blocked = client.post(
        "/api/world/new",
        json={"name": "Delta", "template_id": "empty", "confirm_discard": False},
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "needs_save"


def test_save_as_template(world_client):
    client, _saves, templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Source", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    response = client.post("/api/world/save-as-template", json={"name": "My Template"})
    assert response.status_code == 200
    assert (templates / "My Template.sim").is_file()

    listed_templates = client.get("/api/world/templates").json()
    match = next(
        (t for t in listed_templates if t.get("filename") == "My Template.sim"),
        None,
    )
    assert match is not None
    assert match["name"] == "My Template"
    assert match["kind"] == "template"

    sidecar = json.loads((templates / "My Template.sim.meta.json").read_text(encoding="utf-8"))
    assert sidecar["name"] == "My Template"
    assert sidecar["kind"] == "template"

    listed_saves = client.get("/api/world/saves").json()
    assert any(s.get("name") == "Source" for s in listed_saves)
    assert not any(s.get("filename") == "My Template.sim" for s in listed_saves)
    assert not any(s.get("name") == "My Template" for s in listed_saves)


def test_repair_stale_template_sidecar(world_client):
    client, _saves, templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "ateUup", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    response = client.post("/api/world/save-as-template", json={"name": "Olympics Starter"})
    assert response.status_code == 200
    template_path = templates / "Olympics Starter.sim"
    sidecar_path = templates / "Olympics Starter.sim.meta.json"

    stale = json.loads(sidecar_path.read_text(encoding="utf-8"))
    stale["name"] = "ateUup"
    stale["kind"] = "save"
    sidecar_path.write_text(json.dumps(stale, indent=2), encoding="utf-8")

    listed_before = client.get("/api/world/templates").json()
    stale_match = next(t for t in listed_before if t.get("filename") == "Olympics Starter.sim")
    assert stale_match["kind"] == "template"
    assert stale_match["name"] == "ateUup"

    world_io.repair_stale_template_sidecars()

    repaired = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert repaired["name"] == "Olympics Starter"
    assert repaired["kind"] == "template"

    listed_after = client.get("/api/world/templates").json()
    match = next(t for t in listed_after if t.get("filename") == "Olympics Starter.sim")
    assert match["name"] == "Olympics Starter"
    assert match["kind"] == "template"
    assert template_path.is_file()


def test_delete_and_rename_user_save(world_client):
    client, saves, templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "RenameMe", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    # Create a second save so we can delete a non-active one.
    assert (
        client.post(
            "/api/world/new",
            json={"name": "KeepActive", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    renamed = client.post(
        "/api/world/rename",
        json={"path": str(saves / "RenameMe.sim"), "new_name": "Renamed"},
    )
    assert renamed.status_code == 200, renamed.text
    assert (saves / "Renamed.sim").is_file()
    assert not (saves / "RenameMe.sim").is_file()

    deleted = client.post("/api/world/delete", json={"path": str(saves / "Renamed.sim")})
    assert deleted.status_code == 200, deleted.text
    assert not (saves / "Renamed.sim").is_file()

    blocked = client.post(
        "/api/world/delete",
        json={"path": str(templates / "empty.sim")},
    )
    assert blocked.status_code == 400


def test_delete_after_switch_releases_prior_save(world_client):
    """Load A → switch to B → delete A (Windows file-lock regression)."""
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Olympic", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    olympic = saves / "Olympic.sim"
    assert olympic.is_file()

    assert (
        client.post(
            "/api/world/new",
            json={"name": "Other", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert get_active_db_path().resolve() == (saves / "Other.sim").resolve()

    deleted = client.post("/api/world/delete", json={"path": str(olympic)})
    assert deleted.status_code == 200, deleted.text
    assert not olympic.is_file()
    for suffix in ("-wal", "-shm"):
        assert not Path(str(olympic) + suffix).exists()


def test_delete_olympic_after_switch_with_stale_session(world_client):
    """UAT regression: Session kept across rebind must not keep Olympic-like .sim locked."""
    from sqlalchemy import text

    from backend.database import SessionLocal

    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Olympics", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    olympics = saves / "Olympics.sim"
    assert olympics.is_file()

    # Hold a Session like an in-flight API request while the world switches.
    stale = SessionLocal()
    assert stale.execute(text("SELECT 1")).scalar() == 1

    assert (
        client.post(
            "/api/world/new",
            json={"name": "nationalstart", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert get_active_db_path().resolve() == (saves / "nationalstart.sim").resolve()
    # Rebind must retarget the live Session onto the new engine (not reopen Olympics).
    assert stale.execute(text("SELECT 1")).scalar() == 1
    assert Path(stale.get_bind().url.database).resolve() == (saves / "nationalstart.sim").resolve()

    deleted = client.post("/api/world/delete", json={"path": str(olympics)})
    assert deleted.status_code == 200, deleted.text
    assert not olympics.is_file()
    stale.close()


def test_list_saves_does_not_open_inactive_sim(world_client, monkeypatch):
    """World Gate listing must not sqlite-open inactive saves (Olympics lock regression)."""
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Olympics", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    olympics = saves / "Olympics.sim"
    assert (
        client.post(
            "/api/world/new",
            json={"name": "nationalstart", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )

    opened: list[str] = []
    real_connect = world_io.sqlite3.connect

    def _tracking_connect(*args, **kwargs):
        target = str(args[0]) if args else str(kwargs.get("database", ""))
        opened.append(target)
        if "Olympics.sim" in target.replace("\\", "/"):
            raise AssertionError(f"list/delete path opened inactive Olympics: {target}")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(world_io.sqlite3, "connect", _tracking_connect)

    listed = client.get("/api/world/saves")
    assert listed.status_code == 200, listed.text
    names = {row["name"] for row in listed.json()}
    assert "Olympics" in names
    assert "nationalstart" in names
    assert not any("Olympics.sim" in entry.replace("\\", "/") for entry in opened)


def test_delete_after_switch_with_global_regions_store(world_client):
    """UAT: regions.json / ensure_store_ready must not keep Olympics locked after switch."""
    from backend.global_regions_store import ensure_store_ready, regions_store_path

    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Olympics", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    olympics = saves / "Olympics.sim"
    assert olympics.is_file()

    assert (
        client.post(
            "/api/world/new",
            json={"name": "nationalstart", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert get_active_db_path().resolve() == (saves / "nationalstart.sim").resolve()

    # Same path as region APIs / World Gate side effects after load.
    ensure_store_ready(None)
    assert regions_store_path().is_file()
    listed = client.get("/api/world/saves")
    assert listed.status_code == 200

    deleted = client.post("/api/world/delete", json={"path": str(olympics)})
    assert deleted.status_code == 200, deleted.text
    assert not olympics.is_file()
    assert not Path(str(olympics) + ".meta.json").exists()


def test_cannot_delete_active_world(world_client):
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "ActiveOnly", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    blocked = client.post("/api/world/delete", json={"path": str(saves / "ActiveOnly.sim")})
    assert blocked.status_code == 400
    assert "active" in blocked.json()["detail"].lower()


def test_delete_in_use_returns_clear_message(world_client, monkeypatch):
    """Persistent WinError 32 surfaces as structured in_use, not a raw traceback."""
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "LockedSave", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/world/new",
            json={"name": "KeepGoing", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    target = saves / "LockedSave.sim"
    assert target.is_file()

    def _always_locked(self):
        err = PermissionError(13, "Permission denied")
        err.winerror = 32
        err.filename = str(self)
        raise err

    monkeypatch.setattr(Path, "unlink", _always_locked)
    monkeypatch.setattr(world_io.time, "sleep", lambda _seconds: None)

    response = client.post("/api/world/delete", json={"path": str(target)})
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "in_use"
    assert "in use" in detail["message"].lower()
    assert "winerror" not in detail["message"].lower()


def test_unlink_retries_then_succeeds(tmp_path, monkeypatch):
    path = tmp_path / "retry.sim"
    path.write_text("x", encoding="utf-8")
    calls = {"n": 0}

    original_unlink = Path.unlink

    def _flaky(self, *args, **kwargs):
        if self.resolve() == path.resolve() and calls["n"] < 2:
            calls["n"] += 1
            err = OSError(32, "The process cannot access the file because it is being used by another process")
            err.winerror = 32
            raise err
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _flaky)
    monkeypatch.setattr(world_io.time, "sleep", lambda _seconds: None)
    world_io._unlink_sim_sidecar(path)
    assert calls["n"] == 2
    assert not path.exists()


def test_import_export_round_trip(world_client):
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "ExportSrc", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert client.post("/api/world/save", json={"name": "ExportSrc"}).status_code == 200
    exported = client.get("/api/world/export", params={"path": str(saves / "ExportSrc.sim")})
    assert exported.status_code == 200
    assert exported.content[:15] == b"SQLite format 3"

    imported = client.post(
        "/api/world/import",
        files={"file": ("Copy.sim", exported.content, "application/octet-stream")},
        data={
            "dest": "saves",
            "name": "ImportedCopy",
            "overwrite": "false",
            "confirm_discard": "true",
            "load_immediately": "true",
        },
    )
    assert imported.status_code == 200, imported.text
    payload = imported.json()
    assert payload["loaded"] is True
    assert payload["name"] == "ImportedCopy"
    assert (saves / "ImportedCopy.sim").is_file()


def test_year_end_quicksave_overwrites_active(world_client, monkeypatch):
    client, saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "YearEnd", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    assert client.post("/api/world/save", json={"name": "YearEnd"}).status_code == 200
    path = saves / "YearEnd.sim"
    before = path.stat().st_mtime
    world_io.mark_dirty()
    world_io.request_year_end_quicksave()
    from backend.database import SessionLocal
    from backend.sim.commit import commit_simulation

    with SessionLocal() as db:
        commit_simulation(db)
    assert world_io.is_dirty() is False
    assert path.is_file()
    assert path.stat().st_mtime >= before


def test_checkpoint_shuts_down_worker_pool(world_client, monkeypatch):
    """Save/checkpoint must not race parallel sim worker snapshots (SIM-215)."""
    client, _saves, _templates = world_client
    calls: list[bool] = []

    def _fake_shutdown(*, wait: bool = False):
        calls.append(wait)

    monkeypatch.setattr(
        "backend.sim.parallel_day.shutdown_day_worker_pool",
        _fake_shutdown,
    )
    assert (
        client.post(
            "/api/world/new",
            json={"name": "PoolIdle", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )
    saved = client.post("/api/world/save", json={"name": "PoolIdle"})
    assert saved.status_code == 200, saved.text
    assert calls == [True]


def test_copy_sim_retries_on_winerror_32(tmp_path, monkeypatch):
    src = tmp_path / "src.sim"
    dest = tmp_path / "dest.sim"
    src.write_text("sqlite", encoding="utf-8")
    calls = {"n": 0}
    real_copy2 = world_io.shutil.copy2

    def _flaky_copy2(source, target, *args, **kwargs):
        if Path(source).resolve() == src.resolve() and calls["n"] < 2:
            calls["n"] += 1
            err = PermissionError(13, "Permission denied")
            err.winerror = 32
            raise err
        return real_copy2(source, target, *args, **kwargs)

    monkeypatch.setattr(world_io.shutil, "copy2", _flaky_copy2)
    monkeypatch.setattr(world_io.time, "sleep", lambda _seconds: None)
    world_io._copy_sim(src, dest)
    assert calls["n"] == 2
    assert dest.is_file()


def test_save_returns_json_on_unexpected_error(world_client, monkeypatch):
    client, _saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "JsonSave", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )

    def _boom(_name):
        raise ValueError("save blew up")

    def _broken_converter(_exc):
        raise RuntimeError("converter blew up")

    monkeypatch.setattr(world_io, "save_world", _boom)
    monkeypatch.setattr("backend.routers.world._http_for_world_error", _broken_converter)
    response = client.post("/api/world/save", json={"name": "JsonSave"})
    assert response.status_code == 500, response.text
    assert response.headers["content-type"].startswith("application/json")
    detail = response.json()["detail"]
    assert detail["code"] == "save_failed"
    assert "converter blew up" in detail["message"]


def test_save_in_use_returns_json(world_client, monkeypatch):
    client, _saves, _templates = world_client
    assert (
        client.post(
            "/api/world/new",
            json={"name": "Locked", "template_id": "empty", "confirm_discard": True},
        ).status_code
        == 200
    )

    def _locked(*_args, **_kwargs):
        raise world_io.SimFileInUseError(Path("Locked.sim"))

    monkeypatch.setattr(world_io, "_copy2_with_retry", _locked)
    response = client.post("/api/world/save", json={"name": "Locked Copy"})
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "in_use"
    assert "in use" in detail["message"].lower()


def test_super_test_builtin_registration():
    """SIM-388/389/390: Super Test builtin uses labs + playoff matrix profile."""
    from backend.seed_data import SUPER_TEST_RELEGATION_RULES, temporary_seed_profile

    st = next(b for b in BUILTIN_TEMPLATES if b["id"] == "super-test")
    assert st["filename"] == "super-test.sim"
    assert st["name"] == "Super Test Template"
    assert st["profile"] == "super-test"
    assert not st.get("clone_from")

    with temporary_seed_profile("super-test"):
        from backend import seed_data

        assert len(seed_data.LEAGUE_SPECS) > 8
        abbrs = {lg["abbreviation"] for lg in seed_data.LEAGUE_SPECS}
        assert {"PBL", "TAL", "ESL", "ABC", "BFA", "NABL", "CCAA", "LSAB"} <= abbrs
        assert {"NORD", "NORD2", "ESL2", "NABL2", "LSAB2"} <= abbrs
        assert seed_data.RELEGATION_RULES == list(SUPER_TEST_RELEGATION_RULES)
        lsab = next(lg for lg in seed_data.LEAGUE_SPECS if lg["abbreviation"] == "LSAB")
        assert lsab.get("gac_table_berth") == {"enabled": True, "spots": 2}
        playoff_leagues = {
            spec.get("league_abbreviation")
            for spec in seed_data.TOURNAMENT_SPECS
            if spec.get("type") == "postseason_i" and spec.get("league_abbreviation")
        }
        assert "LSAB" not in playoff_leagues
        assert "TAL" in playoff_leagues and "NABL" in playoff_leagues

    with temporary_seed_profile("eight-league"):
        from backend import seed_data

        assert len(seed_data.LEAGUE_SPECS) == 8
        assert "LSABP" in {spec.get("abbreviation") for spec in seed_data.TOURNAMENT_SPECS}


def test_ensure_builtin_templates_supports_clone_from(tmp_path, monkeypatch):
    """clone_from still copies a sibling .sim then re-identifies (optional hybrid path)."""
    templates = tmp_path / "templates"
    templates.mkdir()
    (tmp_path / "saves").mkdir()
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    monkeypatch.setenv("OOTP_SAVES_DIR", str(tmp_path / "saves"))
    get_settings.cache_clear()

    eight = templates / "eight-league.sim"
    world_io._seed_database_at_path(eight, profile="empty")
    from backend.database import sqlite_url_for_path, Base
    from backend.models import WorldMeta
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(sqlite_url_for_path(eight), future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with Session() as db:
        Base.metadata.create_all(bind=engine, tables=[WorldMeta.__table__])
        world_io.upsert_world_meta(
            db,
            name="Eight League Universe",
            kind="template",
            source_template="eight-league",
            touch_saved=True,
        )
        db.commit()
    engine.dispose()

    world_io._write_builtin_geography_stamp()
    monkeypatch.setattr(
        world_io,
        "BUILTIN_TEMPLATES",
        [
            {
                "id": "eight-league",
                "filename": "eight-league.sim",
                "name": "Eight League Universe",
                "profile": "empty",
                "description": "stub",
            },
            {
                "id": "super-test",
                "filename": "super-test.sim",
                "name": "Super Test Template",
                "profile": "empty",
                "clone_from": "eight-league",
                "description": "stub shell",
            },
        ],
    )

    world_io.ensure_builtin_templates()

    super_path = templates / "super-test.sim"
    assert super_path.is_file()
    meta = world_io.read_sim_meta(super_path, open_database=True)
    assert meta["name"] == "Super Test Template"
    assert meta["source_template"] == "super-test"
    assert meta["kind"] == "template"

    listed = {item["id"]: item for item in world_io.list_templates()}
    assert listed["super-test"]["builtin"] is True
    assert listed["super-test"]["name"] == "Super Test Template"

    get_settings.cache_clear()


def test_bootstrap_skips_full_repair_by_default(tmp_path, monkeypatch):
    """API boot must not run full repair_database on large saves (hang risk)."""
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    monkeypatch.delenv("OOTP_BOOT_REPAIR", raising=False)
    get_settings.cache_clear()

    sim = saves / "boot.sim"
    world_io._seed_database_at_path(sim, profile="empty")
    world_io._write_active_pointer(path=sim, dirty=False)

    seen: dict[str, bool] = {}

    def _fake_activate(sim_path, *, dirty=False, run_repair=False):
        seen["path"] = str(sim_path)
        seen["dirty"] = dirty
        seen["run_repair"] = run_repair
        return {"has_active": True}

    monkeypatch.setattr(world_io, "ensure_builtin_templates", lambda: None)
    monkeypatch.setattr(world_io, "repair_stale_template_sidecars", lambda: None)
    monkeypatch.setattr(world_io, "cleanup_orphaned_world_files", lambda: None)
    monkeypatch.setattr(world_io, "migrate_legacy_sqlite_if_needed", lambda: False)
    monkeypatch.setattr(world_io, "activate_sim", _fake_activate)
    monkeypatch.setattr(world_io, "world_status", lambda: {"ok": True})

    status = world_io.bootstrap_world_system()
    assert status == {"ok": True}
    assert seen["run_repair"] is False
    assert Path(seen["path"]).name == "boot.sim"
    get_settings.cache_clear()


def test_bootstrap_opt_in_repair_via_env(tmp_path, monkeypatch):
    """OOTP_BOOT_REPAIR=1 opts into full repair on activate during bootstrap."""
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    monkeypatch.setenv("OOTP_BOOT_REPAIR", "1")
    get_settings.cache_clear()

    sim = saves / "boot-repair.sim"
    world_io._seed_database_at_path(sim, profile="empty")
    world_io._write_active_pointer(path=sim, dirty=False)

    seen: dict[str, bool] = {}

    def _fake_activate(sim_path, *, dirty=False, run_repair=False):
        seen["run_repair"] = run_repair
        return {"has_active": True}

    monkeypatch.setattr(world_io, "ensure_builtin_templates", lambda: None)
    monkeypatch.setattr(world_io, "repair_stale_template_sidecars", lambda: None)
    monkeypatch.setattr(world_io, "cleanup_orphaned_world_files", lambda: None)
    monkeypatch.setattr(world_io, "migrate_legacy_sqlite_if_needed", lambda: False)
    monkeypatch.setattr(world_io, "activate_sim", _fake_activate)
    monkeypatch.setattr(world_io, "world_status", lambda: {"ok": True})

    world_io.bootstrap_world_system()
    assert seen["run_repair"] is True
    monkeypatch.delenv("OOTP_BOOT_REPAIR", raising=False)
    get_settings.cache_clear()


def test_clear_stale_schema_locks_removes_dead_owner(tmp_path):
    """Orphan schema locks from killed processes must not block the next boot."""
    from backend.database import clear_stale_schema_locks

    lock = tmp_path / "v3.sim.schema.lock"
    # Extremely unlikely PID — treated as dead so the orphan lock is cleared.
    lock.write_text("pid=2147483646\n", encoding="utf-8")
    live = tmp_path / "live.sim.schema.lock"
    live.write_text(f"pid={os.getpid()}\n", encoding="utf-8")
    removed = clear_stale_schema_locks(tmp_path)
    assert removed >= 1
    assert not lock.exists()
    assert live.exists()


def test_world_repair_api_on_demand(world_client):
    """Settings/CLI path: POST /api/world/repair runs sync repair with progress fields."""
    from backend import save_repair

    client, _saves, _templates = world_client
    created = client.post(
        "/api/world/new",
        json={"name": "Repair Me", "template_id": "empty", "confirm_discard": True},
    )
    assert created.status_code == 200, created.text

    with save_repair._job_lock:
        save_repair._job_state["running"] = False

    status = client.get("/api/world/repair")
    assert status.status_code == 200
    assert "job" in status.json()

    response = client.post("/api/world/repair", json={"sync": True})
    assert response.status_code == 200, response.text
    job = response.json()["job"]
    assert job["status"] == "completed"
    assert job["running"] is False
    assert job.get("pct") == 100

