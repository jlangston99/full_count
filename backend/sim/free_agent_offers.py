"""
FILE GUIDE — free-agent offers and advisory payroll bands (SIM-515/516)
======================================================================
What this file does:
    Stores one replaceable club offer per free agent and season, validates
    whole-dollar contract terms, derives payroll bands from league prestige,
    and resolves a normalized offer (persisted or synthetic) for SIM-516
    utility ranking.

Who calls it:
    backend/routers/free_agency.py exposes the backend-only HTTP surface.
    backend/sim/free_agency.py attaches fa_offers to free-agent rows and
    consumes resolve_offer_for_signing during hole fill.

Out of scope:
    Negotiation UI, payroll accounting, and contracts stored on Player.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import FreeAgentOffer, League, Player, Team, TransactionLog
from backend.sql_chunks import iter_id_chunks

MIN_YEARS = 1
MAX_YEARS = 8
MIN_AAV = 500_000
MAX_AAV = 40_000_000
DEFAULT_PRESTIGE = 5


class FreeAgentOfferNotFound(LookupError):
    """A referenced team or player does not exist (HTTP 404)."""


@dataclass(frozen=True)
class PayrollBand:
    """Advisory annual payroll range and per-offer AAV ceiling."""

    key: str
    min_prestige: int
    max_prestige: int
    min_payroll: int
    max_payroll: int
    max_aav: int

    def to_dict(self) -> dict[str, int | str]:
        return {
            "key": self.key,
            "min_prestige": self.min_prestige,
            "max_prestige": self.max_prestige,
            "min_payroll": self.min_payroll,
            "max_payroll": self.max_payroll,
            "max_aav": self.max_aav,
        }


PAYROLL_BANDS: tuple[PayrollBand, ...] = (
    PayrollBand("small", 1, 3, 0, 50_000_000, 10_000_000),
    PayrollBand("middle", 4, 6, 25_000_000, 100_000_000, 15_000_000),
    PayrollBand("large", 7, 8, 100_000_000, 300_000_000, 30_000_000),
    PayrollBand("elite", 9, 10, 200_000_000, 1_000_000_000, 50_000_000),
)


def _integer(value: Any, field_name: str) -> int:
    """Accept integers and integer strings; reject bools, floats, and junk."""
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and (text.isdigit() or (text[0] in "+-" and text[1:].isdigit())):
            return int(text)
    raise ValueError(f"{field_name} must be an integer.")


def normalize_offer_terms(
    years: Any,
    *,
    aav: Any = None,
    total: Any = None,
) -> tuple[int, int, int]:
    """Validate terms and return ``(years, aav, total_value)``.

    Canonical input is years + AAV. A total-only offer is accepted when it
    divides exactly into whole-dollar annual values. Supplying both requires
    ``total == years * aav``.
    """
    years_value = _integer(years, "years")
    if not MIN_YEARS <= years_value <= MAX_YEARS:
        raise ValueError(f"years must be between {MIN_YEARS} and {MAX_YEARS}.")

    aav_supplied = aav is not None
    total_supplied = total is not None
    if not aav_supplied and not total_supplied:
        raise ValueError("aav or total is required.")

    aav_value: int | None = None
    if aav_supplied:
        aav_value = _integer(aav, "aav")
        if not MIN_AAV <= aav_value <= MAX_AAV:
            raise ValueError(f"aav must be between {MIN_AAV} and {MAX_AAV}.")

    total_value: int | None = None
    if total_supplied:
        total_value = _integer(total, "total")
        if total_value <= 0:
            raise ValueError("total must be a positive integer.")
        if total_value % years_value:
            raise ValueError("total must divide evenly by years.")
        derived_aav = total_value // years_value
        if aav_value is None:
            aav_value = derived_aav
            if not MIN_AAV <= aav_value <= MAX_AAV:
                raise ValueError(f"aav must be between {MIN_AAV} and {MAX_AAV}.")
        elif total_value != years_value * aav_value:
            raise ValueError("total must equal years * aav.")

    assert aav_value is not None
    return years_value, aav_value, years_value * aav_value


def _prestige_value(prestige: Any) -> int:
    """League prestige defaults to 5; missing/invalid values use that default."""
    if prestige is None or isinstance(prestige, bool):
        return DEFAULT_PRESTIGE
    try:
        value = int(prestige)
    except (TypeError, ValueError):
        return DEFAULT_PRESTIGE
    if isinstance(prestige, float) and not prestige.is_integer():
        return DEFAULT_PRESTIGE
    if not 1 <= value <= 10:
        return DEFAULT_PRESTIGE
    return value


def payroll_band_for_prestige(prestige: Any) -> PayrollBand:
    """Map league prestige (1–10) to its advisory payroll band."""
    value = _prestige_value(prestige)
    for band in PAYROLL_BANDS:
        if band.min_prestige <= value <= band.max_prestige:
            return band
    return PAYROLL_BANDS[1]


def payroll_band_for_team(team: Team) -> PayrollBand:
    """Map a club's league prestige to a band; league-less clubs use default."""
    league = getattr(team, "league", None)
    return payroll_band_for_prestige(getattr(league, "prestige", DEFAULT_PRESTIGE))


