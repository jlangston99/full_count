"""SIM-306: World Baseball League ladder — field, schedule, movement, rules, no GAC."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from unittest.mock import patch

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import (
    CurrentSeasonState,
    Game,
    Nation,
    QualifierSpot,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim import engine as sim_engine
from backend.sim.engine import simulate_game
from backend.sim.tournament_engine import _initialize_pool_round, _pool_max_rounds, initialize_stage
from backend.wbl import (
    FAMILY_KEY,
    FAMILY_NAME,
    WBL_RULE_PACK,
    WBL_TIEBREAKERS,
    conference_abbreviation,
    configured_nation_ids,
    ensure_wbl_ladder,
    movement_qualification_for_standing,
    partition_ranked_ids,
    repair_wbl_duplicate_nations,
)


def setup_module() -> None:
    seed_database(force=True)
    # SIM-318: the ladder is opt-in. These tests seat it on purpose.
    from backend.models import WorldMeta

    db = SessionLocal()
    try:
        meta = db.get(WorldMeta, 1)
        if meta is None:
            db.add(WorldMeta(id=1, name="WBL Test", kind="save", wbl_enabled=True))
        else:
            meta.wbl_enabled = True
        db.commit()
    finally:
        db.close()


def test_partition_covers_256_without_gaps() -> None:
    ranked = list(range(1, 257))
    slices = partition_ranked_ids(ranked)
    filled = [nation_id for tier in range(1, 14) for nation_id in slices[tier]]
    assert len(filled) == 256
    assert len(set(filled)) == 256
    assert slices[1] == list(range(1, 13))
    assert slices[12] == list(range(133, 145))
    assert len(slices[13]) == 112
    assert set(slices[13]) == set(range(145, 257))


def _nation_id_for_team(db, team: Team) -> int:
    nation = db.scalar(select(Nation).where(Nation.name == team.country))
    assert nation is not None, team.country
    return int(nation.id)


def _events(db, season: int) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament)
            .where(Tournament.family_key == FAMILY_KEY, Tournament.season == season)
            .order_by(Tournament.family_tier)
        ).all()
    )


def _fingerprint(db) -> list[tuple]:
    rows = []
    for tournament in db.scalars(select(Tournament).order_by(Tournament.id)).all():
        if tournament.family_key == FAMILY_KEY:
            continue
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        rows.append(
            (
                tournament.id,
                tournament.name,
                tournament.abbreviation,
                tournament.type,
                tournament.phase,
                tournament.team_source,
                tuple((stage.stage_number, stage.name, stage.format, str(stage.config)) for stage in stages),
            )
        )
    return rows


def _ordered_nation_ids(db, tournament: Tournament) -> list[int]:
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    assert stage is not None
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    if int(tournament.family_tier or 0) >= 13:
        by_group: dict[int, list[TournamentEntry]] = defaultdict(list)
        for entry in entries:
            by_group[int(entry.group_id or 0)].append(entry)
        ordered: list[int] = []
        for group_entries in by_group.values():
            group_entries.sort(key=lambda row: (row.seed or 999, row.id))
            ordered.extend(_nation_id_for_team(db, db.get(Team, row.team_id)) for row in group_entries)
        return ordered
    entries.sort(key=lambda row: (row.seed or 999, row.id))
    return [_nation_id_for_team(db, db.get(Team, entry.team_id)) for entry in entries]


def _xiii_draw(db, tournament: Tournament) -> tuple[list[frozenset[int]], list[int]]:
    """Group membership and the best seed (group winner) in each group."""
    stage = db.scalar(
        select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
    )
    assert stage is not None
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    by_group: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        by_group[int(entry.group_id or 0)].append(entry)
    groups: list[frozenset[int]] = []
    winners: list[int] = []
    for group_entries in by_group.values():
        group_entries.sort(key=lambda row: (row.seed or 999, row.id))
        ids = [_nation_id_for_team(db, db.get(Team, row.team_id)) for row in group_entries]
        groups.append(frozenset(ids))
        winners.append(ids[0])
    return groups, winners


def _write_seed_order_results(db, tournament: Tournament) -> None:
    stage = db.scalar(
        select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
    )
    assert stage is not None
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    by_group: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        by_group[int(entry.group_id)].append(entry)
    games: list[Game] = []
    pending: list[tuple[Game, int, int, int]] = []
    for group_id, group_entries in by_group.items():
        ordered = sorted(group_entries, key=lambda row: (row.seed or 999, row.id))
        for index, better in enumerate(ordered):
            for worse in ordered[index + 1 :]:
                game = Game(
                    tournament_id=tournament.id,
                    home_team_id=better.team_id,
                    away_team_id=worse.team_id,
                    date=date(int(tournament.season), 6, 1),
                    season=int(tournament.season),
                    home_score=5,
                    away_score=1,
                    status="final",
                    game_type="tournament",
                )
                games.append(game)
                pending.append((game, stage.id, group_id, better.team_id, worse.team_id))
    db.add_all(games)
    db.flush()
    for game, stage_id, group_id, home_id, away_id in pending:
        db.add(
            TournamentGame(
                stage_id=stage_id,
                group_id=group_id,
                game_id=game.id,
                round_number=1,
                home_team_id=home_id,
                away_team_id=away_id,
            )
        )
    db.flush()


def _schedule_pool(db, tournament: Tournament) -> int:
    stage = db.scalar(
        select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
    )
    assert stage is not None
    rounds = _pool_max_rounds(db, stage)
    for round_number in range(1, rounds + 1):
        _initialize_pool_round(db, stage, round_number)
    db.flush()
    return int(
        db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1)) is not None
    )


def test_family_hub_lists_all_thirteen_conferences() -> None:
    """Hub lists Tables I through XIII, each with the family mark and nation logos."""
    from backend.logo_utils import resolve_logo_variants
    from backend.serializers import tournament_stage_payload
    from backend.wbl import (
        FAMILY_LOGO_ABBR,
        FAMILY_LOGO_NAME,
        FAMILY_PATH_KEY,
        conference_name,
        family_hub_payload,
    )

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        payload = family_hub_payload(db, FAMILY_KEY)
        assert payload is not None
        assert payload["name"] == FAMILY_NAME
        assert payload["display_name"] == FAMILY_NAME
        assert payload["family_key"] == FAMILY_PATH_KEY
        assert payload["storage_family_key"] == FAMILY_KEY
        assert "movement_report" in payload
        assert payload["movement_report"]["status"] in {"pending", "projected", "ready", "empty"}
        assert set(payload["movement_report"]) >= {
            "status",
            "message",
            "promoted",
            "relegated",
            "stayed",
            "by_tier",
        }
        alias = family_hub_payload(db, FAMILY_PATH_KEY)
        assert alias is not None
        assert alias["family_key"] == FAMILY_PATH_KEY
        assert alias["season"] == payload["season"]
        assert len(alias["events"]) == 13
        assert payload["status"] in {"upcoming", "in_progress", "complete"}
        family_logo = resolve_logo_variants("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR)["main"]
        # SIM-457: hub root carries the family mark for switcher / branded chrome.
        assert payload["abbreviation"] == FAMILY_LOGO_ABBR
        assert payload["logo_path"] == family_logo
        assert payload["logo_missing"] is False
        events = payload["events"]
        assert len(events) == 13
        assert [event["tier"] for event in events] == list(range(1, 14))
        assert [event["name"] for event in events] == [conference_name(tier) for tier in range(1, 14)]
        for event in events:
            assert event["logo_path"] == family_logo
            assert event["logo_missing"] is False
            assert len(event["nations"]) == event["field_size"]
            assert "movement_bands" in event
            for nation in event["nations"]:
                expected = resolve_logo_variants("nations", nation["name"], nation["abbreviation"])
                assert nation["logo_path"] == expected.get("main")

        for tier in (1, 13):
            event = next(row for row in events if row["tier"] == tier)
            tournament = db.get(Tournament, event["id"])
            stage = db.scalar(
                select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
            )
            stage_payload = tournament_stage_payload(
                db, stage, tournament=tournament, include_games=False
            )
            shown = [
                row["team"]
                for group in stage_payload["groups"]
                for row in (group.get("standings") or [])
            ]
            assert len(shown) == event["field_size"]
            assert len({team["name"] for team in shown}) == event["field_size"]
            for team in shown:
                expected = resolve_logo_variants("nations", team["name"], team["abbreviation"])
                assert team["logo_path"] == expected.get("main")
            if tier == 13:
                assert len(stage_payload["groups"]) == 1
                assert stage_payload["groups"][0]["name"] == "Field"
    finally:
        db.rollback()
        db.close()


def test_calendar_family_row_exposes_family_logo() -> None:
    """SIM-457: calendar kind=family rows include a resolvable Big XII logo_path."""
    from backend.logo_utils import resolve_logo_variants
    from backend.sim.season_schedule import schedule_payload
    from backend.wbl import FAMILY_LOGO_ABBR, FAMILY_LOGO_NAME

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        rows = schedule_payload(db, season)
        family_rows = [row for row in rows if row["kind"] == "family"]
        assert len(family_rows) == 1
        family = family_rows[0]
        expected = resolve_logo_variants("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR)["main"]
        assert family["abbreviation"] == FAMILY_LOGO_ABBR
        assert family["logo_path"] == expected
        assert family["logo_missing"] is False
        assert family["logo_path"]
    finally:
        db.rollback()
        db.close()


def test_ladder_field_host_schedule_and_no_gac() -> None:
    db = SessionLocal()
    try:
        before = _fingerprint(db)
        gac_spots_before = int(
            db.scalar(
                select(QualifierSpot.id).where(QualifierSpot.target_series_key == "abbr:gac").limit(1)
            )
            is not None
        )
        nations = list(db.scalars(select(Nation.id)).all())
        assert len(nations) == 256

        assert ensure_wbl_ladder(db) is True
        state_season = db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY))
        assert state_season is not None
        events = _events(db, int(state_season))
        assert [event.family_tier for event in events] == list(range(1, 14))
        assert [event.name for event in events][0] == "Big XII Tables I"
        assert events[-1].name == "Big XII Tables XIII"
        assert _fingerprint(db) == before

        from backend.models import Ballpark

        seen: set[int] = set()
        for event in events:
            assert event.team_source == "national"
            assert event.phase == "intl_phase_i"
            assert event.is_recurring is True
            assert event.recurrence_years == 1
            park = db.get(Ballpark, event.host_ballpark_id)
            assert park is not None
            assert park.name == "Maltby Park"
            assert park.city == "Monroe"
            assert park.country == "USA"
            pack = event.rule_pack or {}
            assert pack.get("uses_dh") is True
            assert pack.get("tie_after_inning") == 12
            assert pack.get("tied_game_result") == "tie"
            stage = db.scalar(
                select(TournamentStage).where(TournamentStage.tournament_id == event.id)
            )
            assert stage is not None
            assert stage.config.get("tiebreakers") == WBL_TIEBREAKERS
            initialize_stage(db, stage.id)
            ids = _ordered_nation_ids(db, event)
            assert len(ids) == len(set(ids))
            assert not seen.intersection(ids)
            seen.update(ids)
            if event.family_tier <= 12:
                assert stage.config.get("games_per_pair") == 2
                assert len(ids) == 12
            else:
                assert stage.config.get("games_per_pair") == 1
                assert stage.config.get("group_draw") == "random"
                assert stage.config.get("keep_groups") is False
                assert len(ids) == 112
                groups, _winners = _xiii_draw(db, event)
                assert len(groups) == 4
                assert {len(group) for group in groups} == {28}
        assert seen == set(nations)

        conference = next(event for event in events if event.family_tier == 1)
        xiii = events[-1]
        _schedule_pool(db, conference)
        conference_stage = db.scalar(
            select(TournamentStage).where(TournamentStage.tournament_id == conference.id)
        )
        assert (
            db.scalar(
                select(TournamentGame.id).where(TournamentGame.stage_id == conference_stage.id)
            )
            is not None
        )
        from sqlalchemy import func

        conference_games = int(
            db.scalar(
                select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == conference_stage.id)
            )
            or 0
        )
        assert conference_games == 132
        xiii_stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == xiii.id))
        _schedule_pool(db, xiii)
        per_group = list(
            db.execute(
                select(TournamentGame.group_id, func.count(TournamentGame.id))
                .where(TournamentGame.stage_id == xiii_stage.id)
                .group_by(TournamentGame.group_id)
            ).all()
        )
        assert len(per_group) == 4
        assert {int(count) for _group_id, count in per_group} == {378}

        spots = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id.in_([event.id for event in events])
                )
            ).all()
        )
        assert spots
        for spot in spots:
            key = (spot.target_series_key or "").lower()
            assert "gac" not in key
            assert key.startswith("abbr:xii-")
            assert spot.qualifier_type in {"finish_band", "group_winners", "group_non_winners"}
        assert gac_spots_before == (
            db.scalar(select(QualifierSpot.id).where(QualifierSpot.target_series_key == "abbr:gac").limit(1))
            is not None
        )

        from backend.sim.calendar import _next_incomplete_tournament

        nxt = _next_incomplete_tournament(db, int(state_season), "intl_phase_i")
        assert nxt is not None
        assert nxt.status != "complete"
    finally:
        db.rollback()
        db.close()


def test_movement_bands_and_xiii_redraw() -> None:
    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = _events(db, season)
        for event in events:
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            initialize_stage(db, stage.id)
        year1 = {int(event.family_tier): _ordered_nation_ids(db, event) for event in events}
        xiii_groups, xiii_winners = _xiii_draw(db, events[-1])
        for event in events:
            _write_seed_order_results(db, event)

        # Same 112-nation field, another year: groups must not stick.
        from backend.creation import create_tournament_from_payload
        from backend.sim.national_entries import assemble_national_entries
        from backend.wbl import _stage_payload

        xiii = events[-1]
        nation_ids = year1[13]
        redraw = create_tournament_from_payload(
            db,
            {
                "name": "Big XII Tables XIII",
                "abbreviation": "WBL-XIII-REDRAW",
                "type": "wbl",
                "team_source": "national",
                "season": season,
                "phase": "intl_phase_i",
                "family_key": FAMILY_KEY,
                "family_tier": 13,
                "is_recurring": False,
                "entry_config": {"nation_ids": nation_ids, "seeding": {"order": "config_order"}},
                "stages": [_stage_payload(13)],
                "rule_pack": dict(WBL_RULE_PACK),
            },
        )
        assemble_national_entries(db, redraw)
        redraw_stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == redraw.id))
        initialize_stage(db, redraw_stage.id)
        redraw_groups, _redraw_winners = _xiii_draw(db, redraw)
        assert set(redraw_groups) != set(xiii_groups)

        ensure_wbl_ladder(db, start_season=season + 1)
        nxt = {int(event.family_tier): event for event in _events(db, season + 1)}
        from backend.sim.tournament_entries import assemble_tournament_entries

        for tier, event in nxt.items():
            assemble_tournament_entries(db, event)
            got = {
                _nation_id_for_team(db, db.get(Team, entry.team_id))
                for entry in db.scalars(
                    select(TournamentEntry).where(TournamentEntry.tournament_id == event.id)
                ).all()
            }
            if tier == 1:
                expected = set(year1[1][:8] + year1[2][:4])
            elif tier <= 11:
                expected = set(year1[tier][4:8] + year1[tier - 1][8:12] + year1[tier + 1][:4])
            elif tier == 12:
                expected = set(year1[12][4:8] + year1[11][8:12] + xiii_winners)
            else:
                expected = (set(year1[13]) - set(xiii_winners)) | set(year1[12][8:12])
            assert got == expected, tier
            assert len(got) == (112 if tier == 13 else 12)

        covered = set()
        for event in nxt.values():
            ids = {
                _nation_id_for_team(db, db.get(Team, entry.team_id))
                for entry in db.scalars(
                    select(TournamentEntry).where(TournamentEntry.tournament_id == event.id)
                ).all()
            }
            assert not covered.intersection(ids)
            covered.update(ids)
        assert covered == set(db.scalars(select(Nation.id)).all())
        assert set(year1[1][:8] + year1[2][:4]) != set(year1[1])
    finally:
        db.rollback()
        db.close()


def test_wbl_rules_fire_in_sim() -> None:
    db = SessionLocal()
    try:
        game = db.scalar(select(Game).where(Game.status == "scheduled", Game.league_id.is_not(None)))
        if game is None:
            game = db.scalar(select(Game).where(Game.league_id.is_not(None)))
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
        probe = Tournament(
            name="Big XII Rules Probe",
            abbreviation="WBL-RULES",
            type="wbl",
            team_source="national",
            season=game.season,
            phase="intl_phase_i",
            status="upcoming",
            rule_pack=dict(WBL_RULE_PACK),
            family_key=FAMILY_KEY,
            family_tier=1,
        )
        db.add(probe)
        db.flush()
        game.tournament_id = probe.id

        seen: list[tuple[int, tuple]] = []

        def _scoreless(*args, **kwargs) -> tuple[int, int]:
            seen.append((int(kwargs["inning"]), tuple(kwargs.get("ghost_bases") or ())))
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            return 0, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_scoreless):
            result = simulate_game(db, game.id, write_logs=False, flush=False)
        assert result["home_score"] == 0
        assert result["away_score"] == 0
        assert game.inning_scores.get("ended_reason") == "tie"
        assert max(inning for inning, _bases in seen) == 12
        by_inning = {inning: bases for inning, bases in seen}
        assert by_inning[9] == ()
        assert by_inning[10] == (1,)
        assert by_inning[11] == (1, 2)
        assert by_inning[12] == (1, 2, 3)

        game.status = "scheduled"
        game.home_score = 0
        game.away_score = 0
        game.inning_scores = None

        def _mercy(*args, **kwargs) -> tuple[int, int]:
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            runs = 40 if kwargs["half"] == "top" and int(kwargs["inning"]) >= 3 else 0
            return runs, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_mercy):
            result = simulate_game(db, game.id, write_logs=False, flush=False)
        assert result["away_score"] >= 30
        assert result["home_score"] == 0
        assert game.inning_scores.get("ended_reason") == "mercy_rule"
        played = max(len(game.inning_scores.get("away") or []), len(game.inning_scores.get("home") or []))
        assert played == 3
        assert conference_abbreviation(13) == "XII-XIII"
    finally:
        db.rollback()
        db.close()


def _retarget_nation(db, tournament: Tournament, old_nation_id: int, new_nation_id: int) -> None:
    """Point one seated nation at another in both the entry row and entry_config."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.sim.national_entries import get_or_create_national_team
    from backend.wbl import _rewrite_nation_id_in_config

    old_nation = db.get(Nation, old_nation_id)
    new_nation = db.get(Nation, new_nation_id)
    old_team = get_or_create_national_team(db, old_nation)
    new_team = get_or_create_national_team(db, new_nation)
    entry = db.scalar(
        select(TournamentEntry).where(
            TournamentEntry.tournament_id == tournament.id,
            TournamentEntry.team_id == old_team.id,
        )
    )
    assert entry is not None
    entry.team_id = new_team.id
    tournament.entry_config = _rewrite_nation_id_in_config(
        tournament.entry_config, old_nation_id, new_nation_id
    )
    flag_modified(tournament, "entry_config")
    db.flush()


