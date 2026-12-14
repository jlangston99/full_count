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
# ---------------------------------------------------------------------------
# SIM-568: a club tied in two deferred ties plays them one after another
# ---------------------------------------------------------------------------


def _add_four_team_bracket(db, tournament: Tournament, teams: list[Team]) -> None:
    """1st, 2nd, T-3 (2) via SF / final games."""
    champ, runner, sf_a, sf_b = teams
    stage = _add_entries(db, tournament, teams, champion=champ)
    _elim_game(db, tournament, stage, champ, sf_a, round_number=1, slot="R1-M1")
    _elim_game(db, tournament, stage, runner, sf_b, round_number=1, slot="R1-M2")
    _final_game(db, tournament, stage, champ, runner, round_number=2)


def _tiebreaker_stages(db, tournament: Tournament) -> list[TournamentStage]:
    from backend.sim.berth_backfill import is_qualifying_tiebreaker_stage

    return [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number.asc())
        ).all()
        if is_qualifying_tiebreaker_stage(stage)
    ]


def _main_stage(db, tournament: Tournament) -> TournamentStage:
    stage = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
    )
    assert stage is not None
    return stage


def _stage_team_ids(db, stage: TournamentStage) -> list[int]:
    return [
        entry.team_id
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    ]


def _group_team_ids(db, stage: TournamentStage) -> dict[str, set[int]]:
    groups = {
        group.id: group.name
        for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    }
    by_name: dict[str, set[int]] = {name: set() for name in groups.values()}
    for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all():
        by_name[groups[entry.group_id]].add(entry.team_id)
    return by_name


def _finish_tiebreaker_stage(db, tournament: Tournament, stage: TournamentStage, ranking: dict[str, list[int]]) -> None:
    """Play every group as a round robin where earlier clubs in ranking beat later ones."""
    from backend.sim.tournament_engine import _advance_stage_entries

    groups = {
        group.name: group
        for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    }
    assert set(groups) == set(ranking)
    for name, order in ranking.items():
        group = groups[name]
        for i, winner_id in enumerate(order):
            for loser_id in order[i + 1 :]:
                game = Game(
                    league_id=None,
                    tournament_id=tournament.id,
                    home_team_id=winner_id,
                    away_team_id=loser_id,
                    date=date(tournament.season, 10, 1),
                    season=tournament.season,
                    home_score=6,
                    away_score=2,
                    status="final",
                    game_type="tournament",
                )
                db.add(game)
                db.flush()
                db.add(
                    TournamentGame(
                        stage_id=stage.id,
                        group_id=group.id,
                        bracket_slot=None,
                        game_id=game.id,
                        round_number=1,
                        home_team_id=winner_id,
                        away_team_id=loser_id,
                    )
                )
    db.flush()
    stage.status = "complete"
    _advance_stage_entries(db, stage)
    db.flush()


def _two_overlapping_cups(db, season: int, *, later_four_team: bool = False):
    """Early 8-club cup (tie for 5th: x, a5, a6, a7) and a later cup whose tie also holds x.

    Later cup is an 8-club bracket (tie for 5th: x, b5, b6, b7) or, with
    later_four_team, a 4-club bracket (tie for 3rd: x, b3).
    """
    pool = _club_teams(db, 20)
    early_teams = pool[0:8]
    x = early_teams[4]
    if later_four_team:
        later_teams = [pool[8], pool[9], x, pool[10]]
    else:
        later_teams = pool[8:12] + [x] + pool[12:15]
    unrelated = pool[15:19]
    return pool, early_teams, later_teams, unrelated, x


def test_sim568_plan_waves_keeps_unrelated_ties_together_and_chains_in_calendar_order() -> None:
    from types import SimpleNamespace

    from backend.sim.berth_backfill import plan_tiebreaker_waves

    def tie(*ids):
        return SimpleNamespace(teams=[SimpleNamespace(id=team_id) for team_id in ids])

    # 2005 GAC shape: American Cup (no overlap), Asian Club Cup, WorldWide Fight (shares Majuro).
    assert plan_tiebreaker_waves([tie(267, 270), tie(333, 336), tie(265, 294, 316, 323, 336)]) == [0, 0, 1]
    # Chain A-B (shares 2), B-C (shares 4): strictly one after another.
    assert plan_tiebreaker_waves([tie(1, 2), tie(2, 3, 4), tie(4, 5)]) == [0, 1, 2]
    # No overlap at all: one wave, exactly as before SIM-568.
    assert plan_tiebreaker_waves([tie(1, 2), tie(3, 4), tie(5, 6)]) == [0, 0, 0]