def _offer_terms_from_payload(payload: Any) -> dict[str, int] | None:
    if not isinstance(payload, dict):
        return None
    offer = payload.get("offer")
    if not isinstance(offer, dict):
        return None
    try:
        years = int(offer.get("years"))
        aav = int(offer.get("aav"))
    except (TypeError, ValueError):
        return None
    total_raw = offer.get("total", offer.get("total_value"))
    try:
        total = int(total_raw) if total_raw is not None else years * aav
    except (TypeError, ValueError):
        total = years * aav
    return {"years": years, "aav": aav, "total": total}


def current_contract_for_player(
    db: Session,
    player: Player,
    team: Team | None = None,
) -> dict[str, Any]:
    """Read-only current deal for the player page.

    Free agents have no current contract. Signed players keep club identity.
    Years / AAV / total appear only when the latest matching sign row stored
    offer terms; otherwise the club is shown without inventing money.
    """
    status = str(getattr(player, "player_status", None) or "pro")
    unsigned = status == "free_agent" or player.team_id is None
    if unsigned:
        return {
            "status": "unsigned",
            "team_id": None,
            "team_name": None,
            "years": None,
            "aav": None,
            "total": None,
            "season": None,
            "source": "none",
        }

    club = team if team is not None else (db.get(Team, player.team_id) if player.team_id else None)
    sign_row = db.scalars(
        select(TransactionLog)
        .where(
            TransactionLog.player_id == player.id,
            TransactionLog.event_type == "sign",
        )
        .order_by(TransactionLog.id.desc())
    ).first()
    terms = _offer_terms_from_payload(getattr(sign_row, "payload", None) if sign_row else None)
    same_club = sign_row is not None and (
        sign_row.team_id is None or int(sign_row.team_id) == int(player.team_id)
    )
    if terms and same_club:
        return {
            "status": "signed",
            "team_id": player.team_id,
            "team_name": club.name if club is not None else None,
            "years": terms["years"],
            "aav": terms["aav"],
            "total": terms["total"],
            "season": sign_row.season if sign_row is not None else None,
            "source": "sign_transaction",
        }
    return {
        "status": "signed",
        "team_id": player.team_id,
        "team_name": club.name if club is not None else None,
        "years": None,
        "aav": None,
        "total": None,
        "season": sign_row.season if sign_row is not None and same_club else None,
        "source": "club_only",
    }


def offer_to_dict(offer: FreeAgentOffer) -> dict[str, Any]:
    """Fixed-key, integer-only offer payload. ``total`` maps total_value."""
    return {
        "id": offer.id,
        "team_id": offer.team_id,
        "player_id": offer.player_id,
        "season": offer.season,
        "years": offer.years,
        "aav": offer.aav,
        "total": offer.total_value,
        "payroll_band": offer.payroll_band,
    }


def _require_club(db: Session, team_id: Any) -> Team:
    team_key = _integer(team_id, "team_id")
    team = db.get(Team, team_key)
    if team is None:
        raise FreeAgentOfferNotFound("Team not found.")
    if team.league_id is None:
        raise ValueError("Offers require a club team.")
    return team