def test_repair_ignores_config_only_overlap() -> None:
    """A stale config that names a nation already listed elsewhere is not a duplicate."""
    import random

    from sqlalchemy.orm.attributes import flag_modified

    from backend.wbl import _rewrite_nation_id_in_config

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        conference_iii = events[3]
        conference_xiii = events[13]
        duplicate_id = configured_nation_ids(events[1])[0]
        displaced_id = configured_nation_ids(conference_iii)[0]
        missing_id = configured_nation_ids(conference_xiii)[-1]
        conference_iii.entry_config = _rewrite_nation_id_in_config(
            conference_iii.entry_config, displaced_id, duplicate_id
        )
        flag_modified(conference_iii, "entry_config")
        conference_xiii.entry_config = _rewrite_nation_id_in_config(
            conference_xiii.entry_config, missing_id, displaced_id
        )
        flag_modified(conference_xiii, "entry_config")
        db.flush()

        swaps = repair_wbl_duplicate_nations(db, season=season, rng=random.Random(0))
        assert swaps == []
        assert duplicate_id in configured_nation_ids(conference_iii)
        assert missing_id not in configured_nation_ids(conference_xiii)
    finally:
        db.rollback()
        db.close()


def test_repair_replaces_later_duplicate_with_a_missing_nation() -> None:
    import random

    from backend.sim.tournament_entries import assemble_tournament_entries

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        for event in events.values():
            assemble_tournament_entries(db, event)
        conference_i = events[1]
        conference_iii = events[3]
        conference_xiii = events[13]
        duplicate_id = _ordered_nation_ids(db, conference_i)[0]
        displaced_id = _ordered_nation_ids(db, conference_iii)[0]
        missing_id = _ordered_nation_ids(db, conference_xiii)[-1]
        _retarget_nation(db, conference_iii, displaced_id, duplicate_id)
        _retarget_nation(db, conference_xiii, missing_id, displaced_id)

        swaps = repair_wbl_duplicate_nations(db, season=season, rng=random.Random(0))
        assert len(swaps) == 1
        assert swaps[0]["removed"] == db.get(Nation, duplicate_id).name
        assert duplicate_id not in _ordered_nation_ids(db, conference_iii)
        assert missing_id in _ordered_nation_ids(db, conference_iii)
        assert missing_id not in _ordered_nation_ids(db, conference_xiii)
        assert duplicate_id in _ordered_nation_ids(db, conference_i)
        assert duplicate_id not in configured_nation_ids(conference_iii)
        assert missing_id in configured_nation_ids(conference_iii)
    finally:
        db.rollback()
        db.close()


