"""SIM-48: this edition / next edition tournament berths."""

from __future__ import annotations

from backend.creation import create_tournament_from_payload, import_tournament_from_csv_text, update_tournament_from_payload
from backend.database import SessionLocal
from backend.models import QualifierSpot, Team, Tournament, TournamentEntry, TournamentStage
from backend.postseason_seed import repair_duplicate_qualifier_spots
from backend.seed import seed_database
from backend.sim.tournament_engine import assemble_tournament_from_qualifiers
from backend.tournament_recurrence import build_clone_payload
from sqlalchemy import select


def _gac_payload(season: int, *, qualifier_spots=None, name="Global Assembly of Champions"):
    payload = {
        "name": name,
        "abbreviation": "GAC",
        "type": "gac",
        "phase": "postseason_ii",
        "season": season,
        "team_source": "club",
        "is_recurring": True,
        "recurrence_years": 1,
        "stages": [
            {
                "stage_number": 1,
                "name": "Final Bracket",
                "format": "single_elim",
                "config": {"team_count": 4, "seeded": True, "default_games": 7},
            }
        ],
    }
    if qualifier_spots is not None:
        payload["qualifier_spots"] = qualifier_spots
    return payload


def _cup_payload(season: int, name: str, abbreviation: str, *, recurrence_years: int | None = None):
    payload = {
        "name": name,
        "abbreviation": abbreviation,
        "type": "league_cup",
        "phase": "preseason_phase_i",
        "season": season,
        "team_source": "club",
        "stages": [
            {
                "stage_number": 1,
                "name": "Final",
                "format": "single_elim",
                "config": {"team_count": 2, "seeded": True, "default_games": 1},
            }
        ],
    }
    if recurrence_years is not None:
        payload["is_recurring"] = True
        payload["recurrence_years"] = recurrence_years
    return payload


def test_next_edition_self_berth_stays_pending_until_edition_exists() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2100
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                        "notes": "Winner returns next year",
                    }
                ],
            ),
        )
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id)).all())
        assert len(spots) == 1
        assert spots[0].target_season == season + 1
        assert spots[0].target_tournament_id is None
        assert spots[0].target_series_key == "abbr:gac"
    finally:
        db.close()


def test_creating_next_gac_retargets_pending_berth_without_duplicate() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2101
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            ),
        )
        db.flush()
        next_gac = create_tournament_from_payload(db, _gac_payload(season + 1))
        db.flush()
        repair_duplicate_qualifier_spots(db)
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id)).all())
        assert len(spots) == 1
        assert spots[0].target_season == season + 1
        assert spots[0].target_tournament_id == next_gac.id
    finally:
        db.close()


def test_gac_winner_fills_next_edition_once_it_exists() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2102
        team = db.scalars(select(Team)).first()
        assert team is not None
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            ),
        )
        db.flush()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == gac.id))
        db.add(
            TournamentEntry(
                tournament_id=gac.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=1,
                status="champion",
            )
        )
        db.flush()
        next_gac = create_tournament_from_payload(db, _gac_payload(season + 1))
        db.flush()
        assemble_tournament_from_qualifiers(db, next_gac)
        db.flush()
        spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id))
        assert spot.target_tournament_id == next_gac.id
        assert spot.assigned_team_id == team.id
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == next_gac.id)).all())
        assert [entry.team_id for entry in entries] == [team.id]
    finally:
        db.close()


def test_same_edition_berth_still_binds_this_year() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2103
        cup_b = create_tournament_from_payload(db, _cup_payload(season, "Cup B", "CUPB"))
        db.flush()
        cup_a = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Cup A", "CUPA"),
                "qualifier_spots": [
                    {
                        "edition": "this",
                        "target_series_key": "abbr:cupb",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == cup_a.id)).all())
        assert len(spots) == 1
        assert spots[0].target_season == season
        assert spots[0].target_tournament_id == cup_b.id
    finally:
        db.close()


def test_recurrence_clone_preserves_next_edition_offset() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2104
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            ),
        )
        db.flush()
        payload = build_clone_payload(db, gac, season=season + 1)
        cloned_spots = payload["qualifier_spots"]
        assert len(cloned_spots) == 1
        assert cloned_spots[0]["target_season"] == season + 2
        assert cloned_spots[0]["target_tournament_id"] is None
        clone = create_tournament_from_payload(db, payload)
        db.flush()
        clone_spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == clone.id)).all())
        assert len(clone_spots) == 1
        assert clone_spots[0].target_season == season + 2
        original = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id))
        assert original.target_tournament_id == clone.id
    finally:
        db.close()


def test_repair_does_not_flatten_next_edition_gac_berth() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2105
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            ),
        )
        db.flush()
        next_gac = create_tournament_from_payload(db, _gac_payload(season + 1))
        db.flush()
        assert repair_duplicate_qualifier_spots(db) in {True, False}
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id)).all())
        assert len(spots) == 1
        assert spots[0].target_tournament_id == next_gac.id
        assert spots[0].target_season == season + 1
    finally:
        db.close()


