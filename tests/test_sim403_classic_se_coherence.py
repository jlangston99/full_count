"""FILE GUIDE
SIM-403 — classic single-elim Stage 1 playoff coherence.

Covers: champion sync from decided series_wins on a complete 4-team field,
Semifinals/Finals labeling (no QF), ghost scrub of non-entrant slots, and
8-team QF/SF/Finals regression.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.serializers import _add_bracket_best_of, tournament_stage_payload
from backend.sim.tournament_engine import (
    scrub_classic_single_elim_ghost_state,
    sync_single_elim_entry_statuses,
)


def _make_classic_se_stage(db, *, team_count: int, name: str) -> tuple[TournamentStage, list[Team]]:
    teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(team_count + 2)).all())
    assert len(teams) >= team_count + 1
    field = teams[:team_count]
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "type": "league_cup",
            "team_source": "club",
            "season": 2000,
            "phase": "preseason_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Stage 1",
                    "format": "single_elim",
                    "config": {
                        "team_count": team_count,
                        "seeded": True,
                        "default_games": 1,
                    },
                    "groups": [],
                }
            ],
        },
    )
    db.flush()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for seed, team in enumerate(field, start=1):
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
    db.flush()
    return stage, field


def test_complete_four_team_champion_sync_from_final_series() -> None:
    """COMPLETE 4-team SE: champion matches final series winner; others eliminated."""
    seed_database()
    db = SessionLocal()
    try:
        stage, field = _make_classic_se_stage(db, team_count=4, name="SIM-403 4-team champ")
        auckland, saigon, bangkok, phnom = field
        # Corrupt statuses like the screenshot: Saigon marked champion, Auckland eliminated.
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)):
            if entry.team_id == saigon.id:
                entry.status = "champion"
            else:
                entry.status = "eliminated"
        # Semifinals decided (Auckland beat Saigon 1-0); leftover inflated team_count.
        stage.status = "complete"
        stage.config = {
            "team_count": 8,
            "seeded": True,
            "default_games": 1,
            "series_wins": {
                "R1-M1": {str(auckland.id): 1, str(bangkok.id): 0},
                "R1-M2": {str(saigon.id): 1, str(phnom.id): 0},
                "R2-M1": {str(auckland.id): 1, str(saigon.id): 0},
            },
            "slot_meta": {
                "R1-M1": {"higher_seed_id": auckland.id, "lower_seed_id": bangkok.id},
                "R1-M2": {"higher_seed_id": saigon.id, "lower_seed_id": phnom.id},
                "R2-M1": {"higher_seed_id": auckland.id, "lower_seed_id": saigon.id},
            },
        }
        db.commit()

        assert sync_single_elim_entry_statuses(db) is True
        db.commit()
        db.refresh(stage)

        statuses = {
            entry.team_id: entry.status
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        }
        assert statuses[auckland.id] == "champion"
        assert statuses[saigon.id] == "eliminated"
        assert statuses[bangkok.id] == "eliminated"
        assert statuses[phnom.id] == "eliminated"
        assert int((stage.config or {}).get("team_count") or 0) == 4
    finally:
        db.close()


def test_four_team_round_labels_are_semifinals_and_finals_only() -> None:
    """4-team SE labels Semifinals then Finals — no Quarterfinals."""
    seed_database()
    db = SessionLocal()
    try:
        stage, field = _make_classic_se_stage(db, team_count=4, name="SIM-403 4-team labels")
        a, b, c, d = field
        # Stale R3 ghost rows must not inflate max-round labeling.
        stage.config = {
            **(stage.config or {}),
            "team_count": 8,
            "series_wins": {
                "R1-M1": {str(a.id): 1, str(b.id): 0},
                "R1-M2": {str(c.id): 1, str(d.id): 0},
                "R2-M1": {str(a.id): 0, str(c.id): 0},
                "R3-M1": {str(a.id): 0, str(c.id): 0},
            },
            "slot_meta": {
                "R1-M1": {"higher_seed_id": a.id, "lower_seed_id": b.id},
                "R1-M2": {"higher_seed_id": c.id, "lower_seed_id": d.id},
                "R2-M1": {"higher_seed_id": a.id, "lower_seed_id": c.id},
                "R3-M1": {"higher_seed_id": a.id, "lower_seed_id": c.id},
            },
        }
        db.commit()

        payload = tournament_stage_payload(db, stage)
        labels = {row.get("round_label") for row in payload["bracket_games"]}
        assert "Quarterfinals" not in labels
        assert "Semifinals" in labels
        assert "Finals" in labels
        assert "Winner Finals" not in labels

        # Locked max-round labeling ignores stale higher rows.
        labeled = _add_bracket_best_of(
            stage.config,
            [
                {"bracket_slot": "R1-M1", "bracket_round": 1, "round_number": 1},
                {"bracket_slot": "R2-M1", "bracket_round": 2, "round_number": 2},
                {"bracket_slot": "R3-M1", "bracket_round": 3, "round_number": 3},
            ],
            max_round_by_tree={"W": 2},
            winners_finals_label="Finals",
        )
        by_round = {row["bracket_round"]: row["round_label"] for row in labeled}
        assert by_round[1] == "Semifinals"
        assert by_round[2] == "Finals"
        assert by_round[3] == "Round 3"
    finally:
        db.close()


def test_ghost_scrub_drops_non_entrant_slots() -> None:
    """Stale non-entrant (Sydney) series_wins/slot_meta are stripped on sync/repair."""
    seed_database()
    db = SessionLocal()
    try:
        stage, field = _make_classic_se_stage(db, team_count=4, name="SIM-403 ghost scrub")
        ghost = list(
            db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(6)).all()
        )[4]
        assert ghost.id not in {team.id for team in field}
        a, b, c, d = field
        config = {
            "team_count": 8,
            "seeded": True,
            "default_games": 1,
            "series_wins": {
                "R1-M1": {str(a.id): 0, str(b.id): 0},
                "R1-M2": {str(ghost.id): 0, str(c.id): 0},
                "R3-M1": {str(a.id): 0, str(d.id): 0},
            },
            "slot_meta": {
                "R1-M1": {"higher_seed_id": a.id, "lower_seed_id": b.id},
                "R1-M2": {"higher_seed_id": ghost.id, "lower_seed_id": c.id},
                "R3-M1": {"higher_seed_id": a.id, "lower_seed_id": d.id},
            },
        }
        assert scrub_classic_single_elim_ghost_state(
            config, {team.id for team in field}, entry_count=4
        )
        assert "R1-M2" not in (config.get("series_wins") or {})
        assert "R3-M1" not in (config.get("series_wins") or {})
        assert "R1-M1" in (config.get("series_wins") or {})
        assert int(config.get("team_count") or 0) == 4

        stage.config = {
            **(stage.config or {}),
            "team_count": 8,
            "series_wins": {
                "R1-M1": {str(a.id): 0, str(b.id): 0},
                "R1-M2": {str(ghost.id): 0, str(c.id): 0},
            },
            "slot_meta": {
                "R1-M1": {"higher_seed_id": a.id, "lower_seed_id": b.id},
                "R1-M2": {"higher_seed_id": ghost.id, "lower_seed_id": c.id},
            },
        }
        db.commit()
        payload = tournament_stage_payload(db, stage)
        body_team_ids = set()
        for row in payload["bracket_games"]:
            game = row.get("game") or {}
            for side in ("away_team", "home_team"):
                team = game.get(side)
                if team and team.get("id") is not None:
                    body_team_ids.add(int(team["id"]))
        assert ghost.id not in body_team_ids
        assert body_team_ids.issubset({team.id for team in field})
    finally:
        db.close()


def test_eight_team_still_labels_quarterfinals() -> None:
    """Regression: 8-team SE still names QF / SF / Finals."""
    seed_database()
    db = SessionLocal()
    try:
        stage, field = _make_classic_se_stage(db, team_count=8, name="SIM-403 8-team labels")
        ids = [team.id for team in field]
        series_wins = {
            "R1-M1": {str(ids[0]): 0, str(ids[7]): 0},
            "R1-M2": {str(ids[3]): 0, str(ids[4]): 0},
            "R1-M3": {str(ids[1]): 0, str(ids[6]): 0},
            "R1-M4": {str(ids[2]): 0, str(ids[5]): 0},
            "R2-M1": {str(ids[0]): 0, str(ids[3]): 0},
            "R2-M2": {str(ids[1]): 0, str(ids[2]): 0},
            "R3-M1": {str(ids[0]): 0, str(ids[1]): 0},
        }
        stage.config = {
            **(stage.config or {}),
            "team_count": 8,
            "series_wins": series_wins,
            "slot_meta": {
                slot: {
                    "higher_seed_id": int(next(iter(wins))),
                    "lower_seed_id": int(list(wins)[1]),
                }
                for slot, wins in series_wins.items()
            },
        }
        db.commit()

        payload = tournament_stage_payload(db, stage)
        labels = {row.get("round_label") for row in payload["bracket_games"]}
        assert "Quarterfinals" in labels
        assert "Semifinals" in labels
        assert "Finals" in labels
        assert "Winner Finals" not in labels
    finally:
        db.close()


def test_play_in_field_labels_include_finals() -> None:
    """SIM-525: non-power-of-2 SE with byes must still name the last round Finals.

    Bug shape (WWF 82): serializer used log2(bracket_size)+1, locking max_round one
    too high so the real final was labeled Semifinals and Finals never appeared.
    """
    seed_database()
    db = SessionLocal()
    try:
        # 6 teams → 2 byes into an 8-bracket; real depth is 3 rounds, not 4.
        stage, field = _make_classic_se_stage(db, team_count=6, name="SIM-525 play-in finals")
        ids = [team.id for team in field]
        series_wins = {
            "R1-M1": {str(ids[4]): 1, str(ids[5]): 0},
            "R2-M1": {str(ids[0]): 1, str(ids[3]): 0},
            "R2-M2": {str(ids[1]): 1, str(ids[4]): 0},
            "R3-M1": {str(ids[0]): 1, str(ids[1]): 0},
        }
        stage.config = {
            **(stage.config or {}),
            "team_count": 6,
            "play_in_byes": 2,
            "series_wins": series_wins,
            "slot_meta": {
                "R1-M1": {"higher_seed_id": ids[4], "lower_seed_id": ids[5]},
                "R2-M1": {"higher_seed_id": ids[0], "lower_seed_id": ids[3]},
                "R2-M2": {"higher_seed_id": ids[1], "lower_seed_id": ids[4]},
                "R3-M1": {"higher_seed_id": ids[0], "lower_seed_id": ids[1]},
            },
        }
        db.commit()

        payload = tournament_stage_payload(db, stage)
        by_round = {
            int(row.get("bracket_round") or row.get("round_number") or 0): row.get("round_label")
            for row in payload["bracket_games"]
            if row.get("bracket_slot")
        }
        assert by_round[3] == "Finals"
        assert "Finals" in by_round.values()
        assert "Winner Finals" not in by_round.values()
        assert by_round.get(4) is None
    finally:
        db.close()


def test_wwf_82_team_labels_match_screenshot_shape() -> None:
    """SIM-525 UAT: 82-team classic SE chips are R1–4 / QF / SF / Finals (not R5+SF-as-last).

    Screenshot had Round 1–5, Quarterfinals, Semifinals with FT2 on the last chip
    because max_round was locked to 8. Real depth is 7; championship is Finals · FT2.
    Also harden against authored play_in_byes=48 which reintroduces the phantom round.

    Uses the serializer labeling helpers directly (seed DBs may not have 82 club teams).
    """
    from backend.sim.multi_elim_bracket import bracket_round_label
    from backend.sim.tournament_engine import _ensure_play_in_byes, _single_elim_total_rounds

    # Wrong authored byes must collapse to inferred 46 → 7 rounds.
    config = {
        "team_count": 82,
        "play_in_byes": 48,
        "default_games": 1,
        "rounds": [{"round": 7, "games": 3}],
    }
    assert _ensure_play_in_byes(config, 82) == 46
    assert config["play_in_byes"] == 46
    winners_rounds = _single_elim_total_rounds(config, entry_count=82)
    assert winners_rounds == 7

    rows = [
        {"bracket_slot": f"R{round_number}-M1", "bracket_round": round_number, "round_number": round_number}
        for round_number in range(1, winners_rounds + 1)
    ]
    labeled = _add_bracket_best_of(
        config,
        rows,
        max_round_by_tree={"W": winners_rounds},
        winners_finals_label="Finals",
    )
    by_round = {row["bracket_round"]: row["round_label"] for row in labeled}
    best_by_round = {row["bracket_round"]: row["best_of"] for row in labeled}
    assert by_round == {
        1: "Round 1",
        2: "Round 2",
        3: "Round 3",
        4: "Round 4",
        5: "Quarterfinals",
        6: "Semifinals",
        7: "Finals",
    }
    assert best_by_round[7] == 3
    assert "Round 5" not in by_round.values()
    assert "Winner Finals" not in by_round.values()
    # Old log2(128)+1 path labeled R7 Semifinals and never showed Finals.
    assert [
        bracket_round_label("W", round_number, 8, winners_finals_label="Finals")
        for round_number in range(1, 8)
    ] == [
        "Round 1",
        "Round 2",
        "Round 3",
        "Round 4",
        "Round 5",
        "Quarterfinals",
        "Semifinals",
    ]


def test_mid_series_does_not_crown_champion_from_partial_wins() -> None:
    """Bo1 undecided / partial series: neither club becomes champion via sync."""
    seed_database()
    db = SessionLocal()
    try:
        stage, field = _make_classic_se_stage(db, team_count=4, name="SIM-403 mid-series")
        a, b, c, d = field
        stage.status = "in_progress"
        # R1 decided; finals open at 0-0 — no champion yet.
        stage.config = {
            **(stage.config or {}),
            "default_games": 7,
            "series_wins": {
                "R1-M1": {str(a.id): 4, str(b.id): 1},
                "R1-M2": {str(c.id): 4, str(d.id): 2},
                "R2-M1": {str(a.id): 1, str(c.id): 0},
            },
            "slot_meta": {
                "R1-M1": {"higher_seed_id": a.id, "lower_seed_id": b.id},
                "R1-M2": {"higher_seed_id": c.id, "lower_seed_id": d.id},
                "R2-M1": {"higher_seed_id": a.id, "lower_seed_id": c.id},
            },
            "rounds": [
                {"round": 1, "games": 7},
                {"round": 2, "games": 7},
            ],
        }
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)):
            entry.status = "champion" if entry.team_id == a.id else "active"
        db.commit()

        assert sync_single_elim_entry_statuses(db) is True
        db.commit()
        statuses = {
            entry.team_id: entry.status
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        }
        assert statuses[a.id] == "active"
        assert statuses[c.id] == "active"
        assert statuses[b.id] == "eliminated"
        assert statuses[d.id] == "eliminated"
        assert "champion" not in statuses.values()
    finally:
        db.close()
