"""GAC create/update authoring normalization."""

from __future__ import annotations

from backend.creation import (
    _looks_like_gac_tournament,
    _normalize_gac_payload,
    create_tournament_from_payload,
)
from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament
from backend.seed import seed_database
from sqlalchemy import select


def test_normalize_gac_payload_fixes_inverted_type_phase() -> None:
    out = _normalize_gac_payload(
        {
            "name": "Global Assembly of Champions",
            "type": "postseason_ii",
            "phase": "gac",
            "entry_config": {"league_ids": [1, 2], "rules": [{"spots": 1}]},
            "season": 2015,
        }
    )
    assert out["type"] == "gac"
    assert out["phase"] == "gac"
    assert out["abbreviation"] == "GAC"
    assert out["entry_config"] is None
    assert out["league_id"] is None


def test_normalize_gac_payload_leaves_normal_postseason_ii() -> None:
    payload = {
        "name": "Two League Cup",
        "type": "postseason_ii",
        "phase": "postseason_ii",
        "entry_config": {"league_ids": [1]},
        "season": 2015,
    }
    assert _looks_like_gac_tournament(payload) is False
    assert _normalize_gac_payload(payload) is payload


def test_create_gac_wires_playoff_berths() -> None:
    seed_database()
    db = SessionLocal()
    try:
        playoffs = list(db.scalars(select(Tournament).where(Tournament.type == "postseason_i")).all())
        if len(playoffs) < 2:
            # Commissioner/empty profile: nothing to wire.
            return
        season = playoffs[0].season
        gac = create_tournament_from_payload(
            db,
            {
                "name": "Global Assembly of Champions",
                "type": "postseason_ii",
                "phase": "gac",
                "season": season + 100,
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
        db.commit()
        assert gac.type == "gac"
        assert gac.phase == "gac"
        assert gac.abbreviation == "GAC"
        assert gac.entry_config is None
        # No playoffs in season+100, so zero berths — create a playoff then re-create path via ensure.
        from backend.creation import _ensure_playoff_berths_for_gac

        # Copy playoffs into the GAC season for wiring.
        for playoff in playoffs[:2]:
            twin = Tournament(
                name=playoff.name,
                abbreviation=f"{playoff.abbreviation}X",
                type="postseason_i",
                team_source="club",
                season=gac.season,
                phase="postseason_i",
                league_id=playoff.league_id,
                status="upcoming",
                stage_count=1,
                is_recurring=True,
                recurrence_years=1,
            )
            db.add(twin)
        db.flush()
        _ensure_playoff_berths_for_gac(db, gac)
        db.commit()
        spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.target_tournament_id == gac.id)).all()
        )
        assert len(spots) == 4
        types = sorted(spot.qualifier_type for spot in spots)
        assert types == ["league_at_large", "league_at_large", "tournament_winner", "tournament_winner"]
    finally:
        db.close()
