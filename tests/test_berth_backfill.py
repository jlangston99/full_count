"""SIM-51: chronological berth backfill and Stage 0 qualifying tiebreakers."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    Game,
    QualifierSpot,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim.tournament_engine import (
    assemble_tournament_from_qualifiers,
    sync_qualifier_spots_for_source_tournament,
)


def _gac_payload(season: int, *, team_count: int = 4, name: str = "Global Assembly of Champions"):
    return {
        "name": name,
        "abbreviation": "GAC",
        "type": "gac",
        "phase": "postseason_ii",
        "season": season,
        "team_source": "club",
        "stages": [
            {
                "stage_number": 1,
                "name": "Final Bracket",
                "format": "single_elim",
                "config": {"team_count": team_count, "seeded": True, "default_games": 7},
            }
        ],
    }


def _cup_payload(season: int, name: str, abbreviation: str, phase: str):
    return {
        "name": name,
        "abbreviation": abbreviation,
        "type": "league_cup",
        "phase": phase,
        "season": season,
        "team_source": "club",
        "stages": [
            {
                "stage_number": 1,
                "name": "Final",
                "format": "single_elim",
                "config": {"team_count": 8, "seeded": True, "default_games": 1},
            }
        ],
    }


def _club_teams(db, count: int) -> list[Team]:
    teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(count)).all())
    assert len(teams) >= count
    return teams


def _add_entries(db, tournament: Tournament, teams: list[Team], *, champion: Team) -> TournamentStage:
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="champion" if team.id == champion.id else "eliminated",
            )
        )
    tournament.status = "complete"
    db.flush()
    return stage


def _final_game(db, tournament: Tournament, stage: TournamentStage, winner: Team, loser: Team, *, round_number: int = 3) -> None:
    game = Game(
        league_id=None,
        tournament_id=tournament.id,
        home_team_id=winner.id,
        away_team_id=loser.id,
        date=date(tournament.season, 6, 1),
        season=tournament.season,
        home_score=5,
        away_score=1,
        status="final",
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            bracket_slot=f"R{round_number}-F",
            game_id=game.id,
            round_number=round_number,
            home_team_id=winner.id,
            away_team_id=loser.id,
        )
    )
    db.flush()


def _elim_game(
    db,
    tournament: Tournament,
    stage: TournamentStage,
    winner: Team,
    loser: Team,
    *,
    round_number: int,
    slot: str,
) -> None:
    game = Game(
        league_id=None,
        tournament_id=tournament.id,
        home_team_id=winner.id,
        away_team_id=loser.id,
        date=date(tournament.season, 5, round_number),
        season=tournament.season,
        home_score=4,
        away_score=2,
        status="final",
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            bracket_slot=slot,
            game_id=game.id,
            round_number=round_number,
            home_team_id=winner.id,
            away_team_id=loser.id,
        )
    )


def _add_eight_team_bracket(db, tournament: Tournament, teams: list[Team]) -> None:
    """1st, 2nd, T-3 (2), T-5 (4) via QF / SF / final games."""
    champ, runner, sf_a, sf_b, qf1, qf2, qf3, qf4 = teams
    stage = _add_entries(db, tournament, teams, champion=champ)
    _elim_game(db, tournament, stage, champ, qf1, round_number=1, slot="R1-M1")
    _elim_game(db, tournament, stage, runner, qf2, round_number=1, slot="R1-M2")
    _elim_game(db, tournament, stage, sf_a, qf3, round_number=1, slot="R1-M3")
    _elim_game(db, tournament, stage, sf_b, qf4, round_number=1, slot="R1-M4")
    _elim_game(db, tournament, stage, champ, sf_a, round_number=2, slot="R2-M1")
    _elim_game(db, tournament, stage, runner, sf_b, round_number=2, slot="R2-M2")
    _final_game(db, tournament, stage, champ, runner, round_number=3)


def _berth(db, *, source: Tournament, target: Tournament, qualifier_type: str, spots: int = 1) -> QualifierSpot:
    spot = QualifierSpot(
        target_season=target.season,
        target_tournament_id=target.id,
        target_series_key="abbr:gac",
        source_tournament_id=source.id,
        qualifier_type=qualifier_type,
        spots=spots,
        status="pending",
    )
    db.add(spot)
    db.flush()
    return spot


def test_already_berthed_winner_passes_top_two_spots_to_second_and_third() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2210
        teams = _club_teams(db, 4)
        early_winner, second, third, fourth = teams
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=4))
        early = create_tournament_from_payload(
            db, _cup_payload(season, "Early Cup", "EARLY", "preseason_phase_i")
        )
        later = create_tournament_from_payload(
            db, _cup_payload(season, "Later Cup", "LATER", "preseason_phase_ii")
        )
        db.flush()

        early_stage = _add_entries(db, early, [early_winner, second], champion=early_winner)
        _final_game(db, early, early_stage, early_winner, second)

        later_stage = _add_entries(db, later, teams, champion=early_winner)
        _final_game(db, later, later_stage, early_winner, second)

        _berth(db, source=early, target=gac, qualifier_type="tournament_winner")
        _berth(db, source=later, target=gac, qualifier_type="tournament_winner")
        _berth(db, source=later, target=gac, qualifier_type="tournament_runner_up")
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        field = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == gac.id)).all()
        }
        assert early_winner.id in field
        assert second.id in field
        assert third.id in field
        assert fourth.id not in field
        stage0 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == gac.id,
                TournamentStage.stage_number == 0,
            )
        )
        assert stage0 is None
    finally:
        db.close()


def test_prior_year_clinches_cascade_later_winner_and_runner_up() -> None:
    """A club that already clinched last year cannot also take this year's cup bids."""
    seed_database()
    db = SessionLocal()
    try:
        season = 2214
        teams = _club_teams(db, 4)
        champ, second, third, fourth = teams
        prior = create_tournament_from_payload(db, _gac_payload(season - 1, team_count=4, name="Prior GAC"))
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=4))
        later = create_tournament_from_payload(
            db, _cup_payload(season, "WorldWide Fight", "WWF", "preseason_phase_iii")
        )
        db.flush()
        prior_stage = _add_entries(db, prior, teams, champion=champ)
        _final_game(db, prior, prior_stage, champ, second)
        later_stage = _add_entries(db, later, teams, champion=champ)
        _final_game(db, later, later_stage, champ, second)

        prior_spot = _berth(db, source=prior, target=gac, qualifier_type="tournament_winner")
        winner_spot = _berth(db, source=later, target=gac, qualifier_type="tournament_winner")
        runner_spot = _berth(db, source=later, target=gac, qualifier_type="tournament_runner_up")
        prior_spot.assigned_team_id = champ.id
        prior_spot.status = "confirmed"
        prior_spot.fill_state = "in"
        winner_spot.assigned_team_id = champ.id
        winner_spot.status = "confirmed"
        winner_spot.fill_state = "in"
        runner_spot.assigned_team_id = second.id
        runner_spot.status = "confirmed"
        runner_spot.fill_state = "in"
        db.flush()

        from backend.serializers import qualifier_spot_payloads

        rows = {row["id"]: row for row in qualifier_spot_payloads(db, [prior_spot, winner_spot, runner_spot])}
        assert rows[prior_spot.id]["assigned_team"]["id"] == champ.id
        assert rows[winner_spot.id]["assigned_team"]["id"] == second.id
        assert rows[winner_spot.id]["fill_state"] == "backfilled"
        assert rows[runner_spot.id]["assigned_team"]["id"] == third.id
        assert rows[runner_spot.id]["fill_state"] == "backfilled"

        from backend.sim.berth_backfill import repair_chronological_berth_assignments

        assert repair_chronological_berth_assignments(db) is True
        db.refresh(winner_spot)
        db.refresh(runner_spot)
        assert winner_spot.assigned_team_id == second.id
        assert winner_spot.fill_state == "backfilled"
        assert runner_spot.assigned_team_id == third.id
        assert runner_spot.fill_state == "backfilled"
        assert fourth.id not in {winner_spot.assigned_team_id, runner_spot.assigned_team_id, prior_spot.assigned_team_id}
    finally:
        db.close()


