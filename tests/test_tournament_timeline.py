"""SIM-433: tournament finishes season timeline + bracket-aware Top N."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import (
    Game,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim.tournament_engine import _tournament_runner_up_team
from backend.tournament_champions import tournament_champion_team
from backend.tournament_history import (
    allowed_tournament_top_n,
    build_tournament_timeline,
    default_tournament_top_n,
    tournament_finishing_places,
    tournament_top_four,
)


client = TestClient(app)


def _add_final_game(
    db,
    *,
    stage: TournamentStage,
    season: int,
    round_number: int,
    home: Team,
    away: Team,
    home_score: int,
    away_score: int,
) -> None:
    game = Game(
        season=season,
        date=date(season, 7, round_number),
        home_team_id=home.id,
        away_team_id=away.id,
        home_score=home_score,
        away_score=away_score,
        status="final",
        league_id=None,
        tournament_id=stage.tournament_id,
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            game_id=game.id,
            round_number=round_number,
            bracket_slot=f"R{round_number}-{min(home.id, away.id)}-{max(home.id, away.id)}",
            home_team_id=home.id,
            away_team_id=away.id,
        )
    )


def test_allowed_top_n_single_elim_power_of_two_not_five() -> None:
    allowed = allowed_tournament_top_n(max_place=5, max_field=8, formats={"single_elim"})
    assert allowed == [1, 2, 4, 8]
    assert 5 not in allowed
    assert default_tournament_top_n(allowed) == 4


def test_allowed_top_n_continuous_olympic() -> None:
    allowed = allowed_tournament_top_n(max_place=6, max_field=8, formats={"double_elim"})
    assert allowed == [1, 2, 3, 4, 5, 6, 7, 8]
    assert default_tournament_top_n(allowed) == 4


def test_allowed_top_n_small_field_defaults_to_max() -> None:
    allowed = allowed_tournament_top_n(max_place=2, max_field=2, formats={"single_elim"})
    assert allowed == [1, 2]
    assert default_tournament_top_n(allowed) == 2


def test_build_tournament_timeline_points_and_empty() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(4)).all())
        assert len(teams) == 4
        a, b, c, d = teams

        def make_edition(season: int, champion: Team, runner_up: Team, third: Team, fourth: Team) -> Tournament:
            tournament = Tournament(
                name="Timeline Cup",
                abbreviation="TC",
                type="international",
                team_source="club",
                season=season,
                phase="intl_phase_i",
                status="complete",
                is_recurring=True,
                recurrence_years=1,
            )
            db.add(tournament)
            db.flush()
            stage = TournamentStage(
                tournament_id=tournament.id,
                stage_number=1,
                name="Bracket",
                format="single_elim",
                status="complete",
                config={"team_count": 4},
            )
            db.add(stage)
            db.flush()
            for seed, team in enumerate((champion, runner_up, third, fourth), start=1):
                db.add(
                    TournamentEntry(
                        tournament_id=tournament.id,
                        stage_id=stage.id,
                        team_id=team.id,
                        seed=seed,
                        status="champion" if team.id == champion.id else "eliminated",
                    )
                )
            _add_final_game(
                db, stage=stage, season=season, round_number=1, home=champion, away=fourth, home_score=5, away_score=1
            )
            _add_final_game(
                db, stage=stage, season=season, round_number=1, home=runner_up, away=third, home_score=4, away_score=2
            )
            _add_final_game(
                db, stage=stage, season=season, round_number=2, home=champion, away=runner_up, home_score=3, away_score=2
            )
            return tournament

        first = make_edition(2010, a, b, c, d)
        second = make_edition(2011, a, c, b, d)
        db.commit()

        timeline = build_tournament_timeline(db, second)
        assert timeline is not None
        assert timeline["tournament_id"] == second.id
        assert timeline["default_top_n"] == 4
        assert timeline["allowed_top_n"] == [1, 2, 4]
        assert 5 not in timeline["allowed_top_n"]

        mode = timeline["modes"][0]
        assert mode["key"] == "finishes"
        assert mode["y_metric"] == "placement"
        assert mode["higher_is_better"] is False
        assert mode["series"]

        by_team = {entry["team_id"]: entry for entry in mode["series"]}
        assert a.id in by_team
        champ_points = {point["season"]: point for point in by_team[a.id]["points"]}
        assert champ_points[2010]["value"] == 1
        assert champ_points[2011]["value"] == 1
        assert champ_points[2011]["label"] == "Champion"

        # Empty competition (no completed editions) still returns a usable shell.
        orphan = Tournament(
            name="Orphan Timeline Cup",
            abbreviation="OTC",
            type="international",
            team_source="club",
            season=2012,
            phase="intl_phase_i",
            status="in_progress",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add(orphan)
        db.commit()
        empty = build_tournament_timeline(db, orphan)
        assert empty["modes"][0]["series"] == []
        assert empty["default_top_n"] == 4
        assert first.id  # keep first edition referenced for linters / clarity
    finally:
        db.close()


def test_tournament_timeline_endpoint() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(4)).all())
        a, b, c, d = teams
        tournament = Tournament(
            name="API Timeline Cup",
            abbreviation="ATC",
            type="international",
            team_source="club",
            season=2015,
            phase="intl_phase_i",
            status="complete",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Bracket",
            format="single_elim",
            status="complete",
            config={"team_count": 4},
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate((a, b, c, d), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == a.id else "eliminated",
                )
            )
        _add_final_game(db, stage=stage, season=2015, round_number=1, home=a, away=d, home_score=5, away_score=1)
        _add_final_game(db, stage=stage, season=2015, round_number=1, home=b, away=c, home_score=4, away_score=2)
        _add_final_game(db, stage=stage, season=2015, round_number=2, home=a, away=b, home_score=3, away_score=2)
        db.commit()
        tournament_id = tournament.id
    finally:
        db.close()

    response = client.get(f"/api/tournaments/{tournament_id}/timeline")
    assert response.status_code == 200
    payload = response.json()
    assert payload["tournament_id"] == tournament_id
    assert payload["default_top_n"] == 4
    assert payload["allowed_top_n"] == [1, 2, 4]
    assert payload["modes"][0]["key"] == "finishes"
    assert payload["modes"][0]["series"]

    missing = client.get("/api/tournaments/999999999/timeline")
    assert missing.status_code == 404


def test_sim446_runner_up_uses_final_stage_not_early_seed() -> None:
    """Stage-2 lowest seed must not become runner-up when a later final four exists."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(5)).all())
        assert len(teams) == 5
        champ, runner, third, fourth, early_exit = teams

        tournament = Tournament(
            name="Euro Timeline Cup",
            abbreviation="ETC",
            type="international",
            team_source="national",
            season=2001,
            phase="intl_phase_i",
            status="complete",
        )
        db.add(tournament)
        db.flush()

        stage2 = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name="Quarter",
            format="single_elim",
            status="complete",
            config={"team_count": 8},
        )
        stage3 = TournamentStage(
            tournament_id=tournament.id,
            stage_number=3,
            name="Final Four",
            format="single_elim",
            status="complete",
            config={"team_count": 4},
        )
        db.add_all([stage2, stage3])
        db.flush()

        # Early exit: lowest seed eliminated in stage 2 (old buggy fallback target).
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage2.id,
                team_id=early_exit.id,
                seed=1,
                status="eliminated",
            )
        )
        for seed, team in enumerate((champ, runner, third, fourth), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage3.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == champ.id else "eliminated",
                )
            )
        _add_final_game(
            db, stage=stage3, season=2001, round_number=1, home=champ, away=fourth, home_score=4, away_score=1
        )
        _add_final_game(
            db, stage=stage3, season=2001, round_number=1, home=runner, away=third, home_score=3, away_score=2
        )
        _add_final_game(
            db, stage=stage3, season=2001, round_number=2, home=champ, away=runner, home_score=5, away_score=2
        )
        db.commit()

        assert _tournament_runner_up_team(db, tournament.id).id == runner.id
        places = {team.id: place for place, team, _tied in tournament_top_four(db, tournament.id)}
        assert places[champ.id] == 1
        assert places[runner.id] == 2
        assert early_exit.id not in places
        assert {third.id, fourth.id} <= set(places)
    finally:
        db.close()


