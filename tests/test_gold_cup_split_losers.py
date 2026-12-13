"""Gold Cup sized triple-elim split entry must seat the losers band and show a bracket."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.serializers import tournament_stage_payload
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def _gold_cup_payload(*, default_games: int) -> dict:
    return {
        "name": "Gold Cup Split Bracket",
        "type": "league_cup",
        "team_source": "club",
        "season": 2000,
        "phase": "intl_phase_i",
        "stages": [
            {
                "stage_number": 1,
                "name": "Gold Cup Bracket",
                "format": "triple_elim",
                "config": {
                    "team_count": 32,
                    "seeded": True,
                    "default_games": default_games,
                    "winners_seeds": 8,
                    "middle_seeds": 8,
                    "play_in_byes": 8,
                    "entry_by_finish": {
                        "1": "winners",
                        "2": "middle",
                        "3": "losers",
                        "4": "losers",
                    },
                    "seeding": {
                        "initial": "split_bracket",
                        "reseed_each_round": False,
                        "reseed_metric": "entry_seed",
                    },
                },
                "groups": [],
            },
        ],
    }


def _two_team_slot_losers(slot_teams: dict, slot_winners: dict, prefix: str) -> set[int]:
    losers: set[int] = set()
    for slot_key, pair in slot_teams.items():
        if not str(slot_key).startswith(prefix) or slot_key not in slot_winners:
            continue
        if not pair or pair[0] is None or pair[1] is None:
            continue
        winner = slot_winners[slot_key]
        loser = pair[1] if pair[0] == winner else pair[0]
        if loser is not None:
            losers.add(int(loser))
    return losers


def _later_losers_team_ids(slot_teams: dict, *, min_round: int) -> set[int]:
    seated: set[int] = set()
    for slot_key, pair in slot_teams.items():
        if not str(slot_key).startswith("L2-R"):
            continue
        round_number = int(str(slot_key).split("-")[1][1:])
        if round_number < min_round:
            continue
        for team_id in pair or []:
            if team_id is not None:
                seated.add(int(team_id))
    return seated


def test_thirty_two_team_three_band_seats_losers_play_in() -> None:
    """8 winners + 8 middle + 16 losers cannot open inside 4 L2 matches.

    The losers band plays L2-R0, and the stage payload includes those series
    so the bracket page is not empty.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(32)).all())
        assert len(teams) == 32
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Gold Cup Split Bracket",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Gold Cup Bracket",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 32,
                            "seeded": True,
                            "default_games": 1,
                            "winners_seeds": 8,
                            "middle_seeds": 8,
                            "play_in_byes": 8,
                            "entry_by_finish": {
                                "1": "winners",
                                "2": "middle",
                                "3": "losers",
                                "4": "losers",
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": False,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        config = stage.config or {}
        state = config.get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        placed = {
            team_id
            for pair in slot_teams.values()
            for team_id in (pair or [])
            if team_id is not None
        }
        assert placed == {team.id for team in teams}

        play_in = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R0-")
        ]
        assert len(play_in) == 8
        assert all(pair and pair[0] is not None and pair[1] is not None for pair in play_in)
        loser_seeds = {
            seed_by_team[team_id]
            for pair in play_in
            for team_id in pair
        }
        assert loser_seeds == set(range(17, 33))

        l2_r1 = (config.get("me_slots") or {}).get("L2-R1-M1") or {}
        assert (l2_r1.get("source_a") or {}).get("kind") == "winner"
        assert str((l2_r1.get("source_a") or {}).get("slot") or "").startswith("L2-R0-")

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        bracket_games = payload.get("bracket_games") or []
        play_in_rows = [row for row in bracket_games if str(row.get("bracket_slot") or "").startswith("L2-R0-")]
        assert len(play_in_rows) == 8
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in play_in_rows
        )
        assert all(row.get("round_label") == "Losers Play-In" for row in play_in_rows)

        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in bracket_games
        )
        assert not any(str(row.get("bracket_slot") or "").startswith("W-R1-") for row in bracket_games)
        middle_openers = [
            row for row in bracket_games if str(row.get("bracket_slot") or "").startswith("L1-R1-")
        ]
        assert len(middle_openers) == 4
        assert all(row.get("round_label") == "Middle Round 1" for row in middle_openers)
        middle_opener_teams = {
            team["id"]
            for row in middle_openers
            for team in (
                (row.get("game") or {}).get("away_team"),
                (row.get("game") or {}).get("home_team"),
            )
            if team and team.get("id") is not None
        }
        assert {seed_by_team[team_id] for team_id in middle_opener_teams} == set(range(9, 17))

        wave_zero = (config.get("me_waves") or [[]])[0]
        assert all(f"L2-R0-M{index}" in wave_zero for index in range(1, 9))

        result = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert not result.get("stuck")
        db.refresh(stage)
        play_in_games = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.bracket_slot.like("L2-R0-%"),
                )
            ).all()
        )
        assert len(play_in_games) == 8

        scheduled_prefixes = set()
        for _ in range(16):
            db.refresh(stage)
            games = list(
                db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
            )
            scheduled_slots = [str(game.bracket_slot or "") for game in games if game.bracket_slot]
            if (
                any(slot.startswith("W-R2-") for slot in scheduled_slots)
                and any(slot.startswith("L1-R1-") for slot in scheduled_slots)
                and any(slot.startswith("L2-R1-") for slot in scheduled_slots)
            ):
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
        wr2_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("W-R2-")
        }
        l1_r1_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("L1-R1-")
        }
        l2_r1_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("L2-R1-")
        }
        assert wr2_slots
        assert l1_r1_slots
        assert l2_r1_slots
        assert (stage.config or {}).get("me_state", {}).get("current_wave_index", 0) >= 1

        wr2_teams = {
            team_id
            for slot_key, pair in ((stage.config or {}).get("me_state") or {}).get("slot_teams", {}).items()
            if str(slot_key).startswith("W-R2-")
            for team_id in (pair or [])
            if team_id is not None
        }
        two_team_wr2 = [
            pair
            for slot_key, pair in ((stage.config or {}).get("me_state") or {}).get("slot_teams", {}).items()
            if str(slot_key).startswith("W-R2-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_wr2) == 4
        assert {seed_by_team[team_id] for team_id in wr2_teams} == set(range(1, 9))

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        labels = {
            str(row.get("bracket_slot")): row.get("round_label")
            for row in (payload.get("bracket_games") or [])
        }
        assert labels.get("W-R2-M1") == "Quarterfinals"
        assert labels.get("L1-R1-M1") == "Middle Round 1"
        middle_round_one = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L1-R1-")
        ]
        assert middle_round_one
        assert all(row.get("round_label") == "Middle Round 1" for row in middle_round_one)
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in middle_round_one
        )
        middle_round_one_open = any(
            str(row.get("bracket_slot") or "").startswith("L1-R1-")
            and (row.get("game") or {}).get("status") != "final"
            for row in (payload.get("bracket_games") or [])
        )
        if middle_round_one_open:
            assert not any(
                str(row.get("bracket_slot") or "").startswith("L1-R2-")
                for row in (payload.get("bracket_games") or [])
            )

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        two_team_middle_one = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L1-R1-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_middle_one) == 4
        middle_one_teams = [team_id for pair in two_team_middle_one for team_id in pair]
        assert len(middle_one_teams) == len(set(middle_one_teams))
        assert {seed_by_team[team_id] for team_id in middle_one_teams} == set(range(9, 17))
        for pair in two_team_middle_one:
            seeds = {seed_by_team[team_id] for team_id in pair}
            assert seeds <= set(range(9, 17))

        for _ in range(12):
            db.refresh(stage)
            games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
            if any(str(game.bracket_slot or "").startswith("L1-R2-") for game in games):
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        slot_winners = state.get("slot_winners") or {}
        wr2_losers = _two_team_slot_losers(slot_teams, slot_winners, "W-R2-")
        middle_one_winners = {
            int(slot_winners[slot_key])
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L1-R1-")
            and slot_key in slot_winners
            and pair
            and pair[0] is not None
            and pair[1] is not None
        }
        two_team_middle_two = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L1-R2-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_middle_two) == 4
        middle_two_teams = [team_id for pair in two_team_middle_two for team_id in pair]
        assert len(middle_two_teams) == len(set(middle_two_teams))
        assert wr2_losers <= set(middle_two_teams)
        assert middle_one_winners <= set(middle_two_teams)
        assert {seed_by_team[team_id] for team_id in wr2_losers} <= set(range(1, 9))
        for pair in two_team_middle_two:
            seeds = {seed_by_team[team_id] for team_id in pair}
            assert seeds & set(range(1, 9))
            assert seeds & set(range(9, 17))
        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        middle_round_two = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L1-R2-")
        ]
        assert middle_round_two
        assert all(row.get("round_label") == "Middle Round 2" for row in middle_round_two)

        for _ in range(8):
            db.refresh(stage)
            games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
            l2_r2 = [game for game in games if str(game.bracket_slot or "").startswith("L2-R2-")]
            if l2_r2:
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        slot_teams = ((stage.config or {}).get("me_state") or {}).get("slot_teams") or {}
        two_team_l2_r2 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R2-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r2) == 4
        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        l2_r2_rows = [
            row for row in (payload.get("bracket_games") or []) if str(row.get("bracket_slot") or "").startswith("L2-R2-")
        ]
        assert {row.get("bracket_slot") for row in l2_r2_rows} == {f"L2-R2-M{index}" for index in range(1, 5)}
        assert all(row.get("round_label") == "Losers Round 2" for row in l2_r2_rows)
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in l2_r2_rows
        )
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in (payload.get("bracket_games") or [])
        )

        for _ in range(24):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        slot_winners = state.get("slot_winners") or {}
        eliminated = _two_team_slot_losers(slot_teams, slot_winners, "L2-R2-") | _two_team_slot_losers(
            slot_teams, slot_winners, "L2-R3-"
        )
        assert eliminated
        assert eliminated.isdisjoint(_later_losers_team_ids(slot_teams, min_round=4))
        two_team_l2_r3 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r3) == 4
        l2_r3_teams = [team_id for pair in two_team_l2_r3 for team_id in pair]
        assert len(l2_r3_teams) == len(set(l2_r3_teams))
        middle_one_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R1-")
        l2_r2_teams = {
            team_id
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R2-")
            for team_id in (pair or [])
            if team_id is not None
        }
        assert middle_one_losers
        assert middle_one_losers <= set(l2_r3_teams)
        middle_two_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R2-")
        assert middle_two_losers
        assert middle_two_losers <= l2_r2_teams
        two_team_l2_r4 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R4-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r4) == 2
        l2_r3_winners = {
            int(slot_winners[slot_key])
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-")
            and slot_key in slot_winners
            and pair
            and pair[0] is not None
            and pair[1] is not None
        }
        l2_r4_teams = [team_id for pair in two_team_l2_r4 for team_id in pair]
        assert set(l2_r4_teams) == l2_r3_winners
        middle_three_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R3-")
        assert middle_three_losers
        assert middle_three_losers.isdisjoint(set(l2_r4_teams))
        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        l2_r4_rows = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L2-R4-")
        ]
        assert {row.get("bracket_slot") for row in l2_r4_rows} == {"L2-R4-M1", "L2-R4-M2"}
        assert all(row.get("round_label") == "Losers Round 4" for row in l2_r4_rows)
        later_payload_teams = set()
        for row in payload.get("bracket_games") or []:
            slot_key = str(row.get("bracket_slot") or "")
            if not slot_key.startswith("L2-R"):
                continue
            round_number = int(slot_key.split("-")[1][1:])
            if round_number < 4:
                continue
            game = row.get("game") or {}
            for side in ("away_team", "home_team"):
                team = game.get(side) or {}
                if team.get("id") is not None:
                    later_payload_teams.add(int(team["id"]))
        assert eliminated.isdisjoint(later_payload_teams)
    finally:
        db.close()


