"""FILE GUIDE
This file checks national and club rosters before games are simulated.
National teams should pull players from clubs in that country, tiny nations
should get filler players, pool stages should not crash, and club teams
missing pitchers should be filled in automatically.
"""

from __future__ import annotations

import random

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Nation, Player, PlayerSeasonStats, PlayerSkills, Team, TournamentStage
from backend.roster_fill import ensure_roster_for_lineup
from backend.roster_utils import active_players_for_team
from backend.seed import seed_database
from backend.sim.engine import build_lineup
from backend.sim.national_entries import assemble_national_entries, get_or_create_national_team
from backend.sim.tournament_engine import initialize_stage, simulate_pool_stage


# ---------------------------------------------------------------------------
# National team player pools
# ---------------------------------------------------------------------------

def test_national_team_uses_club_players_by_nation_id() -> None:
    """A national team should include active club players who share that country."""
    seed_database()
    db = SessionLocal()
    try:
        club_player = db.scalar(select(Player).where(Player.team_id.isnot(None)))
        assert club_player is not None and club_player.nation_id is not None
        nation = db.get(Nation, club_player.nation_id)
        assert nation is not None

        national_team = get_or_create_national_team(db, nation)
        pool = active_players_for_team(db, national_team)
        # Plain: the club player from that nation should appear on the national roster
        assert any(player.id == club_player.id for player in pool)
    finally:
        db.close()


def test_national_team_without_club_players_gets_filler_roster() -> None:
    """A nation with no pro players should receive low-rated filler players for lineups."""
    seed_database()
    db = SessionLocal()
    try:
        nation = db.scalar(select(Nation).where(Nation.name == "Nauru"))
        assert nation is not None
        national_team = get_or_create_national_team(db, nation)
        # Region-pool club generation can put tiny nations on Pacific clubs.
        # Deactivate club eligibles and delete free-agent fillers for an empty pool.
        club_eligibles = [
            player for player in active_players_for_team(db, national_team) if player.team_id is not None
        ]
        for player in club_eligibles:
            player.is_active = False
        leftovers = [
            player for player in active_players_for_team(db, national_team) if player.team_id is None
        ]
        leftover_ids = [player.id for player in leftovers]
        if leftover_ids:
            db.query(PlayerSkills).filter(PlayerSkills.player_id.in_(leftover_ids)).delete(
                synchronize_session=False
            )
            db.query(PlayerSeasonStats).filter(PlayerSeasonStats.player_id.in_(leftover_ids)).delete(
                synchronize_session=False
            )
            db.query(Player).filter(Player.id.in_(leftover_ids)).delete(synchronize_session=False)
        db.flush()
        assert active_players_for_team(db, national_team) == []

        added = ensure_roster_for_lineup(db, national_team, 2000, rng=random.Random(1))
        assert added
        pool = active_players_for_team(db, national_team)
        # Plain: at least 18 filler players, all tied to Nauru and not on a club
        assert len(pool) >= 18
        assert all(player.nation_id == nation.id for player in pool)
        assert all(player.team_id is None for player in pool)
        filler = db.scalar(
            select(PlayerSkills).where(PlayerSkills.player_id == pool[0].id, PlayerSkills.season == 2000)
        )
        assert filler is not None
        assert filler.overall == 20
        for attr in ("contact", "power", "eye", "speed", "defense", "velocity", "control", "stuff", "stamina"):
            value = getattr(filler, attr)
            if value is not None:
                assert value == 20
    finally:
        db.close()


# ---------------------------------------------------------------------------
# End-to-end national pool simulation
# ---------------------------------------------------------------------------

def test_national_pool_stage_sim_does_not_crash() -> None:
    """Simulating a tiny two-nation pool should complete without errors."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Tiny Nations Cup",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Pool A"}], "games_per_pair": 1},
                        "groups": [{"name": "Pool A"}],
                    }
                ],
            },
        )
        db.commit()
        assemble_national_entries(db, tournament)
        db.commit()

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        initialize_stage(db, stage.id)
        db.commit()

        # Plain: running the pool sim should not raise
        simulate_pool_stage(db, stage.id, write_logs=False)
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Club roster gaps — missing pitchers
# ---------------------------------------------------------------------------

def test_club_team_missing_pitcher_gets_filled() -> None:
    """If a club has no active pitchers, roster fill should add one before building a lineup."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.isnot(None)))
        assert team is not None
        for player in db.scalars(select(Player).where(Player.team_id == team.id)).all():
            if player.position in {"SP", "RP", "CL"}:
                player.is_active = False
        db.commit()

        league = team.league
        ensure_roster_for_lineup(db, team, 2000, rng=random.Random(2))
        lineup, staff = build_lineup(db, team, league, 2000, None)
        # Plain: lineup should be complete and a pitcher should be available
        assert len(lineup) == 9
        assert staff.current.player.position in {"SP", "RP", "CL"}
    finally:
        db.close()
