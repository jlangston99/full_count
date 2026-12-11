"""SQLite rejects IN lists past ~999 binds. Season skill loads must stay under that."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.database import Base
from backend.sim.engine import ensure_season_skills_and_stats
from backend.sql_chunks import SQLITE_IN_CHUNK, iter_id_chunks


def test_iter_id_chunks_stays_under_sqlite_limit():
    chunks = list(iter_id_chunks(range(1, 2501)))
    assert all(len(chunk) <= SQLITE_IN_CHUNK for chunk in chunks)
    assert sum(len(chunk) for chunk in chunks) == 2500


def test_ensure_season_skills_accepts_more_ids_than_sqlite_allows():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    ids = list(range(1, 2001))
    with Session(engine) as db:
        skills, stats = ensure_season_skills_and_stats(db, ids, 2008, allow_writes=False)
    assert set(skills) == set(ids)
    assert set(stats) == set(ids)