def test_eliminated_losers_bracket_teams_do_not_reappear() -> None:
    """A team eliminated in Losers Round 2 or 3 cannot be seated again later.

    Gold Cup best-of-3 used to auto-advance leftover L2-R1 winners through
    unused L2-R3 tree slots, then seat those already-eliminated clubs in
    Losers Round 4.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(32)).all())
        assert len(teams) == 32
        tournament = create_tournament_from_payload(db, _gold_cup_payload(default_games=3))
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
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
        initialize_stage(db, stage.id)
        db.commit()

        for _ in range(80):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result
            state = (stage.config or {}).get("me_state") or {}
            slot_teams = state.get("slot_teams") or {}
            slot_winners = state.get("slot_winners") or {}
            eliminated = _two_team_slot_losers(slot_teams, slot_winners, "L2-R2-") | _two_team_slot_losers(
                slot_teams, slot_winners, "L2-R3-"
            )
            if eliminated:
                assert eliminated.isdisjoint(_later_losers_team_ids(slot_teams, min_round=4))

        db.refresh(stage)
        assert stage.status == "complete"
        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        slot_winners = state.get("slot_winners") or {}
        eliminated = _two_team_slot_losers(slot_teams, slot_winners, "L2-R2-") | _two_team_slot_losers(
            slot_teams, slot_winners, "L2-R3-"
        )
        assert len(_two_team_slot_losers(slot_teams, slot_winners, "L2-R2-")) == 4
        assert len(_two_team_slot_losers(slot_teams, slot_winners, "L2-R3-")) == 4
        assert eliminated.isdisjoint(_later_losers_team_ids(slot_teams, min_round=4))
        middle_one_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R1-")
        l2_r3_teams = {
            team_id
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-")
            for team_id in (pair or [])
            if team_id is not None
        }
        assert middle_one_losers
        assert middle_one_losers <= l2_r3_teams

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        l2_r3_rows = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L2-R3-")
        ]
        assert {row.get("bracket_slot") for row in l2_r3_rows} == {f"L2-R3-M{index}" for index in range(1, 5)}
        assert all(row.get("round_label") == "Losers Round 3" for row in l2_r3_rows)
        later_payload_teams = set()
        l2_r4_payload_slots = set()
        for row in payload.get("bracket_games") or []:
            slot_key = str(row.get("bracket_slot") or "")
            if not slot_key.startswith("L2-R"):
                continue
            round_number = int(slot_key.split("-")[1][1:])
            if round_number < 4:
                continue
            game = row.get("game") or {}
            assert game.get("away_team") and game.get("home_team")
            later_payload_teams.add(int(game["away_team"]["id"]))
            later_payload_teams.add(int(game["home_team"]["id"]))
            if round_number == 4:
                l2_r4_payload_slots.add(slot_key)
                assert row.get("round_label") == "Losers Round 4"
        assert eliminated.isdisjoint(later_payload_teams)
        assert l2_r4_payload_slots == {"L2-R4-M1", "L2-R4-M2"}
        two_team_l2_r4 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R4-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r4) == 2
        l2_r3_winners = {
            int(slot_winners[slot_key])
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-")
            and slot_key in slot_winners
            and pair
            and pair[0] is not None
            and pair[1] is not None
        }
        l2_r4_teams = [team_id for pair in two_team_l2_r4 for team_id in pair]
        assert len(l2_r4_teams) == len(set(l2_r4_teams)) == 4
        assert set(l2_r4_teams) == l2_r3_winners
        middle_three_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R3-")
        assert middle_three_losers
        assert middle_three_losers.isdisjoint(set(l2_r4_teams))
        middle_round_one = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L1-R1-")
        ]
        assert middle_round_one
        assert all(row.get("round_label") == "Middle Round 1" for row in middle_round_one)
        middle_one_payload_teams = [
            int(team["id"])
            for row in middle_round_one
            for team in ((row.get("game") or {}).get("away_team"), (row.get("game") or {}).get("home_team"))
            if team and team.get("id") is not None
        ]
        assert len(set(middle_one_payload_teams)) == 8
        middle_one_slot_teams = [
            team_id
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L1-R1-")
            for team_id in (pair or [])
            if team_id is not None
        ]
        assert len(middle_one_slot_teams) == len(set(middle_one_slot_teams)) == 8
        middle_round_two = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L1-R2-")
        ]
        assert middle_round_two
        assert all(row.get("round_label") == "Middle Round 2" for row in middle_round_two)
        middle_two_payload_teams = [
            int(team["id"])
            for row in middle_round_two
            for team in ((row.get("game") or {}).get("away_team"), (row.get("game") or {}).get("home_team"))
            if team and team.get("id") is not None
        ]
        assert len(set(middle_two_payload_teams)) == 8
        middle_two_slot_teams = [
            team_id
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L1-R2-")
            for team_id in (pair or [])
            if team_id is not None
        ]
        assert len(middle_two_slot_teams) == len(set(middle_two_slot_teams)) == 8
    finally:
        db.close()


def test_losers_round_four_consolidates_round_three_winners() -> None:
    """Losers Round 4 is the four Losers Round 3 winners, not a six-club dump.

    Compact later seating used to add Middle Round 3's two losers onto those
    four survivors, which drew three Losers Round 4 series.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(32)).all())
        assert len(teams) == 32
        tournament = create_tournament_from_payload(db, _gold_cup_payload(default_games=1))
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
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
        initialize_stage(db, stage.id)
        db.commit()

        for _ in range(40):
            db.refresh(stage)
            games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
            if any(str(game.bracket_slot or "").startswith("L2-R4-") for game in games):
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        slot_winners = state.get("slot_winners") or {}
        two_team_l2_r3 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r3) == 4
        l2_r3_winners = {
            int(slot_winners[slot_key])
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R3-")
            and slot_key in slot_winners
            and pair
            and pair[0] is not None
            and pair[1] is not None
        }
        assert len(l2_r3_winners) == 4
        two_team_l2_r4 = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R4-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_l2_r4) == 2
        l2_r4_teams = [team_id for pair in two_team_l2_r4 for team_id in pair]
        assert len(l2_r4_teams) == len(set(l2_r4_teams)) == 4
        assert set(l2_r4_teams) == l2_r3_winners
        middle_three_losers = _two_team_slot_losers(slot_teams, slot_winners, "L1-R3-")
        if middle_three_losers:
            assert middle_three_losers.isdisjoint(set(l2_r4_teams))

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        l2_r4_rows = [
            row
            for row in (payload.get("bracket_games") or [])
            if str(row.get("bracket_slot") or "").startswith("L2-R4-")
        ]
        assert {row.get("bracket_slot") for row in l2_r4_rows} == {"L2-R4-M1", "L2-R4-M2"}
        assert all(row.get("round_label") == "Losers Round 4" for row in l2_r4_rows)
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in l2_r4_rows
        )
        payload_l2_r4_teams = [
            int(team["id"])
            for row in l2_r4_rows
            for team in ((row.get("game") or {}).get("away_team"), (row.get("game") or {}).get("home_team"))
            if team and team.get("id") is not None
        ]
        assert len(payload_l2_r4_teams) == len(set(payload_l2_r4_teams)) == 4
        assert set(payload_l2_r4_teams) == l2_r3_winners
    finally:
        db.close()
