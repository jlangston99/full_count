"""FILE GUIDE
SIM-214 — authored stage.config["tiebreakers"] changes pool ranking order.
Two teams with identical W-L: run_diff-first vs h2h+seed produce different order;
``game`` in the list still creates game_type=tiebreaker games.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Nation, Team, TournamentEntry, TournamentGroup, TournamentStage
from backend.seed import seed_database
from backend.sim.group_tiebreakers import resolve_group_standings
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.tiebreaker_criteria import (
    PRESET_DEFAULT,
    PRESET_NO_GAMES,
    PRESETS,
    effective_pool_tiebreakers,
    normalize_tiebreakers,
    parse_tiebreakers,
)
from backend.sim.tournament_engine import _initialize_pool_round, _pool_max_rounds, initialize_stage


def _national_team(db, country: str) -> Team:
    nation = db.scalar(select(Nation).where(Nation.name == country))
    assert nation is not None, f"Nation not found: {country}"
    return get_or_create_national_team(db, nation)


def _split_series_scores(games: list[Game], team_a_id: int, team_b_id: int) -> None:
    """Both teams 1-1; team_a has better run differential (+4 vs -4)."""
    g0, g1 = games[0], games[1]
    if g0.home_team_id == team_a_id:
        g0.home_score, g0.away_score = 5, 0
    else:
        g0.away_score, g0.home_score = 5, 0
    g0.status = "final"
    if g1.home_team_id == team_b_id:
        g1.home_score, g1.away_score = 2, 1
    else:
        g1.away_score, g1.home_score = 2, 1
    g1.status = "final"


def _two_team_pool(db, *, name: str, ladder: list[str], seeds: tuple[int, int]):
    """Build a 2-team home-and-home pool with authored tiebreakers. seeds=(a_seed, b_seed)."""
    team_a = _national_team(db, "North Korea")
    team_b = _national_team(db, "Palestine")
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
                    "format": "pool_play",
                    "config": {
                        "groups": [{"name": "Pool"}],
                        "games_per_pair": 2,
                        "tiebreakers": ladder,
                    },
                    "groups": [{"name": "Pool"}],
                }
            ],
        },
    )
    db.commit()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
    a_seed, b_seed = seeds
    db.add(
        TournamentEntry(
            tournament_id=tournament.id,
            stage_id=stage.id,
            group_id=group.id,
            team_id=team_a.id,
            seed=a_seed,
            status="active",
        )
    )
    db.add(
        TournamentEntry(
            tournament_id=tournament.id,
            stage_id=stage.id,
            group_id=group.id,
            team_id=team_b.id,
            seed=b_seed,
            status="active",
        )
    )
    db.commit()
    initialize_stage(db, stage.id)
    for round_number in range(1, _pool_max_rounds(db, stage) + 1):
        _initialize_pool_round(db, stage, round_number)
    db.commit()
    games = list(
        db.scalars(
            select(Game).where(Game.tournament_id == tournament.id, Game.game_type == "tournament")
        ).all()
    )
    assert len(games) == 2
    _split_series_scores(games, team_a.id, team_b.id)
    db.commit()
    return tournament, stage, group, team_a, team_b


def test_parse_tiebreakers_omit_means_none() -> None:
    assert parse_tiebreakers({}) is None
    assert parse_tiebreakers({"tiebreakers": None}) is None
    assert parse_tiebreakers({"tiebreakers": ["h2h", "run_diff", "bogus", "h2h"]}) == [
        "h2h",
        "run_diff",
    ]


def test_seed_aliases_to_draw_and_new_rate_ids_parse() -> None:
    assert parse_tiebreakers({"tiebreakers": ["seed", "draw", "runs_allowed_per_ip"]}) == [
        "draw",
        "runs_allowed_per_ip",
    ]
    assert normalize_tiebreakers(["runs_scored_per_ab", "seed"]) == [
        "runs_scored_per_ab",
        "draw",
    ]


def test_presets_are_default_and_no_games_only() -> None:
    assert set(PRESETS) == {"default", "no_games"}
    assert PRESET_DEFAULT == ["mini_table", "h2h", "game"]
    assert PRESET_NO_GAMES == [
        "mini_table",
        "h2h",
        "run_diff",
        "runs_scored",
        "runs_allowed_per_ip",
        "runs_scored_per_ab",
        "draw",
    ]
    assert effective_pool_tiebreakers({}) == PRESET_DEFAULT
    assert effective_pool_tiebreakers({"tiebreakers": None}) == PRESET_DEFAULT
    assert effective_pool_tiebreakers({"tiebreakers": ["h2h", "game"]}) == ["h2h", "game"]


def test_h2h_first_vs_run_diff_first_orders_differently() -> None:
    """Split 1-1 series: run_diff favors A; h2h tied then seed favors B → different order."""
    seed_database()
    db = SessionLocal()
    try:
        _, stage_rd, group_rd, team_a, team_b = _two_team_pool(
            db,
            name="Authored RD First",
            ladder=["run_diff", "seed"],
            seeds=(1, 2),
        )
        entries_rd = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage_rd.id)).all()
        )
        order_rd = [
            entry.team_id
            for entry in resolve_group_standings(
                db, stage_rd, entries_rd, group_id=group_rd.id, allow_simulation=False
            )
        ]
        assert order_rd == [team_a.id, team_b.id]

        _, stage_h2h, group_h2h, _, _ = _two_team_pool(
            db,
            name="Authored H2H Seed Flip",
            ladder=["h2h", "seed"],
            seeds=(2, 1),  # B better seed when H2H is tied
        )
        entries_h2h = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage_h2h.id)).all()
        )
        order_h2h = [
            entry.team_id
            for entry in resolve_group_standings(
                db, stage_h2h, entries_h2h, group_id=group_h2h.id, allow_simulation=False
            )
        ]
        assert order_h2h == [team_b.id, team_a.id]
        assert order_rd != order_h2h
    finally:
        db.close()


def test_gac_split_series_plays_deciding_game() -> None:
    """GAC ladder is h2h + mini_table; a 1-1 series still plays game 3."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, _team_a, _team_b = _two_team_pool(
            db,
            name="GAC Split Game Three",
            ladder=["h2h", "mini_table"],
            seeds=(2, 1),
        )
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        ordered = resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
        db.commit()
        assert len(ordered) == 2
        tiebreakers = list(
            db.scalars(
                select(Game).where(
                    Game.tournament_id == tournament.id,
                    Game.game_type == "tiebreaker",
                    Game.status == "final",
                )
            ).all()
        )
        assert len(tiebreakers) == 1
    finally:
        db.close()


