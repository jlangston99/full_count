"""SIM-18: promotion/relegation Create+Edit rules, wildcard, tournament playoffs."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select, text

pytestmark = pytest.mark.serial

from backend.creation import apply_relegation_rules_from_payload, create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.models import (
    Base,
    Game,
    League,
    LeagueDivision,
    RelegationPlayoff,
    RelegationRule,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
)
from backend.sim.relegation import (
    clubs_missing_division,
    clubs_needing_division_assignment,
    process_season_end,
)
from backend.updates import update_league_from_payload


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _two_league_world(db) -> tuple[League, League, list[Team], list[Team]]:
    upper = create_league_from_payload(
        db,
        {
            "name": "Upper League",
            "abbreviation": "UPR",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 10},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "U", "nick_name": f"A{i}", "abbreviation": f"UA{i}", "country": "Germany", "city": "Berlin"}
                for i in range(4)
            ],
        },
    )
    lower = create_league_from_payload(
        db,
        {
            "name": "Lower League",
            "abbreviation": "LWR",
            "region": "Europe",
            "type": "Club",
            "level": "2",
            "schedule": {"config_type": "total_games", "total_games": 10},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "L", "nick_name": f"B{i}", "abbreviation": f"LB{i}", "country": "Germany", "city": "Hamburg"}
                for i in range(4)
            ],
            "relegation_rules": [
                {
                    "rule_type": "top_n",
                    "spots": 1,
                    "to_league_name": "Upper League",
                    "to_subleague": "Main",
                    "to_division": "Main",
                    "league_scope": True,
                }
            ],
        },
    )
    apply_relegation_rules_from_payload(
        db,
        upper,
        [
            {
                "rule_type": "bottom_n",
                "spots": 1,
                "to_league_name": "Lower League",
                "to_subleague": "Main",
                "to_division": "Main",
                "league_scope": True,
            }
        ],
        replace_existing=True,
    )
    db.flush()
    upper_teams = list(db.scalars(select(Team).where(Team.league_id == upper.id)).all())
    lower_teams = list(db.scalars(select(Team).where(Team.league_id == lower.id)).all())
    return upper, lower, upper_teams, lower_teams


def _add_final_game(
    db, *, season: int, league_id: int, home: Team, away: Team, home_score: int, away_score: int
) -> None:
    db.add(
        Game(
            season=season,
            date=date(season, 6, 1),
            home_team_id=home.id,
            away_team_id=away.id,
            home_score=home_score,
            away_score=away_score,
            status="final",
            league_id=league_id,
            game_type="regular",
        )
    )


def _seed_strict_ladder(db, *, season: int, league_id: int, teams: list[Team]) -> list[Team]:
    """Best-first ladder via final regular games (needed so promo/rel is eligible)."""
    ranked = sorted(teams, key=lambda row: row.id)
    for index, better in enumerate(ranked):
        for worse in ranked[index + 1 :]:
            _add_final_game(
                db,
                season=season,
                league_id=league_id,
                home=better,
                away=worse,
                home_score=5,
                away_score=1,
            )
    return ranked


def test_create_and_edit_relegation_rules_with_wildcard() -> None:
    _wipe()
    with SessionLocal() as db:
        upper, lower, _, _ = _two_league_world(db)
        rules = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == lower.id)).all()
        assert len(rules) == 1
        assert rules[0].rule_type == "top_n"
        assert rules[0].spots == 1

        update_league_from_payload(
            db,
            lower.id,
            {
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 2,
                        "to_league_name": upper.name,
                        "to_subleague": "Main",
                        "to_division": "Main",
                        "league_scope": True,
                        "include_wildcard": True,
                        "wildcard_spots": 1,
                    }
                ]
            },
        )
        db.expire_all()
        updated = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == lower.id)).all()
        types = sorted(rule.rule_type for rule in updated)
        assert types == ["top_n", "wildcard"]
        top = next(rule for rule in updated if rule.rule_type == "top_n")
        wild = next(rule for rule in updated if rule.rule_type == "wildcard")
        assert top.spots == 2
        assert wild.spots == 1


def test_automatic_top_n_bottom_n_season_end() -> None:
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, lower_teams = _two_league_world(db)
        # Worst upper team relegates; best lower team promotes.
        ranked_upper = _seed_strict_ladder(db, season=2000, league_id=upper.id, teams=upper_teams)
        ranked_lower = _seed_strict_ladder(db, season=2000, league_id=lower.id, teams=lower_teams)
        db.flush()

        worst_upper = ranked_upper[-1]
        best_lower = ranked_lower[0]
        result = process_season_end(2000, db)
        db.commit()

        assert any(move["movement"] == "relegated" for move in result["applied_moves"])
        assert any(move["movement"] == "promoted" for move in result["applied_moves"])
        db.refresh(worst_upper)
        db.refresh(best_lower)
        assert worst_upper.league_id == lower.id
        assert best_lower.league_id == upper.id


def test_start_season_defers_promo_rel_until_floor_year() -> None:
    """Rules with start_season must not move clubs before that season's results."""
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, lower_teams = _two_league_world(db)
        for rule in db.scalars(select(RelegationRule)).all():
            rule.start_season = 2001
        _seed_strict_ladder(db, season=2000, league_id=upper.id, teams=upper_teams)
        _seed_strict_ladder(db, season=2000, league_id=lower.id, teams=lower_teams)
        db.flush()

        early = process_season_end(2000, db, dry_run=True)
        assert early["applied_moves"] == []
        assert any("rule starts in 2001" in warning for warning in early["warnings"])

        _seed_strict_ladder(db, season=2001, league_id=upper.id, teams=upper_teams)
        _seed_strict_ladder(db, season=2001, league_id=lower.id, teams=lower_teams)
        db.flush()
        later = process_season_end(2001, db, dry_run=True)
        assert later["applied_moves"]
        assert not any("rule starts in 2001" in warning for warning in later["warnings"])


