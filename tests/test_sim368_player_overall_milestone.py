"""SIM-368: BQ ladder milestone for having a player with overall > X."""

from __future__ import annotations

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    ladder_field_rows,
    ladder_kind_catalog,
    update_bq_ladder,
)
from backend.bq_recipes import recipe_label, recipe_met
from backend.database import SessionLocal
from backend.models import Player, PlayerSkills, Team, WorldMeta
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db


def test_recipe_met_uses_strict_greater_than() -> None:
    facts = NationLadderFacts(max_player_overall=75)
    assert recipe_met(facts, "player_overall", {"overall": 70})
    assert not recipe_met(facts, "player_overall", {"overall": 75})
    assert not recipe_met(facts, "player_overall", {"overall": 80})
    assert recipe_label("player_overall", {"overall": 70}) == "Have a player with overall > 70"


def test_catalog_offers_player_overall_preset() -> None:
    catalog = ladder_kind_catalog()
    preset = next(item for item in catalog if item["id"] == "player_overall")
    assert preset["kind"] == "player_overall"
    assert preset["label"] == "Have a player with overall > X"
    knob = next(item for item in preset["knobs"] if item["key"] == "overall")
    assert knob["default"] == 70


def test_collect_counts_nt_and_domestic_club_nationals() -> None:
    _reset_db()
    with SessionLocal() as db:
        home = _nation(db, name="Homeland", abbreviation="HOM")
        abroad = _nation(db, name="Abroad", abbreviation="ABR")
        home_league = _league(db, name="Home League", region="Homeland", abbr="HL")
        abroad_league = _league(db, name="Abroad League", region="Abroad", abbr="AL")
        home_club = _club(db, name="Home Club", country="Homeland", league_id=home_league.id, abbr="HC")
        abroad_club = _club(
            db, name="Abroad Club", country="Abroad", league_id=abroad_league.id, abbr="AC"
        )
        nt_team = Team(
            name="Homeland",
            nick_name="",
            abbreviation="HOM",
            country="Homeland",
            city="Homeland",
            league_id=None,
        )
        db.add(nt_team)
        db.flush()
        home_nt = Player(
            name="NT Star",
            team_id=nt_team.id,
            nation_id=home.id,
            position="CF",
            age=28,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
        )
        domestic = Player(
            name="Domestic Ace",
            team_id=home_club.id,
            nation_id=home.id,
            position="SP",
            age=26,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
        )
        diaspora = Player(
            name="Diaspora Star",
            team_id=abroad_club.id,
            nation_id=home.id,
            position="SS",
            age=27,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
        )
        foreign_on_home = Player(
            name="Import",
            team_id=home_club.id,
            nation_id=abroad.id,
            position="1B",
            age=29,
            debut_age=20,
            peak_age=28,
            bats="L",
            throws="L",
            is_active=True,
        )
        db.add_all([home_nt, domestic, diaspora, foreign_on_home])
        db.flush()
        db.add_all(
            [
                PlayerSkills(player_id=home_nt.id, season=2004, defense=50, overall=72),
                PlayerSkills(player_id=domestic.id, season=2004, defense=50, overall=68),
                PlayerSkills(player_id=diaspora.id, season=2004, defense=50, overall=90),
                PlayerSkills(player_id=foreign_on_home.id, season=2004, defense=50, overall=88),
            ]
        )
        update_bq_ladder(db, {"add": {"kind": "player_overall", "rung": 3, "overall": 70}})
        db.commit()

        snaps = {snap.name: snap for snap in collect_nation_ladder(db)}
        home_facts = snaps["Homeland"].facts
        assert home_facts.max_player_overall == 72
        assert recipe_met(home_facts, "player_overall", {"overall": 70})
        assert not recipe_met(home_facts, "player_overall", {"overall": 80})

        meta = db.get(WorldMeta, 1)
        added = [row for row in ladder_field_rows(meta.bq_ladder) if row["kind"] == "player_overall"]
        assert len(added) == 1
        assert added[0]["label"] == "Have a player with overall > 70"
        assert added[0]["rung"] == 3
