"""SIM-224 / SIM-516: free-agent pool, utility offseason signings, commissioner override."""

from __future__ import annotations

import random
from collections import Counter
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import League, Nation, Player, PlayerSkills, Team, TransactionLog
from backend.sim.development import TARGET_ROSTER_SHAPE
from backend.sim.free_agency import query_free_agents, run_free_agency


client = TestClient(app)
SEASON = 2094


def test_query_free_agents_chunks_skill_lookup_past_sqlite_limit() -> None:
    """Live worlds can put tens of thousands of unsigned pros in one IN list."""
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        nation = _nation(db, token)
        created = []
        for index in range(1100):
            created.append(
                _player(
                    db,
                    f"Pool {index:04d} {token}",
                    "1B",
                    50 + (index % 20),
                    team_id=None,
                    status="free_agent",
                    nation_id=nation.id,
                )
            )
        rows = query_free_agents(db, nation_id=nation.id, season=SEASON, limit=100000)
        assert len(rows) == 1100
        assert {row["id"] for row in rows} == {player.id for player in created}
        assert all(row["overall"] is not None for row in rows)
    finally:
        db.rollback()
        db.close()


def test_unsigned_pros_enter_the_pool_and_stay_queryable() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Full", missing=set())
        nation = _nation(db, token)
        unsigned = _player(
            db,
            f"Unsigned {token}",
            "1B",
            77,
            team_id=None,
            status="pro",
            nation_id=nation.id,
        )
        amateur = _player(db, f"Kid {token}", "SS", 40, team_id=None, status="amateur")
        amateur.age = 16
        _park(db, {team.id}, {unsigned.id, amateur.id})

        result = run_free_agency(db, SEASON, random.Random(4))
        db.refresh(unsigned)
        db.refresh(amateur)

        assert unsigned.team_id is None
        assert unsigned.is_active is True
        assert unsigned.player_status == "free_agent"
        assert amateur.player_status == "amateur"
        assert amateur.team_id is None
        assert result["from_pool"] == 0
        assert result["generated"] == 0

        rows = query_free_agents(db, position="1B", nation_id=nation.id, min_overall=70, season=SEASON)
        assert [row["id"] for row in rows] == [unsigned.id]
        assert rows[0]["team_id"] is None
        assert rows[0]["player_status"] == "free_agent"
        assert query_free_agents(db, position="1B", nation_id=nation.id, min_overall=80, season=SEASON) == []
    finally:
        db.rollback()
        db.close()