def test_edit_persists_and_clears_start_season() -> None:
    """SIM-453: Edit League can set/clear start_season on a rule."""
    _wipe()
    with SessionLocal() as db:
        upper, lower, _, _ = _two_league_world(db)
        update_league_from_payload(
            db,
            lower.id,
            {
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 2,
                        "to_league_name": upper.name,
                        "to_subleague": "Main",
                        "to_division": "Main",
                        "league_scope": True,
                        "start_season": 2004,
                    }
                ]
            },
        )
        db.expire_all()
        rules = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == lower.id)).all()
        assert len(rules) == 1
        assert rules[0].start_season == 2004

        update_league_from_payload(
            db,
            lower.id,
            {
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 2,
                        "to_league_name": upper.name,
                        "to_subleague": "Main",
                        "to_division": "Main",
                        "league_scope": True,
                    }
                ]
            },
        )
        db.expire_all()
        cleared = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == lower.id)).all()
        assert len(cleared) == 1
        assert cleared[0].start_season is None


def test_create_reciprocal_shares_start_season() -> None:
    """SIM-453: create_reciprocal on top_n adds/updates matching bottom_n with same start_season."""
    _wipe()
    with SessionLocal() as db:
        upper = create_league_from_payload(
            db,
            {
                "name": "AL Only",
                "abbreviation": "ALO",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {
                        "name": "A",
                        "nick_name": f"T{i}",
                        "abbreviation": f"AT{i}",
                        "country": "Germany",
                        "city": "Berlin",
                    }
                    for i in range(4)
                ],
            },
        )
        lower = create_league_from_payload(
            db,
            {
                "name": "NL Only",
                "abbreviation": "NLO",
                "region": "Europe",
                "type": "Club",
                "level": "2",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {
                        "name": "N",
                        "nick_name": f"T{i}",
                        "abbreviation": f"NT{i}",
                        "country": "Germany",
                        "city": "Hamburg",
                    }
                    for i in range(4)
                ],
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 3,
                        "to_league_name": "AL Only",
                        "to_subleague": "Main",
                        "to_division": "Main",
                        "league_scope": True,
                        "start_season": 2004,
                        "create_reciprocal": True,
                    }
                ],
            },
        )
        db.expire_all()
        promo = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == lower.id)).all()
        assert len(promo) == 1
        assert promo[0].rule_type == "top_n"
        assert promo[0].start_season == 2004

        recip = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == upper.id)).all()
        assert len(recip) == 1
        assert recip[0].rule_type == "bottom_n"
        assert recip[0].spots == 3
        assert recip[0].to_league_id == lower.id
        assert recip[0].start_season == 2004

        # Saving again with reciprocal must not duplicate; updates start_season.
        update_league_from_payload(
            db,
            lower.id,
            {
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 3,
                        "to_league_name": upper.name,
                        "to_subleague": "Main",
                        "to_division": "Main",
                        "league_scope": True,
                        "start_season": 2005,
                        "create_reciprocal": True,
                    }
                ]
            },
        )
        db.expire_all()
        recip_again = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == upper.id)).all()
        assert len(recip_again) == 1
        assert recip_again[0].start_season == 2005