def test_omitted_tiebreakers_uses_default_ladder_and_plays_game() -> None:
    """No tiebreakers key → Default (mini_table → h2h → game) still simulates a TB game."""
    seed_database()
    db = SessionLocal()
    try:
        team_a = _national_team(db, "North Korea")
        team_b = _national_team(db, "Palestine")
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Default Auto Ladder",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {
                            "groups": [{"name": "Pool"}],
                            "games_per_pair": 2,
                        },
                        "groups": [{"name": "Pool"}],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        assert "tiebreakers" not in (stage.config or {})
        for seed, team in enumerate((team_a, team_b), start=1):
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
        for round_number in range(1, _pool_max_rounds(db, stage) + 1):
            _initialize_pool_round(db, stage, round_number)
        db.commit()
        games = list(
            db.scalars(
                select(Game).where(Game.tournament_id == tournament.id, Game.game_type == "tournament")
            ).all()
        )
        assert len(games) == 2
        _split_series_scores(games, team_a.id, team_b.id)
        db.commit()
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        ordered = resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
        db.commit()
        assert len(ordered) == 2
        tiebreakers = list(
            db.scalars(
                select(Game).where(
                    Game.tournament_id == tournament.id,
                    Game.game_type == "tiebreaker",
                    Game.status == "final",
                )
            ).all()
        )
        assert len(tiebreakers) == 1
    finally:
        db.close()


