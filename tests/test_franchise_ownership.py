"""SIM-227: a club can own clubs in any league, force a roster move, and always win."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    GameLog,
    League,
    Player,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
    TransactionLog,
)
from backend.sim.engine import simulate_game
from backend.sim.ownership import (
    PARENT_ALWAYS_WINS,
    execute_ownership_move,
    parent_win_scores,
    set_parent_team,
)


SEASON = 2098


def test_a_club_can_own_clubs_in_any_league_including_its_own() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        east = _league(db, token, "East")
        west = _league(db, token, "West")
        parent = _club(db, east, token, "Parent", "P")
        same_league = _club(db, east, token, "Sibling", "S")
        other_league = _club(db, west, token, "Child", "C")
        set_parent_team(db, same_league.id, parent.id)
        set_parent_team(db, other_league.id, parent.id)
        db.flush()
        db.refresh(same_league)
        db.refresh(other_league)
        assert same_league.parent_team_id == parent.id
        assert same_league.league_id == parent.league_id
        assert other_league.parent_team_id == parent.id
        assert other_league.league_id != parent.league_id
        owned = {
            row.id
            for row in db.scalars(select(Team).where(Team.parent_team_id == parent.id)).all()
        }
        assert owned == {same_league.id, other_league.id}

        try:
            set_parent_team(db, parent.id, parent.id)
            raise AssertionError("A club must not own itself.")
        except ValueError as exc:
            assert "itself" in str(exc)

        try:
            set_parent_team(db, parent.id, same_league.id)
            raise AssertionError("Ownership must not loop.")
        except ValueError as exc:
            assert "loop" in str(exc)

        # A grandchild is not a direct owned club, so the parent-win rule does not apply.
        set_parent_team(db, other_league.id, same_league.id)
        db.refresh(other_league)
        assert parent_win_scores(parent, other_league) is None
        assert parent_win_scores(same_league, other_league) is not None
    finally:
        db.close()


def test_owned_club_can_share_a_league_and_a_cup() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league = _league(db, token, "Shared")
        parent = _club(db, league, token, "Parent", "P")
        child = _club(db, league, token, "Child", "C")
        set_parent_team(db, child.id, parent.id)
        cup = Tournament(
            name=f"Ownership Cup {token}",
            abbreviation=f"C{token[:4]}".upper(),
            type="international",
            team_source="club",
            season=SEASON,
            phase="intl_phase_i",
            status="in_progress",
        )
        db.add(cup)
        db.flush()
        stage = TournamentStage(
            tournament_id=cup.id,
            stage_number=1,
            name="Group",
            format="group",
            status="active",
        )
        db.add(stage)
        db.flush()
        for team in (parent, child):
            db.add(
                TournamentEntry(
                    tournament_id=cup.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    status="active",
                )
            )
        db.flush()
        db.refresh(parent)
        db.refresh(child)
        assert parent.league_id == child.league_id == league.id
        assert child.parent_team_id == parent.id
        entered = {
            row.team_id
            for row in db.scalars(
                select(TournamentEntry).where(TournamentEntry.tournament_id == cup.id)
            ).all()
        }
        assert entered == {parent.id, child.id}
    finally:
        db.close()


def test_parent_can_force_a_move_with_nobody_coming_back() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        parent_league = _league(db, token, "Owners")
        child_league = _league(db, token, "Owned")
        parent = _club(db, parent_league, token, "Parent", "P")
        child = _club(db, child_league, token, "Child", "C")
        set_parent_team(db, child.id, parent.id)
        player = _pro(db, child, f"Moved {token}", "SS")
        stranger = _club(db, parent_league, token, "Stranger", "X")
        db.flush()

        try:
            execute_ownership_move(
                db,
                season=SEASON,
                from_team_id=child.id,
                to_team_id=stranger.id,
                player_ids_out=[player.id],
                player_ids_in=[],
            )
            raise AssertionError("Unrelated clubs cannot use an ownership move.")
        except ValueError as exc:
            assert "parent" in str(exc).lower()

        result = execute_ownership_move(
            db,
            season=SEASON,
            from_team_id=child.id,
            to_team_id=parent.id,
            player_ids_out=[player.id],
            player_ids_in=[],
        )
        db.refresh(player)
        assert player.team_id == parent.id
        assert result["player_ids_out"] == [player.id]
        assert result["player_ids_in"] == []
        assert result["from_team_ids"] == [child.id]
        assert result["to_team_ids"] == [parent.id]
        row = db.get(TransactionLog, result["transaction_id"])
        assert row is not None
        assert row.event_type == "ownership_move"
        assert row.payload["players_in"] == []
        assert row.payload["players_out"][0]["player_id"] == player.id
        assert result["signings"] == []
    finally:
        db.close()


def test_empty_spot_is_filled_from_the_free_agent_pool() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        parent_league = _league(db, token, "Owners")
        child_league = _league(db, token, "Owned")
        parent = _club(db, parent_league, token, "Parent", "P")
        child = _club(db, child_league, token, "Child", "C")
        set_parent_team(db, child.id, parent.id)
        leaving = _pro(db, child, f"Leaving {token}", "CF")
        free_agent = _pro(db, None, f"Free Agent {token}", "CF")
        free_agent.team_id = None
        free_agent.player_status = "free_agent"
        db.flush()

        result = execute_ownership_move(
            db,
            season=SEASON,
            from_team_id=child.id,
            to_team_id=parent.id,
            player_ids_out=[leaving.id],
            player_ids_in=[],
        )
        db.refresh(leaving)
        db.refresh(free_agent)
        assert leaving.team_id == parent.id
        assert free_agent.team_id == child.id
        assert free_agent.player_status == "pro"
        assert result["signings"][0]["player_id"] == free_agent.id
        assert result["signings"][0]["team_id"] == child.id
        assert result["unfilled_positions"] == []
        sign_row = db.get(TransactionLog, result["signings"][0]["transaction_id"])
        assert sign_row is not None
        assert sign_row.event_type == "sign"
        draft_rows = db.scalars(
            select(TransactionLog).where(TransactionLog.event_type == "draft")
        ).all()
        assert all(row.player_id != free_agent.id for row in draft_rows)
    finally:
        db.close()


def test_parent_always_wins_a_league_game_and_a_tournament_game() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league = _league(db, token, "Meet")
        parent = _club(db, league, token, "Parent", "P")
        child = _club(db, league, token, "Child", "C")
        set_parent_team(db, child.id, parent.id)
        cup = Tournament(
            name=f"Kahoots Cup {token}",
            abbreviation=f"K{token[:4]}".upper(),
            type="international",
            team_source="club",
            season=SEASON,
            phase="intl_phase_i",
            status="in_progress",
        )
        db.add(cup)
        db.flush()

        preview = Game(
            league_id=league.id,
            home_team_id=child.id,
            away_team_id=parent.id,
            date=date(SEASON, 6, 1),
            season=SEASON,
            status="scheduled",
            game_type="regular",
        )
        db.add(preview)
        db.flush()
        worker = simulate_game(db, preview.id, write_logs=False, flush=False, persist=False)
        db.refresh(preview)
        assert preview.status == "scheduled"
        assert worker["home_score"] == 0
        assert worker["away_score"] == 1
        assert worker["result_note"] == PARENT_ALWAYS_WINS
        assert worker["inning_scores"]["ended_reason"] == "parent_win"

        league_game = Game(
            league_id=league.id,
            home_team_id=child.id,
            away_team_id=parent.id,
            date=date(SEASON, 6, 2),
            season=SEASON,
            status="scheduled",
            game_type="regular",
        )
        cup_game = Game(
            league_id=None,
            tournament_id=cup.id,
            home_team_id=parent.id,
            away_team_id=child.id,
            date=date(SEASON, 7, 1),
            season=SEASON,
            status="scheduled",
            game_type="tournament",
        )
        db.add(league_game)
        db.add(cup_game)
        db.flush()

        league_result = simulate_game(db, league_game.id, write_logs=True)
        db.refresh(league_game)
        db.refresh(parent)
        db.refresh(child)
        assert league_result["result_note"] == PARENT_ALWAYS_WINS
        assert league_game.home_score == 0
        assert league_game.away_score == 1
        assert league_game.inning_scores["result_note"] == PARENT_ALWAYS_WINS
        assert league_game.inning_scores["ended_reason"] == "parent_win"
        assert parent.wins == 1
        assert child.losses == 1
        assert _says_parent_always_wins(db, league_game.id)
        assert _box_score_count(db, league_game.id) == 0

        cup_result = simulate_game(db, cup_game.id, write_logs=True)
        db.refresh(cup_game)
        db.refresh(parent)
        assert cup_result["home_score"] == 1
        assert cup_result["away_score"] == 0
        assert cup_result["result_note"] == PARENT_ALWAYS_WINS
        assert cup_game.inning_scores["result_note"] == PARENT_ALWAYS_WINS
        assert parent.wins == 1
        assert _says_parent_always_wins(db, cup_game.id)
        assert _box_score_count(db, cup_game.id) == 0
    finally:
        db.close()


def _says_parent_always_wins(db, game_id: int) -> bool:
    logs = db.scalars(select(GameLog).where(GameLog.game_id == game_id)).all()
    return any(PARENT_ALWAYS_WINS in (row.event_text or "") for row in logs)


def _box_score_count(db, game_id: int) -> int:
    return len(db.scalars(select(BoxScoreLinePlayer).where(BoxScoreLinePlayer.game_id == game_id)).all())


def _league(db, token: str, label: str) -> League:
    league = League(
        name=f"{label} League {token}",
        abbreviation=f"{label[:1]}{token[:4]}".upper(),
        region="WORLD",
        type="Club",
        level="Pro",
    )
    db.add(league)
    db.flush()
    return league


def _club(db, league: League, token: str, label: str, mark: str) -> Team:
    team = Team(
        name=f"{label} City {token}",
        nick_name=label,
        abbreviation=f"{mark}{token[:3]}".upper(),
        league_id=league.id,
        country="Testland",
        city=label,
    )
    db.add(team)
    db.flush()
    return team


def _pro(db, team: Team | None, name: str, position: str) -> Player:
    player = Player(
        name=name,
        team_id=team.id if team is not None else None,
        position=position,
        age=27,
        debut_age=22,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
        player_status="pro",
    )
    db.add(player)
    db.flush()
    return player