def test_idle_league_skips_promo_rel_while_played_league_moves() -> None:
    """SIM-377: new/idle leagues with zero final regular games must not ladder."""
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, lower_teams = _two_league_world(db)
        # Only the upper league played; lower is brand-new / never finished a game.
        ranked_upper = _seed_strict_ladder(db, season=2000, league_id=upper.id, teams=upper_teams)
        db.flush()

        result = process_season_end(2000, db, dry_run=True)
        skip_warnings = [w for w in result["warnings"] if "no games played in 2000" in w]
        assert any(lower.name in w for w in skip_warnings)
        assert not any(upper.name in w for w in skip_warnings)

        relegated_ids = {
            move["team_id"] for move in result["applied_moves"] if move["movement"] == "relegated"
        }
        promoted_ids = {
            move["team_id"] for move in result["applied_moves"] if move["movement"] == "promoted"
        }
        assert ranked_upper[-1].id in relegated_ids
        assert promoted_ids == set()
        for team in lower_teams:
            db.refresh(team)
            assert team.league_id == lower.id


def test_playoff_rule_without_tournament_warns() -> None:
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, lower_teams = _two_league_world(db)
        apply_relegation_rules_from_payload(
            db,
            lower,
            [
                {
                    "rule_type": "playoff",
                    "spots": 2,
                    "to_league_name": upper.name,
                    "to_subleague": "Main",
                    "to_division": "Main",
                    "league_scope": True,
                }
            ],
            replace_existing=True,
        )
        _seed_strict_ladder(db, season=2001, league_id=upper.id, teams=upper_teams)
        _seed_strict_ladder(db, season=2001, league_id=lower.id, teams=lower_teams)
        db.flush()
        result = process_season_end(2001, db)
        assert any("no tournament attached" in warning for warning in result["warnings"])
        assert result["applied_moves"] == [] or all(
            move["from_league_id"] != lower.id for move in result["applied_moves"]
        )


def test_playoff_rule_creates_tournament_and_promotes_champion() -> None:
    _wipe()
    with SessionLocal() as db:
        upper, lower, _, lower_teams = _two_league_world(db)
        created = apply_relegation_rules_from_payload(
            db,
            lower,
            [
                {
                    "rule_type": "playoff",
                    "spots": 2,
                    "to_league_name": upper.name,
                    "to_subleague": "Main",
                    "to_division": "Main",
                    "league_scope": True,
                    "create_tournament": True,
                    "series_length": 3,
                    "include_wildcard": False,
                }
            ],
            replace_existing=True,
        )
        playoff_rule = next(rule for rule in created if rule.rule_type == "playoff")
        assert playoff_rule.tournament_id is not None
        tournament = db.get(Tournament, playoff_rule.tournament_id)
        assert tournament is not None
        assert tournament.league_id == lower.id
        assert "Relegation" in tournament.name or tournament.abbreviation

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        ranked = _seed_strict_ladder(db, season=2002, league_id=lower.id, teams=lower_teams)
        champion = ranked[0]
        runner = ranked[1]
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=champion.id,
                seed=1,
                status="champion",
            )
        )
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=runner.id,
                seed=2,
                status="eliminated",
            )
        )
        tournament.season = 2002
        stage.status = "complete"
        db.flush()

        result = process_season_end(2002, db)
        db.commit()
        assert any(move["movement"] == "promoted" for move in result["applied_moves"])
        db.refresh(champion)
        assert champion.league_id == upper.id
        playoff_rows = db.scalars(select(RelegationPlayoff).where(RelegationPlayoff.rule_id == playoff_rule.id)).all()
        assert playoff_rows
        assert playoff_rows[0].winner_team_id == champion.id
        assert playoff_rows[0].tournament_id == tournament.id