def test_sim568_team_in_two_ties_wins_first_and_is_dropped_from_later_tie() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2230
        pool, early_teams, later_teams, unrelated, x = _two_overlapping_cups(db, season)
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=14))
        early = create_tournament_from_payload(db, _cup_payload(season, "Asian Club Cup", "ACC", "preseason_phase_i"))
        later = create_tournament_from_payload(db, _cup_payload(season, "WorldWide Fight", "WWF", "preseason_phase_iii"))
        other = create_tournament_from_payload(db, _cup_payload(season, "American Cup", "AMRC", "preseason_phase_ii"))
        db.flush()
        _add_eight_team_bracket(db, early, early_teams)
        _add_eight_team_bracket(db, later, later_teams)
        _add_four_team_bracket(db, other, unrelated)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        _berth(db, source=other, target=gac, qualifier_type="tournament_top_n", spots=3)
        _berth(db, source=later, target=gac, qualifier_type="tournament_top_n", spots=6)
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()

        stages = _tiebreaker_stages(db, gac)
        assert [stage.stage_number for stage in stages] == [-1, 0]
        first, second = stages
        assert first.name == second.name == "GAC Qualifying Tiebreaker"
        assert (first.config or {}).get("tiebreaker_wave") == 1
        assert (second.config or {}).get("tiebreaker_wave_count") == 2
        # Wave 1: the early tie plus the unrelated tie, at the same time.
        assert _group_team_ids(db, first) == {
            "Asian Club Cup": {team.id for team in early_teams[4:8]},
            "American Cup": {unrelated[2].id, unrelated[3].id},
        }
        # Wave 2 waits: no groups, no entries yet, so x is never entered twice.
        assert _stage_team_ids(db, second) == []
        waiting = (second.config or {}).get("waiting_groups") or []
        assert [row["name"] for row in waiting] == ["WorldWide Fight"]
        assert waiting[0]["waiting_on"] == ["Asian Club Cup"]
        assert set(waiting[0]["candidate_team_ids"]) == {team.id for team in later_teams[4:8]}

        _finish_tiebreaker_stage(
            db,
            gac,
            first,
            {
                "Asian Club Cup": [x.id] + [team.id for team in early_teams[5:8]],
                "American Cup": [unrelated[2].id, unrelated[3].id],
            },
        )
        db.refresh(second)
        later_tie = {team.id for team in later_teams[5:8]}
        assert _group_team_ids(db, second) == {"WorldWide Fight": later_tie}
        assert "waiting_groups" not in (second.config or {})
        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == second.id)
            ).all()
        )
        assert [rule.spots for rule in rules] == [2]

        _finish_tiebreaker_stage(
            db, gac, second, {"WorldWide Fight": [team.id for team in later_teams[5:8]]}
        )
        main_ids = _stage_team_ids(db, _main_stage(db, gac))
        assert len(main_ids) == len(set(main_ids)) == 14
        assert x.id in main_ids
        assert later_teams[7].id not in main_ids
        for stage in stages:
            ids = _stage_team_ids(db, stage)
            assert len(ids) == len(set(ids))
    finally:
        db.close()


def test_sim568_team_in_two_ties_loses_first_and_still_plays_later_tie() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2231
        pool, early_teams, later_teams, _unrelated, x = _two_overlapping_cups(db, season)
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=12))
        early = create_tournament_from_payload(db, _cup_payload(season, "Asian Club Cup", "ACC", "preseason_phase_i"))
        later = create_tournament_from_payload(db, _cup_payload(season, "WorldWide Fight", "WWF", "preseason_phase_iii"))
        db.flush()
        _add_eight_team_bracket(db, early, early_teams)
        _add_eight_team_bracket(db, later, later_teams)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        _berth(db, source=later, target=gac, qualifier_type="tournament_top_n", spots=7)
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        first, second = _tiebreaker_stages(db, gac)

        winner = early_teams[5]
        _finish_tiebreaker_stage(
            db,
            gac,
            first,
            {"Asian Club Cup": [winner.id, x.id, early_teams[6].id, early_teams[7].id]},
        )
        db.refresh(second)
        assert _group_team_ids(db, second) == {"WorldWide Fight": {team.id for team in later_teams[4:8]}}

        _finish_tiebreaker_stage(
            db,
            gac,
            second,
            {"WorldWide Fight": [x.id, later_teams[5].id, later_teams[6].id, later_teams[7].id]},
        )
        main_ids = _stage_team_ids(db, _main_stage(db, gac))
        assert len(main_ids) == len(set(main_ids)) == 12
        assert winner.id in main_ids
        assert x.id in main_ids
        assert {later_teams[5].id, later_teams[6].id}.issubset(set(main_ids))
        # x played both ties, but in two different stages: one entry per stage.
        assert x.id in _stage_team_ids(db, first)
        assert x.id in _stage_team_ids(db, second)
    finally:
        db.close()


