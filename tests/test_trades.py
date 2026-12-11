"""SIM-225: offseason trades — fairness, swaps, roster integrity, and the log."""

from __future__ import annotations

import random
from collections import Counter
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import League, Player, PlayerSkills, Team, TransactionLog
from backend.sim.development import TARGET_ROSTER_SHAPE
from backend.sim.trades import execute_trade, passes_fairness_band, run_trade_window


client = TestClient(app)
SEASON = 2097


def test_fairness_band_rejects_lopsided_sums() -> None:
    assert passes_fairness_band(85, 100) is True
    assert passes_fairness_band(100, 85) is True
    assert passes_fairness_band(84, 100) is False
    assert passes_fairness_band(40, 90) is False
    assert passes_fairness_band(60, 62) is True


def test_window_rejects_lopsided_swap() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, alpha, beta = _two_clubs(db, token)
        # Surplus is the lower overall at each spot: 80 SS for a 40 CF is outside ±15%.
        star = _pro(db, alpha, f"Star {token}", "SS", 95)
        spare = _pro(db, alpha, f"Spare {token}", "SS", 80)
        bat = _pro(db, beta, f"Bat {token}", "CF", 70)
        weak = _pro(db, beta, f"Weak {token}", "CF", 40)
        db.commit()

        result = run_trade_window(db, SEASON, random.Random(1))
        ours = _trades_touching(result, {alpha.id, beta.id})
        assert ours == []
        db.refresh(star)
        db.refresh(spare)
        db.refresh(bat)
        db.refresh(weak)
        assert star.team_id == alpha.id
        assert spare.team_id == alpha.id
        assert bat.team_id == beta.id
        assert weak.team_id == beta.id
        assert league.id
    finally:
        db.close()


def test_window_swaps_fair_packages_and_keeps_roster_counts() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, alpha, beta = _two_clubs(db, token)
        _pro(db, alpha, f"Anchor {token}", "SS", 80)
        extra = _pro(db, alpha, f"Extra {token}", "SS", 60)
        _pro(db, beta, f"Anchor CF {token}", "CF", 78)
        extra_cf = _pro(db, beta, f"Extra CF {token}", "CF", 62)
        before = _roster_size(db, [alpha.id, beta.id])
        db.commit()

        result = run_trade_window(db, SEASON, random.Random(2))
        ours = _trades_touching(result, {alpha.id, beta.id})
        assert len(ours) == 1
        deal = ours[0]
        assert set(deal["player_ids_out"] + deal["player_ids_in"]) == {extra.id, extra_cf.id}
        db.refresh(extra)
        db.refresh(extra_cf)
        assert {extra.team_id, extra_cf.team_id} == {alpha.id, beta.id}
        assert extra.team_id != alpha.id
        assert extra_cf.team_id != beta.id
        assert _roster_size(db, [alpha.id, beta.id]) == before

        row = db.get(TransactionLog, deal["transaction_id"])
        assert row is not None
        assert row.event_type == "trade"
        assert alpha.name in row.headline or alpha.nick_name in row.headline
        assert extra.name in row.headline
        assert extra_cf.name in row.headline
        payload = row.payload or {}
        assert payload["from_team_ids"]
        assert payload["to_team_ids"]
        assert {payload["from_team_ids"][0], payload["to_team_ids"][0]} == {alpha.id, beta.id}
        out_ids = {entry["player_id"] for entry in payload["players_out"]}
        in_ids = {entry["player_id"] for entry in payload["players_in"]}
        assert out_ids | in_ids == {extra.id, extra_cf.id}
        assert payload.get("source") == "ai"
    finally:
        db.close()


def test_trade_cap_is_two_per_club() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league = _league(db, token)
        alpha = _club(db, league, token, "Alpha", "A")
        partners = [_club(db, league, token, f"Partner{index}", str(index)) for index in range(3)]
        # Three different holes so each partner still helps after the first deal.
        # Partners are only short at shortstop, so they do not trade with each other.
        _stock(db, alpha, token, "Alpha", missing={"CF", "2B", "3B"}, extras=[("SS", 56), ("SS", 56), ("SS", 56)])
        surplus_positions = ("CF", "2B", "3B")
        for index, partner in enumerate(partners):
            _stock(
                db,
                partner,
                token,
                f"P{index}",
                missing={"SS"},
                extras=[(surplus_positions[index], 58)],
            )
        db.commit()

        result = run_trade_window(db, SEASON, random.Random(3))
        involved = [
            deal
            for deal in result["trades"]
            if alpha.id in {deal["from_team_id"], deal["to_team_id"]}
        ]
        assert len(involved) == 2
        for partner in partners:
            partner_deals = [
                deal
                for deal in result["trades"]
                if partner.id in {deal["from_team_id"], deal["to_team_id"]}
            ]
            assert len(partner_deals) <= 2
    finally:
        db.close()