def test_ensure_wbl_does_not_reslice_after_a_conference_has_entries() -> None:
    from backend.sim.national_entries import assemble_national_entries
    from backend.wbl import _entry_count

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        before = dict(events[3].entry_config)
        assemble_national_entries(db, events[1])
        assert _entry_count(db, events[1].id) > 0
        reversed_ids = list(reversed(list(db.scalars(select(Nation.id)).all())))
        with patch("backend.wbl._ranked_nation_ids", return_value=reversed_ids):
            ensure_wbl_ladder(db, start_season=season)
        assert events[3].entry_config == before
    finally:
        db.rollback()
        db.close()


def _field_membership(db, events: dict[int, Tournament]) -> list[int]:
    seated: list[int] = []
    for tier in range(1, 14):
        event = events[tier]
        ids = configured_nation_ids(event)
        size = 112 if tier == 13 else 12
        assert len(ids) == size
        assert len(set(ids)) == size
        if db.scalar(
            select(TournamentEntry.id).where(TournamentEntry.tournament_id == event.id).limit(1)
        ) is not None:
            assert set(_ordered_nation_ids(db, event)) == set(ids)
        seated.extend(ids)
    return seated


def test_year1_snapshot_survives_a_rating_change() -> None:
    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        before = {tier: list(configured_nation_ids(event)) for tier, event in events.items()}
        reversed_ids = list(reversed(list(db.scalars(select(Nation.id)).all())))
        with patch("backend.wbl._ranked_nation_ids", return_value=reversed_ids):
            ensure_wbl_ladder(db, start_season=season)
        after = {tier: configured_nation_ids(event) for tier, event in events.items()}
        assert after == before
        assert set(_field_membership(db, events)) == set(db.scalars(select(Nation.id)).all())
    finally:
        db.rollback()
        db.close()


