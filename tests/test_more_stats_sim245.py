"""FILE GUIDE
Coverage for SIM-245 expanded counting stats: CG/SHO/QS/GF/IRS, PH, non-DH pitcher batting.
"""

from __future__ import annotations

from types import SimpleNamespace

from backend.database import SessionLocal
from backend.models import BoxScoreLinePlayer, Game, League
from backend.seed import seed_database
from backend.sim.engine import (
    PitchingStaffState,
    _assign_pitcher_game_flags,
    _empty_pitcher_box,
    build_lineup,
    simulate_game,
)
from backend.stats_metrics import AggregatedPlayerStats


def _pitcher(pid: int, *, position: str = "SP"):
    return SimpleNamespace(
        player=SimpleNamespace(id=pid, position=position, name=f"P{pid}"),
        skills=SimpleNamespace(stamina=40),
        stats=SimpleNamespace(
            games=0,
            gs=0,
            ip=0.0,
            h=0,
            er=0,
            bb=0,
            so=0,
            runs_allowed=0,
            hr_allowed=0,
            w=0,
            l=0,
            sv=0,
            hld=0,
            bs=0,
            cg=0,
            sho=0,
            qs=0,
            gf=0,
            irs=0,
            era=0.0,
            whip=0.0,
            era_plus=100,
        ),
    )


def test_assign_pitcher_game_flags_credits_cg_sho_qs_gf_irs() -> None:
    """Single-pitcher shutout quality start gets CG/SHO/QS/GF; IRS copies from staff."""
    starter = _pitcher(1)
    staff = PitchingStaffState(team=SimpleNamespace(id=10), current=starter, bullpen=[])
    staff.outs_recorded[1] = 27
    staff.runs_allowed[1] = 0
    staff.earned_runs_allowed[1] = 0
    staff.irs[1] = 0

    pitcher_box = {1: _empty_pitcher_box(10, 1)}
    pitcher_box[1]["gs"] = 1
    pitcher_box[1]["ip_outs"] = 27
    pitcher_box[1]["er"] = 0
    stats = {1: starter.stats}

    _assign_pitcher_game_flags(staff, pitcher_box, stats)
    assert pitcher_box[1]["cg"] == 1
    assert pitcher_box[1]["sho"] == 1
    assert pitcher_box[1]["qs"] == 1
    assert pitcher_box[1]["gf"] == 1
    assert stats[1].cg == 1
    assert stats[1].sho == 1
    assert stats[1].qs == 1
    assert stats[1].gf == 1


def test_assign_pitcher_game_flags_gf_and_irs_for_reliever() -> None:
    """Last pitcher with outs gets GF; IRS from staff tracking lands on the reliever."""
    starter = _pitcher(1)
    reliever = _pitcher(2, position="RP")
    staff = PitchingStaffState(team=SimpleNamespace(id=10), current=starter, bullpen=[])
    staff.used_pitchers = [starter, reliever]
    staff.outs_recorded = {1: 18, 2: 9}
    staff.runs_allowed = {1: 2, 2: 1}
    staff.earned_runs_allowed = {1: 2, 2: 1}
    staff.irs = {1: 0, 2: 2}

    pitcher_box = {
        1: _empty_pitcher_box(10, 1),
        2: _empty_pitcher_box(10, 2),
    }
    pitcher_box[1]["gs"] = 1
    pitcher_box[1]["ip_outs"] = 18
    pitcher_box[1]["er"] = 2
    pitcher_box[2]["ip_outs"] = 9
    pitcher_box[2]["er"] = 1
    stats = {1: starter.stats, 2: reliever.stats}

    _assign_pitcher_game_flags(staff, pitcher_box, stats)
    assert pitcher_box[1]["cg"] == 0
    assert pitcher_box[1]["qs"] == 1  # 6 IP, 2 ER
    assert pitcher_box[2]["gf"] == 1
    assert pitcher_box[2]["irs"] == 2
    assert stats[2].irs == 2
    assert stats[2].gf == 1


def test_aggregated_player_stats_absorbs_sim245_counts() -> None:
    """Multi-season absorb must keep HBP/SF/GDP/HLD/BS and new SIM-245 fields."""
    bag = AggregatedPlayerStats()
    row = SimpleNamespace(
        season=2026,
        team_id=1,
        games=10,
        ab=40,
        hits=12,
        doubles=2,
        triples=0,
        hr=3,
        runs=8,
        rbi=9,
        bb=5,
        so=7,
        sb=1,
        cs=0,
        hbp=2,
        sf=1,
        gdp=3,
        ph=1,
        pr=0,
        gs=2,
        ip=12.0,
        w=1,
        l=0,
        sv=0,
        hld=2,
        bs=1,
        cg=1,
        sho=1,
        qs=2,
        gf=3,
        irs=4,
        h=10,
        er=5,
        runs_allowed=6,
        hr_allowed=1,
    )
    bag.absorb(row)
    assert bag.hbp == 2
    assert bag.sf == 1
    assert bag.gdp == 3
    assert bag.ph == 1
    assert bag.hld == 2
    assert bag.bs == 1
    assert bag.cg == 1
    assert bag.sho == 1
    assert bag.qs == 2
    assert bag.gf == 3
    assert bag.irs == 4


def test_non_dh_lineup_includes_starting_pitcher() -> None:
    """When uses_dh is false, the starter bats and pitcher_lineup_index is set."""
    seed_database()
    db = SessionLocal()
    try:
        league = db.query(League).first()
        assert league is not None
        league.uses_dh = False
        db.flush()
        team = league.teams[0] if getattr(league, "teams", None) else None
        if team is None:
            from backend.models import Team

            team = db.query(Team).filter(Team.league_id == league.id).first()
        assert team is not None
        from backend.models import CurrentSeasonState

        state = db.get(CurrentSeasonState, 1)
        season = state.season if state else 2026
        lineup, staff = build_lineup(db, team, league, season, None)
        assert staff.pitcher_lineup_index is not None
        assert lineup[staff.pitcher_lineup_index].player.id == staff.current.player.id
        assert lineup[staff.pitcher_lineup_index].player.position in {"SP", "RP", "CL"}
    finally:
        db.close()


def test_bulk_sim_persists_sim245_pitching_flags() -> None:
    """Bulk path box lines include the new pitching flag columns."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        if game is None:
            game = db.query(Game).first()
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
            db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).delete()
            db.commit()

        result = simulate_game(db, game.id, write_logs=False, flush=True)
        assert result["status"] == "final"
        lines = db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).all()
        pitchers = [line for line in lines if line.is_pitcher]
        assert pitchers
        assert all(hasattr(line, "cg") and hasattr(line, "qs") and hasattr(line, "gf") for line in pitchers)
        assert any(getattr(line, "gf", 0) for line in pitchers)
        # Every staff should credit exactly one GF.
        by_team: dict[int, int] = {}
        for line in pitchers:
            by_team[line.team_id] = by_team.get(line.team_id, 0) + int(getattr(line, "gf", 0) or 0)
        assert all(count == 1 for count in by_team.values())
    finally:
        db.close()
