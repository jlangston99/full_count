"""SIM-299: named berth recipes for cups, playoffs, and the next edition."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_league_from_payload, create_tournament_from_payload
from backend.database import SessionLocal
from backend.berth_recipes import apply_league_gac_table_berth, berth_recipe_payloads, league_gac_table_berth_summary, sync_berth_recipes
from backend.models import BerthRecipe, CurrentSeasonState, QualifierSpot, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.tournament_engine import assemble_tournament_from_qualifiers, resolve_qualifier_spots, sync_qualifier_spots_for_source_tournament
from backend.tournament_recurrence import build_clone_payload


def _event(season: int, name: str, abbreviation: str, *, phase: str = "preseason_phase_i", recurring: bool = False, league_id: int | None = None, recipes=None):
    payload = {
        "name": name,
        "abbreviation": abbreviation,
        "type": "postseason_i" if league_id else "league_cup",
        "phase": "postseason_i" if league_id else phase,
        "season": season,
        "team_source": "club",
        "stages": [
            {
                "stage_number": 1,
                "name": "Final",
                "format": "single_elim",
                "config": {"team_count": 4, "seeded": True, "default_games": 1},
            }
        ],
    }
    if league_id is not None:
        payload["league_id"] = league_id
    if recurring:
        payload["is_recurring"] = True
        payload["recurrence_years"] = 1
    if recipes is not None:
        payload["berth_recipes"] = recipes
    return payload


def _champion(db, tournament, team, *, runner_up=None):
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    db.add(
        TournamentEntry(
            tournament_id=tournament.id,
            stage_id=stage.id,
            team_id=team.id,
            seed=1,
            status="champion",
        )
    )
    if runner_up is not None:
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=runner_up.id,
                seed=2,
                status="eliminated",
            )
        )
    db.flush()
    return stage


def test_stage_champion_recipe_fills_this_edition_without_hand_edit() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2310
        dest = create_tournament_from_payload(db, _event(season, "Recipe World Cup", "RWC2310"))
        source = create_tournament_from_payload(
            db,
            _event(
                season,
                "Recipe Europe Cup",
                "REC2310",
                recipes=[
                    {
                        "kind": "champion",
                        "edition": "this",
                        "target_series_key": "abbr:rwc2310",
                        "source_stage_number": 1,
                    }
                ],
            ),
        )
        db.flush()
        team = db.scalars(select(Team).order_by(Team.id.asc())).first()
        assert team is not None
        _champion(db, source, team)
        spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id))
        assert spot is not None
        assert spot.recipe_id is not None
        assert spot.qualifier_type == "tournament_winner"
        assert spot.target_tournament_id == dest.id
        assert spot.assigned_team_id is None
        assert spot.fill_state == "pending"
        sync_qualifier_spots_for_source_tournament(db, source.id)
        db.refresh(spot)
        assert spot.assigned_team_id == team.id
        assert spot.fill_state == "in"
        assert spot.status == "confirmed"
    finally:
        db.close()


def test_next_edition_clone_copies_recipe_not_last_years_club() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2311
        source = create_tournament_from_payload(
            db,
            _event(
                season,
                "Recipe Return Cup",
                "RRC2311",
                recurring=True,
                recipes=[
                    {
                        "kind": "champion",
                        "edition": "next",
                        "target_series_key": "__self__",
                        "source_stage_number": 1,
                    }
                ],
            ),
        )
        db.flush()
        team = db.scalars(select(Team).order_by(Team.id.asc())).first()
        assert team is not None
        _champion(db, source, team)
        sync_qualifier_spots_for_source_tournament(db, source.id)
        db.flush()
        original = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id))
        assert original.assigned_team_id == team.id
        assert original.target_season == season + 1
        assert original.target_tournament_id is None

        cloned_payload = build_clone_payload(db, source, season=season + 1)
        assert cloned_payload["berth_recipes"][0]["kind"] == "champion"
        assert "assigned_team_id" not in cloned_payload["berth_recipes"][0]
        assert cloned_payload["qualifier_spots"] == []
        clone = create_tournament_from_payload(db, cloned_payload)
        db.flush()
        clone_spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == clone.id)).all()
        )
        assert clone_spots
        assert all(spot.assigned_team_id is None for spot in clone_spots)
        assert all(spot.fill_state == "pending" for spot in clone_spots)
        assert all(spot.assigned_team_id != team.id for spot in clone_spots)
        recipes = list(db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == clone.id)).all())
        assert len(recipes) == 1
        assert recipes[0].edition == "next"
    finally:
        db.close()


def test_duplicate_champion_is_backfilled_from_the_next_finisher() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2312
        dest = create_tournament_from_payload(db, _event(season, "Recipe October", "ROCT2312", phase="postseason_ii"))
        teams = list(db.scalars(select(Team).order_by(Team.id.asc()).limit(2)).all())
        assert len(teams) == 2
        recipe = {
            "kind": "champion",
            "edition": "this",
            "target_series_key": "abbr:roct2312",
            "source_stage_number": 1,
        }
        first = create_tournament_from_payload(
            db, _event(season, "Recipe Cup A", "RCA2312", recipes=[recipe])
        )
        second = create_tournament_from_payload(
            db, _event(season, "Recipe Cup B", "RCB2312", phase="preseason_phase_ii", recipes=[recipe])
        )
        db.flush()
        _champion(db, first, teams[0])
        _champion(db, second, teams[0], runner_up=teams[1])
        sync_qualifier_spots_for_source_tournament(db, first.id)
        sync_qualifier_spots_for_source_tournament(db, second.id)
        assemble_tournament_from_qualifiers(db, dest)
        db.flush()
        first_spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == first.id))
        second_spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == second.id))
        assert first_spot.fill_state == "in"
        assert first_spot.assigned_team_id == teams[0].id
        assert second_spot.fill_state == "backfilled"
        assert second_spot.assigned_team_id == teams[1].id
        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == dest.id)).all()
        )
        assert {entry.team_id for entry in entries} == {teams[0].id, teams[1].id}
    finally:
        db.close()


def _two_division_league(db, *, season: int, abbreviation: str):
    league = create_league_from_payload(
        db,
        {
            "name": f"Recipe League {abbreviation}",
            "abbreviation": abbreviation,
            "region": "Eastern Asia",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 100},
            "subleagues": [{"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]}],
            "teams": [
                {"name": f"{abbreviation} Alpha", "nick_name": "A", "abbreviation": f"{abbreviation[:2]}A", "country": "Japan", "city": "Tokyo", "division": "East", "subleague": "Main"},
                {"name": f"{abbreviation} Beta", "nick_name": "B", "abbreviation": f"{abbreviation[:2]}B", "country": "Japan", "city": "Osaka", "division": "East", "subleague": "Main"},
                {"name": f"{abbreviation} Gamma", "nick_name": "G", "abbreviation": f"{abbreviation[:2]}G", "country": "Japan", "city": "Nagoya", "division": "West", "subleague": "Main"},
                {"name": f"{abbreviation} Delta", "nick_name": "D", "abbreviation": f"{abbreviation[:2]}D", "country": "Japan", "city": "Fukuoka", "division": "West", "subleague": "Main"},
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id.asc())).all())
    records = [(60, 40), (40, 60), (55, 45), (45, 55)]
    for team, (wins, losses) in zip(teams, records, strict=True):
        team.wins, team.losses = wins, losses
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=season,
                league_id=league.id,
                division_id=team.division_id,
                wins=wins,
                losses=losses,
                final_standing=1,
                movement="stayed",
            )
        )
    db.flush()
    return league, teams


def test_league_playoff_recipe_is_division_winners_plus_wildcard() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2313
        league, teams = _two_division_league(db, season=season, abbreviation="RPL3")
        playoff = create_tournament_from_payload(
            db,
            _event(
                season,
                "Recipe Playoffs",
                "RPLF3",
                league_id=league.id,
                recipes=[
                    {
                        "kind": "league_playoff",
                        "edition": "this",
                        "target_series_key": "__self__",
                        "playoff_mode": "division_wildcards",
                        "wildcard_spots": 1,
                        "source_league_id": league.id,
                    }
                ],
            ),
        )
        db.flush()
        recipes = list(db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == playoff.id)).all())
        assert len(recipes) == 1
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == playoff.id)).all())
        assert len(spots) == 1
        assert spots[0].qualifier_type == "league_playoff"
        assert spots[0].spots == 3
        assert spots[0].fill_state == "pending"
        assemble_tournament_from_qualifiers(db, playoff)
        db.flush()
        db.refresh(spots[0])
        assert spots[0].fill_state == "in"
        entries = list(
            db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == playoff.id)
                .order_by(TournamentEntry.seed.asc())
            ).all()
        )
        # East winner, West winner, then the best club left out (Delta, 45 wins).
        assert [entry.team_id for entry in entries] == [teams[0].id, teams[2].id, teams[3].id]
    finally:
        db.close()


def test_league_playoff_recipe_top_n_uses_the_league_table() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2314
        league, teams = _two_division_league(db, season=season, abbreviation="RPL4")
        playoff = create_tournament_from_payload(
            db,
            _event(
                season,
                "Recipe Top Playoffs",
                "RPLT4",
                league_id=league.id,
                recipes=[
                    {
                        "kind": "league_playoff",
                        "edition": "this",
                        "target_series_key": "__self__",
                        "playoff_mode": "top_n",
                        "top_n": 2,
                        "source_league_id": league.id,
                    }
                ],
            ),
        )
        db.flush()
        spot = db.scalar(select(QualifierSpot).where(QualifierSpot.source_tournament_id == playoff.id))
        assert spot.qualifier_type == "league_top_n"
        assert spot.spots == 2
        assemble_tournament_from_qualifiers(db, playoff)
        db.flush()
        entries = list(
            db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == playoff.id)
                .order_by(TournamentEntry.seed.asc())
            ).all()
        )
        assert [entry.team_id for entry in entries] == [teams[0].id, teams[2].id]
    finally:
        db.close()


def test_league_table_recipe_sends_no_playoff_league_to_gac() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = int(db.get(CurrentSeasonState, 1).season)
        league, teams = _two_division_league(db, season=season, abbreviation="NTBL")
        gac = db.scalar(
            select(Tournament).where(Tournament.type == "gac", Tournament.season == season)
        )
        assert gac is not None
        sync_berth_recipes(
            db,
            gac,
            berth_recipe_payloads(db, gac.id)
            + [
                {
                    "kind": "league_table",
                    "edition": "this",
                    "target_series_key": "__self__",
                    "spots": 1,
                    "source_league_id": league.id,
                }
            ],
        )
        db.flush()
        spots = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_league_id == league.id,
                    QualifierSpot.qualifier_type == "league_champion",
                    QualifierSpot.source_tournament_id.is_(None),
                )
            ).all()
        )
        assert spots
        resolve_qualifier_spots(db, spots)
        db.flush()
        db.refresh(spots[0])
        assert spots[0].assigned_team_id == teams[0].id
    finally:
        db.close()


def test_apply_league_gac_table_berth_without_playoffs() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = int(db.get(CurrentSeasonState, 1).season)
        league, teams = _two_division_league(db, season=season, abbreviation="NTB2")
        apply_league_gac_table_berth(db, league, {"enabled": True, "spots": 1})
        assert league_gac_table_berth_summary(db, league.id)["enabled"] is True
        spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == league.id,
                QualifierSpot.source_tournament_id.is_(None),
            )
        )
        assert spot is not None
        assert spot.qualifier_type == "league_champion"
        apply_league_gac_table_berth(db, league, {"enabled": False, "spots": 1})
        leftover = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == league.id,
                QualifierSpot.source_tournament_id.is_(None),
                QualifierSpot.assigned_team_id.is_(None),
            )
        )
        assert leftover is None
        assert league_gac_table_berth_summary(db, league.id)["enabled"] is False
        apply_league_gac_table_berth(db, league, {"enabled": True, "spots": 1})
        spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == league.id,
                QualifierSpot.source_tournament_id.is_(None),
            )
        )
        resolve_qualifier_spots(db, [spot])
        db.flush()
        db.refresh(spot)
        assert spot.assigned_team_id == teams[0].id
    finally:
        db.close()