def _require_free_agent(db: Session, player_id: Any) -> Player:
    player_key = _integer(player_id, "player_id")
    player = db.get(Player, player_key)
    if player is None:
        raise FreeAgentOfferNotFound("Player not found.")
    if not player.is_active:
        raise ValueError("Player must be active.")
    if player.team_id is not None:
        raise ValueError("Player must be unsigned.")
    if player.player_status != "free_agent":
        raise ValueError("Player must be a free agent.")
    return player


def _season_value(season: Any) -> int:
    if season is None:
        raise ValueError("season is required.")
    value = _integer(season, "season")
    if value <= 0:
        raise ValueError("season must be a positive integer.")
    return value


def create_or_replace_offer(
    db: Session,
    *,
    team_id: Any,
    player_id: Any,
    season: Any,
    years: Any,
    aav: Any = None,
    total: Any = None,
) -> FreeAgentOffer:
    """Create or revise the single offer for this club/player/season."""
    season_value = _season_value(season)
    team = _require_club(db, team_id)
    player = _require_free_agent(db, player_id)
    years_value, aav_value, total_value = normalize_offer_terms(
        years, aav=aav, total=total
    )
    band = payroll_band_for_team(team)

    offer = db.scalar(
        select(FreeAgentOffer).where(
            FreeAgentOffer.team_id == team.id,
            FreeAgentOffer.player_id == player.id,
            FreeAgentOffer.season == season_value,
        )
    )
    if offer is None:
        offer = FreeAgentOffer(
            team_id=team.id,
            player_id=player.id,
            season=season_value,
            years=years_value,
            aav=aav_value,
            total_value=total_value,
            payroll_band=band.key,
        )
        db.add(offer)
    else:
        offer.years = years_value
        offer.aav = aav_value
        offer.total_value = total_value
        offer.payroll_band = band.key
    db.flush()
    return offer


def get_offer(
    db: Session,
    *,
    team_id: Any,
    player_id: Any,
    season: Any,
) -> FreeAgentOffer | None:
    """Return the live offer for a club/player/season, if one exists."""
    season_value = _season_value(season)
    team_key = _integer(team_id, "team_id")
    player_key = _integer(player_id, "player_id")
    cached = db.info.get("fa_offers")
    if isinstance(cached, dict) and cached.get("season") == season_value:
        return cached.get("by_pair", {}).get((team_key, player_key))
    return db.scalar(
        select(FreeAgentOffer).where(
            FreeAgentOffer.team_id == team_key,
            FreeAgentOffer.player_id == player_key,
            FreeAgentOffer.season == season_value,
        )
    )


def list_offers_for_season(
    db: Session,
    season: Any,
    *,
    team_id: Any = None,
    player_id: Any = None,
) -> list[FreeAgentOffer]:
    """List a market's offers in deterministic ``(season, team, player, id)`` order."""
    season_value = _season_value(season)
    query = select(FreeAgentOffer).where(FreeAgentOffer.season == season_value)
    if team_id is not None:
        query = query.where(FreeAgentOffer.team_id == _integer(team_id, "team_id"))
    if player_id is not None:
        query = query.where(
            FreeAgentOffer.player_id == _integer(player_id, "player_id")
        )
    return list(
        db.scalars(
            query.order_by(
                FreeAgentOffer.season,
                FreeAgentOffer.team_id,
                FreeAgentOffer.player_id,
                FreeAgentOffer.id,
            )
        ).all()
    )


def list_offers_for_player(
    db: Session,
    player_id: Any,
    *,
    season: Any = None,
) -> list[FreeAgentOffer]:
    """List one player's offers, optionally scoped to a single market."""
    query = select(FreeAgentOffer).where(
        FreeAgentOffer.player_id == _integer(player_id, "player_id")
    )
    if season is not None:
        query = query.where(FreeAgentOffer.season == _season_value(season))
    return list(
        db.scalars(
            query.order_by(
                FreeAgentOffer.season,
                FreeAgentOffer.team_id,
                FreeAgentOffer.player_id,
                FreeAgentOffer.id,
            )
        ).all()
    )


