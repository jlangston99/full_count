"""SIM-305: slower historic BQ growth, true World Cup quarterfinal, commissioner knobs."""

from __future__ import annotations

from datetime import date

import pytest

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    eligible_level_from_facts,
    get_bq_growth,
    get_bq_ladder,
    ladder_field_rows,
    preset_growth,
    run_bq_auto_adjust,
    set_bq_growth_preset,
    update_bq_growth,
    update_bq_ladder,
)
from backend.models import WorldMeta
from backend.database import SessionLocal
from backend.models import (
    Game,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
)
from tests._custom_ladder_fixture import author_custom_ladder, canonical_custom_rows
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db


def _national(db, name: str) -> Team:
    team = Team(name=name, nick_name="", abbreviation=name[:3].upper(), country=name, city=name, league_id=None)
    db.add(team)
    db.flush()
    return team


def _cup(db, *, name: str = "World Cup", stages: int = 1) -> Tournament:
    tournament = Tournament(
        name=name,
        abbreviation="WC",
        type="international",
        team_source="national",
        season=2004,
        phase="intl_phase_i",
        prestige=10,
        status="complete",
        entry_config={"team_count": 8},
    )
    db.add(tournament)
    db.flush()
    return tournament


def _stage(db, tournament: Tournament, number: int, fmt: str) -> TournamentStage:
    stage = TournamentStage(
        tournament_id=tournament.id,
        stage_number=number,
        name=f"Stage {number}",
        format=fmt,
        status="complete",
    )
    db.add(stage)
    db.flush()
    return stage


def _bracket_game(db, stage: TournamentStage, *, round_number: int, slot: str, home: Team, away: Team, day: int) -> None:
    game = Game(
        season=2004,
        date=date(2004, 10, day),
        home_team_id=home.id,
        away_team_id=away.id,
        home_score=4,
        away_score=2,
        status="final",
        league_id=None,
        tournament_id=stage.tournament_id,
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            game_id=game.id,
            round_number=round_number,
            bracket_slot=slot,
            home_team_id=home.id,
            away_team_id=away.id,
        )
    )


def _qf_field(db, prefix: str) -> list[Team]:
    teams = []
    for index in range(8):
        name = f"{prefix}{index}"
        _nation(db, name=name, abbreviation=name[:3].upper())
        teams.append(_national(db, name))
    return teams


def test_default_presets_match_the_locked_knobs() -> None:
    slow = preset_growth("historic_slow")
    rapid = preset_growth("historic_rapid")
    modern = preset_growth("modern")
    assert (slow.max_climb, slow.neighbor_leak, slow.neighbor_sources, slow.leak_trigger, slow.leak_once) == (
        1.0,
        0.25,
        "land",
        "new_rung_gap2",
        True,
    )
    assert (rapid.max_climb, rapid.neighbor_leak, rapid.neighbor_sources, rapid.leak_trigger, rapid.leak_once) == (
        2.0,
        0.5,
        "land_and_league",
        "any_higher",
        False,
    )
    assert (modern.max_climb, modern.neighbor_leak, modern.neighbor_sources, modern.leak_trigger, modern.leak_once) == (
        1.0,
        0.1,
        "land",
        "new_rung_gap2",
        True,
    )

    _reset_db()
    with SessionLocal() as db:
        assert get_bq_growth(db).preset == "historic_slow"
        # SIM-488: legacy builtin rung maps are ignored, not required.
        assert get_bq_ladder(db) == {}
        stored = set_bq_growth_preset(db, "historic_rapid")
        assert stored.neighbor_leak == 0.5
        modern_saved = set_bq_growth_preset(db, "modern")
        assert modern_saved.neighbor_leak == 0.1
        custom = update_bq_growth(db, {"max_climb": 1.5})
        assert custom.preset == "custom"
        assert custom.max_climb == 1.5
        assert custom.neighbor_leak == 0.1


def test_cap_counts_partial_and_blocks_leak_on_a_full_climb() -> None:
    _reset_db()
    with SessionLocal() as db:
        climber = _nation(db, name="Climber", abbreviation="CLM", baseball_quality=1, bq_partial=0.5)
        league = _league(db, name="Climb League", region="Ocean", abbr="CLB")
        for index in range(8):
            _club(db, name=f"Climb {index}", country="Climber", league_id=league.id, abbr=f"C{index}")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(climber)
        row = next(item for item in summary["changed"] if item["name"] == "Climber")
        assert row["from_stored"] == pytest.approx(1.5)
        assert row["to_stored"] == pytest.approx(2.5)
        assert row["to_stored"] - row["from_stored"] == pytest.approx(1.0)
        assert row["contagion"] == 0
        assert climber.baseball_quality == 2
        assert float(climber.bq_partial) == pytest.approx(0.5)


