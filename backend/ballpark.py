from __future__ import annotations

"""
FILE GUIDE — ballpark effects on gameplay
=========================================
What this file does:
    Loads stadium park factors (hr, doubles, contact, etc.) and fence distances
    from the database and applies them during game simulation. Also resolves
    which city/country a game is played in.

Who calls it:
    Simulation engine and serializers when simulating or displaying game venues.

Key concepts:
    - Park factor 100 = neutral; above 100 favors hitters for that stat.
    - LHB/RHB splits: some parks play differently for left- vs right-handed batters.
"""

from dataclasses import dataclass

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import Ballpark, Game, Team, Tournament
from backend.team_location import team_city_label, team_home_cities
from backend.home_venue import resolve_home_venue_city
from backend.ballpark_rotation import resolve_team_home_ballpark, resolve_tournament_host_ballpark
from backend.tournament_hosts import HOME_BALLPARK_TOURNAMENT_ABBRS


@dataclass(frozen=True)
class FenceDistances:
    """Outfield fence distances in feet at standard field positions."""

    lf_pole: float = 330.0
    lf: float = 330.0
    lcf_gap: float = 375.0
    cf: float = 400.0
    rcf_gap: float = 375.0
    rf: float = 330.0
    rf_pole: float = 330.0


@dataclass(frozen=True)
class ParkFactors:
    """Numeric modifiers (100 = league average) for how a park affects hitting."""

    hr: float = 100.0
    double: float = 100.0
    triple: float = 100.0
    single: float = 100.0
    contact: float = 100.0
    hr_lhb: float = 100.0
    hr_rhb: float = 100.0
    double_lhb: float = 100.0
    double_rhb: float = 100.0
    triple_lhb: float = 100.0
    triple_rhb: float = 100.0
    single_lhb: float = 100.0
    single_rhb: float = 100.0
    contact_lhb: float = 100.0
    contact_rhb: float = 100.0
    fences: FenceDistances | None = None
    # 100 = sea level. Applied on top of the outcome factors in resolve_pa.
    altitude: float = 100.0

    @classmethod
    def neutral(cls) -> ParkFactors:
        """Return park factors with every stat at 100 (neutral)."""
        return cls()


NEUTRAL_PARK = ParkFactors.neutral()


# --- Section: Park factor conversion ---

def _scale(value: int | float | None, default: float = 100.0) -> float:
    """Convert a database integer factor to float, using default when missing."""
    if value is None:
        return default
    return float(value)


def _fence_distances(ballpark: Ballpark) -> FenceDistances:
    """Build a FenceDistances object from a Ballpark database row."""
    return FenceDistances(
        lf_pole=_scale(ballpark.lf_pole_ft, 330),
        lf=_scale(ballpark.lf_ft, 330),
        lcf_gap=_scale(ballpark.lcf_gap_ft, 375),
        cf=_scale(ballpark.cf_ft, 400),
        rcf_gap=_scale(ballpark.rcf_gap_ft, 375),
        rf=_scale(ballpark.rf_ft, 330),
        rf_pole=_scale(ballpark.rf_pole_ft, 330),
    )


def altitude_outcome_scales(altitude_factor: float) -> tuple[float, float, float]:
    """
    Return (hr_scale, extra_base_scale, contact_scale) for an altitude factor.

    100 is sea level (all 1.0). Home runs take the full bump; doubles/triples
    take 55% of it; singles and contact take 35%. Weather is not a factor.
    """
    alt = float(altitude_factor) / 100.0
    if alt == 1.0:
        return (1.0, 1.0, 1.0)
    bump = alt - 1.0
    return (alt, 1.0 + bump * 0.55, 1.0 + bump * 0.35)


def park_factors_from_ballpark(ballpark: Ballpark | None) -> ParkFactors:
    """Convert a Ballpark row to ParkFactors, or neutral if None."""
    if ballpark is None:
        return NEUTRAL_PARK
    from backend.park_adjustment import altitude_index

    return ParkFactors(
        hr=_scale(ballpark.hr_factor),
        double=_scale(ballpark.double_factor),
        triple=_scale(ballpark.triple_factor),
        single=_scale(ballpark.single_factor),
        contact=_scale(ballpark.contact_factor),
        hr_lhb=_scale(ballpark.hr_factor_lhb),
        hr_rhb=_scale(ballpark.hr_factor_rhb),
        double_lhb=_scale(ballpark.double_factor_lhb),
        double_rhb=_scale(ballpark.double_factor_rhb),
        triple_lhb=_scale(ballpark.triple_factor_lhb),
        triple_rhb=_scale(ballpark.triple_factor_rhb),
        single_lhb=_scale(ballpark.single_factor_lhb),
        single_rhb=_scale(ballpark.single_factor_rhb),
        contact_lhb=_scale(ballpark.contact_factor_lhb),
        contact_rhb=_scale(ballpark.contact_factor_rhb),
        fences=_fence_distances(ballpark),
        altitude=float(altitude_index(getattr(ballpark, "altitude_ft", 0))),
    )


def _normalize_bats(bats: str | None) -> str:
    side = (bats or "R").strip().upper()
    if side not in {"L", "R", "S"}:
        return "R"
    return side


def _pick_side(lhb: float, rhb: float, bats: str) -> float:
    if bats == "L":
        return lhb
    if bats == "S":
        return (lhb + rhb) / 2.0
    return rhb


