"""FILE GUIDE
This file checks league playoffs and the Global Assembly of Champions (GAC).
It covers tiebreakers, at-large berths, division repair, win-loss recalculation,
playoff bracket configs, wildcard seeding, and best-of-seven home-field patterns.
"""

from __future__ import annotations

import random
from datetime import date

import pytest

from backend.database import SessionLocal

pytestmark = pytest.mark.serial
from backend.models import Game, League, LeagueDivision, QualifierSpot, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
from sqlalchemy import or_, select
from backend.seed import repair_team_divisions_from_seed, seed_database
from backend.serializers import league_payload, tournament_payload
from backend.team_records import build_team_record_lookup, recalculate_team_records_from_games
from backend.sim.engine import simulate_game
from backend.sim.tiebreakers import select_teams_with_tiebreakers
from backend.sim.tournament_engine import _resolve_single_qualifier_spot


# ---------------------------------------------------------------------------
# Tiebreakers and GAC qualification
# ---------------------------------------------------------------------------

def test_tiebreaker_prefers_playoff_team_for_at_large() -> None:
    """When tied for an at-large spot, the team marked preferred should win the tiebreaker."""
    seed_database()
    db = SessionLocal()
    try:
        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        teams = db.query(Team).filter(Team.league_id == league.id).limit(3).all()
        # Plain: verify expected outcome
        assert len(teams) >= 2
        teams[0].wins, teams[0].losses = 90, 72
        teams[1].wins, teams[1].losses = 90, 72
        db.commit()

        selected = select_teams_with_tiebreakers(
            db,
            teams[:2],
            1,
            season=2000,
            prefer_team_ids={teams[0].id},
            rng=random.Random(1),
        )
        # Plain: verify expected outcome
        assert selected[0].id == teams[0].id
    finally:
        db.close()


def test_league_at_large_excludes_playoff_champion() -> None:
    """League at-large berth should go to the best non-champion team."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import (
            GAC_TOURNAMENT_NAME,
            _create_playoff_tournament,
            _division_ids_for_league_id,
            _ensure_gac_qualifier_spots,
            create_gac_tournament,
        )

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        division_ids = _division_ids_for_league_id(db, league.id)
        # Plain: verify expected outcome
        assert division_ids is not None

        gac = create_gac_tournament(db, start_season=2000)
        playoff = _create_playoff_tournament(db, league, division_ids, start_season=2000)
        _ensure_gac_qualifier_spots(
            db,
            gac,
            playoff,
            [
                {"qualifier_type": "tournament_winner", "spots": 1},
                {"qualifier_type": "league_at_large", "spots": 1},
            ],
            start_season=2000,
        )
        db.commit()

        assert gac.name == GAC_TOURNAMENT_NAME

        league_teams = db.query(Team).filter(Team.league_id == playoff.league_id).all()
        for index, team in enumerate(league_teams):
            team.wins = 95 - index
            team.losses = index
            history = db.scalar(
                select(TeamSeasonHistory).where(
                    TeamSeasonHistory.team_id == team.id,
                    TeamSeasonHistory.season == 2000,
                )
            )
            if history is None:
                db.add(
                    TeamSeasonHistory(
                        team_id=team.id,
                        season=2000,
                        league_id=league.id,
                        division_id=team.division_id,
                        wins=team.wins,
                        losses=team.losses,
                        final_standing=index + 1,
                        movement="stayed",
                    )
                )
            else:
                history.wins = team.wins
                history.losses = team.losses
                history.league_id = league.id
        db.commit()

        champion = league_teams[0]
        stage = playoff.stages[0]
        existing_entries = db.query(TournamentEntry).filter(TournamentEntry.tournament_id == playoff.id).all()
        # Repair/seeding can leave a prior playoff field behind. Replace it so
        # this test always resolves against its known champion and standings.
        for entry in existing_entries:
            db.delete(entry)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=playoff.id,
                stage_id=stage.id,
                group_id=None,
                team_id=champion.id,
                seed=1,
                status="champion",
            )
        )
        for team in league_teams[1:5]:
            db.add(
                TournamentEntry(
                    tournament_id=playoff.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=team.id,
                    status="eliminated",
                )
            )
        db.commit()

        spot = (
            db.query(QualifierSpot)
            .filter(
                QualifierSpot.target_tournament_id == gac.id,
                QualifierSpot.source_tournament_id == playoff.id,
                QualifierSpot.qualifier_type == "league_at_large",
            )
            .one()
        )
        spot.assigned_team_id = None
        db.commit()
        from backend.sim.tournament_engine import _compute_qualifier_spot_team

        at_large = _compute_qualifier_spot_team(db, spot, rng=random.Random(2))
        # Plain: verify expected outcome
        assert at_large is not None
        assert at_large.id != champion.id
        assert at_large.id == league_teams[1].id
    finally:
        db.close()


def test_league_at_large_uses_full_league_not_division() -> None:
    """When the playoff champ is also league #1, at-large is league #2 even across divisions."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import (
            _create_playoff_tournament,
            _division_ids_for_league_id,
            _ensure_gac_qualifier_spots,
            create_gac_tournament,
        )
        from backend.sim.tournament_engine import _compute_qualifier_spot_team

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        assert league is not None
        division_ids = _division_ids_for_league_id(db, league.id)
        assert division_ids is not None and len(division_ids) >= 2

        gac = create_gac_tournament(db, start_season=2000)
        playoff = _create_playoff_tournament(db, league, division_ids, start_season=2000)
        _ensure_gac_qualifier_spots(
            db,
            gac,
            playoff,
            [
                {"qualifier_type": "tournament_winner", "spots": 1},
                {"qualifier_type": "league_at_large", "spots": 1},
            ],
            start_season=2000,
        )

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        div_a = [team for team in teams if team.division_id == division_ids[0]]
        div_b = [team for team in teams if team.division_id == division_ids[1]]
        assert len(div_a) >= 2 and len(div_b) >= 1

        for team in teams:
            team.wins, team.losses = 40, 60
        # League #1 and same-division #2 in div A; true league #2 in the other division.
        div_a[0].wins, div_a[0].losses = 90, 30
        div_a[1].wins, div_a[1].losses = 70, 50
        div_b[0].wins, div_b[0].losses = 80, 40
        db.flush()

        stage = playoff.stages[0]
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == playoff.id)):
            entry.status = "eliminated"
        champ_entry = db.scalar(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id == playoff.id,
                TournamentEntry.team_id == div_a[0].id,
            )
        )
        if champ_entry is None:
            db.add(
                TournamentEntry(
                    tournament_id=playoff.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=div_a[0].id,
                    seed=1,
                    status="champion",
                )
            )
        else:
            champ_entry.status = "champion"
        db.commit()

        # Persist season history so resolve does not depend on live Team.wins.
        for team in teams:
            existing = db.scalar(
                select(TeamSeasonHistory).where(
                    TeamSeasonHistory.team_id == team.id,
                    TeamSeasonHistory.season == 2000,
                )
            )
            if existing is None:
                db.add(
                    TeamSeasonHistory(
                        team_id=team.id,
                        season=2000,
                        league_id=league.id,
                        division_id=team.division_id,
                        wins=team.wins,
                        losses=team.losses,
                        final_standing=1,
                        movement="stayed",
                    )
                )
            else:
                existing.league_id = league.id
                existing.division_id = team.division_id
                existing.wins = team.wins
                existing.losses = team.losses
        # Reset live records to prove history/league-wide logic is used.
        for team in teams:
            team.wins, team.losses = 0, 0
        db.commit()

        spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.target_tournament_id == gac.id,
                QualifierSpot.source_tournament_id == playoff.id,
                QualifierSpot.qualifier_type == "league_at_large",
            )
        )
        assert spot is not None
        # Wrong same-division runner-up assigned previously.
        spot.assigned_team_id = div_a[1].id
        spot.status = "confirmed"
        db.commit()

        from backend.sim.tournament_engine import repair_league_at_large_qualifier_spots

        assert repair_league_at_large_qualifier_spots(db) is True
        db.commit()
        db.refresh(spot)
        assert spot.assigned_team_id == div_b[0].id

        spot.assigned_team_id = None
        preview = _compute_qualifier_spot_team(db, spot, rng=random.Random(0))
        assert preview is not None
        assert preview.id == div_b[0].id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Data repair — divisions and win-loss records
# ---------------------------------------------------------------------------

