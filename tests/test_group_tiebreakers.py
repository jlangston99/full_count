"""FILE GUIDE
This file checks pool-play tiebreakers when teams finish with the same record.
It verifies that a three-way tie triggers real tiebreaker games (not random
ranking) and that standings previews reuse finished tiebreaker results.
"""

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Nation, Team, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.seed import seed_database
from backend.sim.group_tiebreakers import (
    _SQLITE_IN_CHUNK,
    _defensive_outs_by_game,
    _final_group_games,
    group_standings_snapshot,
    resolve_group_standings,
    resolve_group_standings_preview,
)
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.tournament_engine import _initialize_pool_round, _pool_max_rounds, initialize_stage


# ---------------------------------------------------------------------------
# Helpers — national teams for pool tests
# ---------------------------------------------------------------------------

def _national_team(db, country: str) -> Team:
    """Look up a country and return (or create) its national team."""
    nation = db.scalar(select(Nation).where(Nation.name == country))
    assert nation is not None, f"Nation not found: {country}"
    return get_or_create_national_team(db, nation)


# ---------------------------------------------------------------------------
# Three-way ties and tiebreaker games
# ---------------------------------------------------------------------------

def test_three_team_circular_h2h_simulates_tiebreaker_games() -> None:
    """Three teams 1-1 in mini H2H should play tiebreaker games, not random/stats only."""
    seed_database()
    db = SessionLocal()
    try:
        # Plain: three nations that will finish in a circular head-to-head tie
        nk = _national_team(db, "North Korea")
        ci = _national_team(db, "Côte d'Ivoire")
        ps = _national_team(db, "Palestine")
        nations = [nk, ci, ps]

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Three Way Tie Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Wildcard Group",
                        "format": "round_robin",
                        "config": {
                            "groups": [{"name": "Wildcard Group"}],
                            "group_name": "Wildcard Group",
                            "games_per_pair": 1,
                        },
                        "advancement_rules": [{"qualifier_type": "top_n", "spots": 2, "to_stage": 2}],
                        "groups": [{"name": "Wildcard Group"}],
                    },
                    {
                        "stage_number": 2,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"team_count": 2, "seeded": True},
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        assert group is not None

        for seed, team in enumerate(nations, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        max_rounds = _pool_max_rounds(db, stage)
        for round_number in range(1, max_rounds + 1):
            _initialize_pool_round(db, stage, round_number)
        db.commit()

        tournament_games = list(
            db.scalars(
                select(Game).where(
                    Game.tournament_id == tournament.id,
                    Game.game_type == "tournament",
                )
            ).all()
        )
        # Plain: each pair has one winner — overall everyone finishes 1-1 against the group
        score_lines = {
            frozenset({nk.id, ps.id}): (nk.id, 4, 1),
            frozenset({ci.id, nk.id}): (ci.id, 5, 0),
            frozenset({ps.id, ci.id}): (ps.id, 4, 3),
        }
        for game in tournament_games:
            pair_key = frozenset({game.home_team_id, game.away_team_id})
            winner_id, win_score, lose_score = score_lines[pair_key]
            if game.home_team_id == winner_id:
                game.home_score, game.away_score = win_score, lose_score
            else:
                game.away_score, game.home_score = win_score, lose_score
            game.status = "final"
        db.commit()

        stage_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        )
        ordered = resolve_group_standings(db, stage, stage_entries, group_id=group.id, allow_simulation=True)
        db.commit()

        tiebreakers = list(
            db.scalars(
                select(Game).where(
                    Game.tournament_id == tournament.id,
                    Game.game_type == "tiebreaker",
                    Game.status == "final",
                )
            ).all()
        )
        assert len(ordered) == 3
        assert len({entry.team_id for entry in ordered}) == 3
        # Mini-table games continue until a round is no longer a 1-1-1 cycle.
        assert len(tiebreakers) >= 3
        assert len(tiebreakers) % 3 == 0
        last_round = tiebreakers[-3:]
        last_wins = {nk.id: 0, ci.id: 0, ps.id: 0}
        for game in last_round:
            winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            last_wins[winner] += 1
        assert max(last_wins.values()) == 2
        assert min(last_wins.values()) == 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Standings preview vs full resolution
# ---------------------------------------------------------------------------

def test_preview_uses_existing_tiebreaker_games() -> None:
    """A standings preview should match the final order after tiebreakers are already played."""
    seed_database()
    db = SessionLocal()
    try:
        nations = [
            _national_team(db, "North Korea"),
            _national_team(db, "Côte d'Ivoire"),
            _national_team(db, "Palestine"),
        ]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "TB Preview Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "round_robin",
                        "config": {"groups": [{"name": "A"}], "games_per_pair": 1},
                        "groups": [{"name": "A"}],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        assert stage is not None and group is not None

        entries = []
        for seed, team in enumerate(nations, start=1):
            entry = TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
            db.add(entry)
            entries.append(entry)
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()

        for game in db.scalars(select(Game).where(Game.tournament_id == tournament.id, Game.game_type == "tournament")):
            game.status = "final"
            game.home_score = 3
            game.away_score = 2
        db.commit()

        resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
        db.commit()

        preview = resolve_group_standings_preview(db, stage, entries, group_id=group.id)
        simulated = resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=False)
        # Plain: preview order should match the order after tiebreakers are locked in
        assert [entry.team_id for entry in preview] == [entry.team_id for entry in simulated]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# SQLite bind-parameter limit (too many SQL variables)