def test_empty_rungs_fill_from_leftovers_after_conference_i_assembles() -> None:
    """Assemble I, move ratings, repair the ladder: one seat per nation, hub matches entries."""
    from backend.wbl import family_hub_payload

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        from backend.sim.national_entries import assemble_national_entries

        assemble_national_entries(db, events[1])
        original_i = list(configured_nation_ids(events[1]))
        original_viii = list(configured_nation_ids(events[8]))
        kept_iii = dict(events[3].entry_config)
        events[8].entry_config = {"source": "qualifiers"}
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(events[8], "entry_config")
        db.flush()

        reversed_ids = list(reversed(list(db.scalars(select(Nation.id)).all())))
        with patch("backend.wbl._ranked_nation_ids", return_value=reversed_ids):
            ensure_wbl_ladder(db, start_season=season)

        assert events[3].entry_config == kept_iii
        assert configured_nation_ids(events[1]) != reversed_ids[:12]
        assert set(configured_nation_ids(events[1])) == set(_ordered_nation_ids(db, events[1]))
        assert set(configured_nation_ids(events[1])) == set(original_i)
        assert set(configured_nation_ids(events[8])) == set(original_viii)
        assert set(configured_nation_ids(events[8])).isdisjoint(set(configured_nation_ids(events[1])))
        seated = _field_membership(db, events)
        assert len(seated) == 256
        assert len(set(seated)) == 256
        assert set(seated) == set(db.scalars(select(Nation.id)).all())

        payload = family_hub_payload(db, FAMILY_KEY, season=season)
        assert payload is not None
        for row in payload["events"]:
            event = events[int(row["tier"])]
            assert [nation["nation_id"] for nation in row["nations"]] == configured_nation_ids(event)
    finally:
        db.rollback()
        db.close()


