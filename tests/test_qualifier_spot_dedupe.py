"""SIM-44: duplicate GAC qualifier berths (spots=1 appearing more than once)."""

from __future__ import annotations

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament
from backend.postseason_seed import (
    GAC_TOURNAMENT_ABBR,
    _ensure_gac_qualifier_spots,
    repair_duplicate_qualifier_spots,
)
from backend.seed import seed_database
from backend.tournament_recurrence import build_clone_payload
from sqlalchemy import select


def _gac_and_playoff(db):
    gac = db.scalar(select(Tournament).where(Tournament.abbreviation == GAC_TOURNAMENT_ABBR))
    playoff = db.scalar(
        select(Tournament).where(Tournament.type == "postseason_i").order_by(Tournament.id.asc())
    )
    return gac, playoff


def test_ensure_gac_qualifier_spots_is_idempotent() -> None:
    seed_database()
    db = SessionLocal()
    try:
        gac, playoff = _gac_and_playoff(db)
        assert gac is not None and playoff is not None
        qualifiers = [
            {"qualifier_type": "tournament_winner", "spots": 1},
            {"qualifier_type": "league_at_large", "spots": 1},
        ]
        _ensure_gac_qualifier_spots(db, gac, playoff, qualifiers, start_season=gac.season)
        db.flush()
        before = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id == playoff.id,
                    QualifierSpot.qualifier_type.in_(("tournament_winner", "league_at_large")),
                )
            ).all()
        )
        _ensure_gac_qualifier_spots(db, gac, playoff, qualifiers, start_season=gac.season)
        db.flush()
        after = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id == playoff.id,
                    QualifierSpot.qualifier_type.in_(("tournament_winner", "league_at_large")),
                )
            ).all()
        )
        assert len(after) == len(before)
        types = [spot.qualifier_type for spot in after if spot.target_tournament_id == gac.id]
        assert types.count("tournament_winner") == 1
        assert types.count("league_at_large") == 1
    finally:
        db.close()


def test_unbound_clone_plus_ensure_does_not_duplicate() -> None:
    seed_database()
    db = SessionLocal()
    try:
        gac, playoff = _gac_and_playoff(db)
        assert gac is not None and playoff is not None
        db.add(
            QualifierSpot(
                target_season=gac.season,
                target_tournament_id=None,
                source_tournament_id=playoff.id,
                source_league_id=playoff.league_id,
                qualifier_type="tournament_winner",
                spots=1,
                notes="cloned unbound",
                status="pending",
            )
        )
        db.flush()
        _ensure_gac_qualifier_spots(
            db,
            gac,
            playoff,
            [{"qualifier_type": "tournament_winner", "spots": 1}],
            start_season=gac.season,
        )
        repair_duplicate_qualifier_spots(db)
        db.flush()
        rows = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id == playoff.id,
                    QualifierSpot.qualifier_type == "tournament_winner",
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].target_tournament_id == gac.id
        assert rows[0].spots == 1
    finally:
        db.close()


def test_repair_collapses_pending_duplicate_gac_rows() -> None:
    seed_database()
    db = SessionLocal()
    try:
        gac, playoff = _gac_and_playoff(db)
        assert gac is not None and playoff is not None
        db.add(
            QualifierSpot(
                target_season=gac.season,
                target_tournament_id=gac.id,
                source_tournament_id=playoff.id,
                source_league_id=playoff.league_id,
                qualifier_type="tournament_winner",
                spots=1,
                notes="duplicate pending",
                status="pending",
            )
        )
        db.flush()
        assert repair_duplicate_qualifier_spots(db) is True
        rows = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id == playoff.id,
                    QualifierSpot.qualifier_type == "tournament_winner",
                    QualifierSpot.target_tournament_id == gac.id,
                )
            ).all()
        )
        assert len(rows) == 1
    finally:
        db.close()


def test_recurrence_clone_plus_create_does_not_double_gac_berths() -> None:
    seed_database()
    db = SessionLocal()
    try:
        gac, playoff = _gac_and_playoff(db)
        assert gac is not None and playoff is not None
        next_season = int(playoff.season) + 50
        next_gac = create_tournament_from_payload(
            db,
            {
                "name": "Global Assembly of Champions",
                "type": "gac",
                "phase": "postseason_ii",
                "season": next_season,
                "team_source": "club",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "single_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 7},
                    }
                ],
            },
        )
        db.flush()
        payload = build_clone_payload(db, playoff, season=next_season)
        clone = create_tournament_from_payload(db, payload)
        db.flush()
        _ensure_gac_qualifier_spots(
            db,
            next_gac,
            clone,
            [
                {"qualifier_type": "tournament_winner", "spots": 1},
                {"qualifier_type": "league_at_large", "spots": 1},
            ],
            start_season=next_season,
        )
        repair_duplicate_qualifier_spots(db)
        db.flush()
        rows = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == clone.id)).all()
        )
        types = [spot.qualifier_type for spot in rows]
        assert types.count("tournament_winner") == 1
        assert types.count("league_at_large") == 1
        assert all(spot.target_tournament_id == next_gac.id for spot in rows)
        assert all(spot.spots == 1 for spot in rows)
    finally:
        db.close()