def test_repair_team_divisions_from_seed_restores_missing_divisions() -> None:
    """Repair should restore a team's division from seed data when division_id was cleared."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.query(Team).filter(Team.name == "Phnom Penh", Team.nick_name == "Blue Dragons").one()
        team.division_id = None
        db.commit()

        assert repair_team_divisions_from_seed(db) is True
        db.commit()
        db.refresh(team)

        assert team.division_id is not None
        division = db.get(LeagueDivision, team.division_id)
        # Plain: verify expected outcome
        assert division is not None
        assert division.name == "Peninsula"
    finally:
        db.close()


def test_recalculate_team_records_from_games_overwrites_manual_edits() -> None:
    """Recalculating records from games should undo manually edited win-loss totals."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.query(Team).filter(Team.name == "Sydney", Team.nick_name == "Blue Sox").one()
        game = db.scalar(
            select(Game).where(
                Game.season == 2000,
                Game.status != "final",
                or_(Game.home_team_id == team.id, Game.away_team_id == team.id),
            )
        )
        # Plain: verify expected outcome
        assert game is not None
        simulate_game(db, game.id, write_logs=False)
        db.commit()

        team.wins = 95
        team.losses = 0
        db.commit()

        assert recalculate_team_records_from_games(db) is True
        db.commit()
        db.refresh(team)

        assert team.wins < 95
        assert team.wins + team.losses > 0
    finally:
        db.close()


def test_league_standings_records_match_final_games() -> None:
    """Applied standings records should match win-loss totals from finalized games."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.team_records import apply_team_records

        league = db.scalar(select(League).where(League.abbreviation == "LSAB"))
        # Plain: verify expected outcome
        assert league is not None
        teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
        lookup = build_team_record_lookup(db, league_id=league.id, team_ids={team.id for team in teams})

        for team in teams:
            team.wins = 99
            team.losses = 1

        apply_team_records(teams, lookup)
        for team in teams:
            wins, losses = lookup[team.id]
            # Plain: verify expected outcome
            assert team.wins == wins
            assert team.losses == losses
    finally:
        db.close()


def test_tournament_payload_uses_host_league_logo_when_missing() -> None:
    """Playoff tournaments without logos should borrow branding from the host league."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import _create_playoff_tournament, _division_ids_for_league_id

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        division_ids = _division_ids_for_league_id(db, league.id)
        # Plain: verify expected outcome
        assert division_ids is not None
        playoff = _create_playoff_tournament(db, league, division_ids, start_season=2000)
        db.commit()

        assert playoff.logo_path is None
        assert playoff.league_id is not None

        league = db.get(League, playoff.league_id)
        # Plain: verify expected outcome
        assert league is not None

        payload = tournament_payload(playoff, db)
        league_branding = league_payload(league)

        assert payload["logo_path"] == league_branding["logo_path"]
        assert payload["logo_paths"] == league_branding["logo_paths"]
        assert payload["color_primary"] == league_branding["color_primary"]
        assert payload["color_secondary"] == league_branding["color_secondary"]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Playoff bracket configuration and repair
# ---------------------------------------------------------------------------

def test_playoff_configs_from_explicit_spec() -> None:
    """League playoff templates should match division winners plus wildcards and matchup rules."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import (
            _create_playoff_tournament,
            _division_ids_for_league_id,
        )

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        division_ids = _division_ids_for_league_id(db, league.id)
        # Plain: verify expected outcome
        assert division_ids is not None
        assert len(division_ids) == 2

        playoff = _create_playoff_tournament(db, league, division_ids, start_season=2000)
        db.commit()

        stage = playoff.stages[0]
        # Plain: verify expected outcome
        assert stage.config["team_count"] == 4
        assert len(stage.config["rounds"]) == 2
        assert stage.config.get("avoid_divisional_matchups") is True

        rules = playoff.entry_config["rules"]
        # Plain: verify expected outcome
        assert len(rules) == 3
        assert sum(rule["spots"] for rule in rules if rule["selection"] == "top_n") == 2
        assert rules[-1]["selection"] == "wildcard"
        assert rules[-1]["spots"] == 2
        assert playoff.entry_config["seeding"]["wildcards_seeded_last"] is True
        division_names = {rule.get("division_name") for rule in rules if rule.get("scope") == "division"}
        # Plain: verify expected outcome
        assert division_names == {"Archipelago", "Peninsula"}
    finally:
        db.close()


def test_playoff_repair_updates_stale_bracket_config() -> None:
    """Repair should refresh outdated playoff bracket configs to the current spec."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import repair_league_playoff_tournaments

        playoff = db.scalar(select(Tournament).where(Tournament.abbreviation == "PBLP"))
        # Plain: verify expected outcome
        assert playoff is not None
        stage = playoff.stages[0]
        stage.config = {"team_count": 4, "seeded": True, "rounds": [{"round": 1, "games": 5}]}
        playoff.entry_config = {
            "rules": [{"scope": "league", "selection": "top_n", "spots": 4, "after": 0}],
            "seeding": {"order": "rule_order", "bracket": "standard"},
        }
        db.commit()

        assert repair_league_playoff_tournaments(db) is True
        db.commit()
        db.refresh(playoff)
        db.refresh(stage)

        assert stage.config["team_count"] == 4
        assert len(stage.config["rounds"]) == 2
        assert stage.config["rounds"][0]["games"] == 7
        assert stage.config.get("avoid_divisional_matchups") is True
        assert playoff.entry_config["rules"][-1]["selection"] == "wildcard"
        assert playoff.entry_config["rules"][-1]["spots"] == 2
    finally:
        db.close()


def test_merge_bracket_config_preserves_runtime_series_state() -> None:
    """Updating bracket config should keep in-progress series wins and slot metadata."""
    from backend.postseason_seed import _merge_bracket_config

    existing = {
        "rounds": [{"round": 1, "games": 5}],
        "series_wins": {"R1-M1": {"1": 2, "2": 1}},
        "slot_meta": {"R1-M1": {"higher_seed_id": 1, "lower_seed_id": 2}},
        "loss_counts": {"2": 1},
    }
    expected = {
        "team_count": 4,
        "seeded": True,
        "rounds": [{"round": 1, "games": 7}, {"round": 2, "games": 7}],
    }
    merged = _merge_bracket_config(existing, expected)
    # Plain: verify expected outcome
    assert merged["series_wins"] == existing["series_wins"]
    assert merged["slot_meta"] == existing["slot_meta"]
    assert merged["loss_counts"] == existing["loss_counts"]
    assert merged["rounds"][0]["games"] == 7


def test_bracket_sim_recovers_when_series_wins_were_wiped() -> None:
    """Bracket simulation should recover if series_wins were accidentally cleared."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.models import TournamentStage
        from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round

        teams = db.query(Team).limit(4).all()
        playoff = Tournament(
            name="Recover Wins Test",
            abbreviation="RWT",
            type="postseason_i",
            season=2000,
            phase="postseason_i",
            status="active",
            stage_count=1,
            is_recurring=False,
        )
        db.add(playoff)
        db.flush()
        stage = TournamentStage(
            tournament_id=playoff.id,
            stage_number=1,
            name="Playoffs",
            format="single_elim",
            config={"rounds": [{"round": 1, "games": 7}, {"round": 2, "games": 7}]},
            status="pending",
            current_bracket_round=1,
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=playoff.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)

        stage.config = {key: value for key, value in stage.config.items() if key != "series_wins"}
        db.commit()

        # Before the fix, the next sim step raised IndexError while scheduling another game.
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)

        assert stage.config.get("series_wins")
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Playoff entry rules and series home field
# ---------------------------------------------------------------------------

def test_resolve_entry_config_division_names() -> None:
    """Entry config division names should resolve to division IDs in the database."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import resolve_entry_config_division_names

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        divisions = list(
            db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league.id)).all()
        )
        by_name = {division.name: division.id for division in divisions}

        entry_config = {
            "rules": [
                {
                    "scope": "division",
                    "division_name": "Archipelago",
                    "selection": "top_n",
                    "spots": 1,
                    "after": 0,
                },
                {
                    "scope": "division",
                    "division_name": "Peninsula",
                    "selection": "top_n",
                    "spots": 1,
                    "after": 0,
                },
            ],
            "seeding": {"order": "rule_order", "bracket": "standard"},
        }
        resolved = resolve_entry_config_division_names(db, league.id, entry_config)

        assert resolved["rules"][0]["scope_id"] == by_name["Archipelago"]
        assert resolved["rules"][1]["scope_id"] == by_name["Peninsula"]
        assert resolved["rules"][0]["division_name"] == "Archipelago"
    finally:
        db.close()


