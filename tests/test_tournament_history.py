"""Tests for tournament edition history / top-four finishers."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.serial

from backend.database import SessionLocal
from backend.models import Game, Team, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.tournament_history import (
    build_tournament_history,
    format_place_label,
    placement_rank,
    tournament_team_result_label,
    tournament_top_four,
)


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


def test_tournament_history_includes_top_four_and_winner_title_count() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(4)).all())
        assert len(teams) == 4
        a, b, c, d = teams

        def make_edition(season: int, champion: Team, runner_up: Team, third: Team, fourth: Team) -> Tournament:
            tournament = Tournament(
                name="History Cup",
                abbreviation="HC",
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
            # Semis then final.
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

        first = make_edition(2000, a, b, c, d)
        second = make_edition(2001, a, c, b, d)
        db.commit()

        history = build_tournament_history(db, second)
        assert [row["season"] for row in history] == [2001, 2000]

        row_2001 = history[0]
        assert row_2001["is_current"] is True
        assert row_2001["tournament_id"] == second.id
        assert [finisher["team_id"] for finisher in row_2001["top_four"][:2]] == [a.id, c.id]
        # Single-elim semifinal losers share 3rd.
        assert {finisher["team_id"] for finisher in row_2001["top_four"][2:]} == {b.id, d.id}
        assert all(finisher["place"] == 3 and finisher["tied"] for finisher in row_2001["top_four"][2:])
        assert row_2001["top_four"][0]["championships"] == 2
        assert "championships" not in row_2001["top_four"][1]

        row_2000 = history[1]
        assert row_2000["top_four"][0]["championships"] == 1
        assert row_2000["tournament_id"] == first.id

        top = tournament_top_four(db, second.id)
        assert [place for place, _team, _tied in top] == [1, 2, 3, 3]
        assert [tied for _place, _team, tied in top] == [False, False, True, True]
        assert [team.id for _place, team, _tied in top[:2]] == [a.id, c.id]
        assert {team.id for _place, team, _tied in top[2:]} == {b.id, d.id}

        stage = db.scalars(select(TournamentStage).where(TournamentStage.tournament_id == second.id)).one()
        entries = {
            entry.team_id: entry
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        }
        assert (
            tournament_team_result_label(db, team_id=a.id, tournament=second, entry=entries[a.id], stage=stage)
            == "Champion"
        )
        assert (
            tournament_team_result_label(db, team_id=c.id, tournament=second, entry=entries[c.id], stage=stage)
            == "2nd"
        )
        assert (
            tournament_team_result_label(db, team_id=b.id, tournament=second, entry=entries[b.id], stage=stage)
            == "T-3"
        )
        assert (
            tournament_team_result_label(db, team_id=d.id, tournament=second, entry=entries[d.id], stage=stage)
            == "T-3"
        )
    finally:
        db.close()


def test_format_place_label_and_rank() -> None:
    assert format_place_label(1) == "Champion"
    assert format_place_label(2) == "2nd"
    assert format_place_label(3, tied=True) == "T-3"
    assert format_place_label(4) == "4th"
    assert format_place_label(5) == "5th"
    assert format_place_label(5, tied=True) == "T-5th"
    assert placement_rank("Champion") == 1
    assert placement_rank("2nd") == 2
    assert placement_rank("Runner-up") == 2
    assert placement_rank("T-3") == 3
    assert placement_rank("4th") == 4
    assert placement_rank("Eliminated — Final Bracket · 5th") == 5
    assert placement_rank("Eliminated — Final Bracket · T-5th") == 5
    assert placement_rank("Eliminated — Group Stage") is None


def test_tournament_team_result_label_elim_final_and_stale_active() -> None:
    """Pre-final elim, final-stage places, and stale active entries after completion."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(4)).all())
        assert len(teams) == 4
        a, b, c, d = teams

        tournament = Tournament(
            name="Result Label Cup",
            abbreviation="RLC",
            type="international",
            team_source="club",
            season=2002,
            phase="intl_phase_i",
            status="complete",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add(tournament)
        db.flush()

        group_stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Group Stage",
            format="pool_play",
            status="complete",
            config={"team_count": 4},
        )
        final_stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name="Championship",
            format="single_elim",
            status="complete",
            config={"team_count": 2},
        )
        db.add_all([group_stage, final_stage])
        db.flush()

        # d eliminated in groups; a/b/c advanced conceptually — only a/b in final.
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=group_stage.id,
                team_id=d.id,
                seed=4,
                status="eliminated",
            )
        )
        # Stale active on a completed early stage (false in-progress case).
        stale = TournamentEntry(
            tournament_id=tournament.id,
            stage_id=group_stage.id,
            team_id=c.id,
            seed=3,
            status="active",
        )
        db.add(stale)
        for seed, team, status in ((1, a, "champion"), (2, b, "eliminated")):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=final_stage.id,
                    team_id=team.id,
                    seed=seed,
                    status=status,
                )
            )
        _add_final_game(
            db, stage=final_stage, season=2002, round_number=1, home=a, away=b, home_score=4, away_score=2
        )
        db.commit()

        assert (
            tournament_team_result_label(
                db, team_id=d.id, tournament=tournament, entry=db.scalars(
                    select(TournamentEntry).where(
                        TournamentEntry.stage_id == group_stage.id, TournamentEntry.team_id == d.id
                    )
                ).one(), stage=group_stage
            )
            == "Eliminated — Stage 1"
        )
        assert (
            tournament_team_result_label(db, team_id=c.id, tournament=tournament, entry=stale, stage=group_stage)
            == "Eliminated — Stage 1"
        )
        # Internal club year-code semantics can still request authored names.
        assert (
            tournament_team_result_label(
                db,
                team_id=c.id,
                tournament=tournament,
                entry=stale,
                stage=group_stage,
                generic_stage_labels=False,
            )
            == "Eliminated — Group Stage"
        )

        champ_entry = db.scalars(
            select(TournamentEntry).where(
                TournamentEntry.stage_id == final_stage.id, TournamentEntry.team_id == a.id
            )
        ).one()
        runner_entry = db.scalars(
            select(TournamentEntry).where(
                TournamentEntry.stage_id == final_stage.id, TournamentEntry.team_id == b.id
            )
        ).one()
        assert (
            tournament_team_result_label(
                db, team_id=a.id, tournament=tournament, entry=champ_entry, stage=final_stage
            )
            == "Champion"
        )
        assert (
            tournament_team_result_label(
                db, team_id=b.id, tournament=tournament, entry=runner_entry, stage=final_stage
            )
            == "2nd"
        )

        # Truly in-progress: active entry on an open stage of an open tournament.
        live = Tournament(
            name="Live Label Cup",
            abbreviation="LLC",
            type="international",
            team_source="club",
            season=2003,
            phase="intl_phase_i",
            status="in_progress",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add(live)
        db.flush()
        live_stage = TournamentStage(
            tournament_id=live.id,
            stage_number=1,
            name="Bracket",
            format="single_elim",
            status="in_progress",
            config={"team_count": 2},
        )
        db.add(live_stage)
        db.flush()
        live_entry = TournamentEntry(
            tournament_id=live.id,
            stage_id=live_stage.id,
            team_id=a.id,
            seed=1,
            status="active",
        )
        db.add(live_entry)
        db.commit()
        assert (
            tournament_team_result_label(db, team_id=a.id, tournament=live, entry=live_entry, stage=live_stage)
            == "In progress"
        )
    finally:
        db.close()


def test_tournament_team_result_label_final_bracket_placement_beyond_top_four() -> None:
    """Final-stage quarterfinal losers get Eliminated — Stage N · T-5th."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(8)).all())
        assert len(teams) == 8
        champ, runner, semi_a, semi_b, qf_a, qf_b, qf_c, qf_d = teams

        tournament = Tournament(
            name="Deep Bracket Cup",
            abbreviation="DBC",
            type="international",
            team_source="club",
            season=2004,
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
            name="Final Bracket",
            format="single_elim",
            status="complete",
            config={"team_count": 8},
        )
        db.add(stage)
        db.flush()

        bracket_teams = (champ, runner, semi_a, semi_b, qf_a, qf_b, qf_c, qf_d)
        for seed, team in enumerate(bracket_teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == champ.id else "eliminated",
                )
            )

        # Quarters (R1), semis (R2), final (R3).
        _add_final_game(
            db, stage=stage, season=2004, round_number=1, home=champ, away=qf_a, home_score=5, away_score=1
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=1, home=runner, away=qf_b, home_score=4, away_score=2
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=1, home=semi_a, away=qf_c, home_score=3, away_score=1
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=1, home=semi_b, away=qf_d, home_score=6, away_score=0
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=2, home=champ, away=semi_a, home_score=4, away_score=3
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=2, home=runner, away=semi_b, home_score=2, away_score=1
        )
        _add_final_game(
            db, stage=stage, season=2004, round_number=3, home=champ, away=runner, home_score=3, away_score=2
        )
        db.commit()

        entries = {
            entry.team_id: entry
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        }

        assert (
            tournament_team_result_label(
                db, team_id=champ.id, tournament=tournament, entry=entries[champ.id], stage=stage
            )
            == "Champion"
        )
        assert (
            tournament_team_result_label(
                db, team_id=runner.id, tournament=tournament, entry=entries[runner.id], stage=stage
            )
            == "2nd"
        )
        assert (
            tournament_team_result_label(
                db, team_id=semi_a.id, tournament=tournament, entry=entries[semi_a.id], stage=stage
            )
            == "T-3"
        )
        assert (
            tournament_team_result_label(
                db, team_id=semi_b.id, tournament=tournament, entry=entries[semi_b.id], stage=stage
            )
            == "T-3"
        )
        for qf_team in (qf_a, qf_b, qf_c, qf_d):
            assert (
                tournament_team_result_label(
                    db, team_id=qf_team.id, tournament=tournament, entry=entries[qf_team.id], stage=stage
                )
                == "Eliminated — Stage 1 · T-5th"
            )
    finally:
        db.close()
