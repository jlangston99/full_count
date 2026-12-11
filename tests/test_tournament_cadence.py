"""Tests for tournament cadence (recurrence_years) season scheduling."""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Tournament
from backend.postseason_seed import ensure_gac_tournament
from backend.seed import prepare_new_season, reset_database
from backend.seed_data import world_cup_spec
from backend.tournament_recurrence import (
    ensure_history_recurring_editions,
    occurs_in_season,
    repair_postseason_i_yearly_recurrence,
    resolve_create_recurrence,
    tournament_occurs_in_season,
)


def test_occurs_in_season_cadence_math() -> None:
    """Cadence 2 from 2000 fires on even years; non-recurring only on the anchor."""
    assert occurs_in_season(2000, anchor_season=2000, recurrence_years=2, is_recurring=True)
    assert not occurs_in_season(2001, anchor_season=2000, recurrence_years=2, is_recurring=True)
    assert occurs_in_season(2002, anchor_season=2000, recurrence_years=2, is_recurring=True)
    assert occurs_in_season(2004, anchor_season=2000, recurrence_years=4, is_recurring=True)
    assert not occurs_in_season(2002, anchor_season=2000, recurrence_years=4, is_recurring=True)
    assert occurs_in_season(2000, anchor_season=2000, recurrence_years=None, is_recurring=False)
    assert not occurs_in_season(2001, anchor_season=2000, recurrence_years=1, is_recurring=False)
    assert tournament_occurs_in_season(
        2002, is_recurring=True, recurrence_years=2, anchor_season=2000
    )


def test_world_cup_spec_cadence() -> None:
    """World Cup template is recurring every two years."""
    spec = world_cup_spec(award_wbc_berth=False)
    assert spec["is_recurring"] is True
    assert spec["recurrence_years"] == 2


def test_prepare_new_season_respects_world_cup_cadence() -> None:
    """World Cup editions are created only on cadence years during season rollover."""
    import backend.postseason_seed as ps
    import backend.seed_data as sd
    from backend.postseason_seed import create_tournaments_from_specs

    reset_database()
    db = SessionLocal()
    old = list(sd.TOURNAMENT_SPECS)
    old_ps = list(ps.TOURNAMENT_SPECS)
    with_wc = list(old) + [world_cup_spec(award_wbc_berth=False)]
    sd.TOURNAMENT_SPECS = with_wc
    ps.TOURNAMENT_SPECS = with_wc
    try:
        if db.scalar(select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2000)) is None:
            create_tournaments_from_specs(db, {}, start_season=2000)
            db.flush()

        wc_2000 = db.scalar(
            select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2000)
        )
        assert wc_2000 is not None
        assert wc_2000.recurrence_years == 2

        prepare_new_season(db, 2001)
        db.flush()
        assert (
            db.scalar(select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2001))
            is None
        )

        prepare_new_season(db, 2002)
        db.flush()
        wc_2002 = db.scalar(
            select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2002)
        )
        assert wc_2002 is not None
        assert wc_2002.recurrence_years == 2
    finally:
        sd.TOURNAMENT_SPECS = old
        ps.TOURNAMENT_SPECS = old_ps
        db.close()


def test_edited_cadence_applies_on_rollover() -> None:
    """UI cadence edits on a prior edition change which future seasons get a new edition."""
    import backend.postseason_seed as ps
    import backend.seed_data as sd
    from backend.postseason_seed import create_tournaments_from_specs

    reset_database()
    db = SessionLocal()
    old = list(sd.TOURNAMENT_SPECS)
    old_ps = list(ps.TOURNAMENT_SPECS)
    with_wc = list(old) + [world_cup_spec(award_wbc_berth=False)]
    sd.TOURNAMENT_SPECS = with_wc
    ps.TOURNAMENT_SPECS = with_wc
    try:
        if db.scalar(select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2000)) is None:
            create_tournaments_from_specs(db, {}, start_season=2000)
            db.flush()

        wc = db.scalar(select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2000))
        assert wc is not None
        wc.recurrence_years = 3
        db.flush()

        prepare_new_season(db, 2002)
        db.flush()
        assert (
            db.scalar(select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2002))
            is None
        )

        prepare_new_season(db, 2003)
        db.flush()
        wc_2003 = db.scalar(
            select(Tournament).where(Tournament.name == "World Cup", Tournament.season == 2003)
        )
        assert wc_2003 is not None
        assert wc_2003.recurrence_years == 3
    finally:
        sd.TOURNAMENT_SPECS = old
        ps.TOURNAMENT_SPECS = old_ps
        db.close()