def park_factors_for_batter(park: ParkFactors, bats: str | None) -> ParkFactors:
    """Pick left/right/switch-appropriate factors for one batter."""
    side = _normalize_bats(bats)
    return ParkFactors(
        hr=_pick_side(park.hr_lhb, park.hr_rhb, side),
        double=_pick_side(park.double_lhb, park.double_rhb, side),
        triple=_pick_side(park.triple_lhb, park.triple_rhb, side),
        single=_pick_side(park.single_lhb, park.single_rhb, side),
        contact=_pick_side(park.contact_lhb, park.contact_rhb, side),
        hr_lhb=park.hr_lhb,
        hr_rhb=park.hr_rhb,
        double_lhb=park.double_lhb,
        double_rhb=park.double_rhb,
        triple_lhb=park.triple_lhb,
        triple_rhb=park.triple_rhb,
        single_lhb=park.single_lhb,
        single_rhb=park.single_rhb,
        contact_lhb=park.contact_lhb,
        contact_rhb=park.contact_rhb,
        fences=park.fences,
        altitude=park.altitude,
    )


def pull_side_fence_modifier(park: ParkFactors, bats: str | None) -> float:
    """Mild geometry boost when the batter's pull side has shorter fences."""
    if park.fences is None:
        return 1.0
    side = _normalize_bats(bats)
    fences = park.fences
    if side == "L":
        pull = (fences.rf_pole + fences.rf + fences.rcf_gap) / 3.0
        oppo = (fences.lf_pole + fences.lf + fences.lcf_gap) / 3.0
    else:
        pull = (fences.lf_pole + fences.lf + fences.lcf_gap) / 3.0
        oppo = (fences.rf_pole + fences.rf + fences.rcf_gap) / 3.0
    if pull <= 0 or oppo <= 0:
        return 1.0
    return max(0.85, min(1.15, (oppo / pull) ** 0.25))


def get_ballpark(db: Session, city: str | None, country: str | None) -> Ballpark | None:
    """Look up a ballpark by city and country."""
    if not city or not country:
        return None
    return db.scalar(
        select(Ballpark).where(and_(Ballpark.city == city, Ballpark.country == country))
    )


def get_park_factors(db: Session, city: str | None, country: str | None) -> ParkFactors:
    """Load park factors for a city/country pair."""
    return park_factors_from_ballpark(get_ballpark(db, city, country))


def resolve_game_venue(
    db: Session,
    game: Game,
    home_team: Team | None,
) -> tuple[str | None, str | None]:
    """Return (city, country) where this game is played."""
    if game.home_venue_city == "Neutral site":
        return game.home_venue_city, None

    if game.home_venue_city and game.venue_country:
        return game.home_venue_city, game.venue_country

    if game.tournament_id and game.home_venue_city:
        return game.home_venue_city, game.venue_country

    policy = "own"
    if home_team is not None:
        policy = getattr(home_team, "home_venue_policy", None) or "own"
    if home_team is not None and policy != "own" and not game.tournament_id:
        if game.home_venue_city:
            return game.home_venue_city, game.venue_country
        if policy == "neutral":
            return "Neutral site", None
        return game.home_venue_city, game.venue_country

    if home_team is None:
        return game.home_venue_city, game.venue_country

    country = game.venue_country or home_team.country
    city = game.home_venue_city or resolve_home_venue_city(db, game, home_team)
    if city:
        return city, country

    cities = team_home_cities(home_team)
    if cities:
        return cities[0], country

    label = team_city_label(home_team)
    if label and " / " not in label:
        return label, country
    return None, country


def _park_factors_for_home_policy(
    db: Session,
    game: Game,
    home_team: Team | None,
) -> ParkFactors | None:
    """Factors when the home club plays at the opponent's park or a neutral site."""
    if home_team is None:
        return None
    policy = getattr(home_team, "home_venue_policy", None) or "own"
    if policy == "own":
        return None
    if policy == "neutral":
        return NEUTRAL_PARK
    away = db.get(Team, game.away_team_id) if game.away_team_id else None
    if away is None or (getattr(away, "home_venue_policy", None) or "own") != "own":
        return NEUTRAL_PARK
    if away.ballpark_id:
        park = db.get(Ballpark, away.ballpark_id)
        if park is not None:
            return park_factors_from_ballpark(park)
    return get_park_factors(db, (away.city or "").split(" / ")[0].strip() or None, away.country)


def resolve_game_park_factors(db: Session, game: Game, home_team: Team | None) -> ParkFactors:
    """Resolve venue then return park factors for that stadium."""
    # SIM-301: league constant ballpark overrides club parks for league games.
    if not game.tournament_id and getattr(game, "league_id", None):
        from backend.models import League
        from backend.rule_pack import pack_from_league

        league = db.get(League, int(game.league_id))
        pack = pack_from_league(league)
        if pack.constant_ballpark and pack.league_ballpark_id:
            park = db.get(Ballpark, int(pack.league_ballpark_id))
            if park is not None:
                return park_factors_from_ballpark(park)
    if game.tournament_id:
        tournament = db.get(Tournament, game.tournament_id)
        if tournament is not None:
            abbr = (tournament.abbreviation or "").upper()
            if abbr not in HOME_BALLPARK_TOURNAMENT_ABBRS:
                host_park = resolve_tournament_host_ballpark(db, game, tournament)
                if host_park is not None:
                    return park_factors_from_ballpark(host_park)
    policy_factors = _park_factors_for_home_policy(db, game, home_team)
    if policy_factors is not None:
        return policy_factors
    rotated = resolve_team_home_ballpark(db, game, home_team)
    if rotated is not None:
        return park_factors_from_ballpark(rotated)
    city, country = resolve_game_venue(db, game, home_team)
    factors = get_park_factors(db, city, country)
    if factors is not NEUTRAL_PARK:
        return factors
    # Plain: fall back to the club's bound home park when venue lookup misses.
    if home_team is not None and getattr(home_team, "ballpark_id", None):
        return park_factors_from_ballpark(db.get(Ballpark, home_team.ballpark_id))
    return NEUTRAL_PARK