def test_neighbor_leak_does_not_reapply_on_the_same_rung() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI", baseball_quality=1)
        _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=4)
        league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        _club(db, name="Port Club", country="Haiti", league_id=league.id, abbr="POR")
        db.commit()

        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        db.commit()
        db.refresh(haiti)
        assert preview["dry_run"] is True
        assert float(haiti.bq_partial or 0) == 0
        assert haiti.bq_leaked_rungs in (None, [])

        first = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial) == pytest.approx(0.25)
        assert haiti.bq_leaked_rungs == [1]
        assert next(row for row in first["changed"] if row["name"] == "Haiti")["contagion"] == pytest.approx(0.25)

        second = run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial) == pytest.approx(0.25)
        assert not any(row["name"] == "Haiti" for row in second["changed"])

        # Same rung would qualify again under the rapid trigger. Leak-once still blocks it.
        set_bq_growth_preset(db, "historic_rapid")
        update_bq_growth(db, {"leak_once": True})
        haiti.baseball_quality = 0
        haiti.bq_partial = 0
        db.commit()
        blocked = run_bq_auto_adjust(db, as_of_season=2007)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial or 0) == 0
        assert next(row for row in blocked["changed"] if row["name"] == "Haiti")["contagion"] == 0

        haiti.baseball_quality = 0
        haiti.bq_partial = 0
        haiti.bq_leaked_rungs = []
        update_bq_growth(db, {"leak_once": False})
        db.commit()
        again = run_bq_auto_adjust(db, as_of_season=2008)
        db.commit()
        db.refresh(haiti)
        assert float(haiti.bq_partial) == pytest.approx(0.5)
        assert next(row for row in again["changed"] if row["name"] == "Haiti")["contagion"] == pytest.approx(0.5)


def test_historic_slow_ignores_a_one_tier_neighbor_and_league_only_neighbors() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI", baseball_quality=1)
        _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=2)
        league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        _club(db, name="Port Club", country="Haiti", league_id=league.id, abbr="POR")
        db.commit()
        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        assert float(haiti.bq_partial or 0) == 0

        pangaea = _nation(db, name="Pangaea", abbreviation="PAN", baseball_quality=1)
        atlantis = _nation(db, name="Atlantis", abbreviation="ATL", baseball_quality=5)
        shared = _league(db, name="Shared", region="Ocean", abbr="SHR")
        _club(db, name="Pangaea Club", country="Pangaea", league_id=shared.id, abbr="PGC")
        _club(db, name="Atlantis Club", country="Atlantis", league_id=shared.id, abbr="ATC")
        db.commit()
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(pangaea)
        assert float(pangaea.bq_partial or 0) == 0

        set_bq_growth_preset(db, "historic_rapid")
        pangaea.baseball_quality = 0
        pangaea.bq_score = 0
        db.commit()
        run_bq_auto_adjust(db, as_of_season=2007)
        db.commit()
        db.refresh(pangaea)
        assert float(pangaea.bq_partial) == pytest.approx(0.5)


def test_changed_rung_mapping_changes_eligibility() -> None:
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(NationLadderFacts(club_count=1), rows=rows) == 1
    club_one = next(row for row in rows if row["id"] == "extra_clubs_1")
    assert eligible_level_from_facts(
        NationLadderFacts(club_count=1),
        rows=[{**row, "rung": 4} if row["id"] == club_one["id"] else row for row in rows],
    ) == 4
    assert eligible_level_from_facts(NationLadderFacts(world_cup_quarterfinal=True), rows=rows) == 3

    _reset_db()
    with SessionLocal() as db:
        nation = _nation(db, name="Mapped", abbreviation="MAP")
        league = _league(db, name="Mapped League", region="Ocean", abbr="MAP")
        _club(db, name="Mapped Club", country="Mapped", league_id=league.id, abbr="MPC")
        update_bq_ladder(db, {"extra_clubs_1": 4})
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Mapped"].eligible_level == 4
        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        row = next(item for item in summary["changed"] if item["name"] == "Mapped")
        assert row["eligible"] == 4
        assert nation.baseball_quality == 1