def test_season_end_uses_game_records_not_wiped_live_wins() -> None:
    """Offseason may wipe Team.wins; promo/rel must still use that season's games."""
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, lower_teams = _two_league_world(db)
        # True standings from games: best upper stays, worst upper relegates.
        ranked_upper = sorted(upper_teams, key=lambda row: row.id)
        best_upper, *middle_upper, worst_upper = ranked_upper
        # Best beats everyone; middle beat the worst so the floor is unambiguous.
        for opponent in ranked_upper[1:]:
            _add_final_game(
                db,
                season=2002,
                league_id=upper.id,
                home=best_upper,
                away=opponent,
                home_score=5,
                away_score=1,
            )
        for opponent in middle_upper:
            _add_final_game(
                db,
                season=2002,
                league_id=upper.id,
                home=opponent,
                away=worst_upper,
                home_score=3,
                away_score=0,
            )
        ranked_lower = sorted(lower_teams, key=lambda row: row.id)
        best_lower = ranked_lower[0]
        for opponent in ranked_lower[1:]:
            _add_final_game(
                db,
                season=2002,
                league_id=lower.id,
                home=best_lower,
                away=opponent,
                home_score=4,
                away_score=0,
            )
        # Simulate year-roll wipe (what broke Pro/Reg 2002).
        for team in upper_teams + lower_teams:
            team.wins = 0
            team.losses = 0
        db.flush()

        result = process_season_end(2002, db, dry_run=True)
        relegated_ids = {
            move["team_id"] for move in result["applied_moves"] if move["movement"] == "relegated"
        }
        promoted_ids = {
            move["team_id"] for move in result["applied_moves"] if move["movement"] == "promoted"
        }
        assert worst_upper.id in relegated_ids
        assert best_upper.id not in relegated_ids
        assert best_lower.id in promoted_ids


def test_relegation_rule_tiebreakers_persist_and_clubs_missing_division() -> None:
    _wipe()
    with SessionLocal() as db:
        upper, lower, upper_teams, _ = _two_league_world(db)
        apply_relegation_rules_from_payload(
            db,
            upper,
            [
                {
                    "rule_type": "bottom_n",
                    "spots": 1,
                    "to_league_name": lower.name,
                    "to_subleague": "Main",
                    "to_division": "Main",
                    "league_scope": True,
                    # Legacy "seed" is accepted and stored as canonical "draw".
                    "tiebreakers": ["h2h", "run_diff", "seed"],
                }
            ],
            replace_existing=True,
        )
        db.flush()
        rule = db.scalar(select(RelegationRule).where(RelegationRule.from_league_id == upper.id))
        assert rule is not None
        assert rule.tiebreakers == ["h2h", "run_diff", "draw"]
        assert rule.to_division_id is not None

        orphan = upper_teams[0]
        orphan.division_id = None
        orphan.subleague_id = None
        db.flush()
        missing = clubs_missing_division(db)
        assert any(row["team_id"] == orphan.id for row in missing)