def test_mini_table_ranks_tied_leftovers_by_head_to_head() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2215
        teams = _club_teams(db, 4)
        _champ, _second, left, right = teams
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=4))
        cup = create_tournament_from_payload(
            db, _cup_payload(season, "Tie Cup", "TIE", "preseason_phase_i")
        )
        db.flush()
        stage = _add_entries(db, cup, teams, champion=teams[0])
        _final_game(db, cup, stage, left, right)
        spot = _berth(db, source=cup, target=gac, qualifier_type="tournament_top_n", spots=1)
        db.flush()
        from backend.sim.berth_backfill import _mini_table_bands

        bands = _mini_table_bands(db, spot, [left, right])
        assert bands[0][1][0].id == left.id
        assert bands[0][2] is False
    finally:
        db.close()


def test_two_team_split_mini_table_stays_tied() -> None:
    """A 1-1 two-club mini table is still tied — they play, run diff does not decide."""
    seed_database()
    db = SessionLocal()
    try:
        season = 2216
        teams = _club_teams(db, 4)
        _champ, _second, left, right = teams
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=4))
        cup = create_tournament_from_payload(
            db, _cup_payload(season, "Split Cup", "SPLIT", "preseason_phase_i")
        )
        db.flush()
        stage = _add_entries(db, cup, teams, champion=teams[0])
        _final_game(db, cup, stage, left, right, round_number=1)
        _final_game(db, cup, stage, right, left, round_number=2)
        spot = _berth(db, source=cup, target=gac, qualifier_type="tournament_top_n", spots=1)
        db.flush()
        from backend.sim.berth_backfill import _mini_table_bands, _split_by_mini_table

        bands = _mini_table_bands(db, spot, [left, right])
        assert len(bands) == 1
        assert bands[0][2] is True
        assert {team.id for team in bands[0][1]} == {left.id, right.id}
        assert _split_by_mini_table(db, spot, [left, right], 1) is None
    finally:
        db.close()