def test_edit_can_switch_this_edition_to_next() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2106
        gac = create_tournament_from_payload(
            db,
            _gac_payload(
                season,
                qualifier_spots=[
                    {
                        "edition": "this",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            ),
        )
        db.flush()
        spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == gac.id))
        assert spot.target_season == season
        assert spot.target_tournament_id == gac.id
        update_tournament_from_payload(
            db,
            gac.id,
            {
                "qualifier_spots": [
                    {
                        "id": spot.id,
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ]
            },
        )
        db.flush()
        db.refresh(spot)
        assert spot.target_season == season + 1
        assert spot.target_tournament_id is None
    finally:
        db.close()


def test_csv_round_trips_target_season() -> None:
    seed_database()
    db = SessionLocal()
    try:
        csv_text = """tournament_name,type,season,phase,is_recurring,recurrence_years
CSV Next Cup,league_cup,2107,preseason_phase_i,true,1

stage_number,stage_name,format,config_json
1,Final,single_elim,"{""team_count"":2}"

stage,from_group,qualifier_type,spots,to_stage,to_group

target_tournament_id,target_season,qualifier_type,spots,notes
,2108,tournament_winner,1,CSV next edition
"""
        tournament = import_tournament_from_csv_text(db, csv_text)
        db.flush()
        spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == tournament.id)).all()
        )
        assert len(spots) == 1
        assert spots[0].target_season == 2108
        assert spots[0].target_tournament_id is None
        assert spots[0].qualifier_type == "tournament_winner"
    finally:
        db.close()


def test_biennial_source_next_edition_covers_two_yearly_destinations() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2110
        create_tournament_from_payload(db, _cup_payload(season, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Biennial Cup X", "CUPX", recurrence_years=2),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        seasons = sorted(spot.target_season for spot in spots)
        assert seasons == [season + 1, season + 2]
        assert all(spot.target_tournament_id is None for spot in spots)
        assert all(spot.target_series_key == "abbr:cupy" for spot in spots)
    finally:
        db.close()


def test_biennial_winner_fills_next_two_yearly_destinations() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2111
        team = db.scalars(select(Team)).first()
        assert team is not None
        create_tournament_from_payload(db, _cup_payload(season, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Biennial Cup X", "CUPX", recurrence_years=2),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == source.id))
        db.add(
            TournamentEntry(
                tournament_id=source.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=1,
                status="champion",
            )
        )
        db.flush()
        y1 = create_tournament_from_payload(db, _cup_payload(season + 1, "Yearly Cup Y", "CUPY", recurrence_years=1))
        y2 = create_tournament_from_payload(db, _cup_payload(season + 2, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        assemble_tournament_from_qualifiers(db, y1)
        assemble_tournament_from_qualifiers(db, y2)
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert {spot.target_tournament_id for spot in spots} == {y1.id, y2.id}
        assert {spot.assigned_team_id for spot in spots} == {team.id}
        for destination in (y1, y2):
            entries = list(
                db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == destination.id)).all()
            )
            assert [entry.team_id for entry in entries] == [team.id]
    finally:
        db.close()


def test_biennial_self_next_edition_only_covers_next_playing_year() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2112
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Biennial Self Cup", "BSC", recurrence_years=2),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "__self__",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert [spot.target_season for spot in spots] == [season + 2]
        assert spots[0].target_tournament_id is None
    finally:
        db.close()


def test_recurrence_clone_preserves_cadence_gap_offsets() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2113
        create_tournament_from_payload(db, _cup_payload(season, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Biennial Cup X", "CUPX", recurrence_years=2),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        payload = build_clone_payload(db, source, season=season + 2)
        cloned_seasons = sorted(row["target_season"] for row in payload["qualifier_spots"])
        assert cloned_seasons == [season + 3, season + 4]
        clone = create_tournament_from_payload(db, payload)
        db.flush()
        clone_spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == clone.id)).all())
        assert sorted(spot.target_season for spot in clone_spots) == [season + 3, season + 4]
        original = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert len(original) == 2
    finally:
        db.close()


def test_repair_does_not_collapse_cadence_gap_spots() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2114
        create_tournament_from_payload(db, _cup_payload(season, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Biennial Cup X", "CUPX", recurrence_years=2),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        create_tournament_from_payload(db, _cup_payload(season + 1, "Yearly Cup Y", "CUPY", recurrence_years=1))
        create_tournament_from_payload(db, _cup_payload(season + 2, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        repair_duplicate_qualifier_spots(db)
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert sorted(spot.target_season for spot in spots) == [season + 1, season + 2]
        assert len({spot.target_tournament_id for spot in spots}) == 2
    finally:
        db.close()


def test_edit_expands_yearly_next_edition_when_source_becomes_biennial() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2115
        create_tournament_from_payload(db, _cup_payload(season, "Yearly Cup Y", "CUPY", recurrence_years=1))
        db.flush()
        source = create_tournament_from_payload(
            db,
            {
                **_cup_payload(season, "Cup X", "CUPX", recurrence_years=1),
                "qualifier_spots": [
                    {
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert [spot.target_season for spot in spots] == [season + 1]
        source.is_recurring = True
        source.recurrence_years = 2
        db.flush()
        update_tournament_from_payload(
            db,
            source.id,
            {
                "is_recurring": True,
                "recurrence_years": 2,
                "qualifier_spots": [
                    {
                        "id": spots[0].id,
                        "edition": "next",
                        "target_series_key": "abbr:cupy",
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                    }
                ],
            },
        )
        db.flush()
        updated = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all())
        assert sorted(spot.target_season for spot in updated) == [season + 1, season + 2]
    finally:
        db.close()