def test_playoff_bracket_avoid_divisional_matchups_per_league() -> None:
    """Each league playoff should declare whether divisional matchups are avoided."""
    seed_database()
    db = SessionLocal()
    try:
        for abbr, expected in [("PBLP", True), ("TALP", None), ("BFAP", True), ("NABLP", True)]:
            playoff = db.scalar(select(Tournament).where(Tournament.abbreviation == abbr))
            # Plain: verify expected outcome
            assert playoff is not None
            stage = playoff.stages[0]
            # Plain: verify expected outcome
            assert stage.config.get("avoid_divisional_matchups") is expected
    finally:
        db.close()


def test_combined_division_wildcard_tie_allocates_spots_together(monkeypatch) -> None:
    """7.25.2: same-division tie for division + wildcard spots resolves as one pool."""
    from backend.sim import tiebreakers

    def _deterministic_tiebreaker_game(db, home_team, away_team, context):
        return home_team if home_team.id < away_team.id else away_team

    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", _deterministic_tiebreaker_game)

    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        divisions = list(
            db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league.id)).all()
        )
        archipelago = next(division for division in divisions if division.name == "Archipelago")
        peninsula = next(division for division in divisions if division.name == "Peninsula")

        arch_teams = list(
            db.scalars(select(Team).where(Team.division_id == archipelago.id)).all()
        )
        pen_teams = list(
            db.scalars(select(Team).where(Team.division_id == peninsula.id)).all()
        )
        # Plain: verify expected outcome
        assert len(arch_teams) >= 3 and len(pen_teams) >= 1

        tied_teams = arch_teams[:3]
        for team in tied_teams:
            team.wins, team.losses = 90, 72
        for index, team in enumerate(arch_teams[3:], start=1):
            team.wins, team.losses = 70 - index, 92 + index
        pen_teams[0].wins, pen_teams[0].losses = 95, 67
        for index, team in enumerate(pen_teams[1:], start=1):
            team.wins, team.losses = 60 - index, 102 + index
        db.commit()

        entry_config = two_division_champions_two_wildcards_entry_config(("Archipelago", "Peninsula"))
        from backend.postseason_seed import resolve_entry_config_division_names

        entry_config = resolve_entry_config_division_names(db, league.id, entry_config)

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Combined Tie Test",
                "type": "postseason_i",
                "season": 2096,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 7}, {"round": 2, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        # Plain: verify expected outcome
        assert len(resolved) == 4

        resolved_ids = {team.id for team, _seed in resolved}
        # Plain: verify expected outcome
        assert all(team.id in resolved_ids for team in tied_teams)
        assert pen_teams[0].id in resolved_ids
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.name == "Combined Tie Test")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_single_division_entry_config_selects_top_n() -> None:
    """single_division_entry_config(): top N by league standing for one-division leagues."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.seed_data import single_division_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        # Plain: verify expected outcome
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        for index, team in enumerate(teams):
            team.wins, team.losses = 95 - index, 67 + index
        db.commit()

        top_four = sorted(teams, key=lambda t: (-t.wins, t.losses))[:4]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Single Division Top Four Test",
                "type": "postseason_i",
                "season": 2095,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": single_division_entry_config(spots=4),
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 7}, {"round": 2, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        # Plain: verify expected outcome
        assert len(resolved) == 4
        assert {team.id for team, _seed in resolved} == {team.id for team in top_four}
        assert [team.id for team, _seed in resolved] == [team.id for team in top_four]
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(
            select(Tournament).where(Tournament.name == "Single Division Top Four Test")
        ).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_series_home_seven_game_hhaahah_pattern() -> None:
    """Bo7 default series home pattern is H-H-A-A-H-A-H from higher seed perspective."""
    from backend.sim.series_home import home_team_id_for_series_game, resolve_series_home_pattern

    assert resolve_series_home_pattern(7) == "HHAAHAH"

    higher_seed_id = 101
    lower_seed_id = 202
    expected_sides = ["H", "H", "A", "A", "H", "A", "H"]
    for game_number, side in enumerate(expected_sides, start=1):
        home_id, away_id = home_team_id_for_series_game(
            higher_seed_team_id=higher_seed_id,
            lower_seed_team_id=lower_seed_id,
            game_number=game_number,
            series_length=7,
        )
        if side == "H":
            # Plain: verify expected outcome
            assert home_id == higher_seed_id
            assert away_id == lower_seed_id
        else:
            # Plain: verify expected outcome
            assert home_id == lower_seed_id
            assert away_id == higher_seed_id


def test_series_home_pattern_adapts_when_length_mismatches_series() -> None:
    """Stage-level HAH/HHH patterns must not crash BO1 slots (World Cup qualifiers case)."""
    from backend.sim.series_home import home_team_id_for_series_game, resolve_series_home_pattern

    # Longer pattern → prefix for shorter series (HHH + default_games=1).
    assert resolve_series_home_pattern(1, "HHH") == "H"
    assert resolve_series_home_pattern(1, "HAH") == "H"
    assert resolve_series_home_pattern(3, "HHAAHAH") == "HHA"

    # Shorter pattern → canned default for that series length.
    assert resolve_series_home_pattern(5, "HAH") == "HAHAH"
    assert resolve_series_home_pattern(7, "H") == "HHAAHAH"

    home_id, away_id = home_team_id_for_series_game(
        higher_seed_team_id=10,
        lower_seed_team_id=20,
        game_number=1,
        series_length=1,
        pattern="HHH",
    )
    assert home_id == 10
    assert away_id == 20


def test_repair_regional_cup_bracket_configs_upgrades_to_bo7_without_wiping_results() -> None:
    """AFRC/WAC repair should preserve in-progress series state while applying BO7."""
    from backend.postseason_seed import repair_regional_cup_bracket_configs

    seed_database()
    db = SessionLocal()
    try:
        stages = {}
        for abbreviation in ("AFRC", "WAC"):
            tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == abbreviation))
            assert tournament is not None
            bracket_stage = db.scalar(
                select(TournamentStage).where(
                    TournamentStage.tournament_id == tournament.id,
                    TournamentStage.stage_number == 2,
                )
            )
            assert bracket_stage is not None
            bracket_stage.status = "in_progress"
            bracket_stage.config = {
                **dict(bracket_stage.config or {}),
                "default_games": 1,
                "series_wins": {"R1-M1": {"101": 1, "202": 0}},
                "slot_meta": {"R1-M1": {"higher_seed_id": 101, "lower_seed_id": 202}},
            }
            stages[abbreviation] = bracket_stage
        db.commit()

        assert repair_regional_cup_bracket_configs(db) is True
        db.commit()

        for abbreviation, bracket_stage in stages.items():
            db.refresh(bracket_stage)
            assert bracket_stage.format == "single_elim"
            assert bracket_stage.config["default_games"] == 7
            assert bracket_stage.config["series_wins"] == {"R1-M1": {"101": 1, "202": 0}}
            assert bracket_stage.config["slot_meta"]["R1-M1"]["higher_seed_id"] == 101
        # AFRC migrates to Euro-style dual-pool reverse pairings without wiping series.
        afrc_config = stages["AFRC"].config
        assert afrc_config["pairing"] == "cross_group_play_in"
        assert afrc_config["middle_ranks"] == [1, 2, 3, 4]
        assert afrc_config["bottom_ranks"] == [5, 6, 7, 8]
        assert afrc_config["seeding"]["initial"] == "pool_rank"
        # WAC keeps its play-in structure and reseeding after repair.
        wac_config = stages["WAC"].config
        assert wac_config["play_in_byes"] == 4
        assert wac_config["seeding"]["initial"] == "last_round"
        assert wac_config["seeding"]["reseed_each_round"] is True
    finally:
        db.close()


def test_repair_big_ten_final_config_applies_bo7_handicap() -> None:
    """Big Ten repair upgrades the final to BO7 and credits the higher seed's 1-0 head start."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_big_ten_final_config

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "BT"))
        assert tournament is not None
        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        assert stage is not None
        assert stage.format == "single_elim"
        # Legacy save: BO1 final already paired with no handicap credit.
        stage.status = "in_progress"
        stage.config = {
            "team_count": 2,
            "seeded": True,
            "default_games": 1,
            "rounds": [],
            "series_wins": {"R1-M1": {"101": 0, "202": 0}},
            "slot_meta": {"R1-M1": {"higher_seed_id": 101, "lower_seed_id": 202}},
        }
        flag_modified(stage, "config")
        db.commit()

        assert repair_big_ten_final_config(db) is True
        db.commit()
        db.refresh(stage)

        assert stage.config["default_games"] == 7
        assert stage.config["higher_seed_series_handicap"] == 1
        # Plain: the unfinished series gains the phantom win for the higher seed.
        assert stage.config["series_wins"]["R1-M1"] == {"101": 1, "202": 0}
        assert stage.config["slot_meta"]["R1-M1"]["higher_seed_id"] == 101

        # Second run is a no-op, and completed finals are never rewritten.
        assert repair_big_ten_final_config(db) is False
        stage.status = "complete"
        db.commit()
        assert repair_big_ten_final_config(db) is False
    finally:
        db.close()


