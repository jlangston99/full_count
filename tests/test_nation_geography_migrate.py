"""SIM-11: soft-migrate nations to 256-nation geography + builtin stamp rewrite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.database import Base, init_db, rebind_engine, sqlite_url_for_path
from backend.models import Nation, Tournament, WorldMeta
from backend.names_parser import get_name_generator
from backend.seed import migrate_nations_to_geography
from backend.seed_data import BUILTIN_TEMPLATES, olympics_spec
from backend import world_io


@pytest.fixture(autouse=True)
def _restore_memory_engine():
    yield
    rebind_engine(memory=True)
    init_db()


def _session_for(path: Path):
    engine = create_engine(sqlite_url_for_path(path), future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, Session


def test_migrate_nations_adds_missing_and_drops_antilles(tmp_path):
    db_path = tmp_path / "legacy247.sim"
    rebind_engine(db_path)
    init_db()
    from backend.seed import seed_database
    from backend.seed_data import temporary_seed_profile

    with temporary_seed_profile("empty"):
        seed_database(force=True)

    engine, Session = _session_for(db_path)
    try:
        with Session() as db:
            from backend.models import NationRating

            extra = db.scalar(select(Nation).where(Nation.name == "Zanzibar"))
            assert extra is not None
            rating = db.get(NationRating, extra.id)
            if rating is not None:
                db.delete(rating)
            db.delete(extra)
            db.add(
                Nation(
                    name="Netherlands Antilles",
                    abbreviation="ANT",
                    continent="North America",
                    region="NAMER",
                    baseball_quality=0,
                    population=0,
                    gdp_per_capita=18000,
                )
            )
            db.commit()

        with Session() as db:
            assert db.scalar(select(Nation).where(Nation.name == "Zanzibar")) is None
            assert db.scalar(select(Nation).where(Nation.name == "Netherlands Antilles")) is not None
            changed = migrate_nations_to_geography(db)
            db.commit()
            assert changed is True
            names = {n.name for n in db.scalars(select(Nation)).all()}
            assert "Zanzibar" in names
            assert "Netherlands Antilles" not in names
            generator = get_name_generator()
            generator.ensure_loaded()
            assert len(names) == len(generator.nations)
            assert names == {p.name for p in generator.nations.values()}
    finally:
        engine.dispose()


def test_migrate_repairs_olympics_entry_config_nation_ids(tmp_path):
    db_path = tmp_path / "oly.sim"
    rebind_engine(db_path)
    init_db()
    from backend.seed import seed_database
    from backend.seed_data import temporary_seed_profile

    with temporary_seed_profile("olympics"):
        seed_database(force=True)

    engine, Session = _session_for(db_path)
    try:
        with Session() as db:
            tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "OLY"))
            if tournament is None:
                tournament = db.scalar(select(Tournament).where(Tournament.name.ilike("%Olympic%")))
            assert tournament is not None
            tournament_id = tournament.id
            config = dict(tournament.entry_config or {})
            ids = list(config.get("nation_ids") or [])
            assert len(ids) >= 200
            tournament.entry_config = {"nation_ids": ids[:-1]}
            db.commit()

        with Session() as db:
            assert migrate_nations_to_geography(db) is True
            db.commit()
            tournament = db.get(Tournament, tournament_id)
            nation_count = len(db.scalars(select(Nation)).all())
            assert len((tournament.entry_config or {}).get("nation_ids") or []) == nation_count
    finally:
        engine.dispose()


def test_ensure_builtin_templates_rewrites_when_stamp_stale(tmp_path, monkeypatch):
    templates = tmp_path / "templates"
    templates.mkdir()
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    monkeypatch.setenv("OOTP_SAVES_DIR", str(tmp_path / "saves"))
    from backend.config import get_settings

    get_settings.cache_clear()

    empty = templates / "empty.sim"
    world_io._seed_database_at_path(empty, profile="empty")
    engine, Session = _session_for(empty)
    try:
        with Session() as db:
            Base.metadata.create_all(bind=engine, tables=[WorldMeta.__table__])
            world_io.upsert_world_meta(
                db, name="Empty World", kind="template", source_template="empty", touch_saved=True
            )
            db.commit()
            nation_count = len(db.scalars(select(Nation)).all())
    finally:
        engine.dispose()

    assert nation_count == 256
    import shutil

    for builtin in BUILTIN_TEMPLATES:
        dest = templates / builtin["filename"]
        if not dest.exists():
            shutil.copy2(empty, dest)

    (templates / world_io.GEOGRAPHY_STAMP_NAME).write_text("stale-stamp\n", encoding="utf-8")
    assert world_io._builtin_templates_stale() is True

    monkeypatch.setattr(
        world_io,
        "BUILTIN_TEMPLATES",
        [b for b in BUILTIN_TEMPLATES if b["id"] == "empty"],
    )
    world_io.ensure_builtin_templates()
    assert world_io._builtin_templates_stale() is False

    with sqlite3.connect(empty) as conn:
        count = conn.execute("SELECT COUNT(*) FROM nations").fetchone()[0]
    assert count == 256

    get_settings.cache_clear()


def test_geography_nation_count_is_256():
    generator = get_name_generator()
    generator.ensure_loaded()
    assert len(generator.nations) == 256
    assert olympics_spec()["stages"][0]["config"].get("team_count") == 256


def test_migrate_renames_virgin_islands_alias_in_place(tmp_path):
    """SIM-467: Virgin Islands → US Virgin Islands keeps the same Nation row/id."""
    from backend.models import Team
    from backend.region_data import canonicalize_nation_name

    assert canonicalize_nation_name("Virgin Islands") == "US Virgin Islands"

    db_path = tmp_path / "usvi.sim"
    rebind_engine(db_path)
    init_db()
    from backend.seed import seed_database
    from backend.seed_data import temporary_seed_profile

    with temporary_seed_profile("empty"):
        seed_database(force=True)

    engine, Session = _session_for(db_path)
    try:
        with Session() as db:
            nation = db.scalar(select(Nation).where(Nation.name == "US Virgin Islands"))
            assert nation is not None
            nation_id = nation.id
            abbr = nation.abbreviation
            assert abbr == "VIR"
            # Simulate a pre-rename save label.
            nation.name = "Virgin Islands"
            db.add(
                Team(
                    name="Virgin Islands",
                    nick_name="Nationals",
                    abbreviation="VIR",
                    country="Virgin Islands",
                )
            )
            db.commit()

        with Session() as db:
            assert migrate_nations_to_geography(db) is True
            db.commit()
            renamed = db.scalar(select(Nation).where(Nation.id == nation_id))
            assert renamed is not None
            assert renamed.name == "US Virgin Islands"
            assert renamed.abbreviation == "VIR"
            assert db.scalar(select(Nation).where(Nation.name == "Virgin Islands")) is None
            team = db.scalar(select(Team).where(Team.abbreviation == "VIR"))
            assert team is not None
            assert team.name == "US Virgin Islands"
            assert team.country == "US Virgin Islands"
            bvi = db.scalar(select(Nation).where(Nation.name == "British Virgin Islands"))
            assert bvi is not None
            assert bvi.abbreviation == "VGB"
    finally:
        engine.dispose()