# ---------------------------------------------------------------------------

def test_defensive_outs_by_game_chunks_past_sqlite_variable_limit() -> None:
    """IN lists larger than SQLite's ~999 bind cap must not raise OperationalError."""
    db = SessionLocal()
    try:
        oversized = list(range(1, _SQLITE_IN_CHUNK * 3 + 50))
        assert len(oversized) > 999
        # Plain: empty result is fine; the regression is surviving the bind expansion.
        assert _defensive_outs_by_game(db, oversized) == {}
    finally:
        db.close()


def test_final_group_games_uses_join_not_huge_in_list() -> None:
    """Group game load must tolerate many TournamentGame rows without a giant IN()."""
    db = SessionLocal()
    try:
        # Plain: no matching rows — still exercises the join query path safely.
        assert _final_group_games(db, stage_id=9_999_999, group_id=9_999_999) == []
    finally:
        db.close()


def _three_nation_pool(db, name: str):
    nations = [
        _national_team(db, "North Korea"),
        _national_team(db, "Côte d'Ivoire"),
        _national_team(db, "Palestine"),
    ]
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Pool",
                    "format": "round_robin",
                    "config": {
                        "groups": [{"name": "A"}],
                        "games_per_pair": 1,
                        "tiebreakers": ["mini_table", "game"],
                    },
                    "groups": [{"name": "A"}],
                }
            ],
        },
    )
    db.commit()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
    entries = []
    for seed, team in enumerate(nations, start=1):
        entry = TournamentEntry(
            tournament_id=tournament.id,
            stage_id=stage.id,
            group_id=group.id,
            team_id=team.id,
            seed=seed,
            status="active",
        )
        db.add(entry)
        entries.append(entry)
    db.commit()
    return tournament, stage, group, entries, nations


def test_unplayed_group_does_not_invent_tiebreaker_round_robin() -> None:
    """0–0 pools must not spawn a C(n,2) tiebreaker round-robin that blocks round 2."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, entries, _nations = _three_nation_pool(db, "No Fake TB RR")
        initialize_stage(db, stage.id)
        db.commit()
        for row in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all():
            db.delete(row)
        for game in db.scalars(select(Game).where(Game.tournament_id == tournament.id)).all():
            db.delete(game)
        db.commit()

        resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
        db.commit()
        tiebreakers = list(
            db.scalars(
                select(Game).where(Game.tournament_id == tournament.id, Game.game_type == "tiebreaker")
            ).all()
        )
        assert tiebreakers == []
    finally:
        db.close()


def test_snapshot_counts_tiebreaker_only_group_records() -> None:
    """When the only group games are tiebreakers, standings W-L must not stay 0–0."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, entries, nations = _three_nation_pool(db, "TB Only Snapshot")
        initialize_stage(db, stage.id)
        db.commit()
        for row in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all():
            db.delete(row)
        for game in db.scalars(select(Game).where(Game.tournament_id == tournament.id)).all():
            db.delete(game)
        db.commit()

        home, away = nations[0], nations[1]
        game = Game(
            league_id=None,
            tournament_id=tournament.id,
            home_team_id=home.id,
            away_team_id=away.id,
            date=date(2000, 10, 1),
            season=2000,
            home_score=4,
            away_score=1,
            status="final",
            game_type="tiebreaker",
        )
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                group_id=group.id,
                bracket_slot=f"TB-{home.id}-{away.id}",
                game_id=game.id,
                round_number=1,
                home_team_id=home.id,
                away_team_id=away.id,
            )
        )
        db.commit()

        rows = group_standings_snapshot(db, stage, entries, group_id=group.id)
        records = {row["team_id"]: row for row in rows}
        assert records[home.id]["wins"] == 1
        assert records[away.id]["losses"] == 1
        assert records[nations[2].id]["wins"] == 0
        assert records[nations[2].id]["losses"] == 0
    finally:
        db.close()


def test_pool_round_two_schedules_when_round_one_is_only_tiebreakers() -> None:
    """TB games at round 1 must not skip circle-method pool scheduling."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, entries, nations = _three_nation_pool(db, "Pool Round 2")
        initialize_stage(db, stage.id)
        db.commit()
        for game in db.scalars(select(Game).where(Game.tournament_id == tournament.id)).all():
            game.game_type = "tiebreaker"
        db.commit()

        max_rounds = _pool_max_rounds(db, stage)
        assert max_rounds >= 2
        for round_number in range(1, max_rounds + 1):
            _initialize_pool_round(db, stage, round_number)
        db.commit()

        regulation_rounds = {
            row.round_number
            for row in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
            if db.get(Game, row.game_id) is not None and db.get(Game, row.game_id).game_type == "tournament"
        }
        assert 1 in regulation_rounds
        assert 2 in regulation_rounds
    finally:
        db.close()
