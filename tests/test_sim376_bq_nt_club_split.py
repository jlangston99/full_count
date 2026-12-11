"""SIM-376: club and national-team event accomplishments are split on the BQ ladder."""

from __future__ import annotations

from datetime import date

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    eligible_level_from_facts,
    get_bq_ladder,
    ladder_field_rows,
    milestone_reasons,
    normalize_ladder,
    resolve_rows,
    update_bq_ladder,
)
from backend.bq_recipes import EventRecord, LEGACY_EVENT_SPLITS, recipe_met
from backend.database import SessionLocal
from backend.models import Game, Tournament, TournamentEntry, TournamentGame, TournamentStage, WorldMeta
from tests._custom_ladder_fixture import canonical_custom_rows
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db


_SPLIT_BASES = tuple(LEGACY_EVENT_SPLITS.keys())


def _national(db, name: str):
    from backend.models import Team

    team = Team(name=name, nick_name="", abbreviation=name[:3].upper(), country=name, city=name, league_id=None)
    db.add(team)
    db.flush()
    return team


def _club_event(db, *, name: str, prestige: int, champion, others: list, field_size: int | None = None):
    field = [champion, *others]
    tournament = Tournament(
        name=name,
        abbreviation=name[:3].upper(),
        type="club",
        team_source="club",
        season=2004,
        phase="regular",
        prestige=prestige,
        status="complete",
        entry_config={"team_count": field_size or len(field)},
    )
    db.add(tournament)
    db.flush()
    stage = TournamentStage(
        tournament_id=tournament.id,
        stage_number=1,
        name="Final",
        format="single_elim",
        status="complete",
    )
    db.add(stage)
    db.flush()
    for seed, team in enumerate(field, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="champion" if team.id == champion.id else "eliminated",
            )
        )
    if others:
        game = Game(
            season=2004,
            date=date(2004, 10, 1),
            home_team_id=champion.id,
            away_team_id=others[0].id,
            home_score=5,
            away_score=1,
            status="final",
            tournament_id=tournament.id,
            game_type="tournament",
        )
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                game_id=game.id,
                round_number=1,
                bracket_slot="R1-M1",
                home_team_id=champion.id,
                away_team_id=others[0].id,
            )
        )
    return tournament


def test_builtins_split_event_any_into_nt_and_club_twins() -> None:
    by_id = {str(spec["id"]): spec for spec in canonical_custom_rows()}
    for base in _SPLIT_BASES:
        assert base not in by_id
        nt = by_id[f"extra_{base}_nt"]
        club = by_id[f"extra_{base}_club"]
        assert nt["params"]["team_source"] == "nt"
        assert club["params"]["team_source"] == "club"
        assert nt["label"].startswith("NT:")
        assert club["label"].startswith("Club:")
        assert nt["rung"] == club["rung"]
    # Truly NT-only / club-only rows stay exclusive.
    assert by_id["extra_world_cup_quarterfinal"]["params"]["team_source"] == "nt"
    assert by_id["extra_clubs_1"]["kind"] == "clubs"
    mixed = [
        spec
        for spec in by_id.values()
        if spec["kind"] == "event_result" and str(spec["params"].get("team_source")) == "any"
    ]
    assert mixed == []


def test_legacy_any_ids_normalize_onto_both_twins() -> None:
    stored = {
        "large_field_top4": 2,
        "prestige_8_9_win": 5,
        "_disabled": ["large_field_win", "prestige_10_top4"],
    }
    # Legacy premade maps are migration noise under SIM-488.
    assert normalize_ladder(stored) == {}
    assert resolve_rows(stored) == []


def test_club_event_advances_club_twin_not_nt() -> None:
    club_win = NationLadderFacts(
        events=[
            EventRecord(prestige=9, field_size=4, place=1, in_field=True, team_source="club"),
        ]
    )
    nt_params = {
        "result": "place",
        "place": 1,
        "prestige_min": 8,
        "prestige_max": 9,
        "times": 1,
        "age_band": "senior",
        "team_source": "nt",
        "family": False,
    }
    club_params = {**nt_params, "team_source": "club"}
    assert recipe_met(club_win, "event_result", club_params)
    assert not recipe_met(club_win, "event_result", nt_params)
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(club_win, rows=rows) == 4
    reasons = milestone_reasons(club_win, rows)
    assert any(row["key"] == "extra_prestige_8_9_win_club" for row in reasons)
    assert all(row["key"] != "extra_prestige_8_9_win_nt" for row in reasons)
    assert any("Club" in row["detail"] for row in reasons)


