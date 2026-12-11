"""FILE GUIDE
SIM-243: Neutral sites / hosting selection.

Commissioner sets per-edition host sites (zero, one, or many co-hosts);
tournament games stamp those venues; next recurring edition clears edition
hosts while keeping the city pool.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload, update_tournament_from_payload
from backend.database import SessionLocal
from backend.game_venue import stamp_game_venue
from backend.models import Ballpark, Game, Nation, Team, Tournament, TournamentBallparkSlot, TournamentStage
from backend.seed import reset_database, seed_database
from backend.serializers import tournament_payload
from backend.tournament_host_selection import apply_edition_host_venue, host_club_conflict_warning
from backend.tournament_hosts import TOURNAMENT_HOST_CONFIG
from backend.tournament_recurrence import build_clone_payload


def _minimal_stage() -> dict:
    return {
        "stage_number": 1,
        "name": "Final",
        "format": "single_elim",
        "config": {"team_count": 2},
        "groups": [],
    }


def _host_sites_payload(nation_id: int, *park_ids: int) -> list[dict]:
    if not park_ids:
        return [{"nation_id": nation_id, "ballpark_id": None}]
    return [
        {"nation_id": nation_id, "ballpark_id": park_id}
        for park_id in park_ids
    ]


def test_edition_host_stamps_game_venue_and_survives_payload() -> None:
    """Setting host_ballpark_id stamps tournament games at that park."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        assert park is not None
        nation = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert nation is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        assert len(teams) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Host Site Cup",
                "abbreviation": "HSC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_cities": TOURNAMENT_HOST_CONFIG["WC"]["host_cities"][:4],
                "host_city_rotation": "per_event",
                "host_sites": _host_sites_payload(nation.id, park.id),
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        game = Game(
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(2026, 6, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        db.add(game)
        db.flush()
        stamp_game_venue(db, game)
        db.commit()

        assert game.home_venue_city == park.city
        assert game.venue_country == park.country

        payload = tournament_payload(tournament, db)
        assert payload["host_ballpark_id"] == park.id
        assert payload["host_nation_id"] == nation.id
        assert payload["host_site"]
        assert park.name in payload["host_site"]
        assert len(payload["host_sites"]) == 1
        assert payload["host_cities"]
    finally:
        db.close()


def test_multiple_parks_rotate_across_games() -> None:
    """Two edition parks rotate per game index."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park_a = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        park_b = db.scalar(
            select(Ballpark).where(Ballpark.city == "Seoul", Ballpark.country == "South Korea")
        )
        assert park_a is not None and park_b is not None
        nation_jp = db.scalar(select(Nation).where(Nation.name == "Japan"))
        nation_kr = db.scalar(select(Nation).where(Nation.name == "South Korea"))
        assert nation_jp is not None and nation_kr is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        assert len(teams) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Co-Host Cup",
                "abbreviation": "CHC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_sites": [
                    {"nation_id": nation_jp.id, "ballpark_id": park_a.id},
                    {"nation_id": nation_kr.id, "ballpark_id": park_b.id},
                ],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        venues: list[tuple[str, str]] = []
        for day in range(1, 5):
            game = Game(
                home_team_id=teams[0].id,
                away_team_id=teams[1].id,
                date=date(2026, 6, day),
                season=2026,
                status="scheduled",
                game_type="tournament",
                tournament_id=tournament.id,
            )
            db.add(game)
            db.flush()
            stamp_game_venue(db, game)
            venues.append((game.home_venue_city, game.venue_country))
        db.commit()

        assert venues[0] == (park_a.city, park_a.country)
        assert venues[1] == (park_b.city, park_b.country)
        assert venues[2] == (park_a.city, park_a.country)
        assert venues[3] == (park_b.city, park_b.country)

        payload = tournament_payload(tournament, db)
        assert len(payload["host_sites"]) == 2
        assert park_a.name in payload["host_site"]
        assert park_b.name in payload["host_site"]
    finally:
        db.close()


def test_next_edition_clears_host_without_rewriting_pool() -> None:
    """Clone keeps host_cities template but clears per-edition host list."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park_a = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        park_b = db.scalar(
            select(Ballpark).where(Ballpark.city == "Seoul", Ballpark.country == "South Korea")
        )
        assert park_a is not None and park_b is not None
        nation_a = db.scalar(select(Nation).where(Nation.name == "Japan"))
        nation_b = db.scalar(select(Nation).where(Nation.name == "South Korea"))
        assert nation_a is not None and nation_b is not None

        pool = TOURNAMENT_HOST_CONFIG["WC"]["host_cities"][:5]
        source = create_tournament_from_payload(
            db,
            {
                "name": "World Host Classic",
                "abbreviation": "WHC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "is_recurring": True,
                "recurrence_years": 4,
                "host_cities": pool,
                "host_city_rotation": "per_event",
                "host_sites": [
                    {"nation_id": nation_a.id, "ballpark_id": park_a.id},
                    {"nation_id": nation_b.id, "ballpark_id": park_b.id},
                ],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        clone_payload = build_clone_payload(db, source, season=2030)
        assert clone_payload["host_cities"] == pool
        assert clone_payload["host_sites"] is None
        assert clone_payload["host_nation_ids"] is None
        assert clone_payload["host_ballpark_ids"] is None
        assert clone_payload["host_nation_id"] is None
        assert clone_payload["host_ballpark_id"] is None
        source_slots = list(
            db.scalars(
                select(TournamentBallparkSlot).where(
                    TournamentBallparkSlot.tournament_id == source.id
                )
            )
        )
        assert len(source_slots) == 2

        next_edition = create_tournament_from_payload(db, clone_payload)
        db.flush()
        clone_slots = list(
            db.scalars(
                select(TournamentBallparkSlot).where(
                    TournamentBallparkSlot.tournament_id == next_edition.id
                )
            )
        )
        assert clone_slots == []
        update_tournament_from_payload(
            db,
            next_edition.id,
            {
                "host_sites": [{"nation_id": nation_b.id, "ballpark_id": park_b.id}],
            },
        )
        db.commit()

        refreshed = db.get(Tournament, next_edition.id)
        assert refreshed is not None
        assert refreshed.host_ballpark_id == park_b.id
        assert refreshed.host_nation_id == nation_b.id
        assert refreshed.host_sites == [{"nation_id": nation_b.id, "ballpark_id": park_b.id}]
        assert refreshed.host_cities == pool
        assert source.host_ballpark_id == park_a.id
        assert len(source.host_sites or []) == 2
    finally:
        db.close()


def test_host_club_conflict_warning_when_park_is_club_home() -> None:
    """Warn when any selected host park is bound to an active club."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        club = db.scalar(
            select(Team).where(Team.league_id.is_not(None), Team.ballpark_id.is_not(None)).limit(1)
        )
        assert club is not None and club.ballpark_id is not None
        neutral = db.scalar(
            select(Ballpark).where(Ballpark.id != club.ballpark_id).limit(1)
        )
        assert neutral is not None
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Conflict Cup",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_sites": [
                    {"nation_id": None, "ballpark_id": neutral.id},
                    {"nation_id": None, "ballpark_id": club.ballpark_id},
                ],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        warning = host_club_conflict_warning(db, tournament)
        assert warning
        assert club.name in warning
        payload = tournament_payload(tournament, db)
        assert payload["host_conflict_warning"]
        assert club.name in payload["host_conflict_warning"]
    finally:
        db.close()


def test_scalar_host_fields_still_stamp_and_mirror_slot_zero() -> None:
    """Legacy host_nation_id / host_ballpark_id still create a one-site edition."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        nation = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert park is not None and nation is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Scalar Host Cup",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_nation_id": nation.id,
                "host_ballpark_id": park.id,
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        assert tournament.host_sites == [{"nation_id": nation.id, "ballpark_id": park.id}]
        slots = list(
            db.scalars(
                select(TournamentBallparkSlot).where(
                    TournamentBallparkSlot.tournament_id == tournament.id
                )
            )
        )
        assert len(slots) == 1
        assert slots[0].ballpark_id == park.id
        game = Game(
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(2026, 6, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        db.add(game)
        db.flush()
        stamp_game_venue(db, game)
        assert game.home_venue_city == park.city
        payload = tournament_payload(tournament, db)
        assert payload["host_nation_ids"] == [nation.id]
        assert payload["host_ballpark_ids"] == [park.id]
    finally:
        db.close()


def test_multi_nation_payload_and_id_lists() -> None:
    """Co-host nations round-trip on payload, including host_nation_ids lists."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        japan = db.scalar(select(Nation).where(Nation.name == "Japan"))
        korea = db.scalar(select(Nation).where(Nation.name == "South Korea"))
        assert japan is not None and korea is not None
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Two Nations Cup",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_nation_ids": [japan.id, korea.id],
                "host_ballpark_ids": [None, None],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        payload = tournament_payload(tournament, db)
        assert payload["host_nation_ids"] == [japan.id, korea.id]
        assert len(payload["host_sites"]) == 2
        assert payload["host_nation_id"] == japan.id
        assert payload["host_ballpark_id"] is None
        assert japan.name in payload["host_site"]
        assert korea.name in payload["host_site"]
    finally:
        db.close()


def test_empty_host_falls_back_to_host_cities_pool() -> None:
    """No authored hosts means stamp_game_venue uses the host_cities rotator."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        pool = TOURNAMENT_HOST_CONFIG["WC"]["host_cities"][:4]
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Pool Host Cup",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_cities": pool,
                "host_city_rotation": "per_event",
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        game = Game(
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(2026, 8, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        db.add(game)
        db.flush()
        stamp_game_venue(db, game)
        cities = {(row["city"], row["country"]) for row in pool}
        assert (game.home_venue_city, game.venue_country) in cities
    finally:
        db.close()


def test_nation_only_host_stamps_country_without_park() -> None:
    """Nation-only co-host stamps venue country without a ballpark."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        nation = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert nation is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        assert len(teams) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Nation Host Cup",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_sites": [{"nation_id": nation.id, "ballpark_id": None}],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        game = Game(
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(2026, 7, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        db.add(game)
        db.flush()
        stamp_game_venue(db, game)
        db.commit()

        assert game.home_venue_city is None
        assert game.venue_country == nation.name
    finally:
        db.close()


def test_tournament_game_index_allows_unpersisted_game_id() -> None:
    """Prior-game counting must not compare Game.id to None (SQLAlchemy ArgumentError)."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Index Probe Cup",
                "abbreviation": "IPC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        from backend.ballpark_rotation import tournament_game_index

        game = Game(
            home_team_id=1,
            away_team_id=2,
            date=date(2026, 8, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        assert game.id is None
        assert tournament_game_index(db, game, tournament.id) == 0
    finally:
        db.close()


def _two_stages() -> list[dict]:
    return [
        {
            "stage_number": 1,
            "name": "Group Stage",
            "format": "pool_play",
            "config": {"team_count": 4},
            "groups": [{"name": "Group A"}],
        },
        {
            "stage_number": 2,
            "name": "Knockout",
            "format": "single_elim",
            "config": {"team_count": 2},
            "groups": [],
        },
    ]


def test_stage_tagged_hosts_stamp_only_that_stage() -> None:
    """Pool games stay at the pool host; knockout games stay at the knockout host."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park_a = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        park_b = db.scalar(
            select(Ballpark).where(Ballpark.city == "Seoul", Ballpark.country == "South Korea")
        )
        assert park_a is not None and park_b is not None
        nation_jp = db.scalar(select(Nation).where(Nation.name == "Japan"))
        nation_kr = db.scalar(select(Nation).where(Nation.name == "South Korea"))
        assert nation_jp is not None and nation_kr is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Stage Host Cup",
                "abbreviation": "SHC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "host_sites": [
                    {
                        "nation_id": nation_jp.id,
                        "ballpark_id": park_a.id,
                        "stage_number": 1,
                        "stage_scope": "stage",
                    },
                    {
                        "nation_id": nation_kr.id,
                        "ballpark_id": park_b.id,
                        "stage_number": 2,
                        "stage_scope": "stage",
                    },
                ],
                "stages": _two_stages(),
            },
        )
        db.commit()
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        assert [stage.stage_number for stage in stages] == [1, 2]

        venues: list[tuple[str | None, str | None]] = []
        for day, stage in ((1, stages[0]), (2, stages[0]), (3, stages[1])):
            game = Game(
                home_team_id=teams[0].id,
                away_team_id=teams[1].id,
                date=date(2026, 6, day),
                season=2026,
                status="scheduled",
                game_type="tournament",
                tournament_id=tournament.id,
            )
            db.add(game)
            db.flush()
            stamp_game_venue(db, game, stage=stage)
            venues.append((game.home_venue_city, game.venue_country))
        db.commit()

        assert venues[0] == (park_a.city, park_a.country)
        assert venues[1] == (park_a.city, park_a.country)
        assert venues[2] == (park_b.city, park_b.country)

        payload = tournament_payload(tournament, db)
        assert payload["host_sites"][0]["stage_name"] == "Group Stage"
        assert payload["host_sites"][1]["stage_name"] == "Knockout"
        assert "bid" not in payload
    finally:
        db.close()


def test_advance_clone_takes_next_pool_city_and_clear_stays_empty() -> None:
    """Advance fills the next edition; Clear still drops the edition host list."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park_a = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        park_b = db.scalar(
            select(Ballpark).where(Ballpark.city == "Seoul", Ballpark.country == "South Korea")
        )
        assert park_a is not None and park_b is not None
        nation_a = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert nation_a is not None
        pool = [
            {"city": "Tokyo", "country": "Japan"},
            {"city": "Seoul", "country": "South Korea"},
        ]
        advancing = create_tournament_from_payload(
            db,
            {
                "name": "Advance Cup",
                "abbreviation": "ADV",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "is_recurring": True,
                "recurrence_years": 4,
                "host_cities": pool,
                "host_city_rotation": "per_event",
                "host_recurrence": "advance",
                "host_sites": [
                    {
                        "nation_id": nation_a.id,
                        "ballpark_id": park_a.id,
                        "stage_number": 1,
                        "stage_scope": "stage",
                    }
                ],
                "stages": [_minimal_stage()],
            },
        )
        clearing = create_tournament_from_payload(
            db,
            {
                "name": "Clear Cup",
                "abbreviation": "CLR",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "is_recurring": True,
                "recurrence_years": 4,
                "host_cities": pool,
                "host_recurrence": "clear",
                "host_sites": [{"nation_id": nation_a.id, "ballpark_id": park_a.id}],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()

        advanced = build_clone_payload(db, advancing, season=2030)
        assert advanced["host_recurrence"] == "advance"
        assert advanced["host_cities"] == pool
        assert advanced["host_sites"] == [
            {
                "nation_id": db.scalar(select(Nation).where(Nation.name == "South Korea")).id,
                "ballpark_id": park_b.id,
                "stage_number": 1,
                "stage_scope": "stage",
            }
        ]
        assert advanced.get("host_bids") is None

        cleared = build_clone_payload(db, clearing, season=2030)
        assert cleared["host_recurrence"] == "clear"
        assert cleared["host_sites"] is None
        assert cleared["host_cities"] == pool
    finally:
        db.close()


def test_seeded_world_cup_defaults_to_advance() -> None:
    """WC with no recurrence choice fills the next edition from the host pool."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park_b = db.scalar(
            select(Ballpark).where(Ballpark.city == "Seoul", Ballpark.country == "South Korea")
        )
        assert park_b is not None
        pool = [
            {"city": "Tokyo", "country": "Japan"},
            {"city": "Seoul", "country": "South Korea"},
        ]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup",
                "abbreviation": "WC",
                "type": "international",
                "team_source": "national",
                "season": 2026,
                "phase": "intl_phase_ii",
                "is_recurring": True,
                "recurrence_years": 4,
                "host_cities": pool,
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        assert tournament.host_recurrence == "advance"
        clone_payload = build_clone_payload(db, tournament, season=2030)
        assert clone_payload["host_recurrence"] == "advance"
        assert clone_payload["host_sites"]
        assert clone_payload["host_sites"][0]["ballpark_id"] == park_b.id
    finally:
        db.close()


def test_home_ballpark_series_skips_edition_host_stamp() -> None:
    """World Series / GAC-style abbreviations do not use neutral host sites."""
    reset_database()
    seed_database(force=True)
    db = SessionLocal()
    try:
        park = db.scalar(
            select(Ballpark).where(Ballpark.city == "Tokyo", Ballpark.country == "Japan")
        )
        nation = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert park is not None and nation is not None
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Global Amateur Championship",
                "abbreviation": "GAC",
                "type": "gac",
                "team_source": "club",
                "season": 2026,
                "phase": "postseason_ii",
                "host_sites": [{"nation_id": nation.id, "ballpark_id": park.id}],
                "stages": [_minimal_stage()],
            },
        )
        db.commit()
        payload = tournament_payload(tournament, db)
        assert payload["host_uses_home_ballparks"] is True
        assert payload["host_recurrence"] == "clear"
        game = Game(
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(2026, 10, 1),
            season=2026,
            status="scheduled",
            game_type="tournament",
            tournament_id=tournament.id,
        )
        db.add(game)
        db.flush()
        assert apply_edition_host_venue(db, game, tournament) is False
    finally:
        db.close()
