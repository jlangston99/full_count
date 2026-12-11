"""SIM-228 U18 and U21 tournaments — birth-date eligibility, rosters, no U15."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from backend.creation import create_tournament_from_payload, delete_tournament
from backend.database import SessionLocal
from backend.models import (
    Game,
    Nation,
    Player,
    PlayerSkills,
    PlayerTournamentStats,
    Tournament,
    TournamentGame,
    TournamentStage,
    YouthRosterSlot,
)
from backend.sim.career_curve import age_as_of_offseason
from backend.sim.development import TARGET_ROSTER_SHAPE
from backend.sim.engine import simulate_game
from backend.sim.youth_tournaments import (
    ROSTER_CAP,
    age_eligible,
    apply_draft_stock_nudges,
    build_age_group_roster,
    parse_age_band,
    roster_players_for_game_team,
    set_commissioner_roster,
)
from backend.sim.national_entries import get_or_create_national_team


SEASON = 2094


def _born(age: int, month: int = 1, day: int = 1) -> date:
    """Birthday that is exactly ``age`` on 31 December of the test season."""
    return date(SEASON - age, month, day)


def _nation(db, name: str) -> Nation:
    row = Nation(name=name, abbreviation=name[:3].upper(), baseball_quality=3, population=1_000_000)
    db.add(row)
    db.flush()
    return row


def _amateur(
    db,
    *,
    nation: Nation,
    name: str,
    position: str,
    born: date,
    overall: int,
    secondary: Nation | None = None,
    status: str = "amateur",
) -> Player:
    years = age_as_of_offseason(born, SEASON)
    player = Player(
        name=name,
        team_id=None,
        nation_id=nation.id,
        secondary_nation_id=secondary.id if secondary else None,
        position=position,
        age=years,
        debut_age=15,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
        player_status=status,
        max_pot=70,
        birth_date=born,
    )
    db.add(player)
    db.flush()
    pitcher = position in {"SP", "RP", "CL"}
    db.add(
        PlayerSkills(
            player_id=player.id,
            season=SEASON,
            contact=None if pitcher else overall,
            power=None if pitcher else overall,
            eye=None if pitcher else overall,
            speed=None if pitcher else 40,
            velocity=overall if pitcher else None,
            control=overall if pitcher else None,
            stuff=overall if pitcher else None,
            stamina=overall if pitcher else None,
            defense=40,
            overall=overall,
        )
    )
    db.flush()
    return player


def _youth_tournament(db, band: str, nation_ids: list[int]):
    return create_tournament_from_payload(
        db,
        {
            "name": f"Youth {band} {SEASON}",
            "abbreviation": band.upper(),
            "type": "international",
            "team_source": "national",
            "season": SEASON,
            "phase": "intl_phase_ii",
            "age_band": band,
            "entry_config": {"nation_ids": nation_ids},
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Pool",
                    "format": "pool_play",
                    "config": {"games_per_pair": 1, "groups": [{"name": "Group A"}]},
                    "groups": [{"name": "Group A"}],
                }
            ],
        },
    )


def test_u15_band_is_rejected() -> None:
    with pytest.raises(ValueError, match="no U15"):
        parse_age_band("u15")
    with pytest.raises(ValueError, match="no U15"):
        parse_age_band("15")
    assert parse_age_band("u18") == "u18"
    assert parse_age_band("U21") == "u21"
    assert parse_age_band(None) is None


def test_birth_date_edges_and_no_u15_roster() -> None:
    db = SessionLocal()
    try:
        home = _nation(db, "Youthland")
        tournament = _youth_tournament(db, "u18", [home.id])
        u21 = _youth_tournament(db, "u21", [home.id])
        born = {
            "age18": _born(18, 12, 31),
            "age19": _born(19, 12, 31),
            "age21": _born(21, 12, 31),
            "age22": _born(22, 12, 31),
            "age15": _born(15, 12, 31),
            "age14": _born(14, 1, 1),
        }
        players = {
            key: _amateur(db, nation=home, name=key, position="SS", born=value, overall=40)
            for key, value in born.items()
        }
        pro = _amateur(
            db, nation=home, name="pro", position="SS", born=born["age18"], overall=80, status="pro"
        )
        assert age_eligible(players["age18"], tournament)
        assert not age_eligible(players["age19"], tournament)
        assert age_eligible(players["age15"], tournament)
        assert not age_eligible(players["age14"], tournament)
        assert not age_eligible(players["age21"], tournament)
        assert age_eligible(players["age21"], u21)
        assert not age_eligible(players["age22"], u21)
        assert not age_eligible(pro, tournament)
        assert tournament.age_year == 18
        assert u21.age_year == 21
        with pytest.raises(ValueError, match="no U15"):
            create_tournament_from_payload(
                db,
                {
                    "name": "Under 15 Cup",
                    "type": "international",
                    "season": SEASON,
                    "phase": "intl_phase_ii",
                    "age_band": "u15",
                    "stages": [{"name": "Final", "format": "single_elim", "config": {}}],
                },
            )
    finally:
        db.rollback()
        db.close()


def test_roster_cap_nation_filter_and_commissioner_edit() -> None:
    db = SessionLocal()
    try:
        home = _nation(db, "Rosterland")
        other = _nation(db, "Otherland")
        tournament = _youth_tournament(db, "u18", [home.id, other.id])
        for index, position in enumerate(TARGET_ROSTER_SHAPE):
            _amateur(
                db,
                nation=home,
                name=f"Keep {index}",
                position=position,
                born=_born(16),
                overall=50 + index,
            )
        _amateur(db, nation=home, name="Cut A", position="DH", born=_born(16, 6, 1), overall=10)
        _amateur(db, nation=home, name="Cut B", position="DH", born=_born(16, 6, 2), overall=11)
        outsider = _amateur(
            db, nation=other, name="Outsider", position="SS", born=_born(16), overall=99
        )
        locked = _amateur(
            db, nation=home, name="Locked", position="CF", born=_born(16), overall=90
        )
        locked.nt_locked_nation_id = other.id
        locked.nt_lock_season = SEASON
        db.flush()

        picked = build_age_group_roster(db, tournament, home.id)
        names = {player.name for player in picked}
        assert len(picked) == ROSTER_CAP == 18
        assert "Cut A" not in names and "Cut B" not in names
        assert "Outsider" not in names
        assert "Locked" not in names
        assert all(player.player_status == "amateur" for player in picked)
        assert all(player.id != outsider.id for player in picked)

        team = get_or_create_national_team(db, home)
        replacement = next(player for player in picked if player.position == "C")
        edited = set_commissioner_roster(db, tournament, team.id, [replacement.id])
        assert [player.id for player in edited] == [replacement.id]
        slot = db.scalar(select(YouthRosterSlot).where(YouthRosterSlot.player_id == replacement.id))
        assert slot is not None and slot.commissioner_pick is True
        with pytest.raises(ValueError, match="not eligible for this nation"):
            set_commissioner_roster(db, tournament, team.id, [outsider.id])
        too_old = _amateur(
            db, nation=home, name="Too Old", position="DH", born=_born(19), overall=70
        )
        with pytest.raises(ValueError, match="not age-eligible"):
            set_commissioner_roster(db, tournament, team.id, [too_old.id])
    finally:
        db.rollback()
        db.close()


def test_draft_stock_nudge_is_small_and_once() -> None:
    db = SessionLocal()
    try:
        home = _nation(db, "Stockland")
        tournament = _youth_tournament(db, "u21", [home.id])
        star = _amateur(db, nation=home, name="Star", position="CF", born=_born(20), overall=40)
        quiet = _amateur(db, nation=home, name="Quiet", position="SS", born=_born(20), overall=30)
        team = get_or_create_national_team(db, home)
        set_commissioner_roster(db, tournament, team.id, [star.id, quiet.id])
        db.add(
            PlayerTournamentStats(
                player_id=star.id,
                tournament_id=tournament.id,
                season=SEASON,
                team_id=team.id,
                pa=12,
                ab=10,
                hits=5,
                hr=2,
                bb=2,
            )
        )
        db.add(
            PlayerTournamentStats(
                player_id=quiet.id,
                tournament_id=tournament.id,
                season=SEASON,
                team_id=team.id,
                pa=4,
                ab=4,
                hits=1,
            )
        )
        db.flush()
        first = apply_draft_stock_nudges(db, tournament)
        assert first["applied"] is True
        db.refresh(star)
        db.refresh(quiet)
        assert star.draft_stock_modifier == pytest.approx(0.15)
        assert quiet.draft_stock_modifier == pytest.approx(0.0)
        second = apply_draft_stock_nudges(db, tournament)
        assert second["applied"] is False
        db.refresh(star)
        assert star.draft_stock_modifier == pytest.approx(0.15)
    finally:
        db.rollback()
        db.close()


def test_youth_game_uses_amateur_roster_and_writes_a_box() -> None:
    db = SessionLocal()
    try:
        home = _nation(db, "Boxland")
        away = _nation(db, "Visitingland")
        tournament = _youth_tournament(db, "u18", [home.id, away.id])
        for nation in (home, away):
            for index, position in enumerate(TARGET_ROSTER_SHAPE):
                _amateur(
                    db,
                    nation=nation,
                    name=f"{nation.name} {position} {index}",
                    position=position,
                    born=_born(16),
                    overall=35 + (index % 5),
                )
            pro = _amateur(
                db,
                nation=nation,
                name=f"{nation.name} pro",
                position="SS",
                born=_born(16),
                overall=80,
                status="pro",
            )
            assert pro.player_status == "pro"
        home_team = get_or_create_national_team(db, home)
        away_team = get_or_create_national_team(db, away)
        build_age_group_roster(db, tournament, home.id)
        build_age_group_roster(db, tournament, away.id)
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        game = Game(
            league_id=None,
            tournament_id=tournament.id,
            home_team_id=home_team.id,
            away_team_id=away_team.id,
            date=date(SEASON, 7, 1),
            season=SEASON,
            status="scheduled",
            game_type="tournament",
        )
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                game_id=game.id,
                round_number=1,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
            )
        )
        db.flush()
        home_roster = roster_players_for_game_team(db, game, home_team)
        assert home_roster is not None
        assert all(player.player_status == "amateur" for player in home_roster)
        assert all(15 <= age_as_of_offseason(player.birth_date, SEASON) <= 18 for player in home_roster)
        result = simulate_game(db, game.id, write_logs=False)
        assert result["status"] == "final"
        db.refresh(game)
        assert game.box_score_lines
        box_ids = {line.player_id for line in game.box_score_lines}
        amateur_ids = {player.id for player in home_roster}
        amateur_ids.update(player.id for player in roster_players_for_game_team(db, game, away_team))
        assert box_ids <= amateur_ids
    finally:
        db.rollback()
        db.close()


def test_delete_youth_tournament_removes_roster_slots() -> None:
    db = SessionLocal()
    try:
        usa = _nation(db, "DeleteUSA")
        _amateur(db, nation=usa, name="Keep", position="C", born=_born(16), overall=60)
        tournament = _youth_tournament(db, "u18", [usa.id])
        build_age_group_roster(db, tournament, usa.id)
        tournament_id = tournament.id
        assert db.scalars(select(YouthRosterSlot).where(YouthRosterSlot.tournament_id == tournament_id)).first()
        delete_tournament(db, tournament_id)
        db.flush()
        assert db.get(Tournament, tournament_id) is None
        assert db.scalars(select(YouthRosterSlot).where(YouthRosterSlot.tournament_id == tournament_id)).first() is None
    finally:
        db.rollback()
        db.close()
