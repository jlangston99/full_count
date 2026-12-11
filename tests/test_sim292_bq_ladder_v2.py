"""SIM-292: regional BQ contagion, richer milestones, historic vs modern spread."""

from __future__ import annotations

import csv
from datetime import date

import pytest
from sqlalchemy import select, text

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    elo_ladder_level,
    eligible_level_from_facts,
    format_stored_bq,
    get_bq_spread_mode,
    project_stored_bq,
    run_bq_auto_adjust,
    set_bq_spread_mode,
)
from backend.database import SessionLocal, engine, init_db
from backend.land_borders import border_names_in_graph, land_neighbor_names
from backend.models import (
    Base,
    Game,
    League,
    Nation,
    NationRating,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    WorldMeta,
)
from tests._custom_ladder_fixture import author_custom_ladder, canonical_custom_rows


def test_border_names_match_nation_csv_and_islands_stay_isolated() -> None:
    with open("data/csv/nations.csv", encoding="utf-8", newline="") as handle:
        known = {row["name"] for row in csv.DictReader(handle)}
    missing = sorted(name for name in border_names_in_graph() if name not in known)
    assert missing == []
    assert land_neighbor_names("Japan") == frozenset()
    assert land_neighbor_names("Haiti") == frozenset({"Dominican Republic"})
    assert "Haiti" in land_neighbor_names("Dominican Republic")
    assert "Canada" in land_neighbor_names("USA")
    assert "Canada" in land_neighbor_names("United States")
    assert "France" not in land_neighbor_names("England")


def test_new_milestone_rungs_and_elo_bands() -> None:
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(NationLadderFacts(), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(intl_win_count=1), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(world_cup_quarterfinal=True), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(has_domestic_league=True), rows=rows) == 4
    assert eligible_level_from_facts(NationLadderFacts(nt_elo_level=4), rows=rows) == 4
    assert eligible_level_from_facts(NationLadderFacts(nt_elo_level=6), rows=rows) == 6
    assert elo_ladder_level(1500, 0) == 0
    assert elo_ladder_level(1599, 12) == 0
    assert elo_ladder_level(1600, 1) == 1
    assert elo_ladder_level(1800, 4) == 3
    assert elo_ladder_level(2100, 20) == 6


def test_project_stored_bq_keeps_contagion_inside_yearly_cap() -> None:
    # Historic rapid cap 2 leaves room for leak after a one-rung milestone.
    assert project_stored_bq(0, 0, 1, 0.5, max_climb=2)[:2] == (1, 0.5)
    assert project_stored_bq(0, 0, 1, 0.25, max_climb=2)[:2] == (1, 0.25)
    # Historic slow cap 1: a full rung of climb leaves no room for leak.
    assert project_stored_bq(0, 0, 1, 0.25)[:2] == (1, 0.0)
    # Eligible 6 from 0 with cap 2 uses the whole cap. Leak does not ride on top.
    new_int, new_partial, milestone_gain, applied = project_stored_bq(0, 0, 6, 0.5, max_climb=2)
    assert (new_int, new_partial, milestone_gain, applied) == (2, 0.0, 2.0, 0.0)
    # Banked partial counts toward the cap, so 1.5 cannot jump to 3.5.
    capped = project_stored_bq(1, 0.5, 6, 0.25, max_climb=1)
    assert capped == (2, 0.5, 1.0, 0.0)
    assert format_stored_bq(1, 0.5) == "1.5"
    assert format_stored_bq(1, 0.25) == "1.25"
    assert format_stored_bq(2, 0) == "2"


def _reset_db(*, author_ladder: bool = True) -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()
    if author_ladder:
        from tests._custom_ladder_fixture import author_custom_ladder

        with SessionLocal() as db:
            author_custom_ladder(db)


def _club(db, *, name: str, country: str, league_id: int, abbr: str) -> Team:
    team = Team(
        name=name,
        nick_name="Club",
        abbreviation=abbr,
        league_id=league_id,
        country=country,
        city="City",
    )
    db.add(team)
    db.flush()
    return team


def _league(db, *, name: str, region: str, abbr: str) -> League:
    league = League(name=name, abbreviation=abbr, region=region, type="Club", level="Top", prestige=5)
    db.add(league)
    db.flush()
    return league


def _nation(db, **kwargs) -> Nation:
    payload = {"population": 1_000_000, "ai_update_bq": True, "baseball_quality": 0}
    payload.update(kwargs)
    nation = Nation(**payload)
    db.add(nation)
    db.flush()
    return nation


