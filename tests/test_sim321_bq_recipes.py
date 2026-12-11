"""SIM-321: parameterized BQ ladder recipes. No named World Cup quarterfinal kind."""

from __future__ import annotations

from datetime import date

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    eligible_level_from_facts,
    ladder_field_rows,
    ladder_kind_catalog,
    resolve_rows,
    run_bq_auto_adjust,
    update_bq_ladder,
)
from backend.bq_recipes import SeasonFact, recipe_met
from backend.database import SessionLocal
from backend.models import (
    Game,
    NationRating,
    Player,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    WorldMeta,
)
from tests._custom_ladder_fixture import author_custom_ladder, canonical_custom_rows
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db


def _national(db, name: str) -> Team:
    team = Team(name=name, nick_name="", abbreviation=name[:3].upper(), country=name, city=name, league_id=None)
    db.add(team)
    db.flush()
    return team


def _event(
    db,
    *,
    name: str,
    prestige: int,
    champion: Team,
    others: list[Team],
    age_band: str | None = None,
    family_key: str | None = None,
    team_source: str = "national",
    event_type: str = "international",
) -> Tournament:
    field = [champion, *others]
    tournament = Tournament(
        name=name,
        abbreviation=name[:3].upper(),
        type=event_type,
        team_source=team_source,
        season=2004,
        phase="intl_phase_i",
        prestige=prestige,
        status="complete",
        entry_config={"team_count": len(field)},
        age_band=age_band,
        family_key=family_key,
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
            home_score=4,
            away_score=2,
            status="final",
            league_id=None,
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


def test_catalog_has_no_named_world_cup_quarterfinal_and_leak_is_not_a_row() -> None:
    catalog = ladder_kind_catalog()
    assert len(catalog) == 19
    blob = " ".join(f"{item['id']} {item['kind']} {item['label']}" for item in catalog).lower()
    assert "world cup" not in blob
    assert "quarterfinal" not in blob
    assert "neighbor" not in blob
    assert "leak" not in blob
    overall = next(item for item in catalog if item["id"] == "player_overall")
    assert overall["kind"] == "player_overall"
    assert "overall" in str(overall["label"]).lower()
    assert any(knob["key"] == "overall" for knob in overall["knobs"])
    rows = ladder_field_rows()
    assert rows == []
    assert all(row["kind"] != "world_cup_quarterfinal" for row in rows)
    assert all("world cup" not in str(row["label"]).lower() for row in rows)
    assert all(row["kind"] != "neighbor" for row in rows)
    custom = canonical_custom_rows()
    last_eight = next(row for row in custom if row["id"] == "extra_world_cup_quarterfinal")
    assert last_eight["kind"] == "event_result"
    assert last_eight["rung"] == 3
    assert last_eight["params"]["result"] == "last"
    assert last_eight["params"]["place"] == 8
    assert last_eight["params"]["prestige_min"] == 10
    assert last_eight["params"]["times"] == 1
    assert last_eight["params"]["team_source"] == "nt"
    assert last_eight["params"]["age_band"] == "open"
    resolved = {row.id: row for row in resolve_rows(custom)}
    assert resolved["extra_world_cup_quarterfinal"].kind == "event_result"
    assert resolved["extra_intl_win"].kind == "intl_wins"
    assert resolved["extra_found_league"].kind == "found_league"


def test_migrated_defaults_keep_the_old_rungs() -> None:
    rows = canonical_custom_rows()
    assert eligible_level_from_facts(NationLadderFacts(club_count=1), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(club_count=2), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(club_count=8), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(top4_large_field=True), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(win_large_field=True), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(top4_prestige_8_9=True), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(win_prestige_8_9=True), rows=rows) == 4
    # One prestige-10 finish does not borrow the 8–9 rung.
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_top4_count=1), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_top4_count=3), rows=rows) == 5
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_win_count=1), rows=rows) == 0
    assert eligible_level_from_facts(NationLadderFacts(prestige_10_win_count=2), rows=rows) == 6
    assert eligible_level_from_facts(NationLadderFacts(world_cup_quarterfinal=True), rows=rows) == 3
    assert eligible_level_from_facts(NationLadderFacts(nt_elo_level=1), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(nt_elo_level=6), rows=rows) == 6
    assert eligible_level_from_facts(NationLadderFacts(nt_elo=1600, nt_elo_games=1), rows=rows) == 1
    assert eligible_level_from_facts(NationLadderFacts(intl_win_count=1), rows=rows) == 2
    assert eligible_level_from_facts(NationLadderFacts(has_domestic_league=True), rows=rows) == 4

    stored = {
        "world_cup_quarterfinal": 5,
        "large_field_top4": 1,
        "prestige_10_top4": 5,
        "clubs_8": 3,
        "elo_1800": 3,
        "_extra": [
            {
                "id": "extra_oldwc",
                "kind": "world_cup_quarterfinal",
                "threshold": 1,
                "rung": 4,
                "enabled": True,
            }
        ],
    }
    rows = resolve_rows(stored)
    migrated = next(row for row in rows if row.id == "extra_oldwc")
    assert migrated.kind == "event_result"
    assert migrated.params["result"] == "last"
    assert migrated.params["place"] == 8
    assert migrated.params["prestige_min"] == 10
    assert migrated.params["team_source"] == "any"
    # The migrated legacy row is now the canonical last-eight recipe, so the
    # synthetic legacy fact satisfies that commissioner-authored row.
    assert eligible_level_from_facts(NationLadderFacts(world_cup_quarterfinal=True), rows=rows) == 4