def test_final_stage_winners_quarterfinal_counts_and_earlier_stages_do_not() -> None:
    _reset_db()
    with SessionLocal() as db:
        early_teams = []
        for index in range(8):
            name = f"Pool{index}"
            _nation(db, name=name, abbreviation=f"P{index}")
            early_teams.append(_national(db, name))
        qf_teams = _qf_field(db, "Cup")
        r16_only = _national(db, "R16 Only")
        _nation(db, name="R16 Only", abbreviation="R16")
        finalist = qf_teams[0]

        cup = _cup(db)
        pool = _stage(db, cup, 1, "pool_play")
        _bracket_game(db, pool, round_number=1, slot="R1-M1", home=early_teams[0], away=early_teams[1], day=1)
        r32 = _stage(db, cup, 2, "single_elim")
        for index in range(4):
            _bracket_game(
                db,
                r32,
                round_number=1,
                slot=f"R1-M{index + 1}",
                home=early_teams[index * 2],
                away=early_teams[index * 2 + 1],
                day=2 + index,
            )
        _bracket_game(db, r32, round_number=2, slot="R2-M1", home=early_teams[0], away=early_teams[2], day=6)
        _bracket_game(db, r32, round_number=3, slot="R3-M1", home=early_teams[0], away=early_teams[4], day=7)

        final = _stage(db, cup, 3, "single_elim")
        _bracket_game(db, final, round_number=1, slot="R1-M1", home=r16_only, away=qf_teams[1], day=8)
        for index, (home, away) in enumerate(
            ((qf_teams[0], qf_teams[1]), (qf_teams[2], qf_teams[3]), (qf_teams[4], qf_teams[5]), (qf_teams[6], qf_teams[7]))
        ):
            # Round 2 is the quarterfinal when the winners tree runs four rounds.
            _bracket_game(
                db,
                final,
                round_number=2,
                slot=f"R2-M{index + 1}",
                home=home,
                away=away,
                day=9 + index,
            )
        _bracket_game(db, final, round_number=3, slot="R3-M1", home=qf_teams[0], away=qf_teams[2], day=14)
        _bracket_game(db, final, round_number=4, slot="R4-M1", home=finalist, away=qf_teams[2], day=15)

        loser_a = _national(db, "Loser A")
        loser_b = _national(db, "Loser B")
        _nation(db, name="Loser A", abbreviation="LSA")
        _nation(db, name="Loser B", abbreviation="LSB")
        _bracket_game(db, final, round_number=1, slot="L-R1-M1", home=loser_a, away=loser_b, day=16)
        _bracket_game(db, final, round_number=2, slot="L-R2-M1", home=loser_a, away=loser_b, day=17)
        _bracket_game(db, final, round_number=3, slot="L-R3-M1", home=loser_a, away=loser_b, day=18)
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Cup0"].facts.world_cup_quarterfinal is True
        assert snaps["R16 Only"].facts.world_cup_quarterfinal is False
        assert snaps["Pool0"].facts.world_cup_quarterfinal is False
        assert snaps["Loser A"].facts.world_cup_quarterfinal is False
        # SIM-474: Pool0 won four international games, so the commissioner's
        # game-win milestone is eligible at its own rung. Those games are
        # not a tournament title and must not satisfy place=1 event recipes.
        assert snaps["Pool0"].facts.intl_win_count == 4
        assert all(event.place != 1 for event in snaps["Pool0"].facts.events)
        assert snaps["Pool0"].eligible_level == 2


def test_event_title_does_not_read_as_an_international_game_win() -> None:
    """SIM-474: a tournament title is place=1, not an "international wins" fact."""
    _reset_db()
    with SessionLocal() as db:
        _nation(db, name="Champ", abbreviation="CHP")
        _nation(db, name="Runner", abbreviation="RUN")
        champ = _national(db, "Champ")
        runner = _national(db, "Runner")
        # Isolate the two recipes under test: rung 2 is one game win, while
        # rung 4 is an NT tournament title at prestige 8-9.
        author_custom_ladder(
            db,
            rows=[
                row
                for row in canonical_custom_rows()
                if row["id"] in {"extra_intl_win", "extra_prestige_8_9_win_nt"}
            ],
        )
        cup = _cup(db, name="Title Cup")
        cup.prestige = 9
        stage = _stage(db, cup, 1, "single_elim")
        db.add_all(
            [
                TournamentEntry(
                    tournament_id=cup.id,
                    stage_id=stage.id,
                    team_id=champ.id,
                    seed=1,
                    status="champion",
                ),
                TournamentEntry(
                    tournament_id=cup.id,
                    stage_id=stage.id,
                    team_id=runner.id,
                    seed=2,
                    status="eliminated",
                ),
            ]
        )
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        title = snaps["Champ"]
        assert any(event.place == 1 for event in title.facts.events)
        assert title.facts.intl_win_count == 0
        assert title.facts.intl_results == []
        # The canonical fixture has a game-win row at rung 2 and an NT
        # prestige-8/9 title row at rung 4. No game means no rung-2 credit.
        assert title.eligible_level == 4