def test_contagion_lifts_poor_neighbor_and_skips_islands_and_empty_ledgers() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI")
        dr = _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=4)
        japan = _nation(db, name="Japan", abbreviation="JPN")
        canada = _nation(db, name="Canada", abbreviation="CAN", baseball_quality=5)
        quiet = _nation(db, name="Honduras", abbreviation="HON")
        elite = _nation(db, name="Nicaragua", abbreviation="NCA", baseball_quality=5)
        haiti_league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        japan_league = _league(db, name="Japanese League", region="Pacific", abbr="JPL")
        _club(db, name="Port Club", country="Haiti", league_id=haiti_league.id, abbr="POR")
        _club(db, name="Tokyo Club", country="Japan", league_id=japan_league.id, abbr="TOK")
        set_bq_spread_mode(db, "historic_rapid")
        db.commit()

        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 0
        assert float(haiti.bq_partial or 0) == 0
        assert preview["dry_run"] is True
        assert preview["spread_label"] == "Historic (rapid)"

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        db.refresh(japan)
        db.refresh(quiet)
        db.refresh(dr)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial) == 0.5
        japan_row = next(row for row in summary["changed"] if row["name"] == "Japan")
        assert japan.baseball_quality == 1
        assert float(japan.bq_partial or 0) == 0
        assert "neighbor" not in {reason["key"] for reason in japan_row["reasons"]}
        assert quiet.baseball_quality == 0
        assert not any(row["name"] == "Honduras" for row in summary["changed"])
        assert dr.baseball_quality == 4
        assert elite.baseball_quality == 5
        haiti_row = next(row for row in summary["changed"] if row["name"] == "Haiti")
        assert haiti_row["from_label"] == "0"
        assert haiti_row["to_label"] == "1.5"
        assert {reason["key"] for reason in haiti_row["reasons"]} >= {"clubs", "neighbor"}
        groups = {group["label"] for group in summary["bq_groups"]}
        assert "Clubs" in groups
        assert "Neighbor contagion" in groups

        # Caught up to the milestone: no further neighbor drip the next offseason.
        again = run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial) == 0.5
        assert not any(row["name"] == "Haiti" for row in again["changed"])
        assert canada.baseball_quality == 5


def test_same_club_league_neighbor_and_cap_blocks_extra_half() -> None:
    _reset_db()
    with SessionLocal() as db:
        poor = _nation(db, name="Pangaea", abbreviation="PAN")
        rich = _nation(db, name="Atlantis", abbreviation="ATL", baseball_quality=5)
        league = _league(db, name="Shared", region="Ocean", abbr="SHR")
        for index in range(8):
            _club(db, name=f"Pangaea {index}", country="Pangaea", league_id=league.id, abbr=f"P{index}")
        _club(db, name="Atlantis Club", country="Atlantis", league_id=league.id, abbr="ATC")
        set_bq_spread_mode(db, "historic_rapid")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(poor)
        # Eight clubs → eligible 3, from 0 is capped at +2. The half-tier does not fit.
        assert poor.baseball_quality == 2
        assert float(poor.bq_partial or 0) == 0
        row = next(item for item in summary["changed"] if item["name"] == "Pangaea")
        assert row["contagion"] == 0
        assert "neighbor" not in {reason["key"] for reason in row["reasons"]}
        assert rich.baseball_quality == 5


def test_modern_spread_is_slower_than_historic() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI", baseball_quality=1)
        _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=4)
        league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        _club(db, name="Port Club", country="Haiti", league_id=league.id, abbr="POR")
        meta = db.get(WorldMeta, 1)
        assert meta is not None
        meta.bq_spread_mode = "modern"
        db.commit()

        assert get_bq_spread_mode(db) == "modern"
        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        assert summary["spread_label"] == "Modern already-split"
        assert summary["contagion_step"] == 0.1
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial) == pytest.approx(0.1)
        assert next(row for row in summary["changed"] if row["name"] == "Haiti")["to_label"] == "1.1"


def test_sticky_manual_bq_is_not_overwritten() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI", baseball_quality=1, ai_update_bq=False)
        _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=5)
        league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        _club(db, name="Port Club", country="Haiti", league_id=league.id, abbr="POR")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 1
        assert float(haiti.bq_partial or 0) == 0
        assert not any(row["name"] == "Haiti" for row in summary["changed"])