def test_repair_pil_wildcard_structure_migrates_legacy_two_stage_layout() -> None:
    """Legacy two-stage PIL saves gain the wildcard round robin and a 16-team BO7 bracket."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.models import TournamentAdvancementRule, TournamentGroup
    from backend.postseason_seed import repair_pil_wildcard_structure

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "PIL"))
        assert tournament is not None
        stages = {
            stage.stage_number: stage
            for stage in db.scalars(
                select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
            ).all()
        }
        group_stage, wildcard_stage, bracket_stage = stages[1], stages[2], stages[3]

        # Rebuild the legacy layout: drop the wildcard stage and renumber the
        # bracket back to stage 2 with the old 15-team single-game config.
        for rule in db.scalars(
            select(TournamentAdvancementRule).where(
                or_(
                    TournamentAdvancementRule.from_stage_id == wildcard_stage.id,
                    TournamentAdvancementRule.to_stage_id == wildcard_stage.id,
                )
            )
        ).all():
            db.delete(rule)
        for group in db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == wildcard_stage.id)
        ).all():
            db.delete(group)
        db.delete(wildcard_stage)
        db.flush()
        bracket_stage.stage_number = 2
        bracket_stage.config = {
            "team_count": 15,
            "seeded": True,
            "default_games": 1,
            "rounds": [],
            "seeding": {
                "initial": "last_round",
                "shuffle_within_band": True,
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
        }
        flag_modified(bracket_stage, "config")
        tournament.stage_count = 2
        db.commit()

        assert repair_pil_wildcard_structure(db) is True
        db.commit()

        migrated = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        assert [stage.stage_number for stage in migrated] == [1, 2, 3]
        migrated_group, new_wildcard, new_bracket = migrated
        assert migrated_group.id == group_stage.id
        assert new_wildcard.format == "round_robin"
        assert new_wildcard.name == "Wildcard Group"
        # Plain: the old bracket row is reused as stage 3 with the new field/series length.
        assert new_bracket.id == bracket_stage.id
        assert new_bracket.format == "single_elim"
        assert new_bracket.config["team_count"] == 16
        assert new_bracket.config["default_games"] == 7

        stage1_rules = {
            (rule.qualifier_type, rule.spots, rule.to_stage_id)
            for rule in db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == group_stage.id
                )
            ).all()
        }
        assert ("top_n", 3, new_bracket.id) in stage1_rules
        assert ("rank_n", 4, new_wildcard.id) in stage1_rules
        wildcard_rules = [
            (rule.qualifier_type, rule.spots, rule.to_stage_id)
            for rule in db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == new_wildcard.id
                )
            ).all()
        ]
        assert wildcard_rules == [("top_n", 1, new_bracket.id)]
        db.refresh(tournament)
        assert tournament.stage_count == 3

        # Second run is a no-op: the tournament is already migrated.
        assert repair_pil_wildcard_structure(db) is False
    finally:
        db.close()


def test_repair_pil_preserves_pool_finish_labels_on_incomplete_bracket() -> None:
    """PIL repair must retain source-pool labels for pool-finish bracket entries."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_pil_wildcard_structure

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "PIL"))
        assert tournament is not None
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert bracket_stage is not None
        assert bracket_stage.format == "single_elim"
        assert bracket_stage.status != "complete"

        config = dict(bracket_stage.config or {})
        config["entry_pool_groups"] = {"101": "A", "202": "B"}
        config["entry_pool_ranks"] = {"101": 1, "202": 2}
        bracket_stage.config = config
        flag_modified(bracket_stage, "config")
        db.commit()

        assert repair_pil_wildcard_structure(db) is False
        db.commit()
        db.refresh(bracket_stage)

        assert (bracket_stage.config or {}).get("entry_pool_groups") == {"101": "A", "202": "B"}
        assert (bracket_stage.config or {}).get("entry_pool_ranks") == {"101": 1, "202": 2}
        assert repair_pil_wildcard_structure(db) is False
    finally:
        db.close()


def test_repair_euro_bracket_config_clears_legacy_stage3_play_in() -> None:
    """Euro stage 3 repair should migrate legacy 24-team play-in into 8+8 split entry."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_euro_bracket_config
    from backend.seed_data import EURO_ENTRY_BY_FINISH, EURO_WINNERS_SEEDS, the_euro_spec
    from backend.sim.multi_elim_bracket import blueprint_for_format, blueprint_to_config

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "EURO"))
        assert tournament is not None
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert bracket_stage is not None
        assert bracket_stage.format == "double_elim"

        stale_blueprint = blueprint_to_config(blueprint_for_format("double_elim", 24))
        bracket_stage.config = {
            "team_count": 24,
            "seeded": True,
            "default_games": 7,
            "play_in_byes": 8,
            "winners_seeds": 16,
            "entry_by_finish": {str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)},
            "seeding": {
                "initial": "split_bracket",
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
            **stale_blueprint,
            "me_state": {
                "play_in_reseed_applied": True,
                "slot_teams": {"W-R2-M1": [1, 2]},
            },
        }
        bracket_stage.status = "in_progress"
        flag_modified(bracket_stage, "config")
        db.commit()

        assert repair_euro_bracket_config(db) is True
        db.commit()
        db.refresh(bracket_stage)

        expected = the_euro_spec()["stages"][2]["config"]
        assert bracket_stage.config["team_count"] == expected["team_count"] == 16
        assert bracket_stage.config["winners_seeds"] == EURO_WINNERS_SEEDS == 8
        assert bracket_stage.config["entry_by_finish"] == EURO_ENTRY_BY_FINISH
        # Inferred full-split byes (every winners seed skips W-R1).
        assert bracket_stage.config.get("play_in_byes") in {None, 8}
        assert bracket_stage.config["seeding"]["initial"] == "split_bracket"
        assert bracket_stage.config["seeding"]["reseed_each_round"] is True
        assert not (bracket_stage.config.get("me_state") or {}).get("play_in_reseed_applied")
        assert bracket_stage.status == "pending"
        assert bracket_stage.config.get("me_team_count") == 16
        wr1_slots = [key for key in bracket_stage.config.get("me_slots", {}) if key.startswith("W-R1-M")]
        assert len(wr1_slots) == 8
    finally:
        db.close()


def test_repair_euro_bracket_config_upgrades_plain_16_team_to_split_entry() -> None:
    """Euro repair should replace a plain all-in-winners 16-team config with split entry."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_euro_bracket_config
    from backend.seed_data import EURO_WINNERS_SEEDS, the_euro_spec

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "EURO"))
        assert tournament is not None
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert bracket_stage is not None
        bracket_stage.config = {
            "team_count": 16,
            "seeded": True,
            "default_games": 7,
            "seeding": {
                "initial": "last_round",
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
        }
        bracket_stage.status = "pending"
        flag_modified(bracket_stage, "config")
        db.commit()

        assert repair_euro_bracket_config(db) is True
        db.commit()
        db.refresh(bracket_stage)

        expected = the_euro_spec()["stages"][2]["config"]
        assert bracket_stage.config["winners_seeds"] == expected["winners_seeds"] == EURO_WINNERS_SEEDS
        assert bracket_stage.config["entry_by_finish"] == expected["entry_by_finish"]
        assert bracket_stage.config["seeding"]["initial"] == "split_bracket"
    finally:
        db.close()


def test_repair_euro_bracket_config_targets_stage3_not_play_in() -> None:
    """Euro repair should refresh play-in stage 2 without touching its single-elim format."""
    from backend.postseason_seed import repair_euro_bracket_config
    from backend.seed_data import the_euro_spec

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "EURO"))
        assert tournament is not None
        play_in_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert play_in_stage is not None and bracket_stage is not None

        play_in_stage.config = dict(play_in_stage.config or {})
        play_in_stage.config["default_games"] = 1
        bracket_stage.config = dict(the_euro_spec()["stages"][2]["config"])
        db.commit()

        assert repair_euro_bracket_config(db) is True
        db.commit()
        db.refresh(play_in_stage)
        db.refresh(bracket_stage)

        assert play_in_stage.format == "single_elim"
        assert play_in_stage.config["default_games"] == 7
        assert play_in_stage.config["pairing"] == "cross_group_play_in"
        assert bracket_stage.format == "double_elim"
        assert bracket_stage.config["team_count"] == 16
        assert bracket_stage.config["winners_seeds"] == 8
        assert bracket_stage.config.get("play_in_byes") in {None, 8}
    finally:
        db.close()