def test_two_team_finals_series_does_not_grant_a_quarterfinal() -> None:
    _reset_db()
    with SessionLocal() as db:
        _nation(db, name="Alpha", abbreviation="ALP")
        _nation(db, name="Beta", abbreviation="BET")
        alpha = _national(db, "Alpha")
        beta = _national(db, "Beta")
        cup = _cup(db)
        stage = _stage(db, cup, 1, "single_elim")
        for round_number in (1, 2, 3):
            _bracket_game(
                db,
                stage,
                round_number=round_number,
                slot=f"R{round_number}",
                home=alpha,
                away=beta,
                day=round_number,
            )
            _bracket_game(
                db,
                stage,
                round_number=round_number,
                slot=f"R{round_number}-M1",
                home=alpha,
                away=beta,
                day=round_number + 3,
            )
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Alpha"].facts.world_cup_quarterfinal is False
        assert snaps["Beta"].facts.world_cup_quarterfinal is False


def test_mapped_world_cup_quarterfinal_uses_the_commissioner_rung() -> None:
    _reset_db()
    with SessionLocal() as db:
        teams = _qf_field(db, "Map")
        cup = _cup(db)
        stage = _stage(db, cup, 1, "single_elim")
        pairs = ((0, 1), (2, 3), (4, 5), (6, 7))
        for index, (left, right) in enumerate(pairs):
            _bracket_game(
                db,
                stage,
                round_number=1,
                slot=f"W-R1-M{index + 1}",
                home=teams[left],
                away=teams[right],
                day=index + 1,
            )
        _bracket_game(db, stage, round_number=2, slot="W-R2-M1", home=teams[0], away=teams[2], day=5)
        _bracket_game(db, stage, round_number=3, slot="W-R3-M1", home=teams[0], away=teams[4], day=6)
        update_bq_ladder(db, {"extra_world_cup_quarterfinal": 5})
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Map0"].facts.world_cup_quarterfinal is True
        assert snaps["Map0"].eligible_level == 5
        raw_ladder = db.get(WorldMeta, 1).bq_ladder
        assert (
            eligible_level_from_facts(
                NationLadderFacts(world_cup_quarterfinal=True),
                raw_ladder if isinstance(raw_ladder, dict) else None,
            )
            == 5
        )


def test_milestone_checkbox_turns_a_row_off_and_added_rows_count() -> None:
    fixture_rows = canonical_custom_rows()
    turned_off = [
        {**row, "enabled": False} if row["id"] == "extra_world_cup_quarterfinal" else row
        for row in fixture_rows
    ]
    assert eligible_level_from_facts(NationLadderFacts(world_cup_quarterfinal=True), turned_off) == 0
    assert eligible_level_from_facts(NationLadderFacts(club_count=1), turned_off) == 1

    _reset_db()
    with SessionLocal() as db:
        nation = _nation(db, name="Four", abbreviation="FOR")
        league = _league(db, name="Elsewhere", region="Ocean", abbr="ELS")
        for index in range(4):
            _club(db, name=f"Four {index}", country="Four", league_id=league.id, abbr=f"F{index}")
        update_bq_ladder(db, {"extra_clubs_1": {"enabled": False}, "extra_clubs_2": {"enabled": False}})
        # SIM-414: same kind+params as another custom row is allowed.
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 8, "rung": 3}})
        with pytest.raises(ValueError, match="That milestone is not on the ladder"):
            update_bq_ladder(db, {"remove": "clubs_8"})
        added = update_bq_ladder(
            db,
            {"add": {"kind": "clubs", "threshold": 4, "rung": 5}},
        )
        assert added == {}
        meta = db.get(WorldMeta, 1)
        rows = ladder_field_rows(meta.bq_ladder)
        extras = [row for row in rows if row["builtin"] is False]
        assert {row["label"] for row in extras} >= {"8 clubs", "4 clubs"}
        extra = next(row for row in extras if row["label"] == "4 clubs")
        assert extra["enabled"] is True
        assert next(row["enabled"] for row in rows if row["key"] == "extra_clubs_1") is False
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Four"].eligible_level == 5
        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        assert preview["dry_run"] is True
        assert next(row for row in preview["changed"] if row["name"] == "Four")["eligible"] == 5

        update_bq_ladder(db, {"add": {"kind": "elo", "threshold": 1750, "rung": 6}})
        meta = db.get(WorldMeta, 1)
        elo_rows = ladder_field_rows(meta.bq_ladder)
        assert (
            eligible_level_from_facts(
                NationLadderFacts(nt_elo=1750, nt_elo_games=8, nt_elo_level=2),
                elo_rows,
            )
            == 6
        )
        assert (
            eligible_level_from_facts(
                NationLadderFacts(nt_elo=1750, nt_elo_games=0, nt_elo_level=0),
                elo_rows,
            )
            == 0
        )
        update_bq_ladder(db, {extra["key"]: {"enabled": False}})
        meta = db.get(WorldMeta, 1)
        quiet = ladder_field_rows(meta.bq_ladder)
        assert eligible_level_from_facts(NationLadderFacts(club_count=4), quiet) == 0