def test_nt_event_advances_nt_twin_not_club() -> None:
    nt_win = NationLadderFacts(
        events=[
            EventRecord(prestige=9, field_size=4, place=1, in_field=True, team_source="nt"),
        ]
    )
    nt_params = {
        "result": "place",
        "place": 1,
        "prestige_min": 8,
        "prestige_max": 9,
        "times": 1,
        "age_band": "senior",
        "team_source": "nt",
        "family": False,
    }
    club_params = {**nt_params, "team_source": "club"}
    assert recipe_met(nt_win, "event_result", nt_params)
    assert not recipe_met(nt_win, "event_result", club_params)
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(nt_win, rows=rows) == 4
    reasons = milestone_reasons(nt_win, rows)
    assert any(row["key"] == "extra_prestige_8_9_win_nt" for row in reasons)
    assert all(row["key"] != "extra_prestige_8_9_win_club" for row in reasons)


def test_world_collects_club_and_nt_separately() -> None:
    _reset_db()
    with SessionLocal() as db:
        home = _nation(db, name="Homeland", abbreviation="HOM")
        other = _nation(db, name="Elsewhere", abbreviation="ELS")
        league = _league(db, name="Home League", region="Homeland", abbr="HML")
        other_league = _league(db, name="Else League", region="Elsewhere", abbr="ELL")
        home_club = _club(db, name="Home FC", country="Homeland", league_id=league.id, abbr="HFC")
        else_club = _club(db, name="Else FC", country="Elsewhere", league_id=other_league.id, abbr="EFC")
        _club_event(db, name="Club Prestige Nine", prestige=9, champion=home_club, others=[else_club])
        # NT for Elsewhere reaches prestige 8–9 win so Homland's NT twin stays cold.
        else_nt = _national(db, "Elsewhere")
        home_nt = _national(db, "Homeland")
        tournament = Tournament(
            name="NT Prestige Nine",
            abbreviation="NTP",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=9,
            status="complete",
            entry_config={"team_count": 2},
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate((else_nt, home_nt), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == else_nt.id else "eliminated",
                )
            )
        game = Game(
            season=2004,
            date=date(2004, 11, 1),
            home_team_id=else_nt.id,
            away_team_id=home_nt.id,
            home_score=3,
            away_score=1,
            status="final",
            tournament_id=tournament.id,
            game_type="tournament",
        )
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                game_id=game.id,
                round_number=1,
                bracket_slot="R1-M1",
                home_team_id=else_nt.id,
                away_team_id=home_nt.id,
            )
        )
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        home_facts = snaps["Homeland"].facts
        else_facts = snaps["Elsewhere"].facts
        assert any(event.team_source == "club" and event.place == 1 for event in home_facts.events)
        assert not any(
            event.team_source == "nt" and event.place == 1 and event.prestige in (8, 9)
            for event in home_facts.events
        )
        assert recipe_met(
            home_facts,
            "event_result",
            {
                "result": "place",
                "place": 1,
                "prestige_min": 8,
                "prestige_max": 9,
                "times": 1,
                "age_band": "senior",
                "team_source": "club",
                "family": False,
            },
        )
        assert not recipe_met(
            home_facts,
            "event_result",
            {
                "result": "place",
                "place": 1,
                "prestige_min": 8,
                "prestige_max": 9,
                "times": 1,
                "age_band": "senior",
                "team_source": "nt",
                "family": False,
            },
        )
        assert recipe_met(
            else_facts,
            "event_result",
            {
                "result": "place",
                "place": 1,
                "prestige_min": 8,
                "prestige_max": 9,
                "times": 1,
                "age_band": "senior",
                "team_source": "nt",
                "family": False,
            },
        )
        rows = canonical_custom_rows()
        home_reasons = milestone_reasons(home_facts, rows)
        assert any(row["key"] == "extra_prestige_8_9_win_club" for row in home_reasons)
        assert all(row["key"] != "extra_prestige_8_9_win_nt" for row in home_reasons)


def test_add_milestone_catalog_still_allows_any_team_source() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        update_bq_ladder(
            db,
            {
                "add": {
                    "kind": "win_prestige",
                    "rung": 3,
                    "prestige_min": 7,
                    "times": 1,
                    "team_source": "any",
                }
            },
        )
        db.commit()
        meta = db.get(WorldMeta, 1)
        added = [row for row in ladder_field_rows(meta.bq_ladder) if row["builtin"] is False]
        assert len(added) == 1
        assert added[0]["params"]["team_source"] == "any"
        # Legacy bare rung maps are ignored; default ladder stays empty.
        assert get_bq_ladder(db) == {}


def test_ladder_field_rows_show_nt_and_club_labels() -> None:
    rows = {row["key"]: row for row in ladder_field_rows(canonical_custom_rows())}
    assert rows["extra_prestige_8_9_win_nt"]["label"].startswith("NT:")
    assert rows["extra_prestige_8_9_win_club"]["label"].startswith("Club:")
    assert rows["extra_prestige_8_9_win_nt"]["params"]["team_source"] == "nt"
    assert rows["extra_prestige_8_9_win_club"]["params"]["team_source"] == "club"