def test_repair_euro_bracket_config_rebuilds_stale_blueprint_without_legacy_keys() -> None:
    """Stage 3 with clean team_count but stale me_slots should still be repaired."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_euro_bracket_config
    from backend.sim.multi_elim_bracket import blueprint_for_format, blueprint_to_config

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "EURO"))
        assert tournament is not None
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert bracket_stage is not None

        stale_blueprint = blueprint_to_config(blueprint_for_format("double_elim", 24))
        bracket_stage.config = {
            "team_count": 16,
            "seeded": True,
            "default_games": 7,
            "seeding": {
                "initial": "last_round",
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
            **stale_blueprint,
        }
        bracket_stage.status = "pending"
        flag_modified(bracket_stage, "config")
        db.commit()

        assert repair_euro_bracket_config(db) is True
        db.commit()
        db.refresh(bracket_stage)

        assert bracket_stage.config["team_count"] == 16
        assert bracket_stage.config["me_team_count"] == 16
        wr1_slots = [key for key in bracket_stage.config.get("me_slots", {}) if key.startswith("W-R1-M")]
        assert len(wr1_slots) == 8
    finally:
        db.close()


def test_repair_euro_bracket_config_migrates_mid_save_and_sims_to_completion() -> None:
    """A mid-save plain-16 stage 3 migrates to split entry and completes with repairs interleaved.

    Regression coverage: the play-in W-R2 repair must not wipe split-entry
    pairings, commit-time status sync must keep the losers-band 1-loss baseline,
    and startup repairs must not rebuild the blueprint (wiping me_state).
    """
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import repair_euro_bracket_config, repair_multi_elim_reseed_config
    from backend.sim.multi_elim_sim import simulate_multi_elim_wave
    from backend.sim.tournament_engine import initialize_stage, repair_stuck_bracket_stages

    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == "EURO"))
        assert tournament is not None
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert bracket_stage is not None

        # Legacy plain 16-team config: all 16 teams open in the winners bracket.
        bracket_stage.config = {
            "team_count": 16,
            "seeded": True,
            "default_games": 7,
            "seeding": {
                "initial": "last_round",
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
        }
        bracket_stage.status = "pending"
        flag_modified(bracket_stage, "config")

        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(16)).all())
        assert len(teams) == 16
        loser_band_team_ids: set[int] = set()
        for seed, team in enumerate(teams, start=1):
            if seed > 8:
                loser_band_team_ids.add(team.id)
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=bracket_stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        # Mid-save: the plain bracket has started and has games on the books.
        initialize_stage(db, bracket_stage.id)
        simulate_multi_elim_wave(db, bracket_stage, write_logs=False)
        db.commit()

        assert repair_euro_bracket_config(db) is True
        db.commit()
        db.refresh(bracket_stage)
        assert bracket_stage.config["winners_seeds"] == 8
        assert bracket_stage.config["seeding"]["initial"] == "split_bracket"
        assert bracket_stage.status == "pending"

        initialize_stage(db, bracket_stage.id)
        db.commit()
        db.refresh(bracket_stage)
        state = (bracket_stage.config or {}).get("me_state") or {}
        losers_placed = {
            team_id
            for slot_key, pair in (state.get("slot_teams") or {}).items()
            if slot_key.startswith("L-R1-M")
            for team_id in pair
            if team_id is not None
        }
        assert losers_placed == loser_band_team_ids

        # Simulate day by day with the commit-path repair after every wave, plus
        # one simulated backend restart (startup repairs) mid-bracket.
        for day in range(80):
            db.refresh(bracket_stage)
            if bracket_stage.status == "complete":
                break
            result = simulate_multi_elim_wave(db, bracket_stage, write_logs=False)
            # Keep the production repair coverage at restart/checkpoint moments;
            # running the database-wide sweep after every wave makes this test
            # spend minutes re-scanning unrelated stages.
            if day in {10, 20, 30, 40, 50, 60, 70}:
                repair_stuck_bracket_stages(db)
            db.commit()
            if day == 10:
                assert repair_euro_bracket_config(db) in {True, False}
                assert repair_multi_elim_reseed_config(db) in {True, False}
                db.commit()
            assert not result.get("stuck"), f"bracket stuck on day {day}: {result}"

        db.refresh(bracket_stage)
        assert bracket_stage.status == "complete"
        config = bracket_stage.config or {}
        state = config.get("me_state") or {}
        assert state.get("champion_team_id") is not None
        # Losers-band starters open one loss down, so a single bracket loss eliminates them.
        loss_counts = config.get("loss_counts") or {}
        for team_id in loser_band_team_ids:
            assert int(loss_counts.get(str(team_id), 0)) >= 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# ESL / NABL playoff entry + seeding regressions
# ---------------------------------------------------------------------------

def test_esl_playoff_seeds_best_division_winner_first() -> None:
    """ESL-style field: best record among division winners is seed 1 (Rome case)."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.bracket_seeding import apply_initial_seeds_to_stage_entries
        from backend.sim.postseason_entries import assemble_club_entries, resolve_entry_config_teams
        from backend.sim.tournament_engine import initialize_stage

        league = db.scalar(select(League).where(League.abbreviation == "ESL"))
        assert league is not None
        east = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "East")
        )
        west = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "West")
        )
        assert east is not None and west is not None

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_div = {east.id: [], west.id: []}
        for team in teams:
            by_div.setdefault(team.division_id, []).append(team)
        # Rome-like: West 65-35, East 64-36, West WC 60-40, East WC 58-42
        records = {
            by_div[west.id][0].id: (65, 35),
            by_div[east.id][0].id: (64, 36),
            by_div[west.id][1].id: (60, 40),
            by_div[east.id][1].id: (58, 42),
        }
        for team in teams:
            team.wins, team.losses = records.get(team.id, (40, 60))
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("East", "West"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "ESL Seed Regression",
                "abbreviation": "ESLSR",
                "type": "postseason_i",
                "season": 2095,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                            "rounds": [{"round": 1, "games": 7}, {"round": 2, "games": 7}],
                        },
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        seed1 = resolved[0][0]
        assert seed1.id == by_div[west.id][0].id
        assert seed1.wins == 65
        assert [team.id for team, _ in resolved] == [
            by_div[west.id][0].id,
            by_div[east.id][0].id,
            by_div[west.id][1].id,
            by_div[east.id][1].id,
        ]

        # league_standing initial (used by some brackets) must still put best record first
        # even when entry.seed values were assembled in reverse order.
        stage = tournament.stages[0]
        scrambled = []
        for seed, (team, _) in enumerate(reversed(resolved), start=1):
            entry = TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
            db.add(entry)
            scrambled.append(entry)
        db.flush()
        stage.config = {
            **(stage.config or {}),
            "seeding": {
                "initial": "league_standing",
                "reseed_each_round": True,
                "reseed_metric": "entry_seed",
            },
        }
        ordered = apply_initial_seeds_to_stage_entries(db, stage, scrambled, stage.config)
        assert ordered[0].team_id == by_div[west.id][0].id
        assert ordered[0].seed == 1

        # Written entries + round-1 pairings must honor assembly seeds (preserve_entry_seeds).
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)):
            db.delete(entry)
        db.flush()
        assemble_club_entries(db, tournament)
        db.commit()
        written = list(
            db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == tournament.id)
                .order_by(TournamentEntry.seed)
            ).all()
        )
        assert [entry.team_id for entry in written] == [
            by_div[west.id][0].id,
            by_div[east.id][0].id,
            by_div[west.id][1].id,
            by_div[east.id][1].id,
        ]
        assert written[0].seed == 1

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)
        slot_meta = (stage.config or {}).get("slot_meta") or {}
        r1_slots = sorted(key for key in slot_meta if key.startswith("R1-M"))
        assert len(r1_slots) == 2
        seed1_match = next(
            meta
            for meta in slot_meta.values()
            if meta.get("higher_seed_id") == by_div[west.id][0].id
            or meta.get("lower_seed_id") == by_div[west.id][0].id
        )
        assert seed1_match["higher_seed_id"] == by_div[west.id][0].id
        assert seed1_match["lower_seed_id"] == by_div[east.id][1].id
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "ESLSR")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_wildcard_with_better_record_stays_behind_division_winners() -> None:
    """A strong wildcard must not leapfrog a weaker division champion for seed 1."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "ESL"))
        assert league is not None
        east = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "East")
        )
        west = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "West")
        )
        assert east is not None and west is not None

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_div = {east.id: [], west.id: []}
        for team in teams:
            by_div.setdefault(team.division_id, []).append(team)
        records = {
            by_div[east.id][0].id: (85, 55),
            by_div[west.id][0].id: (78, 62),
            by_div[east.id][1].id: (80, 60),
            by_div[west.id][1].id: (70, 50),
        }
        for team in teams:
            team.wins, team.losses = records.get(team.id, (40, 60))
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("East", "West"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Wildcard Seed Guard",
                "abbreviation": "WCSG",
                "type": "postseason_i",
                "season": 2094,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        seeds_by_record = {(team.wins, team.losses): seed for team, seed in resolved}
        assert seeds_by_record[(85, 55)] == 1
        assert seeds_by_record[(78, 62)] == 2
        assert seeds_by_record[(80, 60)] == 3
        assert seeds_by_record[(70, 50)] == 4
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "WCSG")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_repair_entry_config_backfills_wildcards_seeded_last() -> None:
    """Repair should add wildcards_seeded_last when wildcard rules exist but flag is missing."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.sim.postseason_entries import repair_entry_config_wildcards_seeded_last

        config = {
            "rules": [
                {"scope": "division", "selection": "top_n", "spots": 1},
                {"scope": "division", "selection": "top_n", "spots": 1},
                {"scope": "league", "selection": "wildcard", "spots": 2},
            ],
            "seeding": {"order": "rule_order", "bracket": "standard"},
        }
        repaired, changed = repair_entry_config_wildcards_seeded_last(config)
        assert changed is True
        assert repaired["seeding"]["wildcards_seeded_last"] is True
        _, changed_again = repair_entry_config_wildcards_seeded_last(repaired)
        assert changed_again is False

        standing_config = {
            "rules": config["rules"],
            "seeding": {"order": "league_standing", "bracket": "standard"},
        }
        standing_repaired, standing_changed = repair_entry_config_wildcards_seeded_last(standing_config)
        assert standing_changed is False
        assert "wildcards_seeded_last" not in standing_repaired["seeding"]
    finally:
        db.close()