def test_each_recipe_can_be_added() -> None:
    payloads = [
        {"kind": "top_at_prestige", "rung": 1, "place": 6, "prestige_min": 7, "times": 2},
        {"kind": "win_prestige", "rung": 2, "prestige_min": 6, "times": 2},
        {"kind": "reach_last", "rung": 3, "place": 16, "prestige_min": 9, "times": 2},
        {"kind": "field_place", "rung": 1, "place": 3, "field_min": 12},
        {"kind": "clubs", "rung": 2, "count": 12},
        {"kind": "clubs_in_league", "rung": 3, "count": 3, "prestige_min": 7},
        {"kind": "found_league", "rung": 4, "min_clubs": 6, "prestige_min": 7},
        {"kind": "league_table", "rung": 2, "place": 2, "prestige_min": 6, "times": 2},
        {"kind": "club_reach", "rung": 4, "prestige_min": 9, "times": 2},
        {"kind": "elo", "rung": 1, "rating": 1550},
        {"kind": "host", "rung": 3, "prestige_min": 7, "times": 2},
        {"kind": "intl_wins", "rung": 5, "wins": 4, "opponent_elo_min": 1700},
        {"kind": "players_on_rosters", "rung": 2, "count": 3, "prestige_min": 9},
        {"kind": "player_overall", "rung": 4, "overall": 75},
        {"kind": "promotion", "rung": 3, "prestige_min": 9},
        {"kind": "family_place", "rung": 4, "place": 2, "prestige_min": 7},
        {"kind": "youth_place", "rung": 5, "place": 2, "prestige_min": 6},
        {"kind": "consecutive", "rung": 6, "inner": "clubs", "years": 4, "count": 5},
    ]
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        for payload in payloads:
            update_bq_ladder(db, {"add": payload})
        db.commit()
        meta = db.get(WorldMeta, 1)
        added = [row for row in ladder_field_rows(meta.bq_ladder) if row["builtin"] is False]
        assert len(added) == 18
        assert {row["rung"] for row in added} <= {0, 1, 2, 3, 4, 5, 6}
        assert all(row["kind"] != "world_cup_quarterfinal" for row in added)
        overall_row = next(row for row in added if row["kind"] == "player_overall")
        assert overall_row["label"] == "Have a player with overall > 75"
        assert overall_row["params"]["overall"] == 75