def test_history_clone_for_custom_recurring_tournament() -> None:
    """Custom recurring tournaments (not in seed specs) clone on cadence years."""
    reset_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.seed_data import TOURNAMENT_SPECS
        from backend.tournament_recurrence import tournament_identity_key

        create_tournament_from_payload(
            db,
            {
                "name": "Custom Cadence Cup",
                "abbreviation": "CCC",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_ii",
                "is_recurring": True,
                "recurrence_years": 2,
                "entry_config": {"mode": "nations", "nation_ids": []},
                "stages": [{"stage_number": 1, "name": "Final", "format": "single_elim", "config": {"team_count": 2}}],
            },
        )
        db.flush()

        ensure_gac_tournament(db, start_season=2001)
        db.flush()
        assert (
            db.scalar(select(Tournament).where(Tournament.abbreviation == "CCC", Tournament.season == 2001))
            is None
        )

        skip = {tournament_identity_key(spec) for spec in TOURNAMENT_SPECS}
        created = ensure_history_recurring_editions(db, 2002, skip_identities=skip)
        db.flush()
        assert any(row.abbreviation == "CCC" and row.season == 2002 for row in created)
        ccc = db.scalar(select(Tournament).where(Tournament.abbreviation == "CCC", Tournament.season == 2002))
        assert ccc is not None
        assert ccc.recurrence_years == 2
    finally:
        db.close()


def test_postseason_i_create_defaults_to_yearly_recurrence() -> None:
    """Omitting recurrence fields on Postseason I create should default to yearly."""
    assert resolve_create_recurrence({}, "postseason_i") == (True, 1)
    assert resolve_create_recurrence({"is_recurring": False}, "postseason_i") == (False, None)
    assert resolve_create_recurrence({"is_recurring": True, "recurrence_years": 3}, "postseason_i") == (True, 3)
    assert resolve_create_recurrence({}, "international") == (False, None)

    reset_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.models import League

        league = db.scalars(select(League)).first()
        assert league is not None
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Default Cadence Playoffs",
                "type": "postseason_i",
                "season": 2000,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": {
                    "rules": [{"scope": "league", "selection": "top_n", "spots": 4}],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        db.flush()
        assert tournament.is_recurring is True
        assert tournament.recurrence_years == 1
    finally:
        db.close()


def test_history_clone_strips_runtime_series_wins() -> None:
    """New-season clones must not carry prior edition series_wins into fresh brackets."""
    reset_database()
    db = SessionLocal()
    try:
        from backend.creation import create_tournament_from_payload
        from backend.models import League, TournamentStage
        from backend.tournament_recurrence import build_clone_payload

        league = db.scalars(select(League)).first()
        assert league is not None
        source = create_tournament_from_payload(
            db,
            {
                "name": "Clone Strip Playoffs",
                "abbreviation": "CSP",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2000,
                "phase": "postseason_i",
                "league_id": league.id,
                "is_recurring": True,
                "recurrence_years": 1,
                "entry_config": {
                    "rules": [{"scope": "league", "selection": "top_n", "spots": 2}],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "best_of_series",
                        "config": {
                            "team_count": 2,
                            "seeded": True,
                            "default_games": 7,
                            "matchups": [{"games": 7}],
                            "series_wins": {"S1": {"10": 4, "11": 2}},
                            "slot_meta": {"S1": {"higher_seed_id": 10, "lower_seed_id": 11}},
                        },
                    }
                ],
            },
        )
        db.flush()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == source.id))
        assert stage is not None
        assert "series_wins" in (stage.config or {})

        payload = build_clone_payload(db, source, season=2001)
        cloned_config = payload["stages"][0]["config"]
        assert "series_wins" not in cloned_config
        assert "slot_meta" not in cloned_config
        assert cloned_config.get("default_games") == 7
        assert payload["stages"][0]["status"] == "pending"
    finally:
        db.close()


def test_repair_postseason_i_yearly_recurrence() -> None:
    """Config repair should restore yearly recurrence without wiping tournament rows."""
    reset_database()
    db = SessionLocal()
    try:
        playoff = db.scalar(select(Tournament).where(Tournament.abbreviation == "PBLP"))
        assert playoff is not None
        playoff_id = playoff.id
        playoff.is_recurring = False
        playoff.recurrence_years = None
        db.flush()

        updated = repair_postseason_i_yearly_recurrence(db)
        db.flush()
        assert updated >= 1
        db.refresh(playoff)
        assert playoff.id == playoff_id
        assert playoff.is_recurring is True
        assert playoff.recurrence_years == 1

        # Plain: custom cadence stays intact.
        playoff.recurrence_years = 2
        db.flush()
        assert repair_postseason_i_yearly_recurrence(db) == 0
        db.refresh(playoff)
        assert playoff.recurrence_years == 2
    finally:
        db.close()