def test_later_berth_cancels_pending_fifth_place_tiebreaker() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2211
        teams = _club_teams(db, 9)
        eight = teams[:8]
        later_winner = teams[8]
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=5))
        early = create_tournament_from_payload(
            db, _cup_payload(season, "Eight Team Cup", "EIGHT", "preseason_phase_i")
        )
        later = create_tournament_from_payload(
            db, _cup_payload(season, "Fill Cup", "FILL", "preseason_phase_ii")
        )
        db.flush()
        _add_eight_team_bracket(db, early, eight)
        later_stage = _add_entries(db, later, [later_winner, eight[0]], champion=later_winner)
        _final_game(db, later, later_stage, later_winner, eight[0])

        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        _berth(db, source=later, target=gac, qualifier_type="tournament_winner")
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        stage0 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == gac.id,
                TournamentStage.stage_number == 0,
            )
        )
        assert stage0 is None
        field = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == gac.id)).all()
        }
        assert later_winner.id in field
        assert eight[0].id in field
        assert eight[1].id in field
        assert len(field) == 5
    finally:
        db.close()


def test_fifth_place_tie_creates_named_stage_zero_one_game_groups() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2212
        eight = _club_teams(db, 8)
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=5))
        early = create_tournament_from_payload(
            db, _cup_payload(season, "Eight Team Cup", "EIGHT", "preseason_phase_i")
        )
        db.flush()
        _add_eight_team_bracket(db, early, eight)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        stage0 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == gac.id,
                TournamentStage.stage_number == 0,
            )
        )
        assert stage0 is not None
        assert stage0.name == "GAC Qualifying Tiebreaker"
        assert stage0.format == "pool_play"
        assert (stage0.config or {}).get("games_per_pair") == 1
        groups = list(db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage0.id)).all())
        assert [group.name for group in groups] == ["Eight Team Cup"]
        group_teams = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage0.id)).all()
        }
        assert group_teams == {eight[4].id, eight[5].id, eight[6].id, eight[7].id}
        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage0.id)
            ).all()
        )
        assert len(rules) == 1
        assert rules[0].qualifier_type == "top_n"
        assert rules[0].spots == 1
        main = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == gac.id,
                TournamentStage.stage_number == 1,
            )
        )
        main_teams = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == main.id)).all()
        }
        assert main_teams == {eight[0].id, eight[1].id, eight[2].id, eight[3].id}
    finally:
        db.close()


def test_source_finish_does_not_create_destination_tiebreaker() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2213
        eight = _club_teams(db, 8)
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=5))
        early = create_tournament_from_payload(
            db, _cup_payload(season, "Eight Team Cup", "EIGHT", "preseason_phase_i")
        )
        db.flush()
        _add_eight_team_bracket(db, early, eight)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        db.flush()

        sync_qualifier_spots_for_source_tournament(db, early.id)
        db.flush()
        stage0 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == gac.id,
                TournamentStage.stage_number == 0,
            )
        )
        assert stage0 is None
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == gac.id)).all())
        assert entries == []
    finally:
        db.close()


def test_finish_band_payload_lists_every_team() -> None:
    """A 4-spot finish band must serialize every club in the band, not only first place."""
    seed_database()
    db = SessionLocal()
    try:
        season = 2220
        teams = _club_teams(db, 4)
        source = create_tournament_from_payload(
            db,
            {
                "name": "Conference Pool",
                "abbreviation": "CONF",
                "type": "international",
                "phase": "intl_phase_i",
                "season": season,
                "team_source": "club",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Conference",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Conference"}], "games_per_pair": 1},
                        "groups": [{"name": "Conference"}],
                    }
                ],
            },
        )
        target = create_tournament_from_payload(db, _gac_payload(season + 1, team_count=4, name="Next Conference"))
        db.flush()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == source.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=source.id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        source.status = "complete"
        db.flush()
        spot = QualifierSpot(
            target_season=target.season,
            target_tournament_id=target.id,
            source_tournament_id=source.id,
            source_stage_number=1,
            qualifier_type="finish_band",
            spots=4,
            place_from=1,
            place_to=4,
            status="pending",
        )
        db.add(spot)
        db.flush()

        from backend.serializers import qualifier_spot_payloads

        row = qualifier_spot_payloads(db, [spot])[0]
        ids = [team["id"] for team in row["assigned_teams"]]
        assert len(ids) == 4
        assert set(ids) == {team.id for team in teams}
        assert row["assigned_team"]["id"] == ids[0]
        assert row["spots"] == 4
    finally:
        db.close()


def test_mini_table_games_loads_league_regular_season_without_select_all() -> None:
    """League-source leftover ranking must execute the Select, not call .all() on it."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.sim.berth_backfill import _mini_table_games

        team = db.scalar(select(Team).where(Team.league_id.isnot(None)))
        assert team is not None
        spot = QualifierSpot(
            target_season=2003,
            source_league_id=team.league_id,
            qualifier_type="league_table",
            spots=1,
            status="pending",
        )
        games = _mini_table_games(db, spot)
        assert isinstance(games, list)
    finally:
        db.close()