def test_last_eight_counts_without_a_world_cup_name_and_ignores_a_two_team_final() -> None:
    _reset_db()
    with SessionLocal() as db:
        for index in range(8):
            _nation(db, name=f"Side{index}", abbreviation=f"S{index}")
        teams = [_national(db, f"Side{index}") for index in range(8)]
        cup = Tournament(
            name="Global Classic",
            abbreviation="GC",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=10,
            status="complete",
            entry_config={"team_count": 8},
        )
        db.add(cup)
        db.flush()
        stage = TournamentStage(
            tournament_id=cup.id,
            stage_number=1,
            name="Knockout",
            format="single_elim",
            status="complete",
        )
        db.add(stage)
        db.flush()
        for index, (left, right) in enumerate(((0, 1), (2, 3), (4, 5), (6, 7))):
            game = Game(
                season=2004,
                date=date(2004, 10, index + 1),
                home_team_id=teams[left].id,
                away_team_id=teams[right].id,
                home_score=3,
                away_score=1,
                status="final",
                tournament_id=cup.id,
                game_type="tournament",
            )
            db.add(game)
            db.flush()
            db.add(
                TournamentGame(
                    stage_id=stage.id,
                    game_id=game.id,
                    round_number=1,
                    bracket_slot=f"W-R1-M{index + 1}",
                    home_team_id=teams[left].id,
                    away_team_id=teams[right].id,
                )
            )
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Side0"].facts.world_cup_quarterfinal is True
        assert snaps["Side0"].eligible_level == 3
        assert recipe_met(
            snaps["Side0"].facts,
            "event_result",
            {
                "result": "last",
                "place": 8,
                "prestige_min": 10,
                "times": 1,
                "age_band": "open",
                "team_source": "nt",
                "family": False,
            },
        )


def test_youth_and_senior_recipes_ignore_each_other() -> None:
    _reset_db()
    with SessionLocal() as db:
        _nation(db, name="Seniorland", abbreviation="SEN")
        _nation(db, name="Youthland", abbreviation="YOU")
        _nation(db, name="Filler", abbreviation="FIL")
        senior = _national(db, "Seniorland")
        youth = _national(db, "Youthland")
        filler = _national(db, "Filler")
        _event(db, name="Senior Cup", prestige=9, champion=senior, others=[filler])
        _event(db, name="Under 18 Cup", prestige=9, champion=youth, others=[filler], age_band="u18")
        update_bq_ladder(
            db,
            {"add": {"kind": "youth_place", "rung": 6, "place": 1, "prestige_min": 9, "times": 1}},
        )
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        assert snaps["Seniorland"].facts.win_prestige_8_9 is True
        assert snaps["Youthland"].facts.win_prestige_8_9 is False
        assert snaps["Seniorland"].eligible_level == 4
        assert snaps["Youthland"].eligible_level == 6
        senior_only = {
            "result": "place",
            "place": 1,
            "prestige_min": 8,
            "prestige_max": 9,
            "times": 1,
            "age_band": "senior",
            "team_source": "any",
            "family": False,
        }
        youth_only = {
            "result": "place",
            "place": 1,
            "prestige_min": 9,
            "times": 1,
            "age_band": "youth",
            "team_source": "any",
            "family": False,
        }
        assert recipe_met(snaps["Seniorland"].facts, "event_result", senior_only)
        assert not recipe_met(snaps["Seniorland"].facts, "event_result", youth_only)
        assert recipe_met(snaps["Youthland"].facts, "event_result", youth_only)
        assert not recipe_met(snaps["Youthland"].facts, "event_result", senior_only)


def test_family_recipe_ignores_a_non_family_cup_of_the_same_prestige() -> None:
    _reset_db()
    with SessionLocal() as db:
        _nation(db, name="Family Nation", abbreviation="FAM")
        _nation(db, name="Open Nation", abbreviation="OPN")
        _nation(db, name="Other", abbreviation="OTH")
        family_nt = _national(db, "Family Nation")
        open_nt = _national(db, "Open Nation")
        other = _national(db, "Other")
        _event(db, name="Conference I", prestige=9, champion=family_nt, others=[other], family_key="wbl")
        _event(db, name="Open Cup", prestige=9, champion=open_nt, others=[other])
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        family = {
            "result": "place",
            "place": 1,
            "prestige_min": 9,
            "times": 1,
            "age_band": "senior",
            "team_source": "any",
            "family": True,
        }
        assert recipe_met(snaps["Family Nation"].facts, "event_result", family)
        assert not recipe_met(snaps["Open Nation"].facts, "event_result", family)


