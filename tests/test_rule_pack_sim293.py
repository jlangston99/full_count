"""FILE GUIDE
SIM-293 rule pack: resolution order (tournament > league > world), tournament-only
mercy, world defaults copied onto a new league, and preset catalog.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import Game, League, Tournament, WorldMeta
from backend.rule_pack import (
    default_rule_pack,
    list_presets,
    pack_to_dict,
    preset_pack,
    resolve_rule_pack,
)
from backend.seed import reset_database, seed_database
from backend.sim import engine as sim_engine
from backend.sim.engine import simulate_game


client = TestClient(app)


def _scheduled_game(db) -> Game:
    game = db.query(Game).filter(Game.status == "scheduled", Game.league_id.isnot(None)).first()
    if game is None:
        game = db.query(Game).filter(Game.league_id.isnot(None)).first()
        assert game is not None
        game.status = "scheduled"
        game.home_score = 0
        game.away_score = 0
        game.inning_scores = None
        db.commit()
    return game


def _league_payload(**overrides) -> dict:
    payload = {
        "name": "Rule Pack League",
        "abbreviation": "RPL",
        "region": "Europe",
        "level": "1",
        "schedule": {"config_type": "total_games", "total_games": 60},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_resolution_order_tournament_then_league_then_world() -> None:
    classic = default_rule_pack()
    world = replace(classic, mercy_rule_enabled=True, mercy_rule_run_diff=20, regulation_innings=9)
    league = replace(classic, mercy_rule_enabled=True, mercy_rule_run_diff=12, regulation_innings=7)
    tournament_pack = {"mercy_rule_run_diff": 8}

    resolved = resolve_rule_pack(world=world, league=league, tournament_pack=tournament_pack)
    assert resolved.mercy_rule_run_diff == 8
    assert resolved.regulation_innings == 7
    assert resolved.mercy_rule_enabled is True

    league_only = resolve_rule_pack(world=world, league=league, tournament_pack=None)
    assert league_only.mercy_rule_run_diff == 12
    assert league_only.regulation_innings == 7

    world_only = resolve_rule_pack(world=world, league=None, tournament_pack=None)
    assert world_only.mercy_rule_run_diff == 20
    assert world_only.regulation_innings == 9


def test_presets_include_mlb_and_amateur_mercy() -> None:
    presets = list_presets()
    ids = {item["id"] for item in presets}
    assert "mlb_2024" in ids
    assert "amateur_7_mercy" in ids
    assert "wbc_extras" in ids
    assert len(presets) >= 2

    mlb = preset_pack("mlb_2024")
    assert mlb.regulation_innings == 9
    assert mlb.extra_inning_ghost_runner is True
    assert mlb.ghost_runner_from_inning == 10
    assert mlb.mercy_rule_enabled is False

    amateur = preset_pack("amateur_7_mercy")
    assert amateur.regulation_innings == 7
    assert amateur.mercy_rule_enabled is True
    assert amateur.mercy_rule_after_inning == 5
    assert amateur.mercy_rule_run_diff == 10


def test_rule_pack_catalog_endpoint() -> None:
    reset_database()
    response = client.get("/api/world/rule-pack")
    assert response.status_code == 200, response.text
    body = response.json()
    ids = {item["id"] for item in body["presets"]}
    assert {"mlb_2024", "amateur_7_mercy"} <= ids
    assert body["pack"]["regulation_innings"] == 9
    assert body["pack"]["mercy_rule_enabled"] is False


def test_new_league_inherits_world_rule_pack() -> None:
    reset_database()
    db = SessionLocal()
    try:
        meta = db.get(WorldMeta, 1)
        if meta is None:
            meta = WorldMeta(id=1, name="Test World", kind="save")
            db.add(meta)
        meta.rule_pack = pack_to_dict(preset_pack("amateur_7_mercy"))
        db.commit()
    finally:
        db.close()

    response = client.post("/api/leagues", json=_league_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["regulation_innings"] == 7
    assert body["mercy_rule_enabled"] is True
    assert body["mercy_rule_after_inning"] == 5
    assert body["mercy_rule_run_diff"] == 10
    assert body["extra_inning_ghost_runner"] is False
    assert body["uses_dh"] is True


def test_tournament_mercy_overrides_league() -> None:
    """League mercy stays off; the tournament pack alone ends the game early."""
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.mercy_rule_enabled = False
        league.regulation_innings = 9
        tournament = Tournament(
            name="Mercy Cup",
            abbreviation="MC",
            type="international",
            team_source="national",
            season=game.season,
            phase="intl_phase_ii",
            league_id=league.id,
            rule_pack={
                "mercy_rule_enabled": True,
                "mercy_rule_after_inning": 5,
                "mercy_rule_run_diff": 10,
            },
        )
        db.add(tournament)
        db.flush()
        game.tournament_id = tournament.id
        db.commit()

        def _mercy_halves(*args, **kwargs) -> tuple[int, int]:
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            runs = 10 if kwargs["half"] == "top" else 0
            return runs, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_mercy_halves):
            result = simulate_game(db, game.id, write_logs=False, flush=False)

        assert result["away_score"] >= 50
        assert result["home_score"] == 0
        assert game.inning_scores is not None
        assert game.inning_scores.get("ended_reason") == "mercy_rule"
        played = max(len(game.inning_scores.get("away") or []), len(game.inning_scores.get("home") or []))
        assert played == 5
    finally:
        db.close()


def test_ghost_and_mercy_chains_pick_the_latest_step() -> None:
    from backend.rule_pack import ghost_bases_for_inning, mercy_run_diff_for_inning

    ladder = preset_pack("extra_inning_ladder")
    assert ghost_bases_for_inning(ladder, 9) == ()
    assert ghost_bases_for_inning(ladder, 10) == (1,)
    assert ghost_bases_for_inning(ladder, 11) == (2,)
    assert ghost_bases_for_inning(ladder, 13) == (1, 2)
    assert ghost_bases_for_inning(ladder, 15) == (1, 2, 3)
    assert mercy_run_diff_for_inning(ladder, 2) is None
    assert mercy_run_diff_for_inning(ladder, 3) == 20
    assert mercy_run_diff_for_inning(ladder, 4) == 15
    assert mercy_run_diff_for_inning(ladder, 7) == 8
    assert ladder.tie_after_inning == 15
    assert ladder.tied_game_result == "tie"


def test_regulation_innings_allow_three_through_twenty_one() -> None:
    from backend.rule_pack import RulePackError, parse_rule_value

    assert parse_rule_value("regulation_innings", 3) == 3
    assert parse_rule_value("regulation_innings", 21) == 21
    try:
        parse_rule_value("regulation_innings", 2)
    except RulePackError:
        pass
    else:
        raise AssertionError("2 innings should be rejected")


def test_dh_plus_pitchers_hit_bats_ten() -> None:
    import random
    from types import SimpleNamespace

    from backend.sim.manager_ai import order_batting_lineup

    hitters = [SimpleNamespace(id=index, position="OF", bats="R") for index in range(1, 10)]
    pitcher = SimpleNamespace(id=99, position="SP", bats="R")
    skills = {player.id: SimpleNamespace(speed=40, overall=50, contact=50, power=40, eye=40) for player in hitters}
    skills[99] = SimpleNamespace(speed=10, overall=40, contact=20, power=10, eye=10)
    stats = {player.id: SimpleNamespace(ops=0.7) for player in [*hitters, pitcher]}
    ordered = order_batting_lineup(
        hitters,
        skills,
        stats,
        opponent_throws="R",
        rng=random.Random(1),
        pitcher=pitcher,
        uses_dh=True,
        pitchers_hit=True,
    )
    assert len(ordered) == 10
    assert ordered[-1].id == 99


def test_tie_rule_ends_level_without_a_phantom_run() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.tie_after_inning = 3
        league.tied_game_result = "tie"
        league.regulation_innings = 9
        db.commit()
        calls = {"n": 0}

        def _scoreless(*args, **kwargs) -> tuple[int, int]:
            calls["n"] += 1
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            return 0, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_scoreless):
            result = simulate_game(db, game.id, write_logs=False, flush=False)

        assert result["home_score"] == 0
        assert result["away_score"] == 0
        assert game.inning_scores.get("ended_reason") == "tie"
        assert calls["n"] == 6
    finally:
        db.close()


def test_replay_plays_the_game_a_second_time() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.tie_after_inning = 2
        league.tied_game_result = "replay"
        db.commit()
        calls = {"n": 0}

        def _scoreless(*args, **kwargs) -> tuple[int, int]:
            calls["n"] += 1
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            return 0, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_scoreless):
            result = simulate_game(db, game.id, write_logs=False, flush=False)

        assert result["home_score"] == result["away_score"] == 0
        assert game.inning_scores.get("ended_reason") == "tie"
        assert game.inning_scores.get("replayed") is True
        assert calls["n"] == 8
    finally:
        db.close()


def test_mercy_chain_uses_the_early_threshold() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.mercy_rule_enabled = True
        league.mercy_steps = [
            {"after_inning": 3, "run_diff": 20},
            {"after_inning": 5, "run_diff": 8},
        ]
        league.mercy_rule_after_inning = 7
        league.mercy_rule_run_diff = 10
        db.commit()

        def _mercy_halves(*args, **kwargs) -> tuple[int, int]:
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            runs = 10 if kwargs["half"] == "top" else 0
            return runs, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_mercy_halves):
            result = simulate_game(db, game.id, write_logs=False, flush=False)

        assert result["away_score"] == 30
        assert result["home_score"] == 0
        assert game.inning_scores.get("ended_reason") == "mercy_rule"
        played = max(len(game.inning_scores.get("away") or []), len(game.inning_scores.get("home") or []))
        assert played == 3
    finally:
        db.close()


def test_save_and_delete_custom_rule_preset() -> None:
    reset_database()
    response = client.post(
        "/api/world/rule-pack/presets",
        json={
            "label": "My cup rules",
            "pack": {
                "regulation_innings": 12,
                "pitchers_hit": True,
                "uses_dh": True,
                "tie_after_inning": 15,
                "tied_game_result": "replay",
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    preset = body["preset"]
    assert preset["custom"] is True
    assert preset["pack"]["regulation_innings"] == 12
    assert preset["pack"]["pitchers_hit"] is True
    assert preset["id"].startswith("custom_")

    catalog = client.get("/api/world/rule-pack")
    assert catalog.status_code == 200
    ids = {item["id"] for item in catalog.json()["presets"]}
    assert preset["id"] in ids
    assert "extra_inning_ladder" in ids

    removed = client.delete(f"/api/world/rule-pack/presets/{preset['id']}")
    assert removed.status_code == 200, removed.text
    ids_after = {item["id"] for item in removed.json()["presets"]}
    assert preset["id"] not in ids_after
    assert "mlb_2024" in ids_after