def test_commissioner_can_force_and_reverse_trade() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, alpha, beta = _two_clubs(db, token)
        left = _pro(db, alpha, f"Left {token}", "SS", 90)
        right = _pro(db, beta, f"Right {token}", "CF", 40)
        before = _roster_size(db, [alpha.id, beta.id])
        db.commit()

        forced = client.post(
            "/api/transactions/override/trade",
            json={
                "season": SEASON,
                "from_team_id": alpha.id,
                "to_team_id": beta.id,
                "player_ids_out": [left.id],
                "player_ids_in": [right.id],
            },
        )
        assert forced.status_code == 200, forced.text
        body = forced.json()
        assert "trade" in body["headline"].lower() or "Trade" in body["headline"] or left.name in body["headline"]
        assert body["payload"]["from_team_ids"] == [alpha.id]
        assert body["payload"]["to_team_ids"] == [beta.id]
        assert body["payload"]["source"] == "commissioner"

        db.expire_all()
        assert db.get(Player, left.id).team_id == beta.id
        assert db.get(Player, right.id).team_id == alpha.id
        assert _roster_size(db, [alpha.id, beta.id]) == before

        undone = client.post(
            "/api/transactions/override/trade",
            json={"season": SEASON, "undo_transaction_id": body["transaction_id"]},
        )
        assert undone.status_code == 200, undone.text
        db.expire_all()
        assert db.get(Player, left.id).team_id == alpha.id
        assert db.get(Player, right.id).team_id == beta.id
        assert _roster_size(db, [alpha.id, beta.id]) == before

        listed = client.get(f"/api/transactions?type=trade&team_id={beta.id}&limit=20")
        assert listed.status_code == 200
        rows = listed.json()
        assert any(row["id"] == body["transaction_id"] for row in rows)
        match = next(row for row in rows if row["id"] == body["transaction_id"])
        assert match["payload"]["from_team_name"]
        assert match["payload"]["to_team_name"]
        assert match["payload"]["players_out"]
        assert match["payload"]["players_in"]
    finally:
        db.close()


def test_execute_trade_refuses_empty_side() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, alpha, beta = _two_clubs(db, token)
        left = _pro(db, alpha, f"Only {token}", "SS", 50)
        db.commit()
        try:
            execute_trade(
                db,
                season=SEASON,
                from_team_id=alpha.id,
                to_team_id=beta.id,
                player_ids_out=[left.id],
                player_ids_in=[],
                source="commissioner",
            )
        except ValueError as exc:
            assert "1 to 3" in str(exc)
        else:
            raise AssertionError("expected an empty package to be rejected")
    finally:
        db.rollback()
        db.close()


def test_offseason_hook_normalizes_pool_then_trades_then_free_agency() -> None:
    import backend.sim.free_agency as free_agency_mod
    import backend.sim.trades as trades_mod
    from backend.sim import calendar as calendar_mod

    order: list[str] = []

    def fake_enter(db):
        order.append("enter_amateurs")
        return 0

    def fake_normalize(db):
        order.append("normalize_pool")
        return 0

    def fake_free_agency(db, season, rng, *, allow_generate: bool = True):
        order.append(f"free_agency:{int(season)}")
        return {
            "season": int(season),
            "new_players": ["signee"],
            "from_pool": 1,
            "generated": 0,
            "signings": 1,
            "amateurs_entered": 0,
            "entered_pool": 0,
            "remaining_free_agents": 0,
        }

    def fake_window(db, season, rng):
        order.append(f"trades:{int(season)}")
        return {"season": int(season), "trade_count": 0, "trades": []}

    original_window = trades_mod.run_trade_window
    original_free_agency = free_agency_mod.run_free_agency
    original_enter = free_agency_mod.enter_amateurs_into_free_agency
    original_normalize = free_agency_mod.normalize_free_agent_pool
    trades_mod.run_trade_window = fake_window
    free_agency_mod.run_free_agency = fake_free_agency
    free_agency_mod.enter_amateurs_into_free_agency = fake_enter
    free_agency_mod.normalize_free_agent_pool = fake_normalize
    try:
        result = calendar_mod._run_offseason_trade_window(None, SEASON, random.Random(0))
        assert order == [
            "enter_amateurs",
            "normalize_pool",
            f"trades:{SEASON}",
            f"free_agency:{SEASON}",
        ]
        assert result["trade_count"] == 0
        assert result["free_agency"]["season"] == SEASON
        assert result["free_agency"]["new_players"] == ["signee"]
    finally:
        trades_mod.run_trade_window = original_window
        free_agency_mod.run_free_agency = original_free_agency
        free_agency_mod.enter_amateurs_into_free_agency = original_enter
        free_agency_mod.normalize_free_agent_pool = original_normalize