def test_later_conference_does_not_seat_a_nation_twice() -> None:
    from backend.sim.national_entries import assemble_national_entries
    from backend.wbl import _drop_later_duplicate_entries

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        assemble_national_entries(db, events[1])
        assemble_national_entries(db, events[2])
        duplicate_id = _ordered_nation_ids(db, events[1])[0]
        from backend.sim.national_entries import get_or_create_national_team

        duplicate_team = get_or_create_national_team(db, db.get(Nation, duplicate_id))
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == events[2].id))
        db.add(
            TournamentEntry(
                tournament_id=events[2].id,
                stage_id=stage.id,
                team_id=duplicate_team.id,
                seed=99,
                status="active",
            )
        )
        db.flush()
        assert _drop_later_duplicate_entries(db, events[2]) is True
        assert duplicate_id not in _ordered_nation_ids(db, events[2])
        assert duplicate_id in _ordered_nation_ids(db, events[1])
        assert len(_ordered_nation_ids(db, events[2])) == 12
    finally:
        db.rollback()
        db.close()


def _put_calendar_on_wbl(db) -> tuple[CurrentSeasonState, list[Tournament]]:
    """Point the live calendar at Big XII so family sim is the next event."""
    ensure_wbl_ladder(db)
    season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
    events = _events(db, season)
    phase = events[0].phase
    for other in db.scalars(
        select(Tournament).where(
            Tournament.season == season,
            Tournament.phase == phase,
            Tournament.family_key != FAMILY_KEY,
        )
    ).all():
        other.status = "complete"
    state = db.get(CurrentSeasonState, 1)
    state.season = season
    state.current_phase = phase
    db.flush()
    return state, events


