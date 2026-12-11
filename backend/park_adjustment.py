from __future__ import annotations

"""
FILE GUIDE — simple park-adjusted rate stats
=============================================
What this file does:
    Turns a ballpark's factors and altitude into one offense scalar, then
    adjusts rate stats (OPS, ERA, and similar) for a 50/50 home/road mix.
    Counting stats are never changed. This is the simple scalar (B1);
    multi-year per-game regression is out of scope.

Who calls it:
    Leaderboards, player career lines, and team stat tables.
    The sim reads altitude separately via ParkFactors — this module does not
    change plate-appearance outcomes.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Ballpark, Team

# Half the games at the club's current home park, half at a neutral road park.
HOME_GAME_SHARE = 0.5

# Run-environment rates. Strikeouts, walks, and counting stats stay raw.
RATE_DIGITS = {
    "avg": 3,
    "obp": 3,
    "slg": 3,
    "ops": 3,
    "woba": 3,
    "babip": 3,
    "iso": 3,
    "era": 2,
    "whip": 2,
    "fip": 2,
    "ra": 2,
}
# Higher-is-better offense indexes move with the rate (divide).
DIVIDE_INDEXES = ("ops_plus", "wrc_plus", "fip_minus")
# ERA+ is the inverse of ERA, so a hitter-friendly park raises it.
MULTIPLY_INDEXES = ("era_plus",)


def altitude_index(altitude_ft: int | None) -> int:
    """Park factor for elevation. 100 = sea level; +1 per 200 feet, clamped 70–140."""
    feet = 0 if altitude_ft is None else int(altitude_ft)
    if feet < 0:
        feet = 0
    return max(70, min(140, 100 + feet // 200))


def offense_index(ballpark: Ballpark | None) -> float:
    """Weighted offense environment. 100 = neutral, before the home/road mix."""
    if ballpark is None:
        return 100.0
    base = (
        float(ballpark.hr_factor or 100) * 0.40
        + float(ballpark.double_factor or 100) * 0.20
        + float(ballpark.triple_factor or 100) * 0.08
        + float(ballpark.single_factor or 100) * 0.12
        + float(ballpark.contact_factor or 100) * 0.20
    )
    return base * (altitude_index(getattr(ballpark, "altitude_ft", 0)) / 100.0)


def park_scalar_for_ballpark(ballpark: Ballpark | None) -> float:
    """
    Simple scalar for a player's home/road mix.

    1.0 leaves rates unchanged. Above 1.0 is a hitter-friendly home park
    (rates are divided so Coors lines shrink toward average).
    """
    mixed = HOME_GAME_SHARE * offense_index(ballpark) + (1.0 - HOME_GAME_SHARE) * 100.0
    scalar = mixed / 100.0
    return round(max(0.70, min(1.40, scalar)), 4)


def scalars_for_teams(db: Session, teams: dict[int, Team | None]) -> dict[int, float]:
    """Map team id → park scalar using each club's current home ballpark."""
    park_ids = {
        team.ballpark_id
        for team in teams.values()
        if team is not None and getattr(team, "ballpark_id", None)
    }
    parks: dict[int, Ballpark] = {}
    if park_ids:
        parks = {
            park.id: park
            for park in db.scalars(select(Ballpark).where(Ballpark.id.in_(park_ids))).all()
        }
    scalars: dict[int, float] = {}
    for team_id, team in teams.items():
        park = None
        if team is not None and getattr(team, "ballpark_id", None):
            park = parks.get(team.ballpark_id)
        scalars[team_id] = park_scalar_for_ballpark(park)
    return scalars


def stamp_park_scalars(db: Session, rows: list[dict]) -> None:
    """Attach park_scalar to stat dicts that carry team_id. Missing teams stay 1.0."""
    team_ids = {row.get("team_id") for row in rows if row.get("team_id")}
    teams: dict[int, Team | None] = {}
    if team_ids:
        teams = {
            team.id: team
            for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
        }
    scalars = scalars_for_teams(db, teams)
    for row in rows:
        team_id = row.get("team_id")
        row["park_scalar"] = scalars.get(team_id, 1.0) if team_id else 1.0


def apply_park_adjustment(row: dict) -> dict:
    """
    Rewrite rate stats on one leaderboard/career row using its park_scalar.

    Counting stats (HR, hits, strikeouts, innings) are left as stored.
    No-op when the scalar is neutral.
    """
    scalar = float(row.get("park_scalar") or 1.0)
    if scalar <= 0 or abs(scalar - 1.0) < 1e-6:
        return row
    for key, digits in RATE_DIGITS.items():
        value = row.get(key)
        if value is None or value == "":
            continue
        row[key] = round(float(value) / scalar, digits)
    for key in DIVIDE_INDEXES:
        value = row.get(key)
        if value is None or value == "":
            continue
        row[key] = int(round(float(value) / scalar))
    for key in MULTIPLY_INDEXES:
        value = row.get(key)
        if value is None or value == "":
            continue
        row[key] = int(round(float(value) * scalar))
    return row