def test_sim568_later_tie_left_with_no_more_teams_than_spots_is_skipped() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2232
        pool, early_teams, later_teams, _unrelated, x = _two_overlapping_cups(db, season, later_four_team=True)
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=8))
        early = create_tournament_from_payload(db, _cup_payload(season, "Asian Club Cup", "ACC", "preseason_phase_i"))
        later = create_tournament_from_payload(db, _cup_payload(season, "WorldWide Fight", "WWF", "preseason_phase_iii"))
        db.flush()
        _add_eight_team_bracket(db, early, early_teams)
        _add_four_team_bracket(db, later, later_teams)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=5)
        _berth(db, source=later, target=gac, qualifier_type="tournament_top_n", spots=3)
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        stages = _tiebreaker_stages(db, gac)
        assert len(stages) == 2
        first = stages[0]
        _finish_tiebreaker_stage(
            db, gac, first, {"Asian Club Cup": [x.id] + [team.id for team in early_teams[5:8]]}
        )
        # The WorldWide Fight tie (x vs later_teams[3]) lost x, so later_teams[3] goes straight in
        # and the empty wave is removed.
        assert [stage.stage_number for stage in _tiebreaker_stages(db, gac)] == [-1]
        main_ids = _stage_team_ids(db, _main_stage(db, gac))
        assert len(main_ids) == len(set(main_ids)) == 8
        assert x.id in main_ids
        assert later_teams[3].id in main_ids
    finally:
        db.close()


def test_sim568_empty_later_tie_backfills_with_next_finishers() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2233
        pool = _club_teams(db, 20)
        early_teams = pool[0:8]
        x, y = early_teams[4], early_teams[5]
        # Later cup: x and y lose the semis (tie for 3rd); 4 more clubs tie for 5th.
        later_teams = [pool[8], pool[9], x, y] + pool[10:14]
        gac = create_tournament_from_payload(db, _gac_payload(season, team_count=9))
        early = create_tournament_from_payload(db, _cup_payload(season, "Asian Club Cup", "ACC", "preseason_phase_i"))
        later = create_tournament_from_payload(db, _cup_payload(season, "WorldWide Fight", "WWF", "preseason_phase_iii"))
        db.flush()
        _add_eight_team_bracket(db, early, early_teams)
        _add_eight_team_bracket(db, later, later_teams)
        _berth(db, source=early, target=gac, qualifier_type="tournament_top_n", spots=6)
        _berth(db, source=later, target=gac, qualifier_type="tournament_top_n", spots=3)
        db.flush()

        assemble_tournament_from_qualifiers(db, gac)
        db.flush()
        first, second = _tiebreaker_stages(db, gac)
        _finish_tiebreaker_stage(
            db,
            gac,
            first,
            {"Asian Club Cup": [x.id, y.id, early_teams[6].id, early_teams[7].id]},
        )
        db.refresh(second)
        # Both tied clubs already qualified: the WorldWide Fight spot goes to its next finishers.
        # They are tied for 5th with no games among them, so they play for it.
        assert _group_team_ids(db, second) == {"WorldWide Fight": {team.id for team in pool[10:14]}}
        skipped = (second.config or {}).get("skipped_groups") or []
        assert skipped and skipped[0]["qualified_team_ids"] == []
        _finish_tiebreaker_stage(db, gac, second, {"WorldWide Fight": [team.id for team in pool[10:14]]})
        main_ids = _stage_team_ids(db, _main_stage(db, gac))
        assert len(main_ids) == len(set(main_ids)) == 9
        assert pool[10].id in main_ids
    finally:
        db.close()