def test_family_round_plays_every_incomplete_conference() -> None:
    """One calendar step walks every open Big XII conference, skipping finished ones."""
    from backend.sim import calendar as calendar_mod

    db = SessionLocal()
    try:
        state, events = _put_calendar_on_wbl(db)
        events[0].status = "complete"
        events[1].status = "complete"
        db.flush()
        seen: list[int] = []

        def fake_round(db, state, tournament, *, bulk=False):  # noqa: ARG001
            seen.append(int(tournament.family_tier or 0))
            return {"games": 6}, False, None

        with patch.object(calendar_mod, "_run_one_tournament_round", fake_round):
            payload = calendar_mod._run_family_tournament_round(db, state, FAMILY_KEY, bulk=True)
        assert seen == list(range(3, 14))
        assert payload["family_key"] == FAMILY_KEY
        assert payload["tournament_name"] == FAMILY_NAME
        assert payload["details"]["conferences"] == 11
        assert payload["details"]["games"] == 66
    finally:
        db.rollback()
        db.close()


def test_tournament_phase_event_runs_big_xii_as_one_family_round() -> None:
    from backend.sim import calendar as calendar_mod

    db = SessionLocal()
    try:
        state, _events_for_season = _put_calendar_on_wbl(db)
        called = {"n": 0}

        def fake_family(db, state, family_key, *, bulk=False):  # noqa: ARG001
            called["n"] += 1
            return {"family_key": family_key, "message": FAMILY_NAME}

        with patch.object(calendar_mod, "_run_family_tournament_round", fake_family):
            payload = calendar_mod._run_tournament_phase_event(db, state, bulk=True)
        assert called["n"] == 1
        assert payload["family_key"] == FAMILY_KEY
    finally:
        db.rollback()
        db.close()