def test_club_reach_fires_when_only_a_club_is_in_the_field() -> None:
    _reset_db()
    with SessionLocal() as db:
        _nation(db, name="Clubland", abbreviation="CLB")
        _nation(db, name="Only NT", abbreviation="ONT")
        league = _league(db, name="Clubland League", region="Ocean", abbr="CLL")
        league.prestige = 4
        club = _club(db, name="Clubland FC", country="Clubland", league_id=league.id, abbr="CFC")
        nt = _national(db, "Only NT")
        tournament = Tournament(
            name="GAC Style",
            abbreviation="GAC",
            type="international",
            team_source="club",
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
            name="Field",
            format="group",
            status="complete",
        )
        db.add(stage)
        db.flush()
        db.add_all(
            [
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=club.id,
                    seed=1,
                    status="active",
                ),
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=nt.id,
                    seed=2,
                    status="active",
                ),
            ]
        )
        db.commit()
        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        reach = {
            "result": "reach",
            "prestige_min": 9,
            "times": 1,
            "age_band": "senior",
            "team_source": "club",
            "family": False,
        }
        assert recipe_met(snaps["Clubland"].facts, "event_result", reach)
        assert not recipe_met(snaps["Only NT"].facts, "event_result", reach)


def test_other_recipe_kinds_read_clubs_tables_host_talent_and_streaks() -> None:
    _reset_db()
    with SessionLocal() as db:
        home = _nation(db, name="Homeland", abbreviation="HOM")
        rival = _nation(db, name="Rival", abbreviation="RIV")
        high = _league(db, name="High League", region="Homeland", abbr="HIG")
        high.prestige = 9
        low = _league(db, name="Low League", region="Ocean", abbr="LOW")
        low.prestige = 3
        clubs = [_club(db, name=f"Home {index}", country="Homeland", league_id=high.id, abbr=f"H{index}") for index in range(3)]
        promoted = clubs[0]
        for season in (2002, 2003, 2004):
            db.add(
                TeamSeasonHistory(
                    team_id=promoted.id,
                    season=season,
                    league_id=high.id,
                    wins=20,
                    losses=4,
                    final_standing=1,
                    movement="promoted" if season == 2004 else "stayed",
                )
            )
        for club in clubs[1:]:
            db.add(
                TeamSeasonHistory(
                    team_id=club.id,
                    season=2004,
                    league_id=high.id,
                    wins=10,
                    losses=10,
                    final_standing=4,
                    movement="stayed",
                )
            )
        db.add(
            Player(
                name="Export",
                team_id=promoted.id,
                nation_id=home.id,
                position="SS",
                age=24,
                debut_age=20,
                peak_age=27,
                bats="R",
                throws="R",
                is_active=True,
            )
        )
        hosted = Tournament(
            name="Hosted Classic",
            abbreviation="HST",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=8,
            status="complete",
            host_nation_id=home.id,
            entry_config={"team_count": 2},
        )
        db.add(hosted)
        home_nt = _national(db, "Homeland")
        rival_nt = _national(db, "Rival")
        db.add(NationRating(nation_id=rival.id, rating=1800, games_played=10, legacy_points=0))
        _event(db, name="Finals", prestige=8, champion=home_nt, others=[rival_nt])
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        facts = snaps["Homeland"].facts
        assert recipe_met(facts, "clubs_in_league", {"count": 3, "prestige_min": 9})
        assert not recipe_met(facts, "clubs_in_league", {"count": 3, "prestige_min": 10})
        assert recipe_met(facts, "found_league", {"min_clubs": 3, "prestige_min": 9})
        assert recipe_met(facts, "league_table", {"place": 1, "prestige_min": 9, "times": 3})
        assert recipe_met(facts, "host", {"prestige_min": 8, "times": 1})
        assert recipe_met(facts, "players_on_rosters", {"count": 1, "prestige_min": 9})
        assert recipe_met(facts, "promotion", {"prestige_min": 9})
        assert recipe_met(
            facts,
            "intl_wins",
            {"wins": 1, "opponent_elo_min": 1700, "prestige_min": 8},
        )
        assert not recipe_met(
            facts,
            "intl_wins",
            {"wins": 1, "opponent_elo_min": 1900, "prestige_min": None},
        )
        streak = SeasonFact(season=2002, club_count=3)
        facts.seasons = [
            SeasonFact(season=2002, club_count=3, club_prestiges=(9, 9, 9), table=((1, 9),)),
            SeasonFact(season=2003, club_count=3, club_prestiges=(9,), table=((1, 9),)),
            SeasonFact(season=2004, club_count=3, club_prestiges=(9, 9, 9), table=((1, 9),)),
        ]
        assert recipe_met(facts, "consecutive", {"inner": "clubs", "years": 3, "count": 3})
        assert recipe_met(
            facts,
            "consecutive",
            {"inner": "league_table", "years": 3, "place": 1, "prestige_min": 9},
        )
        assert not recipe_met(facts, "consecutive", {"inner": "clubs", "years": 4, "count": 3})
        assert streak.club_count == 3