def test_league_playoff_entry_config_honors_seeding_order() -> None:
    """Create League playoff payload maps winners_first vs league_standing into entry_config."""
    from backend.creation import (
        _division_winners_wildcards_entry_config,
        _normalize_playoff_seeding_order,
        apply_league_playoff_config,
        playoff_summary_from_tournament,
    )

    assert _normalize_playoff_seeding_order({"seeding_order": "winners_first"}) == "rule_order"
    assert _normalize_playoff_seeding_order({"seeding_order": "league_standing"}) == "league_standing"

    winners = _division_winners_wildcards_entry_config(
        ["East", "West"],
        wildcard_spots=2,
        seeding_order="rule_order",
    )
    assert winners["seeding"]["order"] == "rule_order"
    assert winners["seeding"]["wildcards_seeded_last"] is True

    standing = _division_winners_wildcards_entry_config(
        ["East", "West"],
        wildcard_spots=2,
        seeding_order="league_standing",
    )
    assert standing["seeding"]["order"] == "league_standing"
    assert standing["seeding"]["wildcards_seeded_last"] is False

    seed_database()
    db = SessionLocal()
    try:
        league = db.scalar(select(League).where(League.abbreviation == "ESL"))
        assert league is not None
        playoff = apply_league_playoff_config(
            db,
            league,
            {
                "enabled": True,
                "mode": "division_winners_wildcards",
                "wildcard_spots": 2,
                "series_length": 7,
                "seeding_order": "league_standing",
            },
        )
        db.flush()
        assert playoff is not None
        assert playoff.entry_config["seeding"]["order"] == "league_standing"
        assert playoff.entry_config["seeding"]["wildcards_seeded_last"] is False
        assert playoff_summary_from_tournament(db, playoff)["seeding_order"] == "league_standing"

        winners_playoff = apply_league_playoff_config(
            db,
            league,
            {
                "enabled": True,
                "mode": "division_winners_wildcards",
                "wildcard_spots": 2,
                "series_length": 7,
                "seeding_order": "winners_first",
            },
        )
        db.flush()
        assert winners_playoff is not None
        assert winners_playoff.entry_config["seeding"]["order"] == "rule_order"
        assert winners_playoff.entry_config["seeding"]["wildcards_seeded_last"] is True
        assert playoff_summary_from_tournament(db, winners_playoff)["seeding_order"] == "winners_first"
    finally:
        db.close()