def test_window_swaps_complementary_holes_without_count_surplus() -> None:
    """Post-retirement shape: each club has a hole and a full position to offer."""
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, alpha, beta = _two_clubs(db, token)
        # Full target rosters, then open complementary holes (CF vs SS).
        _stock(db, alpha, token, "A", missing=set(), extras=[])
        _stock(db, beta, token, "B", missing=set(), extras=[])
        a_cf = db.scalars(
            select(Player).where(
                Player.team_id == alpha.id,
                Player.position == "CF",
                Player.is_active.is_(True),
            )
        ).first()
        b_ss = db.scalars(
            select(Player).where(
                Player.team_id == beta.id,
                Player.position == "SS",
                Player.is_active.is_(True),
            )
        ).first()
        assert a_cf is not None and b_ss is not None
        a_ss = db.scalars(
            select(Player).where(
                Player.team_id == alpha.id,
                Player.position == "SS",
                Player.is_active.is_(True),
            )
        ).first()
        b_cf = db.scalars(
            select(Player).where(
                Player.team_id == beta.id,
                Player.position == "CF",
                Player.is_active.is_(True),
            )
        ).first()
        a_cf.is_active = False
        a_cf.team_id = None
        b_ss.is_active = False
        b_ss.team_id = None
        db.flush()
        before = _roster_size(db, [alpha.id, beta.id])
        db.commit()

        result = run_trade_window(db, SEASON, random.Random(4))
        ours = _trades_touching(result, {alpha.id, beta.id})
        assert len(ours) == 1
        db.refresh(a_ss)
        db.refresh(b_cf)
        assert a_ss.team_id == beta.id
        assert b_cf.team_id == alpha.id
        assert _roster_size(db, [alpha.id, beta.id]) == before
        row = db.get(TransactionLog, ours[0]["transaction_id"])
        assert row is not None
        assert row.event_type == "trade"
        assert a_ss.name in row.headline and b_cf.name in row.headline
    finally:
        db.close()


def _trades_touching(result: dict, team_ids: set[int]) -> list[dict]:
    return [
        deal
        for deal in result["trades"]
        if deal["from_team_id"] in team_ids or deal["to_team_id"] in team_ids
    ]


def _roster_size(db, team_ids: list[int]) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Player)
            .where(Player.team_id.in_(team_ids), Player.is_active.is_(True))
        )
        or 0
    )


def _two_clubs(db, token: str) -> tuple[League, Team, Team]:
    league = _league(db, token)
    alpha = _club(db, league, token, "Alpha", "A")
    beta = _club(db, league, token, "Beta", "B")
    return league, alpha, beta


def _league(db, token: str) -> League:
    league = League(
        name=f"Trade League {token}",
        abbreviation=f"T{token[:4]}".upper(),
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


def _stock(db, team: Team, token: str, prefix: str, *, missing: set[str], extras: list[tuple[str, int]]) -> None:
    """Target roster at overall 70, with holes and extra pieces for a trade test."""
    counts = Counter(TARGET_ROSTER_SHAPE)
    for position, count in counts.items():
        have = 0 if position in missing else count
        for index in range(have):
            _pro(db, team, f"{prefix} {position} {index} {token}", position, 70)
    for index, (position, overall) in enumerate(extras):
        _pro(db, team, f"{prefix} extra {position} {index} {token}", position, overall)


def _pro(db, team: Team, name: str, position: str, overall: int) -> Player:
    player = Player(
        name=name,
        team_id=team.id,
        position=position,
        age=27,
        debut_age=22,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
        player_status="pro",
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