def test_family_end_tournament_stops_when_every_conference_is_done() -> None:
    from backend.sim.calendar import build_milestone_checkpoint_plan

    db = SessionLocal()
    try:
        _state, events = _put_calendar_on_wbl(db)
        plan = build_milestone_checkpoint_plan(db, "end_tournament")
        assert plan.get("bound_family_key") == FAMILY_KEY
        assert plan["should_stop"](db) is False
        for event in events:
            event.status = "complete"
        db.flush()
        assert plan["should_stop"](db) is True
    finally:
        db.rollback()
        db.close()


def test_conference_i_table_leader_is_year_champion() -> None:
    """Conference I first place is the Big XII year champion; other rungs are not."""
    from backend.tournament_champions import tournament_champion_entry
    from backend.wbl import conference_i_table_leader_entry, family_hub_payload

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = {int(event.family_tier): event for event in _events(db, season)}
        conference_i = events[1]
        conference_ii = events[2]
        for event in (conference_i, conference_ii):
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            initialize_stage(db, stage.id)
        _write_seed_order_results(db, conference_i)
        _write_seed_order_results(db, conference_ii)
        for event in (conference_i, conference_ii):
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            stage.status = "complete"
            event.status = "complete"
        db.flush()

        leader = conference_i_table_leader_entry(db, conference_i)
        assert leader is not None
        champ = tournament_champion_entry(db, conference_i.id)
        assert champ is not None
        assert champ.team_id == leader.team_id
        assert tournament_champion_entry(db, conference_ii.id) is None

        payload = family_hub_payload(db, FAMILY_KEY, season=season)
        assert payload["champion"] is not None
        assert payload["champion"]["team_id"] == leader.team_id
    finally:
        db.rollback()
        db.close()


def test_family_hub_defaults_to_in_progress_not_empty_next_year() -> None:
    """SIM-465: omit season → active ladder year, not empty next-year shells."""
    from backend.wbl import family_hub_payload

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        active_season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = _events(db, active_season)
        assert events
        for event in events:
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            initialize_stage(db, stage.id)
            event.status = "in_progress"
            stage.status = "in_progress"
        next_season = active_season + 1
        ensure_wbl_ladder(db, start_season=next_season)
        empty = _events(db, next_season)
        assert empty
        assert all(event.status == "upcoming" for event in empty)
        assert not any(
            db.scalar(select(TournamentEntry.id).where(TournamentEntry.tournament_id == event.id).limit(1))
            for event in empty
        )

        payload = family_hub_payload(db, FAMILY_KEY)
        assert payload is not None
        assert payload["season"] == active_season
        assert payload["status"] == "in_progress"
        assert all(row["entrants"] > 0 for row in payload["events"])
        assert all(row["nations"] for row in payload["events"])

        upcoming = family_hub_payload(db, FAMILY_KEY, season=next_season)
        assert upcoming is not None
        assert upcoming["season"] == next_season
        assert all(row["entrants"] == 0 for row in upcoming["events"])
    finally:
        db.rollback()
        db.close()


