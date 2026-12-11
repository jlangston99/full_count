"""SIM-269: BQ auto-adjust milestone ladder (max +2 per offseason)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import text

from backend.bq_auto_adjust import (
    NationLadderFacts,
    apply_level_delta,
    eligible_level_from_facts,
    run_bq_auto_adjust,
)
from backend.database import SessionLocal, engine, init_db
from backend.models import (
    Base,
    Game,
    League,
    Nation,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
)
from backend.nation_quality import effective_quality, max_pot_for_nation, max_pot_for_quality
from backend.seed import _nation_from_profile
from backend.bq_recipes import params_for_add, recipe_met
from tests._custom_ladder_fixture import author_custom_ladder, canonical_custom_rows


class _Profile:
    name = "Testland"
    abbreviation = "TST"
    continent = "Europe"
    region_code = "EUR"
    baseball_quality = 5  # must be ignored by seed helper
    population = 1_000_000
    primary_etid = None
    ethnicity_weights = []


class _Generator:
    ethnicity_names: dict = {}


def test_seed_forces_stored_quality_zero() -> None:
    nation = _nation_from_profile(_Generator(), _Profile())
    assert nation.baseball_quality == 0
    assert nation.ai_update_bq is True


def test_apply_level_delta_max_plus_two_no_drop() -> None:
    assert apply_level_delta(0, 2) == 2
    assert apply_level_delta(0, 1) == 1
    assert apply_level_delta(0, 3) == 2
    assert apply_level_delta(0, 6) == 2
    assert apply_level_delta(2, 4) == 4
    assert apply_level_delta(2, 5) == 4
    assert apply_level_delta(3, 5) == 5
    assert apply_level_delta(4, 6) == 6
    assert apply_level_delta(5, 6) == 6
    # Never auto-drop
    assert apply_level_delta(4, 2) == 4
    assert apply_level_delta(3, 0) == 3
    assert apply_level_delta(3, 3) == 3


def test_compound_bq_recipe_any_and_n_of_m() -> None:
    facts = NationLadderFacts(club_count=4, has_domestic_league=True)

    clubs = {"kind": "clubs", "params": {"count": 4}}
    league = {"kind": "found_league", "params": {"min_clubs": 4, "prestige_min": 1}}
    elo = {"kind": "elo", "params": {"rating": 1800}}

    any_params = {"conditions": [clubs, league, elo], "operator": "any", "required": 1}
    assert recipe_met(facts, "compound", any_params)
    n_of_params = {"conditions": [clubs, league, elo], "operator": "n_of", "required": 3}
    assert not recipe_met(facts, "compound", n_of_params)
    n_of_met = {
        "conditions": [
            {"kind": "clubs", "params": {"count": 4}},
            {"kind": "clubs", "params": {"count": 1}},
            {"kind": "elo", "params": {"rating": 1400}},
        ],
        "operator": "n_of",
        "required": 3,
    }
    facts.nt_elo = 1500
    facts.nt_elo_games = 10
    assert recipe_met(facts, "compound", n_of_met)

    kind, params, label = params_for_add({
        "kind": "compound",
        "operator": "n_of",
        "required": 3,
        "conditions": [clubs, league, elo],
    })
    assert kind == "compound"
    assert params["required"] == 3
    assert "of 3" in label


def test_eligible_ladder_club_and_domestic() -> None:
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(NationLadderFacts(), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(club_count=1), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(club_count=2), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(club_count=7), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(club_count=8), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(has_domestic_league=True), rows=rows) == 4


def test_eligible_ladder_tournament_results() -> None:
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(NationLadderFacts(top4_large_field=True), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(win_large_field=True), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(top4_prestige_8_9=True), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(win_prestige_8_9=True), rows=rows) == 4
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_top4_count=2), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_top4_count=3), rows=rows) == 5
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_win_count=1), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_win_count=2), rows=rows) == 6
    # Higher rung wins without requiring lower ones
    assert (
        eligible_level_from_facts(
            NationLadderFacts(prestige_10_win_count=2, club_count=0),
            rows=rows,
        )
        == 6
    )


def test_max_pot_still_uses_effective_quality() -> None:
    """BQ≥1: continuous pot from the live blend (may differ from rounded tier pot)."""
    stored = 2
    from backend.nation_quality import continuous_blend_for_nation, continuous_max_pot_from_blend

    blend = continuous_blend_for_nation(
        stored_quality=stored,
        population=1_000_000_000,
        neighbor_stored_qualities=[],
    )
    assert max_pot_for_nation(stored_quality=stored, population=1_000_000_000) == continuous_max_pot_from_blend(
        blend
    )
    # Rounded tier path remains available for labels; creation uses continuous.
    eff = effective_quality(stored_quality=stored, population=1_000_000_000, neighbor_stored_qualities=[])
    assert max_pot_for_quality(eff) == 20 + 10 * eff


def _reset_db() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()
    # SIM-488: premade pack removed; seed its semantics as commissioner rows.
    with SessionLocal() as db:
        author_custom_ladder(db)


def _add_club(db, *, name: str, country: str, league_id: int, abbr: str) -> Team:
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


def _add_national(db, *, country: str, abbr: str) -> Team:
    team = Team(
        name=country,
        nick_name="",
        abbreviation=abbr,
        league_id=None,
        country=country,
        city="Capital",
    )
    db.add(team)
    db.flush()
    return team


def _add_final_game(
    db,
    *,
    stage: TournamentStage,
    season: int,
    round_number: int,
    home: Team,
    away: Team,
    home_score: int,
    away_score: int,
) -> None:
    game = Game(
        season=season,
        date=date(season, 10, min(round_number, 28)),
        home_team_id=home.id,
        away_team_id=away.id,
        home_score=home_score,
        away_score=away_score,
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
            bracket_slot=f"R{round_number}-{min(home.id, away.id)}-{max(home.id, away.id)}",
            home_team_id=home.id,
            away_team_id=away.id,
        )
    )


def _make_tournament(
    db,
    *,
    name: str,
    season: int,
    prestige: int,
    teams: list[Team],
    champion: Team,
    runner_up: Team | None = None,
    third: Team | None = None,
    fourth: Team | None = None,
    team_count_override: int | None = None,
) -> Tournament:
    field = team_count_override if team_count_override is not None else len(teams)
    tournament = Tournament(
        name=name,
        abbreviation=name[:3].upper(),
        type="international",
        team_source="national",
        season=season,
        phase="intl_phase_i",
        prestige=prestige,
        status="complete",
        entry_config={"team_count": field},
    )
    db.add(tournament)
    db.flush()
    stage = TournamentStage(
        tournament_id=tournament.id,
        stage_number=1,
        name="Final",
        format="single_elim",
        status="complete",
        config={"team_count": field},
    )
    db.add(stage)
    db.flush()
    for seed, team in enumerate(teams, start=1):
        status = "champion" if team.id == champion.id else "eliminated"
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status=status,
            )
        )
    if runner_up is not None and third is not None and fourth is not None:
        _add_final_game(
            db,
            stage=stage,
            season=season,
            round_number=1,
            home=champion,
            away=fourth,
            home_score=5,
            away_score=1,
        )
        _add_final_game(
            db,
            stage=stage,
            season=season,
            round_number=1,
            home=runner_up,
            away=third,
            home_score=4,
            away_score=2,
        )
        _add_final_game(
            db,
            stage=stage,
            season=season,
            round_number=2,
            home=champion,
            away=runner_up,
            home_score=3,
            away_score=2,
        )
    elif runner_up is not None:
        _add_final_game(
            db,
            stage=stage,
            season=season,
            round_number=1,
            home=champion,
            away=runner_up,
            home_score=3,
            away_score=1,
        )
    return tournament


def test_run_one_club_reaches_one_sticky_unchanged() -> None:
    _reset_db()
    with SessionLocal() as db:
        alpha = Nation(name="Alpha", abbreviation="ALP", baseball_quality=0, ai_update_bq=True, population=1)
        sticky = Nation(name="Sticky", abbreviation="STK", baseball_quality=4, ai_update_bq=False, population=1)
        db.add_all([alpha, sticky])
        db.flush()
        league = League(
            name="Mixed",
            abbreviation="MIX",
            region="Pacific",
            type="Club",
            level="1",
            prestige=5,
        )
        db.add(league)
        db.flush()
        _add_club(db, name="Alpha Club", country="Alpha", league_id=league.id, abbr="AC")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(alpha)
        db.refresh(sticky)
        assert alpha.baseball_quality == 1
        assert sticky.baseball_quality == 4
        assert summary["max_delta"] == 1


def test_run_two_clubs_from_zero_lands_at_two() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = Nation(name="Beta", abbreviation="BET", baseball_quality=0, ai_update_bq=True, population=1)
        db.add(nation)
        db.flush()
        league = League(
            name="Mixed",
            abbreviation="MIX",
            region="Pacific",
            type="Club",
            level="1",
            prestige=5,
        )
        db.add(league)
        db.flush()
        _add_club(db, name="Beta 1", country="Beta", league_id=league.id, abbr="B1")
        _add_club(db, name="Beta 2", country="Beta", league_id=league.id, abbr="B2")
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 1
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 2


def test_run_eight_clubs_eligible_three_climbs_plus_two() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = Nation(name="Gamma", abbreviation="GAM", baseball_quality=0, ai_update_bq=True, population=1)
        db.add(nation)
        db.flush()
        league = League(
            name="Mixed",
            abbreviation="MIX",
            region="Pacific",
            type="Club",
            level="1",
            prestige=5,
        )
        db.add(league)
        db.flush()
        for i in range(8):
            _add_club(db, name=f"Gamma {i}", country="Gamma", league_id=league.id, abbr=f"G{i}")
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        # Eligible 3, from 0, historic cap +1 → 1, then one rung per year.
        assert nation.baseball_quality == 1
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 2
        run_bq_auto_adjust(db, as_of_season=2007)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 3


def test_run_domestic_league_eligible_four() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = Nation(name="Delta", abbreviation="DEL", baseball_quality=2, ai_update_bq=True, population=1)
        db.add(nation)
        db.flush()
        domestic = League(
            name="Delta Premier",
            abbreviation="DP",
            region="Delta",
            type="Club",
            level="1",
            prestige=6,
        )
        db.add(domestic)
        db.flush()
        _add_club(db, name="Delta FC", country="Delta", league_id=domestic.id, abbr="DFC")
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        # Eligible 4, from 2, historic cap +1 → 3, then 4.
        assert nation.baseball_quality == 3
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 4


def test_run_large_field_top4_and_win() -> None:
    _reset_db()
    with SessionLocal() as db:
        top4_nation = Nation(name="Echo", abbreviation="ECH", baseball_quality=0, ai_update_bq=True, population=1)
        win_nation = Nation(name="Foxtrot", abbreviation="FOX", baseball_quality=0, ai_update_bq=True, population=1)
        filler_names = [f"Fill{i}" for i in range(6)]
        fillers = [
            Nation(name=name, abbreviation=name[:3].upper(), baseball_quality=0, ai_update_bq=True, population=1)
            for name in filler_names
        ]
        db.add_all([top4_nation, win_nation, *fillers])
        db.flush()

        echo_nt = _add_national(db, country="Echo", abbr="ECH")
        fox_nt = _add_national(db, country="Foxtrot", abbr="FOX")
        filler_nts = [_add_national(db, country=name, abbr=name[:3].upper()) for name in filler_names]
        field = [fox_nt, echo_nt, *filler_nts]
        assert len(field) == 8

        _make_tournament(
            db,
            name="Big Cup",
            season=2004,
            prestige=5,
            teams=field,
            champion=fox_nt,
            runner_up=echo_nt,
            third=filler_nts[0],
            fourth=filler_nts[1],
        )
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(top4_nation)
        db.refresh(win_nation)
        assert top4_nation.baseball_quality == 1
        assert win_nation.baseball_quality == 1
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(win_nation)
        assert win_nation.baseball_quality == 2


def test_run_prestige_8_9_top4_and_win() -> None:
    _reset_db()
    with SessionLocal() as db:
        top4 = Nation(name="Hotel", abbreviation="HOT", baseball_quality=1, ai_update_bq=True, population=1)
        winner = Nation(name="India", abbreviation="IND", baseball_quality=2, ai_update_bq=True, population=1)
        other_a = Nation(name="Juliet", abbreviation="JUL", baseball_quality=0, ai_update_bq=True, population=1)
        other_b = Nation(name="Kilo", abbreviation="KIL", baseball_quality=0, ai_update_bq=True, population=1)
        db.add_all([top4, winner, other_a, other_b])
        db.flush()
        hotel_nt = _add_national(db, country="Hotel", abbr="HOT")
        india_nt = _add_national(db, country="India", abbr="IND")
        juliet_nt = _add_national(db, country="Juliet", abbr="JUL")
        kilo_nt = _add_national(db, country="Kilo", abbr="KIL")

        _make_tournament(
            db,
            name="Prestige Nine",
            season=2004,
            prestige=9,
            teams=[india_nt, hotel_nt, juliet_nt, kilo_nt],
            champion=india_nt,
            runner_up=hotel_nt,
            third=juliet_nt,
            fourth=kilo_nt,
            team_count_override=4,
        )
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(top4)
        db.refresh(winner)
        # Eligible 3 from top4 prestige 8/9; from 1, cap +1 → 2, then 3.
        assert top4.baseball_quality == 2
        # Eligible 4 from win prestige 8/9; from 2, cap +1 → 3, then 4.
        assert winner.baseball_quality == 3
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(top4)
        db.refresh(winner)
        assert top4.baseball_quality == 3
        assert winner.baseball_quality == 4


def test_run_prestige_10_thrice_top4_and_twice_win() -> None:
    _reset_db()
    with SessionLocal() as db:
        climber = Nation(name="Lima", abbreviation="LIM", baseball_quality=0, ai_update_bq=True, population=1)
        other = Nation(name="Mike", abbreviation="MIK", baseball_quality=0, ai_update_bq=True, population=1)
        db.add_all([climber, other])
        db.flush()
        lima = _add_national(db, country="Lima", abbr="LIM")
        mike = _add_national(db, country="Mike", abbr="MIK")

        # Three prestige-10 top-4s via runner-up (not wins) → eligible 5
        for season in (2001, 2002, 2003):
            _make_tournament(
                db,
                name="World Classic",
                season=season,
                prestige=10,
                teams=[mike, lima],
                champion=mike,
                runner_up=lima,
            )
        db.commit()

        run_bq_auto_adjust(db, as_of_season=2004)
        db.commit()
        db.refresh(climber)
        # Eligible 5, from 0, historic cap +1 each offseason.
        assert climber.baseball_quality == 1
        run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(climber)
        assert climber.baseball_quality == 2
        run_bq_auto_adjust(db, as_of_season=2006)
        db.commit()
        db.refresh(climber)
        assert climber.baseball_quality == 3
        run_bq_auto_adjust(db, as_of_season=2007)
        db.commit()
        db.refresh(climber)
        assert climber.baseball_quality == 4
        run_bq_auto_adjust(db, as_of_season=2008)
        db.commit()
        db.refresh(climber)
        assert climber.baseball_quality == 5

        # Two prestige-10 titles → eligible 6; climb from 5 → 6
        _make_tournament(
            db,
            name="Olympics",
            season=2005,
            prestige=10,
            teams=[lima, mike],
            champion=lima,
            runner_up=mike,
        )
        _make_tournament(
            db,
            name="Olympics",
            season=2006,
            prestige=10,
            teams=[lima, mike],
            champion=lima,
            runner_up=mike,
        )
        db.commit()
        run_bq_auto_adjust(db, as_of_season=2007)
        db.commit()
        db.refresh(climber)
        assert climber.baseball_quality == 6


def test_run_ai_update_bq_unchecked_skips_climb() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = Nation(name="November", abbreviation="NOV", baseball_quality=0, ai_update_bq=False, population=1)
        db.add(nation)
        db.flush()
        league = League(
            name="November League",
            abbreviation="NL",
            region="November",
            type="Club",
            level="1",
            prestige=5,
        )
        db.add(league)
        db.flush()
        for i in range(8):
            _add_club(db, name=f"Nov {i}", country="November", league_id=league.id, abbr=f"N{i}")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        assert not any(row["nation_id"] == nation.id for row in summary["changed"])