def offers_by_player_for_ids(
    db: Session,
    player_ids: list[int] | set[int] | tuple[int, ...],
    *,
    season: int | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load ``fa_offers`` rows for a free-agent page, sorted per player."""
    ids = sorted({int(player_id) for player_id in player_ids})
    grouped: dict[int, list[dict[str, Any]]] = {player_id: [] for player_id in ids}
    if not ids:
        return grouped
    offers = []
    for chunk in iter_id_chunks(ids):
        query = select(FreeAgentOffer).where(FreeAgentOffer.player_id.in_(chunk))
        if season is not None:
            query = query.where(FreeAgentOffer.season == int(season))
        offers.extend(
            db.scalars(
                query.order_by(
                    FreeAgentOffer.player_id,
                    FreeAgentOffer.team_id,
                    FreeAgentOffer.season,
                    FreeAgentOffer.id,
                )
            ).all()
        )
    offers.sort(
        key=lambda offer: (offer.player_id, offer.team_id, offer.season, offer.id)
    )
    for offer in offers:
        grouped.setdefault(offer.player_id, []).append(offer_to_dict(offer))
    return grouped


def payroll_context_for_team(
    db: Session,
    team_id: Any,
    season: Any,
) -> dict[str, Any]:
    """Band details, league prestige, and this club/season's offered AAV total."""
    season_value = _season_value(season)
    team = _require_club(db, team_id)
    league = db.get(League, team.league_id) if team.league_id is not None else None
    prestige = _prestige_value(getattr(league, "prestige", DEFAULT_PRESTIGE))
    band = payroll_band_for_prestige(prestige)
    offered_aav = db.scalar(
        select(func.coalesce(func.sum(FreeAgentOffer.aav), 0)).where(
            FreeAgentOffer.team_id == team.id,
            FreeAgentOffer.season == season_value,
        )
    )
    return {
        "team_id": team.id,
        "season": season_value,
        "league_id": team.league_id,
        "prestige": prestige,
        "payroll_band": band.key,
        "min_payroll": band.min_payroll,
        "max_payroll": band.max_payroll,
        "max_aav": band.max_aav,
        "offered_aav": int(offered_aav or 0),
    }


@dataclass(frozen=True)
class NormalizedOffer:
    """Offer terms consumed by utility ranking (persisted or synthetic)."""

    team_id: int
    years: int
    aav: int
    total: int
    payroll_band: str
    source: str  # "persisted" | "synthetic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "team_id": self.team_id,
            "years": self.years,
            "aav": self.aav,
            "total": self.total,
            "payroll_band": self.payroll_band,
            "source": self.source,
        }


def build_synthetic_offer(
    team: Team,
    league: League | None = None,
) -> NormalizedOffer:
    """Deterministic club offer when no FreeAgentOffer row exists.

    years = clamp(round(2 + prestige/5), 1, 4). AAV is the band midpoint
    nudged by prestige within the band, capped by band.max_aav and MAX_AAV.
    """
    prestige = _prestige_value(
        getattr(league, "prestige", None)
        if league is not None
        else getattr(getattr(team, "league", None), "prestige", DEFAULT_PRESTIGE)
    )
    band = payroll_band_for_prestige(prestige)
    years = max(MIN_YEARS, min(4, int(round(2 + prestige / 5.0))))
    span = max(0, band.max_prestige - band.min_prestige)
    t = 0.0 if span == 0 else (prestige - band.min_prestige) / span
    # Midpoint of 0..max_aav, nudged 40%→70% of the ceiling by prestige.
    aav = int(round(band.max_aav * (0.40 + 0.30 * t)))
    aav = max(MIN_AAV, min(aav, band.max_aav, MAX_AAV))
    return NormalizedOffer(
        team_id=int(team.id),
        years=years,
        aav=aav,
        total=years * aav,
        payroll_band=band.key,
        source="synthetic",
    )


def resolve_offer_for_signing(
    db: Session,
    team: Team,
    player: Player,
    season: int,
    *,
    league: League | None = None,
) -> NormalizedOffer:
    """Return the persisted offer for this club/player/season, else a synthetic one."""
    season_value = int(season)
    offer = get_offer(
        db, team_id=team.id, player_id=player.id, season=season_value
    )
    if offer is not None:
        return NormalizedOffer(
            team_id=int(offer.team_id),
            years=int(offer.years),
            aav=int(offer.aav),
            total=int(offer.total_value),
            payroll_band=str(offer.payroll_band),
            source="persisted",
        )
    if league is None and team.league_id is not None:
        league = db.get(League, team.league_id)
    return build_synthetic_offer(team, league)