def test_neediest_club_still_fills_first_under_utility_ranking() -> None:
    """Equal prefs + synthetic offers → overall still decides; same-league hole order holds."""
    from backend.sim.free_agent_preferences import (
        PlayerPreferences,
        PreferenceNos,
        PreferenceWeights,
    )

    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, needy, quiet = _two_clubs(db, token)
        _stock(db, needy, token, "Needy", missing={"SS", "CF"})
        _stock(db, quiet, token, "Quiet", missing={"SS"})
        star = _player(db, f"Star {token}", "SS", 90)
        scrub = _player(db, f"Scrub {token}", "SS", 40)
        center = _player(db, f"Center {token}", "CF", 70)
        leftover = _player(db, f"Extra {token}", "1B", 99, status="pro")
        equal = PlayerPreferences(
            weights=PreferenceWeights(),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        for player in (star, scrub, center, leftover):
            player.fa_preferences = equal
        _park(db, {needy.id, quiet.id}, {star.id, scrub.id, center.id, leftover.id})

        result = run_free_agency(db, SEASON, random.Random(5))
        for player in (star, scrub, center, leftover):
            db.refresh(player)

        assert star.team_id == needy.id
        assert star.player_status == "pro"
        assert center.team_id == needy.id
        assert scrub.team_id == quiet.id
        assert leftover.team_id is None
        assert leftover.player_status == "free_agent"
        assert result["from_pool"] == 3
        assert result["generated"] == 0
        assert result["remaining_free_agents"] >= 1

        for player, club in ((star, needy), (scrub, quiet), (center, needy)):
            row = db.scalar(
                select(TransactionLog).where(
                    TransactionLog.player_id == player.id,
                    TransactionLog.event_type == "sign",
                )
            )
            assert row is not None
            assert row.team_id == club.id
            assert row.payload.get("source") == "ai"
            assert player.name in row.headline
            assert "offer" in row.payload
            assert "utility" in row.payload
    finally:
        db.rollback()
        db.close()


def test_exhausted_pool_generates_a_debut_instead_of_a_free_agent() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Closer", missing={"CL"})
        spare = _player(db, f"Spare {token}", "SS", 80)
        _park(db, {team.id}, {spare.id})

        result = run_free_agency(db, SEASON, random.Random(6))
        db.refresh(spare)
        assert spare.team_id is None
        assert spare.player_status == "free_agent"
        assert result["from_pool"] == 0
        assert result["generated"] == 1

        debuts = db.scalars(
            select(Player).where(Player.team_id == team.id, Player.position == "CL", Player.is_active.is_(True))
        ).all()
        assert len(debuts) == 1
        debut = debuts[0]
        assert debut.player_status == "pro"
        assert token not in debut.name

        row = db.scalar(
            select(TransactionLog).where(
                TransactionLog.player_id == debut.id,
                TransactionLog.event_type == "sign",
            )
        )
        assert row is not None
        assert row.team_id == team.id
        assert row.payload.get("source") == "ai"
        assert "Rookie debut" in (row.detail or "")
    finally:
        db.rollback()
        db.close()


def test_commissioner_can_force_sign_and_release() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    player_id = None
    try:
        _league, team = _one_club(db, token)
        nation = _nation(db, token)
        player = _player(db, f"Vet {token}", "CF", 64, nation_id=nation.id)
        player_id = player.id
        db.commit()

        signed = client.post(
            "/api/transactions/override/sign",
            json={"player_id": player.id, "team_id": team.id, "action": "sign", "season": SEASON},
        )
        assert signed.status_code == 200, signed.text
        body = signed.json()
        assert body["payload"]["source"] == "commissioner"
        assert body["action"] == "sign"
        assert body["team_id"] == team.id

        db.expire_all()
        stored = db.get(Player, player.id)
        assert stored.team_id == team.id
        assert stored.player_status == "pro"

        listed = client.get(f"/api/transactions?type=sign&player_id={player.id}&limit=20")
        assert listed.status_code == 200
        match = next(row for row in listed.json() if row["id"] == body["transaction_id"])
        assert match["player"]["id"] == player.id
        assert match["team"]["id"] == team.id
        assert match["payload"]["source"] == "commissioner"

        released = client.post(
            "/api/transactions/override/sign",
            json={"player_id": player.id, "action": "release", "season": SEASON},
        )
        assert released.status_code == 200, released.text
        released_body = released.json()
        assert released_body["payload"]["source"] == "commissioner"
        assert released_body["action"] == "release"

        db.expire_all()
        stored = db.get(Player, player.id)
        assert stored.team_id is None
        assert stored.is_active is True
        assert stored.player_status == "free_agent"

        pool = client.get(f"/api/players/free-agents?position=CF&nation_id={nation.id}&min_overall=60")
        assert pool.status_code == 200, pool.text
        ids = [row["id"] for row in pool.json()["players"]]
        assert player.id in ids
        listed_player = next(row for row in pool.json()["players"] if row["id"] == player.id)
        assert listed_player["team_id"] is None
        assert listed_player["player_status"] == "free_agent"

        release_row = db.get(TransactionLog, released_body["transaction_id"])
        assert release_row is not None
        assert release_row.event_type == "release"
        assert release_row.player_id == player.id
        assert release_row.payload.get("source") == "commissioner"
    finally:
        if player_id is not None:
            cleanup = SessionLocal()
            try:
                row = cleanup.get(Player, player_id)
                if row is not None:
                    row.is_active = False
                    row.player_status = "pro"
                    row.team_id = None
                    cleanup.commit()
            finally:
                cleanup.close()
        db.close()


def _park(db, keep_team_ids: set[int], keep_player_ids: set[int]) -> None:
    """Keep this test's clubs and free agents from mixing with other rows."""
    clubs = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    for team in clubs:
        if team.id not in keep_team_ids:
            team.league_id = None
    loose = db.scalars(
        select(Player).where(
            Player.team_id.is_(None),
            Player.is_active.is_(True),
            Player.player_status.in_(("free_agent", "pro")),
        )
    ).all()
    for player in loose:
        if player.id not in keep_player_ids:
            player.is_active = False
    db.flush()


def _one_club(db, token: str) -> tuple[League, Team]:
    league = _league(db, token)
    return league, _club(db, league, token, "Alpha", "A")


def _two_clubs(db, token: str) -> tuple[League, Team, Team]:
    league = _league(db, token)
    return league, _club(db, league, token, "Needy", "N"), _club(db, league, token, "Quiet", "Q")


def _league(db, token: str) -> League:
    league = League(
        name=f"FA League {token}",
        abbreviation=f"F{token[:4]}".upper(),
        region="WORLD",
        type="Club",
        level="Pro",
    )
    db.add(league)
    db.flush()
    return league


def _club(db, league: League, token: str, label: str, mark: str) -> Team:
    team = Team(
        name=f"{label} City {token}",
        nick_name=label,
        abbreviation=f"{mark}{token[:2]}".upper(),
        league_id=league.id,
        country="Testland",
        city=label,
    )
    db.add(team)
    db.flush()
    return team


def _nation(db, token: str) -> Nation:
    nation = Nation(name=f"FAland {token}", abbreviation=token[:3].upper(), baseball_quality=3)
    db.add(nation)
    db.flush()
    return nation


def _stock(db, team: Team, token: str, prefix: str, *, missing: set[str]) -> None:
    counts = Counter(TARGET_ROSTER_SHAPE)
    for position, count in counts.items():
        have = 0 if position in missing else count
        for index in range(have):
            _player(
                db,
                f"{prefix} {position} {index} {token}",
                position,
                55,
                team_id=team.id,
                status="pro",
            )


def _player(
    db,
    name: str,
    position: str,
    overall: int,
    *,
    team_id: int | None = None,
    status: str = "free_agent",
    nation_id: int | None = None,
) -> Player:
    player = Player(
        name=name,
        team_id=team_id,
        nation_id=nation_id,
        position=position,
        age=28,
        debut_age=22,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
        player_status=status,
    )
    db.add(player)
    db.flush()
    db.add(
        PlayerSkills(
            player_id=player.id,
            season=SEASON,
            overall=overall,
            defense=overall,
        )
    )
    db.flush()
    return player