def test_authored_game_creates_tiebreaker_game() -> None:
    """With only ``game`` in the ladder, a two-team W-L tie simulates a TB game."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, _team_a, _team_b = _two_team_pool(
            db,
            name="Game Criterion TB",
            ladder=["game"],
            seeds=(1, 2),
        )
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        ordered = resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
        db.commit()
        assert len(ordered) == 2

        tiebreakers = list(
            db.scalars(
                select(Game).where(
                    Game.tournament_id == tournament.id,
                    Game.game_type == "tiebreaker",
                    Game.status == "final",
                )
            ).all()
        )
        assert len(tiebreakers) == 1
    finally:
        db.close()


def _set_game_winner(game: Game, winner_id: int) -> None:
    if game.home_team_id == winner_id:
        game.home_score, game.away_score = 3, 1
    else:
        game.away_score, game.home_score = 3, 1
    game.status = "final"


def _pair_games(games: list[Game], team_a_id: int, team_b_id: int) -> list[Game]:
    pair = [
        game
        for game in games
        if frozenset({game.home_team_id, game.away_team_id}) == frozenset({team_a_id, team_b_id})
    ]
    assert len(pair) == 2
    return pair


def _four_team_two_knots(db, *, name: str, advance_spots: int):
    """A/B 5-1 with a 1-1 series; C/D 1-5 with a 1-1 series. Top N advance."""
    team_a = _national_team(db, "North Korea")
    team_b = _national_team(db, "Palestine")
    team_c = _national_team(db, "Côte d'Ivoire")
    team_d = _national_team(db, "Japan")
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
                    "format": "pool_play",
                    "config": {
                        "groups": [{"name": "Pool"}],
                        "games_per_pair": 2,
                        "tiebreakers": ["h2h", "mini_table"],
                    },
                    "groups": [{"name": "Pool"}],
                    "advancement_rules": [{"qualifier_type": "top_n", "spots": advance_spots, "to_stage": 2}],
                },
                {
                    "stage_number": 2,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"team_count": 4, "seeded": True},
                    "groups": [],
                },
            ],
        },
    )
    db.commit()
    stage = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id, TournamentStage.stage_number == 1
        )
    )
    group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
    for seed, team in enumerate((team_a, team_b, team_c, team_d), start=1):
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
    for round_number in range(1, _pool_max_rounds(db, stage) + 1):
        _initialize_pool_round(db, stage, round_number)
    db.commit()
    games = list(
        db.scalars(select(Game).where(Game.tournament_id == tournament.id, Game.game_type == "tournament")).all()
    )
    a_id, b_id, c_id, d_id = team_a.id, team_b.id, team_c.id, team_d.id
    ab = _pair_games(games, a_id, b_id)
    _set_game_winner(ab[0], a_id)
    _set_game_winner(ab[1], b_id)
    cd = _pair_games(games, c_id, d_id)
    _set_game_winner(cd[0], c_id)
    _set_game_winner(cd[1], d_id)
    for winner_id, loser_id in ((a_id, c_id), (a_id, d_id), (b_id, c_id), (b_id, d_id)):
        for game in _pair_games(games, winner_id, loser_id):
            _set_game_winner(game, winner_id)
    db.commit()
    return tournament, stage, group, (team_a, team_b, team_c, team_d)


def test_gac_leftover_skips_games_when_both_in_or_both_out() -> None:
    """Top 2 of 4: A/B both advance and C/D both miss — no deciding games."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, _teams = _four_team_two_knots(
            db, name="Both In Both Out", advance_spots=2
        )
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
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
        assert tiebreakers == []
    finally:
        db.close()


def test_gac_leftover_plays_game_when_cutoff_straddled() -> None:
    """Top 3 of 4: C/D 1-1 leftover plays a deciding game; A/B both already in do not."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, teams = _four_team_two_knots(
            db, name="Cutoff Straddle", advance_spots=3
        )
        team_a, team_b, team_c, team_d = teams
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        resolve_group_standings(db, stage, entries, group_id=group.id, allow_simulation=True)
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
        assert len(tiebreakers) == 1
        pair = {tiebreakers[0].home_team_id, tiebreakers[0].away_team_id}
        assert pair == {team_c.id, team_d.id}
        assert team_a.id not in pair and team_b.id not in pair
    finally:
        db.close()


def test_rate_criteria_split_tied_band() -> None:
    """runs_allowed_per_ip (lower better) and runs_scored_per_ab (higher better) order teams."""
    from unittest.mock import MagicMock

    from backend.sim.group_tiebreakers import GroupRecord, GroupTiebreakerContext, _split_by_criterion

    entry_a = MagicMock()
    entry_a.team_id = 1
    entry_a.seed = 2
    entry_b = MagicMock()
    entry_b.team_id = 2
    entry_b.seed = 1

    record_a = GroupRecord(entry=entry_a, team=MagicMock())
    record_a.runs_scored = 10
    record_a.runs_allowed = 6
    record_a.at_bats = 40
    record_a.defensive_outs = 27  # 9 IP → 6/27

    record_b = GroupRecord(entry=entry_b, team=MagicMock())
    record_b.runs_scored = 8
    record_b.runs_allowed = 9
    record_b.at_bats = 50
    record_b.defensive_outs = 27  # 9 IP → 9/27

    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={1: record_a, 2: record_b},
        criteria=["runs_allowed_per_ip", "runs_scored_per_ab", "draw"],
    )
    db = MagicMock()
    rng = __import__("random").Random(0)

    ip_bands = _split_by_criterion(
        db,
        context,
        [entry_a, entry_b],
        "runs_allowed_per_ip",
        rng=rng,
        allow_simulation=False,
    )
    assert [[e.team_id for e in band] for band in ip_bands] == [[1], [2]]

    ab_bands = _split_by_criterion(
        db,
        context,
        [entry_a, entry_b],
        "runs_scored_per_ab",
        rng=rng,
        allow_simulation=False,
    )
    # 10/40 = 0.25 > 8/50 = 0.16 → A first
    assert [[e.team_id for e in band] for band in ab_bands] == [[1], [2]]

    draw_bands = _split_by_criterion(
        db,
        context,
        [entry_a, entry_b],
        "draw",
        rng=rng,
        allow_simulation=False,
    )
    # Lower seed wins draw → B (seed 1) before A (seed 2)
    assert [[e.team_id for e in band] for band in draw_bands] == [[2], [1]]
