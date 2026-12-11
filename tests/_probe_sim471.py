from __future__ import annotations

import os

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round

W = int(os.environ.get("P_W", "16"))
M = int(os.environ.get("P_M", "8"))
L = int(os.environ.get("P_L", "8"))
RESEED = os.environ.get("P_RESEED", "0") == "1"


def test_probe() -> None:
    seed_database()
    db = SessionLocal()
    total = W + M + L
    teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(total)).all())
    groups = 4
    per_group = total // groups
    w_r, m_r = W // groups, M // groups
    ebf = {
        str(rank): ("winners" if rank <= w_r else "middle" if rank <= w_r + m_r else "losers")
        for rank in range(1, per_group + 1)
    }
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "Probe",
            "type": "international",
            "team_source": "club",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "B",
                    "format": "triple_elim",
                    "config": {
                        "team_count": total,
                        "seeded": True,
                        "default_games": 1,
                        "winners_seeds": W,
                        "middle_seeds": M,
                        "entry_by_finish": ebf,
                        "seeding": {
                            "initial": "split_bracket",
                            "reseed_each_round": RESEED,
                            "reseed_metric": "entry_seed",
                        },
                    },
                    "groups": [],
                }
            ],
        },
    )
    db.commit()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    for seed, team in enumerate(teams, start=1):
        db.add(TournamentEntry(tournament_id=tournament.id, stage_id=stage.id, team_id=team.id, seed=seed, status="active"))
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    db.refresh(stage)
    st = (stage.config or {}).get("me_state") or {}
    print("\nINIT slot_teams:")
    for k, v in sorted((st.get("slot_teams") or {}).items()):
        if v and any(x is not None for x in v):
            print("  ", k, v)
    seen: set[str] = set()
    for i in range(80):
        db.refresh(stage)
        if stage.status == "complete":
            break
        result = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        sw = (stage.config or {}).get("series_wins") or {}
        new = sorted(set(sw) - seen)
        seen |= set(sw)
        print(f"ROUND {i+1}: {len(new)} new slots: {new}  stuck={result.get('stuck')}")
    print("status", stage.status)