def test_nt_top16_at_prestige_10_from_deep_place_facts() -> None:
    """SIM-425: place > 4 from winners-tree depth; Top 16 @ prestige ≥ 10 matches R16 exits."""
    _reset_db()
    with SessionLocal() as db:
        teams = []
        for index in range(16):
            name = f"Nation{index}"
            _nation(db, name=name, abbreviation=f"N{index}", baseball_quality=0)
            teams.append(_national(db, name))
        _nation(db, name="EarlyOut", abbreviation="EAR", baseball_quality=0)
        early = _national(db, "EarlyOut")
        r16_loser = teams[15]
        cup = Tournament(
            name="Prestige Classic",
            abbreviation="PC",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=10,
            status="complete",
            entry_config={"team_count": 16},
        )
        db.add(cup)
        db.flush()
        prelim = TournamentStage(
            tournament_id=cup.id,
            stage_number=1,
            name="Prelim",
            format="single_elim",
            status="complete",
        )
        knockout = TournamentStage(
            tournament_id=cup.id,
            stage_number=2,
            name="Knockout",
            format="single_elim",
            status="complete",
        )
        db.add_all([prelim, knockout])
        db.flush()
        # Early exit: only appears on the prelim stage, never the final winners tree.
        prelim_game = Game(
            season=2004,
            date=date(2004, 9, 1),
            home_team_id=teams[0].id,
            away_team_id=early.id,
            home_score=5,
            away_score=1,
            status="final",
            tournament_id=cup.id,
            game_type="tournament",
        )
        db.add(prelim_game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=prelim.id,
                game_id=prelim_game.id,
                round_number=1,
                bracket_slot="W-R1-M1",
                home_team_id=teams[0].id,
                away_team_id=early.id,
            )
        )
        # Round of 16 on the final stage (field of 16). Home wins → teams[8..] are R16 exits.
        for index in range(8):
            home = teams[index]
            away = teams[index + 8]
            game = Game(
                season=2004,
                date=date(2004, 10, index + 1),
                home_team_id=home.id,
                away_team_id=away.id,
                home_score=4,
                away_score=1,
                status="final",
                tournament_id=cup.id,
                game_type="tournament",
            )
            db.add(game)
            db.flush()
            db.add(
                TournamentGame(
                    stage_id=knockout.id,
                    game_id=game.id,
                    round_number=1,
                    bracket_slot=f"W-R1-M{index + 1}",
                    home_team_id=home.id,
                    away_team_id=away.id,
                )
            )
        # Quarters → semis → final so champion / deeper places resolve.
        day = 20
        advancing = teams[:8]
        round_number = 2
        while len(advancing) > 1:
            nxt = []
            for index in range(0, len(advancing), 2):
                home = advancing[index]
                away = advancing[index + 1]
                game = Game(
                    season=2004,
                    date=date(2004, 10, day),
                    home_team_id=home.id,
                    away_team_id=away.id,
                    home_score=3,
                    away_score=2,
                    status="final",
                    tournament_id=cup.id,
                    game_type="tournament",
                )
                db.add(game)
                db.flush()
                db.add(
                    TournamentGame(
                        stage_id=knockout.id,
                        game_id=game.id,
                        round_number=round_number,
                        bracket_slot=f"W-R{round_number}-M{index // 2 + 1}",
                        home_team_id=home.id,
                        away_team_id=away.id,
                    )
                )
                nxt.append(home)
                day += 1
            advancing = nxt
            round_number += 1

        # Prestige < 10 finish must not count for this milestone.
        low_prestige = Tournament(
            name="Low Classic",
            abbreviation="LC",
            type="international",
            team_source="national",
            season=2004,
            phase="intl_phase_i",
            prestige=9,
            status="complete",
            entry_config={"team_count": 2},
        )
        db.add(low_prestige)
        db.flush()
        low_stage = TournamentStage(
            tournament_id=low_prestige.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
        )
        db.add(low_stage)
        db.flush()
        low_game = Game(
            season=2004,
            date=date(2004, 11, 1),
            home_team_id=early.id,
            away_team_id=teams[0].id,
            home_score=6,
            away_score=0,
            status="final",
            tournament_id=low_prestige.id,
            game_type="tournament",
        )
        db.add(low_game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=low_stage.id,
                game_id=low_game.id,
                round_number=1,
                bracket_slot="W-R1-M1",
                home_team_id=early.id,
                away_team_id=teams[0].id,
            )
        )

        # Club twin at prestige 10 must not satisfy team_source=nt.
        club_nation = _nation(db, name="ClubHost", abbreviation="CLH", baseball_quality=0)
        league = _league(db, name="Host League", region="Ocean", abbr="HSL")
        club = _club(db, name="Host FC", country="ClubHost", league_id=league.id, abbr="HFC")
        other_club = _club(db, name="Visitor FC", country="Nation0", league_id=league.id, abbr="VFC")
        club_cup = Tournament(
            name="Club Prestige",
            abbreviation="CP",
            type="international",
            team_source="club",
            season=2004,
            phase="intl_phase_i",
            prestige=10,
            status="complete",
            entry_config={"team_count": 2},
        )
        db.add(club_cup)
        db.flush()
        club_stage = TournamentStage(
            tournament_id=club_cup.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
        )
        db.add(club_stage)
        db.flush()
        club_game = Game(
            season=2004,
            date=date(2004, 11, 2),
            home_team_id=club.id,
            away_team_id=other_club.id,
            home_score=2,
            away_score=1,
            status="final",
            tournament_id=club_cup.id,
            game_type="tournament",
        )
        db.add(club_game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=club_stage.id,
                game_id=club_game.id,
                round_number=1,
                bracket_slot="W-R1-M1",
                home_team_id=club.id,
                away_team_id=other_club.id,
            )
        )

        update_bq_ladder(
            db,
            {
                "use_builtins": False,
                "add": {
                    "kind": "top_at_prestige",
                    "rung": 2,
                    "place": 16,
                    "prestige_min": 10,
                    "times": 1,
                    "age_band": "open",
                    "team_source": "nt",
                },
            },
        )
        # Isolate the top16 custom row: premade canonical rows are not part of
        # this scenario anymore (SIM-488). Remove the canonical fixture and
        # keep only the commissioner-added top-16 row.
        meta = db.get(WorldMeta, 1)
        kept = [
            row
            for row in (meta.bq_ladder or {}).get("_extra", [])
            if row.get("kind") == "event_result"
            and row.get("params", {}).get("place") == 16
        ]
        meta.bq_ladder = {**(meta.bq_ladder or {}), "_extra": kept}
        db.commit()
        assert [row["key"] for row in ladder_field_rows(meta.bq_ladder)] == [row["id"] for row in kept]

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        r16_event = next(
            event
            for event in snaps[r16_loser.name].facts.events
            if event.team_source == "nt" and int(event.prestige) == 10
        )
        assert r16_event.place is not None and int(r16_event.place) <= 16
        assert 16 in set(r16_event.reached_exact)

        top16 = {
            "result": "place",
            "place": 16,
            "prestige_min": 10,
            "times": 1,
            "age_band": "open",
            "team_source": "nt",
            "family": False,
        }
        assert recipe_met(snaps[r16_loser.name].facts, "event_result", top16)
        assert snaps[r16_loser.name].eligible_level == 2
        assert not recipe_met(snaps["EarlyOut"].facts, "event_result", top16)
        assert snaps["EarlyOut"].eligible_level == 0
        assert not recipe_met(snaps[club_nation.name].facts, "event_result", top16)

        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        climber = next(row for row in preview["changed"] if row["name"] == r16_loser.name)
        assert climber["eligible"] == 2
        assert any(
            "Top 16" in reason["detail"] and "prestige ≥ 10" in reason["detail"] for reason in climber["reasons"]
        )
        assert all(row["name"] != "EarlyOut" for row in preview["changed"])


def test_dry_run_still_does_not_write_and_leak_stays_off_the_ladder() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = _nation(db, name="Preview", abbreviation="PRV", baseball_quality=0)
        league = _league(db, name="Preview League", region="Ocean", abbr="PRV")
        _club(db, name="Preview Club", country="Preview", league_id=league.id, abbr="PRC")
        db.commit()
        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        db.commit()
        db.refresh(nation)
        assert preview["dry_run"] is True
        assert nation.baseball_quality == 0
        assert all(row["kind"] != "neighbor" for row in ladder_field_rows())