def test_two_division_wildcard_seeds_above_weak_champ_under_league_standing() -> None:
    """2-div + 2-WC: best wildcard outranks a weak division champ only under league_standing."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "ESL"))
        assert league is not None
        east = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "East")
        )
        west = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "West")
        )
        assert east is not None and west is not None

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_div: dict[int, list] = {east.id: [], west.id: []}
        for team in teams:
            by_div.setdefault(team.division_id, []).append(team)

        # Strong East champ, weak West champ, two East wildcards better than West champ.
        records = {
            by_div[east.id][0].id: (100, 62),  # East winner
            by_div[west.id][0].id: (82, 80),  # West winner (weak)
            by_div[east.id][1].id: (95, 67),  # WC1 — better than West champ
            by_div[east.id][2].id: (90, 72),  # WC2 — better than West champ
        }
        for team in teams:
            team.wins, team.losses = records.get(team.id, (40, 100))
        db.commit()

        assert len(by_div[east.id]) >= 3 and len(by_div[west.id]) >= 1

        winners_first = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("East", "West"))
        )
        standing_config = two_division_champions_two_wildcards_entry_config(("East", "West"))
        standing_config["seeding"] = {
            "order": "league_standing",
            "bracket": "standard",
            "wildcards_seeded_last": False,
        }
        standing = resolve_entry_config_division_names(db, league.id, standing_config)

        def _seeds_for(entry_config: dict, abbreviation: str) -> dict[tuple[int, int], int]:
            tournament = create_tournament_from_payload(
                db,
                {
                    "name": f"Seed Mode {abbreviation}",
                    "abbreviation": abbreviation,
                    "type": "postseason_i",
                    "season": 2095,
                    "phase": "postseason_i",
                    "league_id": league.id,
                    "entry_config": entry_config,
                    "stages": [
                        {
                            "stage_number": 1,
                            "name": "Playoffs",
                            "format": "single_elim",
                            "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                        }
                    ],
                },
            )
            resolved = resolve_entry_config_teams(db, tournament)
            return {(team.wins, team.losses): seed for team, seed in resolved}

        winners_seeds = _seeds_for(winners_first, "SMWF")
        assert winners_seeds[(100, 62)] == 1
        assert winners_seeds[(82, 80)] == 2
        assert winners_seeds[(95, 67)] == 3
        assert winners_seeds[(90, 72)] == 4

        standing_seeds = _seeds_for(standing, "SMLS")
        assert standing_seeds[(100, 62)] == 1
        assert standing_seeds[(95, 67)] == 2
        assert standing_seeds[(90, 72)] == 3
        assert standing_seeds[(82, 80)] == 4
        assert standing_seeds[(95, 67)] < standing_seeds[(82, 80)]
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(
            select(Tournament).where(Tournament.abbreviation.in_(("SMWF", "SMLS")))
        ).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_nabl_playoff_includes_montreal_not_third_place_angels(monkeypatch) -> None:
    """NABL-style: division winners + best wildcards; 3rd in West cannot beat Montreal."""
    from backend.sim import tiebreakers

    def _deterministic_tiebreaker_game(db, home_team, away_team, context):
        return home_team if home_team.id < away_team.id else away_team

    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", _deterministic_tiebreaker_game)

    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "NABL"))
        assert league is not None
        east = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "East")
        )
        west = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "West")
        )
        assert east is not None and west is not None

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_abbr = {team.abbreviation: team for team in teams}
        # Mirror 2003 NABL table that exposed the Angels-over-Expos bug.
        standings = {
            "HAU": (73, 27),
            "MTL": (61, 39),
            "SEA": (58, 42),
            "HCS": (58, 42),
            "LAA": (52, 48),
            "TML": (49, 51),
            "WAS": (48, 52),
            "CBC": (41, 59),
            "VSK": (33, 67),
            "NYL": (27, 73),
        }
        for abbr, record in standings.items():
            team = by_abbr[abbr]
            team.wins, team.losses = record
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("East", "West"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "NABL Entry Regression",
                "abbreviation": "NABLR",
                "type": "postseason_i",
                "season": 2094,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        abbrs = {team.abbreviation for team, _ in resolved}
        assert "HAU" in abbrs
        assert "MTL" in abbrs
        assert "LAA" not in abbrs
        assert "TML" not in abbrs
        # West winner is one of the 58-42 clubs; the other is a wildcard.
        assert ("SEA" in abbrs) or ("HCS" in abbrs)
        assert len(abbrs & {"SEA", "HCS"}) == 2
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "NABLR")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_zero_record_division_does_not_swallow_wildcard_spots(monkeypatch) -> None:
    """All 0-0 teams must not trigger combined division+wildcard mass-tie allocation."""
    from backend.sim import tiebreakers

    def _deterministic_tiebreaker_game(db, home_team, away_team, context):
        return home_team if home_team.id < away_team.id else away_team

    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", _deterministic_tiebreaker_game)

    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "LSAB"))
        assert league is not None
        andes = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "Andes")
        )
        amazon = db.scalar(
            select(LeagueDivision).where(LeagueDivision.league_id == league.id, LeagueDivision.name == "Amazon")
        )
        assert andes is not None and amazon is not None

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        for team in teams:
            team.wins, team.losses = 0, 0
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("Andes", "Amazon"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Zero Record Mass Tie Guard",
                "abbreviation": "ZRM TG",
                "type": "postseason_i",
                "season": 2093,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        assert len(resolved) == 4
        andes_count = sum(1 for team, _ in resolved if team.division_id == andes.id)
        amazon_count = sum(1 for team, _ in resolved if team.division_id == amazon.id)
        # Plain: without the 0-0 guard, Andes would consume winner+both wildcards (3-1).
        assert andes_count == 2 and amazon_count == 2
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(
            select(Tournament).where(Tournament.name == "Zero Record Mass Tie Guard")
        ).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_lsab_playoff_seeds_division_winners_and_top_wildcards() -> None:
    """LSAB-style: Andes/Amazon champs plus best remaining records (not basement clubs)."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "LSAB"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        for team in teams:
            team.wins, team.losses = 40, 60
        sao = next(t for t in teams if "Paulo" in (t.name or ""))
        bog = next(t for t in teams if "Bogot" in (t.name or ""))
        rio = next(t for t in teams if "Rio" in (t.name or ""))
        car = next(t for t in teams if "Caracas" in (t.name or ""))
        snt = next(t for t in teams if "Santiago" in (t.name or ""))
        mct = next(t for t in teams if "Montevideo" in (t.name or ""))
        sao.wins, sao.losses = 60, 40
        bog.wins, bog.losses = 59, 41
        rio.wins, rio.losses = 58, 42
        car.wins, car.losses = 52, 48
        snt.wins, snt.losses = 41, 59
        mct.wins, mct.losses = 45, 55
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("Andes", "Amazon"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "LSAB Entry Regression",
                "abbreviation": "LSABR",
                "type": "postseason_i",
                "season": 2092,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        ids = {team.id for team, _ in resolved}
        assert sao.id in ids and bog.id in ids and rio.id in ids and car.id in ids
        assert snt.id not in ids and mct.id not in ids
        assert resolved[0][0].id == sao.id
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "LSABR")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_tal_playoff_includes_top_team_pyongyang() -> None:
    """TAL-style: North champ with best league record must be seed 1, not a basement club."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "TAL"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_abbr = {team.abbreviation: team for team in teams}
        # Mirror 2004 TAL table that left Pyongyang out of the field.
        standings = {
            "PYG": (80, 20),
            "LHA": (69, 31),
            "NTC": (63, 37),
            "SEO": (62, 38),
            "HKK": (52, 48),
            "ULB": (48, 52),
            "MCU": (38, 62),
            "YETI": (33, 67),
            "BGL": (28, 72),
            "TKY": (27, 73),
        }
        for abbr, record in standings.items():
            team = by_abbr[abbr]
            team.wins, team.losses = record
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("North", "South"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "TAL Entry Regression",
                "abbreviation": "TALR",
                "type": "postseason_i",
                "season": 2091,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        abbrs = [team.abbreviation for team, _ in resolved]
        assert abbrs == ["PYG", "LHA", "NTC", "SEO"]
        assert "ULB" not in abbrs and "TKY" not in abbrs
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "TALR")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_pbl_playoff_includes_top_team_phnom_penh() -> None:
    """PBL-style: Peninsula champ with best league record must qualify as seed 1."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_abbr = {team.abbreviation: team for team in teams}
        # Mirror 2004 PBL table that left Phnom Penh out of the field.
        standings = {
            "PPH": (70, 30),
            "JAK": (57, 43),
            "ACK": (56, 44),
            "SBS": (54, 46),
            "YNG": (52, 48),
            "BGK": (49, 51),
            "SAI": (43, 57),
            "MSK": (41, 59),
            "KUL": (40, 60),
            "PMV": (38, 62),
        }
        for abbr, record in standings.items():
            team = by_abbr[abbr]
            team.wins, team.losses = record
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("Archipelago", "Peninsula"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "PBL Entry Regression",
                "abbreviation": "PBLR",
                "type": "postseason_i",
                "season": 2090,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        abbrs = [team.abbreviation for team, _ in resolved]
        assert abbrs == ["PPH", "JAK", "ACK", "SBS"]
        assert "YNG" not in abbrs and "MSK" not in abbrs
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "PBLR")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_repair_unstarted_league_playoff_entries_fixes_wrong_field() -> None:
    """Unstarted club playoffs with stale entries are re-seeded; started brackets are skipped."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config
        from backend.sim.postseason_entries import (
            repair_unstarted_league_playoff_entries,
            resolve_entry_config_teams,
        )

        league = db.scalar(select(League).where(League.abbreviation == "TAL"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_abbr = {team.abbreviation: team for team in teams}
        for team in teams:
            team.wins, team.losses = 40, 60
        by_abbr["PYG"].wins, by_abbr["PYG"].losses = 80, 20
        by_abbr["LHA"].wins, by_abbr["LHA"].losses = 69, 31
        by_abbr["NTC"].wins, by_abbr["NTC"].losses = 63, 37
        by_abbr["SEO"].wins, by_abbr["SEO"].losses = 62, 38
        by_abbr["ULB"].wins, by_abbr["ULB"].losses = 48, 52
        by_abbr["TKY"].wins, by_abbr["TKY"].losses = 27, 73
        db.commit()

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("North", "South"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "TAL Repair Regression",
                "abbreviation": "TALFIX",
                "type": "postseason_i",
                "season": 2089,
                "phase": "postseason_i",
                "league_id": league.id,
                "status": "in_progress",
                "team_source": "club",
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        )
        assert stage is not None
        # Stale field that omitted the true top team (same shape as live TALP 2004).
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)):
            db.delete(entry)
        db.flush()
        wrong = [by_abbr["LHA"], by_abbr["ULB"], by_abbr["NTC"], by_abbr["TKY"]]
        for seed, team in enumerate(wrong, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        assert repair_unstarted_league_playoff_entries(db) is True
        db.commit()
        repaired = [
            db.get(Team, entry.team_id).abbreviation
            for entry in db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == tournament.id)
                .order_by(TournamentEntry.seed)
            )
        ]
        assert repaired == ["PYG", "LHA", "NTC", "SEO"]

        # Started brackets must not be rewritten even when the field is wrong.
        pbl = db.scalar(select(League).where(League.abbreviation == "PBL"))
        assert pbl is not None
        pbl_teams = {team.abbreviation: team for team in db.scalars(select(Team).where(Team.league_id == pbl.id))}
        for team in pbl_teams.values():
            team.wins, team.losses = 40, 60
        pbl_teams["PPH"].wins, pbl_teams["PPH"].losses = 70, 30
        pbl_teams["JAK"].wins, pbl_teams["JAK"].losses = 57, 43
        pbl_teams["ACK"].wins, pbl_teams["ACK"].losses = 56, 44
        pbl_teams["SBS"].wins, pbl_teams["SBS"].losses = 54, 46
        pbl_entry = resolve_entry_config_division_names(
            db, pbl.id, two_division_champions_two_wildcards_entry_config(("Archipelago", "Peninsula"))
        )
        started = create_tournament_from_payload(
            db,
            {
                "name": "PBL Started Skip",
                "abbreviation": "PBLSKIP",
                "type": "postseason_i",
                "season": 2088,
                "phase": "postseason_i",
                "league_id": pbl.id,
                "status": "in_progress",
                "team_source": "club",
                "entry_config": pbl_entry,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        started_stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == started.id)
            .order_by(TournamentStage.stage_number)
        )
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == started.id)):
            db.delete(entry)
        db.flush()
        wrong_pbl = [pbl_teams["ACK"], pbl_teams["YNG"], pbl_teams["JAK"], pbl_teams["MSK"]]
        for seed, team in enumerate(wrong_pbl, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=started.id,
                    stage_id=started_stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active" if seed > 1 else "champion",
                )
            )
        db.add(
            Game(
                season=2088,
                date=date(2088, 10, 1),
                home_team_id=pbl_teams["ACK"].id,
                away_team_id=pbl_teams["JAK"].id,
                home_score=1,
                away_score=2,
                status="final",
                game_type="tournament",
                tournament_id=started.id,
                league_id=None,
            )
        )
        db.commit()

        before = [
            entry.team_id
            for entry in db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == started.id)
                .order_by(TournamentEntry.seed)
            )
        ]
        # May still repair other leftover fixtures; this tournament must be untouched.
        repair_unstarted_league_playoff_entries(db)
        db.commit()
        after = [
            entry.team_id
            for entry in db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == started.id)
                .order_by(TournamentEntry.seed)
            )
        ]
        assert after == before
        expected = resolve_entry_config_teams(db, started)
        assert [team.id for team, _ in expected] != after
    finally:
        from backend.creation import delete_tournament

        for abbr in ("TALFIX", "PBLSKIP"):
            for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == abbr)).all():
                delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_repair_unstarted_playoff_clears_scheduled_ghost_bracket() -> None:
    """Scheduled-only (unplayed) wrong fields are rewritten; final games are not."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.models import TournamentGame
        from backend.sim.postseason_entries import repair_unstarted_league_playoff_entries

        league = db.scalar(select(League).where(League.abbreviation == "TAL"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        by_abbr = {team.abbreviation: team for team in teams}
        for team in teams:
            team.wins, team.losses = 40, 60
        by_abbr["PYG"].wins, by_abbr["PYG"].losses = 80, 20
        by_abbr["LHA"].wins, by_abbr["LHA"].losses = 69, 31
        by_abbr["NTC"].wins, by_abbr["NTC"].losses = 63, 37
        by_abbr["SEO"].wins, by_abbr["SEO"].losses = 62, 38
        db.commit()

        from backend.postseason_seed import resolve_entry_config_division_names
        from backend.seed_data import two_division_champions_two_wildcards_entry_config

        entry_config = resolve_entry_config_division_names(
            db, league.id, two_division_champions_two_wildcards_entry_config(("North", "South"))
        )
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "TAL Ghost Repair",
                "abbreviation": "TALGHOST",
                "type": "postseason_i",
                "season": 2090,
                "phase": "postseason_i",
                "league_id": league.id,
                "status": "in_progress",
                "team_source": "club",
                "entry_config": entry_config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "rounds": [{"round": 1, "games": 7}],
                            "series_wins": {"R1-M1": {str(by_abbr["ULB"].id): 0, str(by_abbr["TKY"].id): 0}},
                            "slot_meta": {
                                "R1-M1": {
                                    "higher_seed_id": by_abbr["ULB"].id,
                                    "lower_seed_id": by_abbr["TKY"].id,
                                }
                            },
                        },
                    }
                ],
            },
        )
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        )
        assert stage is not None
        stage.status = "in_progress"
        stage.current_bracket_round = 1
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)):
            db.delete(entry)
        db.flush()
        wrong = [by_abbr["ULB"], by_abbr["TKY"], by_abbr["LHA"], by_abbr["NTC"]]
        for seed, team in enumerate(wrong, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        ghost = Game(
            season=2090,
            date=date(2090, 10, 1),
            home_team_id=by_abbr["ULB"].id,
            away_team_id=by_abbr["TKY"].id,
            home_score=0,
            away_score=0,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
            league_id=None,
        )
        db.add(ghost)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                group_id=None,
                bracket_slot="R1-M1",
                game_id=ghost.id,
                series_game_number=1,
                round_number=1,
                home_team_id=by_abbr["ULB"].id,
                away_team_id=by_abbr["TKY"].id,
            )
        )
        db.commit()

        assert repair_unstarted_league_playoff_entries(db) is True
        db.commit()
        repaired = [
            db.get(Team, entry.team_id).abbreviation
            for entry in db.scalars(
                select(TournamentEntry)
                .where(TournamentEntry.tournament_id == tournament.id)
                .order_by(TournamentEntry.seed)
            )
        ]
        assert repaired == ["PYG", "LHA", "NTC", "SEO"]
        assert (
            db.scalar(select(TournamentGame).where(TournamentGame.stage_id == stage.id)) is None
        )
        assert (
            db.scalar(select(Game).where(Game.tournament_id == tournament.id)) is None
        )
        db.refresh(stage)
        assert stage.status == "pending"
        assert stage.current_bracket_round is None
        assert "series_wins" not in (stage.config or {})
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "TALGHOST")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_one_division_top_n_includes_league_winner() -> None:
    """Olympic-shaped one-table top_n must include the regular-season #1 (SIM-46)."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.seed_data import single_division_entry_config
        from backend.sim.postseason_entries import resolve_entry_config_teams

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        assert league is not None
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        assert len(teams) >= 6
        for index, team in enumerate(teams):
            team.wins, team.losses = 40 - index, 40 + index
        winner = teams[0]
        winner.wins, winner.losses = 90, 10
        basement = teams[-1]
        basement.wins, basement.losses = 10, 90
        db.commit()

        config = dict(single_division_entry_config(spots=4))
        config["league_ids"] = [league.id]
        config["rules"][0]["after"] = 1
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Olympic Shape Playoffs",
                "abbreviation": "OLY46",
                "type": "postseason_i",
                "season": 2099,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        ids = {team.id for team, _ in resolved}
        assert winner.id in ids
        assert resolved[0][0].id == winner.id
        assert basement.id not in ids
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "OLY46")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()


def test_repair_unstarted_champion_status_without_games() -> None:
    """Cloned champion/eliminated flags with no final games must not freeze a wrong field."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.seed_data import single_division_entry_config
        from backend.sim.postseason_entries import repair_unstarted_league_playoff_entries

        league = db.scalar(select(League).where(League.abbreviation == "PBL"))
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        for team in teams:
            team.wins, team.losses = 40, 60
        winner = teams[0]
        winner.wins, winner.losses = 88, 12
        wrong = teams[-4:]
        db.commit()

        config = dict(single_division_entry_config(spots=4))
        config["league_ids"] = [league.id]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Ghost Champion Field",
                "abbreviation": "GHOST1",
                "type": "postseason_i",
                "season": 2098,
                "phase": "postseason_i",
                "league_id": league.id,
                "status": "in_progress",
                "team_source": "club",
                "entry_config": config,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 7}]},
                    }
                ],
            },
        )
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        )
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)):
            db.delete(entry)
        db.flush()
        for seed, team in enumerate(wrong, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if seed == 1 else "eliminated",
                )
            )
        db.commit()

        assert winner.id not in {team.id for team in wrong}
        assert repair_unstarted_league_playoff_entries(db) is True
        db.commit()
        repaired_ids = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id))
        }
        assert winner.id in repaired_ids
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "GHOST1")).all():
            delete_tournament(db, tournament.id)
        db.commit()
        db.close()