def test_destination_division_matches_name_when_subleague_default_wrong() -> None:
    """UI often sends to_subleague=Main; bind by division name when that is unique."""
    _wipe()
    with SessionLocal() as db:
        upper = create_league_from_payload(
            db,
            {
                "name": "Prime League",
                "abbreviation": "PRM",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [{"name": "AL", "divisions": [{"name": "AL"}]}],
                "teams": [
                    {"name": "P", "nick_name": f"T{i}", "abbreviation": f"PT{i}", "country": "USA", "city": "NY"}
                    for i in range(2)
                ],
            },
        )
        lower = create_league_from_payload(
            db,
            {
                "name": "Reserve League",
                "abbreviation": "RSV",
                "region": "Europe",
                "type": "Club",
                "level": "2",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [{"name": "NL", "divisions": [{"name": "NL"}]}],
                "teams": [
                    {"name": "R", "nick_name": f"T{i}", "abbreviation": f"RT{i}", "country": "USA", "city": "LA"}
                    for i in range(2)
                ],
            },
        )
        created = apply_relegation_rules_from_payload(
            db,
            upper,
            [
                {
                    "rule_type": "bottom_n",
                    "spots": 1,
                    "to_league_id": lower.id,
                    "to_league_name": lower.name,
                    "to_subleague": "Main",
                    "to_division": "NL",
                    "league_scope": True,
                }
            ],
            replace_existing=True,
        )
        db.flush()
        rule = created[0]
        dest = db.scalar(select(LeagueDivision).where(LeagueDivision.league_id == lower.id))
        assert dest is not None
        assert rule.to_division_id == dest.id


def test_pending_division_assignment_applies_with_move() -> None:
    """Multi-division destinations need a pick with the move, not a year later."""
    _wipe()
    with SessionLocal() as db:
        upper = create_league_from_payload(
            db,
            {
                "name": "Top Flight",
                "abbreviation": "TOP",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [
                    {
                        "name": "Main",
                        "divisions": [{"name": "East"}, {"name": "West"}],
                    }
                ],
                "teams": [
                    {
                        "name": "U",
                        "nick_name": f"A{i}",
                        "abbreviation": f"UA{i}",
                        "country": "Germany",
                        "city": "Berlin",
                        "subleague": "Main",
                        "division": "East" if i < 2 else "West",
                    }
                    for i in range(4)
                ],
            },
        )
        lower = create_league_from_payload(
            db,
            {
                "name": "Second Flight",
                "abbreviation": "SEC",
                "region": "Europe",
                "type": "Club",
                "level": "2",
                "schedule": {"config_type": "total_games", "total_games": 10},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {
                        "name": "L",
                        "nick_name": f"B{i}",
                        "abbreviation": f"LB{i}",
                        "country": "Germany",
                        "city": "Hamburg",
                        "subleague": "Main",
                        "division": "Main",
                    }
                    for i in range(4)
                ],
                "relegation_rules": [
                    {
                        "rule_type": "top_n",
                        "spots": 1,
                        "to_league_name": "Top Flight",
                        "to_subleague": "Main",
                        "to_division": "",
                        "league_scope": True,
                    }
                ],
            },
        )
        db.flush()
        rule = db.scalar(select(RelegationRule).where(RelegationRule.from_league_id == lower.id))
        assert rule is not None
        rule.to_division_id = None
        db.flush()

        lower_teams = list(db.scalars(select(Team).where(Team.league_id == lower.id)).all())
        ranked_lower = _seed_strict_ladder(db, season=2000, league_id=lower.id, teams=lower_teams)
        champ = ranked_lower[0]
        db.flush()

        preview = process_season_end(2000, db, dry_run=True)
        assert any(
            move["team_id"] == champ.id and move["to_division_id"] is None
            for move in preview["applied_moves"]
        )
        pending = clubs_needing_division_assignment(db, preview["applied_moves"])
        pending_row = next(row for row in pending if row["team_id"] == champ.id)
        assert pending_row["pending_move"] is True
        assert len(pending_row["divisions"]) == 2

        east = next(div for div in pending_row["divisions"] if div["name"] == "East")
        applied = process_season_end(
            2000,
            db,
            division_overrides={champ.id: east["id"]},
        )
        move = next(row for row in applied["applied_moves"] if row["team_id"] == champ.id)
        assert move["to_division_id"] == east["id"]
        db.refresh(champ)
        assert champ.league_id == upper.id
        assert champ.division_id == east["id"]