def test_sim446_final_pool_champion_not_intermediate_bracket_winner() -> None:
    """Euro-style: stage-2 bracket 'champions' must not win when Final Pool decides the title.

    Mirrors v3 Euro 2001: independent-bracket winners stay status=champion on stage 2,
    Final Pool entries stay active with no crowned champion — table leader is the winner.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(6)).all())
        assert len(teams) == 6
        pool_a, pool_b, pool_c, pool_d, fake_champ_a, fake_champ_b = teams

        tournament = Tournament(
            name="Euro Final Pool Cup",
            abbreviation="EFP",
            type="international",
            team_source="national",
            season=2001,
            phase="intl_phase_i",
            status="complete",
        )
        db.add(tournament)
        db.flush()

        brackets = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name="Brackets",
            format="double_elim",
            status="complete",
            config={"independent_bracket_count": 4, "no_grand_finals": True},
        )
        final_pool = TournamentStage(
            tournament_id=tournament.id,
            stage_number=3,
            name="Final Pool",
            format="pool_play",
            status="complete",
            config={"games_per_pair": 1, "groups": [{"name": "Group A"}]},
        )
        db.add_all([brackets, final_pool])
        db.flush()

        # Intermediate bracket winners (Estonia-style) — never reached the final pool.
        for seed, team in enumerate((fake_champ_a, fake_champ_b), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=brackets.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion",
                )
            )
        # True finalists advanced from brackets.
        for seed, team in enumerate((pool_a, pool_b, pool_c, pool_d), start=10):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=brackets.id,
                    team_id=team.id,
                    seed=seed,
                    status="advanced",
                )
            )

        group = TournamentGroup(stage_id=final_pool.id, name="Group A")
        db.add(group)
        db.flush()
        for seed, team in enumerate((pool_a, pool_b, pool_c, pool_d), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=final_pool.id,
                    group_id=group.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )

        # Round-robin slate: pool_a goes 3-0, pool_b 2-1, pool_c 1-2, pool_d 0-3.
        pairings = (
            (pool_a, pool_b, 5, 1),
            (pool_a, pool_c, 4, 2),
            (pool_a, pool_d, 6, 0),
            (pool_b, pool_c, 3, 1),
            (pool_b, pool_d, 4, 2),
            (pool_c, pool_d, 2, 1),
        )
        for round_number, (home, away, hs, aws) in enumerate(pairings, start=1):
            _add_final_game(
                db,
                stage=final_pool,
                season=2001,
                round_number=round_number,
                home=home,
                away=away,
                home_score=hs,
                away_score=aws,
            )
        db.commit()

        champ = tournament_champion_team(db, tournament.id)
        assert champ is not None
        assert champ.id == pool_a.id
        assert champ.id not in {fake_champ_a.id, fake_champ_b.id}

        runner = _tournament_runner_up_team(db, tournament.id)
        assert runner is not None
        assert runner.id == pool_b.id

        places = {team.id: place for place, team, _tied in tournament_top_four(db, tournament.id)}
        assert places == {
            pool_a.id: 1,
            pool_b.id: 2,
            pool_c.id: 3,
            pool_d.id: 4,
        }
        assert fake_champ_a.id not in places
        assert fake_champ_b.id not in places
    finally:
        db.close()


def test_sim446_pool_final_places_follow_standings_not_seed_or_last_game() -> None:
    """Big XII-style: seed 1 / last-round opponent of champion must not become 2nd.

    Mirrors Conf I where Austria (seed 1) and Cameroon (seed 2) finished near the
    bottom / relegation band while USA topped the table — elim-loss ranking and
    seed order wrongly showed them as 2nd / T-3.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(4)).all())
        assert len(teams) == 4
        # Seeds deliberately inverted vs wins: seed1=bottom, seed2=3rd, seed3=2nd, seed4=champ.
        bottom, third, runner, champ = teams

        tournament = Tournament(
            name="Big XII Pool Places Cup",
            abbreviation="BXP",
            type="international",
            team_source="national",
            season=2003,
            phase="intl_phase_i",
            status="complete",
            family_key="wbl",
            family_tier=1,
        )
        db.add(tournament)
        db.flush()

        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Table",
            format="pool_play",
            status="complete",
            config={"games_per_pair": 1, "team_count": 4},
        )
        db.add(stage)
        db.flush()
        group = TournamentGroup(stage_id=stage.id, name="Table")
        db.add(group)
        db.flush()

        for seed, team, status in (
            (1, bottom, "active"),
            (2, third, "active"),
            (3, runner, "active"),
            (4, champ, "champion"),
        ):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team.id,
                    seed=seed,
                    status=status,
                )
            )

        # Round-robin: champ 3-0, runner 2-1, third 1-2, bottom 0-3.
        # Last round includes champ vs bottom so elim-loss path would crown bottom as "2nd".
        pairings = (
            (champ, runner, 5, 1),
            (champ, third, 4, 2),
            (champ, bottom, 6, 0),
            (runner, third, 3, 1),
            (runner, bottom, 4, 1),
            (third, bottom, 2, 0),
        )
        for round_number, (home, away, hs, aws) in enumerate(pairings, start=1):
            _add_final_game(
                db,
                stage=stage,
                season=2003,
                round_number=round_number,
                home=home,
                away=away,
                home_score=hs,
                away_score=aws,
            )
        db.commit()

        places = tournament_finishing_places(db, tournament.id)
        assert places[champ.id] == 1
        assert places[runner.id] == 2
        assert places[third.id] == 3
        assert places[bottom.id] == 4

        top4 = {team.id: place for place, team, _tied in tournament_top_four(db, tournament.id)}
        assert top4 == places

        tl = build_tournament_timeline(db, tournament)
        assert tl is not None
        by_name = {
            (series.get("team") or {}).get("name"): series.get("points") or []
            for series in tl["modes"][0]["series"]
        }
        assert by_name[bottom.name][0]["value"] == 4
        assert by_name[bottom.name][0]["label"] == "4th"
        assert by_name[third.name][0]["value"] == 3
        assert "T-3" not in by_name[third.name][0]["label"]
        assert by_name[runner.name][0]["value"] == 2
        assert by_name[champ.name][0]["value"] == 1
    finally:
        db.close()