def test_report_groups_new_milestone_kinds() -> None:
    _reset_db()
    with SessionLocal() as db:
        champ = _nation(db, name="Alpha Cup", abbreviation="ACP")
        other = _nation(db, name="Beta Cup", abbreviation="BCP")
        quartz = _nation(db, name="Quartz", abbreviation="QRZ")
        rival = _nation(db, name="Rivals", abbreviation="RIV")
        founder = _nation(db, name="Founders", abbreviation="FND")
        elo_nation = _nation(db, name="Elo Land", abbreviation="ELO")
        db.flush()
        champ_nt = Team(name="Alpha Cup", nick_name="", abbreviation="ACP", country="Alpha Cup", city="A")
        other_nt = Team(name="Beta Cup", nick_name="", abbreviation="BCP", country="Beta Cup", city="B")
        quartz_nt = Team(name="Quartz", nick_name="", abbreviation="QRZ", country="Quartz", city="Q")
        rival_nt = Team(name="Rivals", nick_name="", abbreviation="RIV", country="Rivals", city="R")
        db.add_all([champ_nt, other_nt, quartz_nt, rival_nt])
        db.flush()

        regional = Tournament(
            name="Regional Cup",
            abbreviation="REG",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=5,
            status="complete",
            entry_config={"team_count": 2},
        )
        db.add(regional)
        db.flush()
        regional_stage = TournamentStage(
            tournament_id=regional.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
        )
        db.add(regional_stage)
        db.flush()
        db.add_all(
            [
                TournamentEntry(
                    tournament_id=regional.id,
                    stage_id=regional_stage.id,
                    team_id=champ_nt.id,
                    seed=1,
                    status="champion",
                ),
                TournamentEntry(
                    tournament_id=regional.id,
                    stage_id=regional_stage.id,
                    team_id=other_nt.id,
                    seed=2,
                    status="eliminated",
                ),
            ]
        )

        world_cup = Tournament(
            name="World Cup",
            abbreviation="WC",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=5,
            status="complete",
            entry_config={"team_count": 4},
        )
        db.add(world_cup)
        db.flush()
        cup_stage = TournamentStage(
            tournament_id=world_cup.id,
            stage_number=1,
            name="Knockout",
            format="single_elim",
            status="complete",
        )
        db.add(cup_stage)
        db.flush()
        db.add_all(
            [
                TournamentEntry(
                    tournament_id=world_cup.id,
                    stage_id=cup_stage.id,
                    team_id=rival_nt.id,
                    seed=1,
                    status="champion",
                ),
                TournamentEntry(
                    tournament_id=world_cup.id,
                    stage_id=cup_stage.id,
                    team_id=quartz_nt.id,
                    seed=2,
                    status="eliminated",
                ),
            ]
        )
        db.add(
            Game(
                season=2004,
                date=date(2004, 9, 1),
                home_team_id=champ_nt.id,
                away_team_id=other_nt.id,
                home_score=5,
                away_score=2,
                status="final",
                league_id=None,
                tournament_id=regional.id,
                game_type="tournament",
            )
        )
        db.flush()
        db.add(
            TournamentGame(
                stage_id=regional_stage.id,
                game_id=db.scalar(
                    select(Game.id).where(
                        Game.tournament_id == regional.id,
                        Game.home_team_id == champ_nt.id,
                    )
                ),
                round_number=1,
                bracket_slot="R1-M1",
                home_team_id=champ_nt.id,
                away_team_id=other_nt.id,
            )
        )
        for round_number, home, away in (
            (1, quartz_nt, rival_nt),
            (2, rival_nt, quartz_nt),
            (3, rival_nt, quartz_nt),
        ):
            game = Game(
                season=2004,
                date=date(2004, 10, round_number),
                home_team_id=home.id,
                away_team_id=away.id,
                home_score=1 if home is quartz_nt else 4,
                away_score=4 if home is quartz_nt else 1,
                status="final",
                league_id=None,
                tournament_id=world_cup.id,
                game_type="tournament",
            )
            db.add(game)
            db.flush()
            db.add(
                TournamentGame(
                    stage_id=cup_stage.id,
                    game_id=game.id,
                    round_number=round_number,
                    bracket_slot=f"R{round_number}",
                    home_team_id=home.id,
                    away_team_id=away.id,
                )
            )

        founded = _league(db, name="Founders Premier", region="Founders", abbr="FPR")
        _club(db, name="Founders Club", country="Founders", league_id=founded.id, abbr="FDC")
        db.add(NationRating(nation_id=elo_nation.id, rating=1850, games_played=12, legacy_points=0))
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Alpha Cup"].facts.intl_win_count == 1
        assert snaps["Alpha Cup"].eligible_level == 2
        # A two-team series with three round numbers is not a winners-tree quarterfinal.
        assert snaps["Quartz"].facts.world_cup_quarterfinal is False
        assert snaps["Founders"].facts.has_domestic_league is True
        assert snaps["Elo Land"].facts.nt_elo_level == 3

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        labels = {group["label"] for group in summary["bq_groups"]}
        assert "International wins" in labels
        assert "World Cup quarterfinals" not in labels
        assert "Professional league founding" in labels
        assert "National-team Elo" in labels
        db.commit()
        db.refresh(quartz)
        db.refresh(elo_nation)
        db.refresh(founder)
        db.refresh(champ)
        assert champ.baseball_quality == 1
        assert founder.baseball_quality == 1
        assert quartz.baseball_quality == 0
        assert elo_nation.baseball_quality == 1


def test_spread_mode_rejects_unknown_values() -> None:
    _reset_db()
    with SessionLocal() as db:
        assert get_bq_spread_mode(db) == "historic_slow"
        assert set_bq_spread_mode(db, "modern") == "modern"
        assert set_bq_spread_mode(db, "Historic spread") == "historic_slow"
        assert set_bq_spread_mode(db, "historic_rapid") == "historic_rapid"
        with pytest.raises(ValueError):
            set_bq_spread_mode(db, "auto")