def test_family_hub_bigxii_alias_and_movement_report() -> None:
    """Public path key bigxii resolves; finish-band promo/releg lists who moves."""
    from backend.wbl import FAMILY_PATH_KEY, family_hub_payload

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        season = int(db.scalar(select(Tournament.season).where(Tournament.family_key == FAMILY_KEY)))
        events = _events(db, season)

        pending = family_hub_payload(db, FAMILY_PATH_KEY, season=season)
        assert pending is not None
        assert pending["family_key"] == FAMILY_PATH_KEY
        assert pending["storage_family_key"] == FAMILY_KEY
        assert pending["directory_href"] == f"/tournaments/family/{FAMILY_PATH_KEY}?season={season}"
        assert pending["movement_report"]["status"] == "pending"
        assert pending["movement_report"]["promoted"] == []
        assert pending["movement_report"]["relegated"] == []

        for event in events:
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            initialize_stage(db, stage.id)
        year1 = {int(event.family_tier): _ordered_nation_ids(db, event) for event in events}
        for event in events:
            _write_seed_order_results(db, event)
            event.status = "complete"
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == event.id))
            stage.status = "complete"
        db.flush()

        ready = family_hub_payload(db, "bigxii", season=season)
        assert ready is not None
        report = ready["movement_report"]
        # Complete tables without a next edition seated → projected finish bands.
        assert report["status"] in {"ready", "projected", "applied"}
        assert report["promoted"]
        assert report["relegated"]
        assert report["stayed"]
        promoted_ids = {row["nation_id"] for row in report["promoted"]}
        # Conference II places 1–4 promote into Conference I.
        assert set(year1[2][:4]).issubset(promoted_ids)
        for row in report["promoted"]:
            assert row["movement"] == "promoted"
            assert row["to_tier"] < row["from_tier"]
        for row in report["relegated"]:
            assert row["to_tier"] > row["from_tier"]
            assert row["movement"] == "relegated"
        # SIM-448: per-tier accordion payload (Conference I → XIII).
        by_tier = report.get("by_tier") or []
        assert len(by_tier) == 13
        assert [block["tier"] for block in by_tier] == list(range(1, 14))
        tier2 = next(block for block in by_tier if block["tier"] == 2)
        assert {row["nation_id"] for row in tier2["promote"]} == set(year1[2][:4])
        assert tier2["promote_count"] == 4
        assert tier2["relegate_count"] == 4
    finally:
        db.rollback()
        db.close()


def test_movement_qualification_for_standing_sim476() -> None:
    """SIM-476: Big XII berth bands project into league-style — P / — R qualifications."""
    # Conference I: top four stay (no P); bottom four relegate.
    assert movement_qualification_for_standing(tier=1, standing=1) == []
    assert movement_qualification_for_standing(tier=1, standing=4) == []
    assert movement_qualification_for_standing(tier=1, standing=5) == []
    releg_i = movement_qualification_for_standing(tier=1, standing=9)
    assert len(releg_i) == 1
    assert releg_i[0]["category"] == "relegation"
    assert releg_i[0]["rule_type"] == "bottom_n"

    # Mid ladder: 1–4 promote, 9–12 relegate.
    promote_ii = movement_qualification_for_standing(tier=2, standing=3)
    assert promote_ii[0]["category"] == "promotion"
    assert promote_ii[0]["rule_type"] == "top_n"
    releg_ii = movement_qualification_for_standing(tier=2, standing=12)
    assert releg_ii[0]["category"] == "relegation"
    assert movement_qualification_for_standing(tier=2, standing=6) == []

    # Conference XIII: only group winners promote.
    promote_xiii = movement_qualification_for_standing(tier=13, standing=1)
    assert promote_xiii[0]["category"] == "promotion"
    assert movement_qualification_for_standing(tier=13, standing=2) == []
    assert movement_qualification_for_standing(tier=13, standing=8) == []


def test_conference_table_stage_payload_includes_movement_qualifications_sim476() -> None:
    """SIM-476 UAT: Stage 1 Table standings carry — P / — R qualifications."""
    from backend.serializers import tournament_stage_payload

    db = SessionLocal()
    try:
        ensure_wbl_ladder(db)
        state = db.get(CurrentSeasonState, 1)
        season = int(state.season) if state is not None else 1
        events = _events(db, season)
        mid = next((row for row in events if int(row.family_tier or 0) == 5), None)
        assert mid is not None, "expected Tables V for — P / — R bands"
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == mid.id)
            .order_by(TournamentStage.stage_number)
        )
        assert stage is not None
        payload = tournament_stage_payload(db, stage, tournament=mid, include_games=False)
        standings = [
            row
            for group in payload.get("groups") or []
            for row in (group.get("standings") or [])
        ]
        assert standings, "Table stage must expose group standings"
        by_place = {
            int(row.get("standing") or row.get("pool_standing") or 0): row for row in standings
        }
        top = by_place.get(1) or standings[0]
        assert any(
            item.get("category") == "promotion" for item in (top.get("qualifications") or [])
        ), top
        bottom_place = max((place for place in by_place if place > 0), default=0)
        bottom = by_place.get(bottom_place) or standings[-1]
        assert any(
            item.get("category") == "relegation" for item in (bottom.get("qualifications") or [])
        ), bottom
        mid_row = by_place.get(6)
        if mid_row is not None:
            assert mid_row.get("qualifications") == []
        # Entries keep the same projection so PoolStandings rebuild-from-games still suffixes.
        entry_rows = [
            row
            for group in payload.get("groups") or []
            for row in (group.get("entries") or [])
        ]
        assert entry_rows
        assert all("qualifications" in row for row in entry_rows)
    finally:
        db.rollback()
        db.close()
