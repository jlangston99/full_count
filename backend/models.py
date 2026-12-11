from __future__ import annotations

"""
FILE GUIDE — database table definitions (ORM models)
====================================================
What this file does:
    Defines every database table as a Python class: nations, leagues, teams,
    players, games, tournaments, standings history, and more. Each class maps
    columns to attributes and describes how rows relate (e.g. a Team has many Players).

Who calls it:
    `database.py` imports this module so SQLAlchemy knows which tables exist.
    Routers, seed scripts, serializers, and the sim engine read/write these models.

Key concepts:
    - ORM: Object-Relational Mapping — Python objects instead of raw SQL.
    - Relationship: links between tables (team.players, league.teams).
    - Mapped column: a typed field stored in one database column.
"""

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


# --- Section: Nations and ratings ---

class Nation(Base):
    """A country in the game world (population, region, baseball quality, ethnicity)."""

    __tablename__ = "nations"

    id: Mapped[int] = mapped_column(primary_key=True)
    etid: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    abbreviation: Mapped[str | None] = mapped_column(String(12), nullable=True)
    continent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    region: Mapped[str | None] = mapped_column(String(32), nullable=True)
    baseball_quality: Mapped[int] = mapped_column(Integer, default=0)
    # When True, offseason auto-adjust may overwrite stored baseball_quality.
    # When False, manual editor value is sticky.
    ai_update_bq: Mapped[bool] = mapped_column(Boolean, default=True)
    bq_score: Mapped[float] = mapped_column(Float, default=0.0)
    # SIM-292: banked fraction of a stored tier (0, 0.25, 0.5, 0.75) from neighbor contagion.
    bq_partial: Mapped[float] = mapped_column(Float, default=0.0)
    # SIM-305: eligible rungs that already received neighbor leak.
    bq_leaked_rungs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    bq_last_adjusted_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    population: Mapped[int] = mapped_column(Integer, default=0)
    gdp_per_capita: Mapped[int] = mapped_column(Integer, default=0)
    ethnicity_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    players: Mapped[list["Player"]] = relationship(
        back_populates="nation",
        foreign_keys="Player.nation_id",
    )
    rating: Mapped["NationRating | None"] = relationship(back_populates="nation", uselist=False)


class NationRating(Base):
    """Elo-style strength rating and legacy points for a nation's baseball team."""

    __tablename__ = "nation_ratings"

    nation_id: Mapped[int] = mapped_column(ForeignKey("nations.id"), primary_key=True)
    rating: Mapped[float] = mapped_column(Float, default=1500.0)
    games_played: Mapped[int] = mapped_column(Integer, default=0)
    legacy_points: Mapped[int] = mapped_column(Integer, default=0)

    nation: Mapped["Nation"] = relationship(back_populates="rating")


class ClubPowerRating(Base):
    """Elo-style club power rating (league/tournament results; separate from nation Elo)."""

    __tablename__ = "club_power_ratings"

    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    rating: Mapped[float] = mapped_column(Float, default=1500.0)
    games_played: Mapped[int] = mapped_column(Integer, default=0)

    team: Mapped["Team"] = relationship(back_populates="power_rating")


class CustomRegion(Base):
    """Legacy per-save custom region table (migration source; live CRUD uses global store)."""

    __tablename__ = "custom_regions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)

    nations: Mapped[list["CustomRegionNation"]] = relationship(
        back_populates="region",
        cascade="all, delete-orphan",
    )


class CustomRegionNation(Base):
    """Legacy per-save membership rows (migration source; live CRUD uses global store)."""

    __tablename__ = "custom_region_nations"
    __table_args__ = (UniqueConstraint("region_id", "nation_name", name="uq_custom_region_nation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("custom_regions.id", ondelete="CASCADE"), index=True)
    nation_name: Mapped[str] = mapped_column(String(120), index=True)

    region: Mapped["CustomRegion"] = relationship(back_populates="nations")


# --- Section: Leagues and structure ---

class League(Base):
    """A professional or international league (name, region, DH rule, divisions)."""

    __tablename__ = "leagues"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    abbreviation: Mapped[str] = mapped_column(String(16), index=True)
    region: Mapped[str] = mapped_column(String(120), index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(32), default="None")
    prestige: Mapped[int] = mapped_column(Integer, default=5)
    logo_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    color_primary: Mapped[str | None] = mapped_column(String(7), nullable=True)
    color_secondary: Mapped[str | None] = mapped_column(String(7), nullable=True)
    current_leader_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    uses_dh: Mapped[bool] = mapped_column(Boolean, default=True)
    # SIM-293: pitcher also bats. With the DH on, the lineup is 10.
    pitchers_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-293: regulation length (3–21). Default 9 keeps old leagues unchanged.
    regulation_innings: Mapped[int] = mapped_column(Integer, default=9)
    # SIM-247: on-field rules (defaults preserve pre-rule-pack behavior).
    # Ghost runner: automatic runner on 2B from ghost_runner_from_inning onward,
    # unless ghost_steps names bases for each extra inning.
    extra_inning_ghost_runner: Mapped[bool] = mapped_column(Boolean, default=False)
    ghost_runner_from_inning: Mapped[int] = mapped_column(Integer, default=10)
    ghost_steps: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    # Mercy: end early when run differential is met after mercy_rule_after_inning,
    # unless mercy_steps is a chain of leads.
    mercy_rule_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mercy_rule_after_inning: Mapped[int] = mapped_column(Integer, default=7)
    mercy_rule_run_diff: Mapped[int] = mapped_column(Integer, default=10)
    # Skip the bottom half when home is already up by the mercy margin.
    mercy_walkoff: Mapped[bool] = mapped_column(Boolean, default=True)
    mercy_steps: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    # 0 = play on. Otherwise end after this inning if the score is still level.
    tie_after_inning: Mapped[int] = mapped_column(Integer, default=0)
    # play_on | tie | replay
    tied_game_result: Mapped[str] = mapped_column(String(16), default="play_on")
    # SIM-301: roster limits (0 = no rule). Mode total uses active_roster_*; split uses pitchers/hitters.
    roster_limit_mode: Mapped[str] = mapped_column(String(16), default="total")
    active_roster_min: Mapped[int] = mapped_column(Integer, default=0)
    active_roster_max: Mapped[int] = mapped_column(Integer, default=0)
    active_pitchers_min: Mapped[int] = mapped_column(Integer, default=0)
    active_pitchers_max: Mapped[int] = mapped_column(Integer, default=0)
    active_hitters_min: Mapped[int] = mapped_column(Integer, default=0)
    active_hitters_max: Mapped[int] = mapped_column(Integer, default=0)
    reserve_roster_max: Mapped[int] = mapped_column(Integer, default=0)
    # SIM-301: force every league game into one park when on.
    constant_ballpark: Mapped[bool] = mapped_column(Boolean, default=False)
    league_ballpark_id: Mapped[int | None] = mapped_column(ForeignKey("ballparks.id"), nullable=True)
    # SIM-301: one-roll PA scaled from a 4-ball / 3-strike baseline.
    balls_for_walk: Mapped[int] = mapped_column(Integer, default=4)
    strikes_for_strikeout: Mapped[int] = mapped_column(Integer, default=3)
    # SIM-301: pitching-change rules (0 = off).
    max_pitches_per_game: Mapped[int] = mapped_column(Integer, default=0)
    min_batters_faced: Mapped[int] = mapped_column(Integer, default=0)
    # banned | allowed
    pitcher_reentry: Mapped[str] = mapped_column(String(16), default="banned")
    lose_dh_when_starter_leaves: Mapped[bool] = mapped_column(Boolean, default=False)
    drop_third_strike: Mapped[bool] = mapped_column(Boolean, default=False)
    # standard | four_outfield | five_infield
    defense_shape: Mapped[str] = mapped_column(String(24), default="standard")
    max_teams_per_division: Mapped[int] = mapped_column(Integer, default=8)

    current_leader_team: Mapped["Team | None"] = relationship(foreign_keys=[current_leader_team_id], post_update=True)
    subleagues: Mapped[list["LeagueSubLeague"]] = relationship(back_populates="league", cascade="all, delete-orphan")
    divisions: Mapped[list["LeagueDivision"]] = relationship(back_populates="league", cascade="all, delete-orphan")
    schedule_configs: Mapped[list["LeagueScheduleConfig"]] = relationship(back_populates="league", cascade="all, delete-orphan")
    teams: Mapped[list["Team"]] = relationship(back_populates="league", foreign_keys="Team.league_id")


class LeagueSubLeague(Base):
    """A subdivision within a league (e.g. American League vs National League)."""

    __tablename__ = "league_subleagues"
    __table_args__ = (UniqueConstraint("league_id", "name", name="uq_subleague_name_per_league"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))

    league: Mapped["League"] = relationship(back_populates="subleagues")
    divisions: Mapped[list["LeagueDivision"]] = relationship(back_populates="subleague", cascade="all, delete-orphan")
    teams: Mapped[list["Team"]] = relationship(back_populates="subleague")


class LeagueDivision(Base):
    """A competitive grouping inside a subleague (East, West, etc.)."""

    __tablename__ = "league_divisions"
    __table_args__ = (UniqueConstraint("league_id", "subleague_id", "name", name="uq_division_name_per_subleague"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    subleague_id: Mapped[int | None] = mapped_column(ForeignKey("league_subleagues.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(64))

    league: Mapped["League"] = relationship(back_populates="divisions")
    subleague: Mapped["LeagueSubLeague | None"] = relationship(back_populates="divisions")
    teams: Mapped[list["Team"]] = relationship(back_populates="division")


class LeagueScheduleConfig(Base):
    """How many games a league plays against division vs non-division opponents."""

    __tablename__ = "league_schedule_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    config_type: Mapped[str] = mapped_column(String(32))
    total_games: Mapped[int | None] = mapped_column(Integer, nullable=True)
    games_vs_division: Mapped[int | None] = mapped_column(Integer, nullable=True)
    games_vs_same_subleague: Mapped[int | None] = mapped_column(Integer, nullable=True)
    games_vs_other_subleague: Mapped[int | None] = mapped_column(Integer, nullable=True)

    league: Mapped["League"] = relationship(back_populates="schedule_configs")


# --- Section: Teams ---

class Team(Base):
    """A club or national team (name, colors, wins/losses, league placement)."""

    __tablename__ = "teams"
    __table_args__ = (
        Index("ix_teams_league_wins_losses", "league_id", "wins", "losses"),
        UniqueConstraint("league_id", "abbreviation", name="uq_team_abbreviation_per_league"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    nick_name: Mapped[str] = mapped_column(String(120))
    abbreviation: Mapped[str] = mapped_column(String(12), index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    subleague_id: Mapped[int | None] = mapped_column(ForeignKey("league_subleagues.id"), nullable=True, index=True)
    division_id: Mapped[int | None] = mapped_column(ForeignKey("league_divisions.id"), nullable=True, index=True)
    country: Mapped[str] = mapped_column(String(80), index=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    # own = rotate home cities/parks; opponent = away club's park; neutral = league-average site.
    home_venue_policy: Mapped[str] = mapped_column(String(16), default="own", server_default="own")
    # First season this club belongs in standings. Null means an original club (every season).
    debut_season: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    ballpark_id: Mapped[int | None] = mapped_column(ForeignKey("ballparks.id"), nullable=True, index=True)
    logo_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    color_primary: Mapped[str | None] = mapped_column(String(7), nullable=True)
    color_secondary: Mapped[str | None] = mapped_column(String(7), nullable=True)
    # SIM-312: authored standings bar. Null keeps the logo/color fallback.
    standings_bar: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    # SIM-293: regular-season games that end level. Default 0 keeps old records.
    ties: Mapped[int] = mapped_column(Integer, default=0)
    # SIM-227: the club that owns this one. Null means nobody owns it.
    # A parent may own clubs in any league, including its own. This is not a farm level.
    parent_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)

    league: Mapped["League | None"] = relationship(back_populates="teams", foreign_keys=[league_id])
    parent_team: Mapped["Team | None"] = relationship(
        back_populates="owned_teams",
        remote_side=[id],
        foreign_keys=[parent_team_id],
    )
    owned_teams: Mapped[list["Team"]] = relationship(
        back_populates="parent_team",
        foreign_keys=[parent_team_id],
    )
    subleague: Mapped["LeagueSubLeague | None"] = relationship(back_populates="teams")
    division: Mapped["LeagueDivision | None"] = relationship(back_populates="teams")
    ballpark: Mapped["Ballpark | None"] = relationship(foreign_keys=[ballpark_id])
    players: Mapped[list["Player"]] = relationship(back_populates="team")
    # SIM-515: one replaceable free-agent offer per club/player/season.
    free_agent_offers: Mapped[list["FreeAgentOffer"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    season_history: Mapped[list["TeamSeasonHistory"]] = relationship(back_populates="team", cascade="all, delete-orphan")
    ballpark_history: Mapped[list["TeamBallparkHistory"]] = relationship(
        back_populates="team",
        cascade="all, delete-orphan",
    )
    ballpark_slots: Mapped[list["TeamBallparkSlot"]] = relationship(
        back_populates="team",
        cascade="all, delete-orphan",
        order_by="TeamBallparkSlot.slot_order",
    )
    power_rating: Mapped["ClubPowerRating | None"] = relationship(
        back_populates="team",
        uselist=False,
        cascade="all, delete-orphan",
    )


class RelegationRule(Base):
    """Rule for promotion/relegation or playoff qualification between leagues."""

    __tablename__ = "relegation_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    from_division_id: Mapped[int | None] = mapped_column(ForeignKey("league_divisions.id"), nullable=True, index=True)
    to_league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    to_division_id: Mapped[int | None] = mapped_column(ForeignKey("league_divisions.id"), nullable=True, index=True)
    spots: Mapped[int] = mapped_column(Integer, default=1)
    rule_type: Mapped[str] = mapped_column(String(32), index=True)
    # Optional tournament for playoff-type rules (commissioner create/attach).
    tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)
    # Optional authored standings tiebreaker ladder (criterion ids); null = W-L then name.
    tiebreakers: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # First season whose results this rule may move (null = active for every in-world season).
    # Standings zones and offseason process_season_end both honor this floor.
    start_season: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)


class TeamSeasonHistory(Base):
    """Archived wins, losses, and final standing for one team in one season."""

    __tablename__ = "team_season_history"
    __table_args__ = (
        UniqueConstraint("team_id", "season", name="uq_team_season_history"),
        Index("ix_team_season_history_league_division", "season", "league_id", "division_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    division_id: Mapped[int | None] = mapped_column(ForeignKey("league_divisions.id"), nullable=True, index=True)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    final_standing: Mapped[int | None] = mapped_column(Integer, nullable=True)
    movement: Mapped[str | None] = mapped_column(String(32), nullable=True)

    team: Mapped["Team"] = relationship(back_populates="season_history")


class FranchiseEvent(Base):
    """Audit log for expansion, relocation, and realignment (franchise id = team id)."""

    __tablename__ = "franchise_events"
    __table_args__ = (
        Index("ix_franchise_events_team_season", "team_id", "effective_season"),
        Index("ix_franchise_events_type_season", "event_type", "effective_season"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    effective_season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)

    team: Mapped["Team | None"] = relationship(foreign_keys=[team_id])


# --- Section: Players and skills ---

class Player(Base):
    """An individual athlete (position, age curve, nationality, active roster slot)."""

    __tablename__ = "players"
    __table_args__ = (
        Index("ix_players_team_position_active", "team_id", "position", "is_active"),
        Index("ix_players_nation_active", "nation_id", "is_active"),
        Index("ix_players_secondary_nation_active", "secondary_nation_id", "is_active"),
        # SIM-229: amateur directory filters by status, nation, and age.
        Index("ix_players_status_nation_age", "player_status", "nation_id", "age"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    nation_id: Mapped[int | None] = mapped_column(ForeignKey("nations.id"), nullable=True, index=True)
    secondary_nation_id: Mapped[int | None] = mapped_column(
        ForeignKey("nations.id"), nullable=True, index=True
    )
    # City / state of birth (display texture). No coordinates.
    birth_city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    birth_state: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # One-NT-per-year commitment. Heritage fields stay; the window is nt_lock_season.
    nt_locked_nation_id: Mapped[int | None] = mapped_column(
        ForeignKey("nations.id"), nullable=True, index=True
    )
    nt_lock_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position: Mapped[str] = mapped_column(String(8), index=True)
    age: Mapped[int] = mapped_column(Integer)
    debut_age: Mapped[int] = mapped_column(Integer)
    peak_age: Mapped[int] = mapped_column(Integer)
    bats: Mapped[str] = mapped_column(String(2))
    throws: Mapped[str] = mapped_column(String(2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    # SIM-301: club roster list — 'active' plays; 'reserve' sits behind active-roster caps.
    roster_list: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    # SIM-229: 'amateur' is unsigned youth through the U21 window.
    # SIM-224: 'free_agent' is an active unsigned player (team_id NULL).
    # SIM-226: there is no draft. Amateurs older than that window become
    # free agents, then a signing sets 'pro'. 'retired' also uses is_active=False.
    player_status: Mapped[str] = mapped_column(String(16), default="pro", nullable=False)
    # SIM-228: youth eligibility uses this date against 31 December of the event season.
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # SIM-228: small draft-board nudge from U18/U21 performance. 0 means no nudge.
    draft_stock_modifier: Mapped[float] = mapped_column(Float, default=0.0)
    retired_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # SIM-232: commissioner postpone — skip auto-retire for seasons <= this value.
    retirement_postponed_until_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # SIM-231: hit + pitch as first-class identity (dual skill columns when True).
    is_two_way: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    max_pot: Mapped[int] = mapped_column(Integer, default=80)
    # SIM-291: per-skill ceilings (each ≤ max_pot). Null until a profile is rolled.
    skill_pot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # SIM-291 E: early / steady / late growth, and steady / mid / steep decline.
    growth_shape: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decline_shape: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # SIM-291 B: season of the capped in-season +1, so it cannot fire twice.
    in_season_bump_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # SIM-514: free-agency preference weights + hard/soft nos. Null until the
    # player is created/backfilled; child stories read this, not greedy FA yet.
    fa_preferences: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # SIM-40: optional IL (days remaining); ignored when world injuries_enabled is off.
    injury_days_remaining: Mapped[int] = mapped_column(Integer, default=0)
    injury_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # SIM-310: unavailable to the club while on an active national-team roster.
    # Cleared when that tournament ends. team_id stays put (no release or signing).
    nt_duty_nation_id: Mapped[int | None] = mapped_column(
        ForeignKey("nations.id"), nullable=True, index=True
    )
    nt_duty_tournament_id: Mapped[int | None] = mapped_column(
        ForeignKey("tournaments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    nt_duty_status: Mapped[str | None] = mapped_column(String(64), nullable=True)

    team: Mapped["Team | None"] = relationship(back_populates="players")
    free_agent_offers: Mapped[list["FreeAgentOffer"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )
    nation: Mapped["Nation | None"] = relationship(
        back_populates="players",
        foreign_keys=[nation_id],
    )
    secondary_nation: Mapped["Nation | None"] = relationship(foreign_keys=[secondary_nation_id])
    nt_locked_nation: Mapped["Nation | None"] = relationship(foreign_keys=[nt_locked_nation_id])
    nt_appearances: Mapped[list["NationalTeamAppearance"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )
    skills: Mapped[list["PlayerSkills"]] = relationship(back_populates="player", cascade="all, delete-orphan")
    season_stats: Mapped[list["PlayerSeasonStats"]] = relationship(back_populates="player", cascade="all, delete-orphan")
    tournament_stats: Mapped[list["PlayerTournamentStats"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class FreeAgentOffer(Base):
    """SIM-515: one replaceable club offer to an unsigned player for a season.

    Offer terms are integer whole dollars. ``aav`` is the canonical annual
    value; ``total_value`` is persisted for queryability and consistency.
    ``payroll_band`` snapshots the advisory league-prestige band at write time.
    """

    __tablename__ = "free_agent_offers"
    __table_args__ = (
        UniqueConstraint(
            "team_id",
            "player_id",
            "season",
            name="uq_free_agent_offer_team_player_season",
        ),
        Index("ix_free_agent_offers_team_season", "team_id", "season"),
        Index("ix_free_agent_offers_player_season", "player_id", "season"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), nullable=False, index=True)
    season: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    years: Mapped[int] = mapped_column(Integer, nullable=False)
    aav: Mapped[int] = mapped_column(Integer, nullable=False)
    total_value: Mapped[int] = mapped_column(Integer, nullable=False)
    payroll_band: Mapped[str] = mapped_column(String(16), nullable=False)

    team: Mapped["Team"] = relationship(back_populates="free_agent_offers")
    player: Mapped["Player"] = relationship(back_populates="free_agent_offers")


class NationalTeamAppearance(Base):
    """One season a player took a national-team lineup for one nation.

    Written at the same moment as the year lock. Cooldown, lifetime, until-age,
    and max-switches read this log. Do not rebuild it from box scores.
    """

    __tablename__ = "nt_appearances"
    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "nation_id",
            "season",
            name="uq_nt_appearance_player_nation_season",
        ),
        Index("ix_nt_appearances_player_season", "player_id", "season"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), nullable=False, index=True)
    nation_id: Mapped[int] = mapped_column(ForeignKey("nations.id"), nullable=False, index=True)
    season: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    player: Mapped["Player"] = relationship(back_populates="nt_appearances")
    nation: Mapped["Nation"] = relationship(foreign_keys=[nation_id])


class PlayerSkills(Base):
    """Rated abilities for one player in one season (contact, velocity, etc.)."""

    __tablename__ = "player_skills"
    __table_args__ = (
        UniqueConstraint("player_id", "season", name="uq_player_skills_per_season"),
        Index("ix_player_skills_season_overall", "season", "overall"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    contact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    power: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eye: Mapped[int | None] = mapped_column(Integer, nullable=True)
    speed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    velocity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    control: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stuff: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stamina: Mapped[int | None] = mapped_column(Integer, nullable=True)
    defense: Mapped[int] = mapped_column(Integer, default=40)
    # SIM-296: fielding subskills. Null falls back to defense in the engine.
    field_range: Mapped[int | None] = mapped_column(Integer, nullable=True)
    arm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    glove: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overall: Mapped[int] = mapped_column(Integer, default=40, index=True)

    player: Mapped["Player"] = relationship(back_populates="skills")

    @property
    def is_pitcher(self) -> bool:
        """True when this row has pitching ratings instead of (or in addition to) hitting."""
        return any(value is not None for value in (self.velocity, self.control, self.stuff, self.stamina))

    def as_dict(self) -> dict[str, Any]:
        """Export skill columns as a plain dictionary for the sim engine."""
        return {
            "contact": self.contact,
            "power": self.power,
            "eye": self.eye,
            "speed": self.speed,
            "velocity": self.velocity,
            "control": self.control,
            "stuff": self.stuff,
            "stamina": self.stamina,
            "defense": self.defense,
            "field_range": self.field_range,
            "arm": self.arm,
            "glove": self.glove,
            "overall": self.overall,
        }


class PlayerSeasonStats(Base):
    """Accumulated batting and pitching statistics for one player in one season."""

    __tablename__ = "player_season_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "season", name="uq_player_stats_per_season"),
        Index("ix_player_stats_team_season", "team_id", "season"),
        Index("ix_player_stats_batting", "season", "ops_plus", "avg", "hr"),
        Index("ix_player_stats_pitching", "season", "era_plus", "whip", "so"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    # SIM-308: uniform worn that season for team_id. Null means it was never recorded.
    uniform_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    games: Mapped[int] = mapped_column(Integer, default=0)
    pa: Mapped[int] = mapped_column(Integer, default=0)
    ab: Mapped[int] = mapped_column(Integer, default=0)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    doubles: Mapped[int] = mapped_column(Integer, default=0)
    triples: Mapped[int] = mapped_column(Integer, default=0)
    hr: Mapped[int] = mapped_column(Integer, default=0)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    rbi: Mapped[int] = mapped_column(Integer, default=0)
    bb: Mapped[int] = mapped_column(Integer, default=0)
    so: Mapped[int] = mapped_column(Integer, default=0)
    sb: Mapped[int] = mapped_column(Integer, default=0)
    cs: Mapped[int] = mapped_column(Integer, default=0)
    hbp: Mapped[int] = mapped_column(Integer, default=0)
    sf: Mapped[int] = mapped_column(Integer, default=0)
    gdp: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    # SIM-294: NULL until a simulated game records a fielding chance. 0 is a real zero.
    putouts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assists: Mapped[int | None] = mapped_column(Integer, nullable=True)
    double_plays: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg: Mapped[float] = mapped_column(Float, default=0.0)
    obp: Mapped[float] = mapped_column(Float, default=0.0)
    slg: Mapped[float] = mapped_column(Float, default=0.0)
    ops: Mapped[float] = mapped_column(Float, default=0.0)
    ops_plus: Mapped[int] = mapped_column(Integer, default=100)
    gs: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[float] = mapped_column(Float, default=0.0)
    w: Mapped[int] = mapped_column(Integer, default=0)
    l: Mapped[int] = mapped_column(Integer, default=0)
    sv: Mapped[int] = mapped_column(Integer, default=0)
    hld: Mapped[int] = mapped_column(Integer, default=0)
    bs: Mapped[int] = mapped_column(Integer, default=0)
    cg: Mapped[int] = mapped_column(Integer, default=0)
    sho: Mapped[int] = mapped_column(Integer, default=0)
    qs: Mapped[int] = mapped_column(Integer, default=0)
    gf: Mapped[int] = mapped_column(Integer, default=0)
    irs: Mapped[int] = mapped_column(Integer, default=0)
    ph: Mapped[int] = mapped_column(Integer, default=0)
    pr: Mapped[int] = mapped_column(Integer, default=0)
    era: Mapped[float] = mapped_column(Float, default=0.0)
    whip: Mapped[float] = mapped_column(Float, default=0.0)
    h: Mapped[int] = mapped_column(Integer, default=0)
    er: Mapped[int] = mapped_column(Integer, default=0)
    runs_allowed: Mapped[int] = mapped_column(Integer, default=0)
    hr_allowed: Mapped[int] = mapped_column(Integer, default=0)
    era_plus: Mapped[int] = mapped_column(Integer, default=100)

    player: Mapped["Player"] = relationship(back_populates="season_stats")


class PlayerTournamentStats(Base):
    """Accumulated batting/pitching stats for one player in one tournament.

    Includes club tournaments (playoffs, GAC) and national-team competitions
    (WBC, World Cup, regional cups). Unique per (player_id, tournament_id).
    """

    __tablename__ = "player_tournament_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "tournament_id", name="uq_player_stats_per_tournament"),
        Index("ix_player_tournament_stats_team_season", "team_id", "season"),
        Index("ix_player_tournament_stats_tournament", "tournament_id", "ops_plus", "era_plus"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    tournament_id: Mapped[int] = mapped_column(
        ForeignKey("tournaments.id", ondelete="CASCADE"), index=True
    )
    season: Mapped[int] = mapped_column(Integer, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    games: Mapped[int] = mapped_column(Integer, default=0)
    pa: Mapped[int] = mapped_column(Integer, default=0)
    ab: Mapped[int] = mapped_column(Integer, default=0)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    doubles: Mapped[int] = mapped_column(Integer, default=0)
    triples: Mapped[int] = mapped_column(Integer, default=0)
    hr: Mapped[int] = mapped_column(Integer, default=0)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    rbi: Mapped[int] = mapped_column(Integer, default=0)
    bb: Mapped[int] = mapped_column(Integer, default=0)
    so: Mapped[int] = mapped_column(Integer, default=0)
    sb: Mapped[int] = mapped_column(Integer, default=0)
    cs: Mapped[int] = mapped_column(Integer, default=0)
    hbp: Mapped[int] = mapped_column(Integer, default=0)
    sf: Mapped[int] = mapped_column(Integer, default=0)
    gdp: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    putouts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assists: Mapped[int | None] = mapped_column(Integer, nullable=True)
    double_plays: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg: Mapped[float] = mapped_column(Float, default=0.0)
    obp: Mapped[float] = mapped_column(Float, default=0.0)
    slg: Mapped[float] = mapped_column(Float, default=0.0)
    ops: Mapped[float] = mapped_column(Float, default=0.0)
    ops_plus: Mapped[int] = mapped_column(Integer, default=100)
    gs: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[float] = mapped_column(Float, default=0.0)
    w: Mapped[int] = mapped_column(Integer, default=0)
    l: Mapped[int] = mapped_column(Integer, default=0)
    sv: Mapped[int] = mapped_column(Integer, default=0)
    hld: Mapped[int] = mapped_column(Integer, default=0)
    bs: Mapped[int] = mapped_column(Integer, default=0)
    cg: Mapped[int] = mapped_column(Integer, default=0)
    sho: Mapped[int] = mapped_column(Integer, default=0)
    qs: Mapped[int] = mapped_column(Integer, default=0)
    gf: Mapped[int] = mapped_column(Integer, default=0)
    irs: Mapped[int] = mapped_column(Integer, default=0)
    ph: Mapped[int] = mapped_column(Integer, default=0)
    pr: Mapped[int] = mapped_column(Integer, default=0)
    era: Mapped[float] = mapped_column(Float, default=0.0)
    whip: Mapped[float] = mapped_column(Float, default=0.0)
    h: Mapped[int] = mapped_column(Integer, default=0)
    er: Mapped[int] = mapped_column(Integer, default=0)
    runs_allowed: Mapped[int] = mapped_column(Integer, default=0)
    hr_allowed: Mapped[int] = mapped_column(Integer, default=0)
    era_plus: Mapped[int] = mapped_column(Integer, default=100)

    player: Mapped["Player"] = relationship(back_populates="tournament_stats")
    tournament: Mapped["Tournament"] = relationship()


class PlayerSplitStats(Base):
    """Accumulated split lines (home/away, vs L/R) for one player in one season."""

    __tablename__ = "player_split_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "season", "split_type", "split_value", name="uq_player_split"),
        Index("ix_player_split_stats_season_type", "season", "split_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    split_type: Mapped[str] = mapped_column(String(32), index=True)  # home_away | vs_hand
    split_value: Mapped[str] = mapped_column(String(16), index=True)  # home/away | L/R
    games: Mapped[int] = mapped_column(Integer, default=0)
    pa: Mapped[int] = mapped_column(Integer, default=0)
    ab: Mapped[int] = mapped_column(Integer, default=0)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    doubles: Mapped[int] = mapped_column(Integer, default=0)
    triples: Mapped[int] = mapped_column(Integer, default=0)
    hr: Mapped[int] = mapped_column(Integer, default=0)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    rbi: Mapped[int] = mapped_column(Integer, default=0)
    bb: Mapped[int] = mapped_column(Integer, default=0)
    so: Mapped[int] = mapped_column(Integer, default=0)
    hbp: Mapped[int] = mapped_column(Integer, default=0)
    sf: Mapped[int] = mapped_column(Integer, default=0)
    avg: Mapped[float] = mapped_column(Float, default=0.0)
    obp: Mapped[float] = mapped_column(Float, default=0.0)
    slg: Mapped[float] = mapped_column(Float, default=0.0)
    ops: Mapped[float] = mapped_column(Float, default=0.0)
    ip: Mapped[float] = mapped_column(Float, default=0.0)
    er: Mapped[int] = mapped_column(Integer, default=0)
    h_allowed: Mapped[int] = mapped_column(Integer, default=0)
    bb_allowed: Mapped[int] = mapped_column(Integer, default=0)
    so_pitched: Mapped[int] = mapped_column(Integer, default=0)
    era: Mapped[float] = mapped_column(Float, default=0.0)

    player: Mapped["Player"] = relationship()


# --- Section: Ballparks ---

class Ballpark(Base):
    """A stadium with park factors and fence distances that affect scoring."""

    __tablename__ = "ballparks"
    __table_args__ = (UniqueConstraint("city", "country", name="uq_ballpark_city_country"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    city: Mapped[str] = mapped_column(String(120), index=True)
    country: Mapped[str] = mapped_column(String(80), index=True)
    hr_factor: Mapped[int] = mapped_column(Integer, default=100)
    double_factor: Mapped[int] = mapped_column(Integer, default=100)
    triple_factor: Mapped[int] = mapped_column(Integer, default=100)
    single_factor: Mapped[int] = mapped_column(Integer, default=100)
    contact_factor: Mapped[int] = mapped_column(Integer, default=100)
    hr_factor_lhb: Mapped[int] = mapped_column(Integer, default=100)
    hr_factor_rhb: Mapped[int] = mapped_column(Integer, default=100)
    double_factor_lhb: Mapped[int] = mapped_column(Integer, default=100)
    double_factor_rhb: Mapped[int] = mapped_column(Integer, default=100)
    triple_factor_lhb: Mapped[int] = mapped_column(Integer, default=100)
    triple_factor_rhb: Mapped[int] = mapped_column(Integer, default=100)
    single_factor_lhb: Mapped[int] = mapped_column(Integer, default=100)
    single_factor_rhb: Mapped[int] = mapped_column(Integer, default=100)
    contact_factor_lhb: Mapped[int] = mapped_column(Integer, default=100)
    contact_factor_rhb: Mapped[int] = mapped_column(Integer, default=100)
    lf_pole_ft: Mapped[int] = mapped_column(Integer, default=330)
    lf_ft: Mapped[int] = mapped_column(Integer, default=330)
    lcf_gap_ft: Mapped[int] = mapped_column(Integer, default=375)
    cf_ft: Mapped[int] = mapped_column(Integer, default=400)
    rcf_gap_ft: Mapped[int] = mapped_column(Integer, default=375)
    rf_ft: Mapped[int] = mapped_column(Integer, default=330)
    rf_pole_ft: Mapped[int] = mapped_column(Integer, default=330)
    # Extra engine factor. 0 = sea level (index 100). Weather and time-of-day are not stored.
    altitude_ft: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Presentation only — games do not simulate sellouts or attendance.
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    logo_path: Mapped[str | None] = mapped_column(String(255), nullable=True)

    tenants: Mapped[list["TeamBallparkHistory"]] = relationship(back_populates="ballpark")
    team_slots: Mapped[list["TeamBallparkSlot"]] = relationship(
        back_populates="ballpark",
        cascade="all, delete-orphan",
    )
    tournament_slots: Mapped[list["TournamentBallparkSlot"]] = relationship(
        back_populates="ballpark",
        cascade="all, delete-orphan",
    )


class TeamBallparkSlot(Base):
    """Ordered home stadiums for a club; rotates between home games when multiple."""

    __tablename__ = "team_ballpark_slots"
    __table_args__ = (
        UniqueConstraint("team_id", "ballpark_id", name="uq_team_ballpark_slot"),
        UniqueConstraint("team_id", "slot_order", name="uq_team_ballpark_slot_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    ballpark_id: Mapped[int] = mapped_column(ForeignKey("ballparks.id"), index=True)
    slot_order: Mapped[int] = mapped_column(Integer, default=0)

    team: Mapped["Team"] = relationship(back_populates="ballpark_slots")
    ballpark: Mapped["Ballpark"] = relationship(back_populates="team_slots")


class TournamentBallparkSlot(Base):
    """Ordered host stadiums for a tournament edition; rotates between games."""

    __tablename__ = "tournament_ballpark_slots"
    __table_args__ = (
        UniqueConstraint("tournament_id", "ballpark_id", name="uq_tournament_ballpark_slot"),
        UniqueConstraint("tournament_id", "slot_order", name="uq_tournament_ballpark_slot_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"), index=True)
    ballpark_id: Mapped[int] = mapped_column(ForeignKey("ballparks.id"), index=True)
    slot_order: Mapped[int] = mapped_column(Integer, default=0)

    tournament: Mapped["Tournament"] = relationship(back_populates="ballpark_slots")
    ballpark: Mapped["Ballpark"] = relationship(back_populates="tournament_slots")


class TeamBallparkHistory(Base):
    """Tenure of a franchise at a ballpark (survives relocation; old parks stay browsable)."""

    __tablename__ = "team_ballpark_history"
    __table_args__ = (
        Index("ix_team_ballpark_history_team_active", "team_id", "end_season"),
        Index("ix_team_ballpark_history_ballpark", "ballpark_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    ballpark_id: Mapped[int] = mapped_column(ForeignKey("ballparks.id"), index=True)
    start_season: Mapped[int] = mapped_column(Integer, index=True)
    end_season: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    team: Mapped["Team"] = relationship(back_populates="ballpark_history")
    ballpark: Mapped["Ballpark"] = relationship(back_populates="tenants")


# --- Section: Games and box scores ---

class Game(Base):
    """One scheduled or completed baseball game (scores, date, venue, type)."""

    __tablename__ = "games"
    __table_args__ = (
        Index("ix_games_league_date", "league_id", "date"),
        Index("ix_games_season_status", "season", "status"),
        Index("ix_games_tournament_round", "tournament_id", "season"),
        Index("ix_games_season_status_type_date", "season", "status", "game_type", "date"),
        Index("ix_games_league_status_date_id", "league_id", "status", "date", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    home_venue_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    venue_country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    home_score: Mapped[int] = mapped_column(Integer, default=0)
    away_score: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="scheduled", index=True)
    inning_scores: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    game_type: Mapped[str] = mapped_column(String(32), default="regular", index=True)

    logs: Mapped[list["GameLog"]] = relationship(back_populates="game", cascade="all, delete-orphan")
    play_archive: Mapped["GamePlayArchive | None"] = relationship(
        back_populates="game",
        cascade="all, delete-orphan",
        uselist=False,
    )
    box_score_lines: Mapped[list["BoxScoreLinePlayer"]] = relationship(back_populates="game", cascade="all, delete-orphan")


class GameLog(Base):
    """Play-by-play text for one half-inning event in a game."""

    __tablename__ = "game_logs"
    __table_args__ = (Index("ix_game_logs_game_inning_half", "game_id", "inning", "half"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"), index=True)
    inning: Mapped[int] = mapped_column(Integer)
    half: Mapped[str] = mapped_column(String(8))
    event_text: Mapped[str] = mapped_column(Text)
    batter_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True)
    pitcher_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True)
    # SIM-445: pre-PA scorebug snapshot (outs, bases mask, score, count). Compact keys.
    state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    game: Mapped["Game"] = relationship(back_populates="logs")


class GamePlayArchive(Base):
    """SIM-298: one compact play log per game (JSON for recent seasons, gzip for historic)."""

    __tablename__ = "game_play_archives"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"), primary_key=True)
    # "json" opens immediately; "gzip" is historic and may be slower to expand.
    encoding: Mapped[str] = mapped_column(String(16), default="json")
    payload: Mapped[bytes] = mapped_column(LargeBinary)

    game: Mapped["Game"] = relationship(back_populates="play_archive")


class BoxScoreLinePlayer(Base):
    """One player's batting or pitching line in a single game's box score."""

    __tablename__ = "box_score_line_players"
    __table_args__ = (
        Index("ix_box_score_game_team_player", "game_id", "team_id", "player_id"),
        Index("ix_box_score_team_pitcher_game", "team_id", "is_pitcher", "game_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"), index=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    is_pitcher: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-250: batting order (1-9), defensive position, and pitcher entry inning for box UI.
    batting_order: Mapped[int] = mapped_column(Integer, default=0)
    defensive_position: Mapped[str] = mapped_column(String(8), default="")
    entered_inning: Mapped[int] = mapped_column(Integer, default=0)
    ab: Mapped[int] = mapped_column(Integer, default=0)
    r: Mapped[int] = mapped_column(Integer, default=0)
    h: Mapped[int] = mapped_column(Integer, default=0)
    doubles: Mapped[int] = mapped_column(Integer, default=0)
    triples: Mapped[int] = mapped_column(Integer, default=0)
    hr: Mapped[int] = mapped_column(Integer, default=0)
    rbi: Mapped[int] = mapped_column(Integer, default=0)
    bb: Mapped[int] = mapped_column(Integer, default=0)
    so: Mapped[int] = mapped_column(Integer, default=0)
    sb: Mapped[int] = mapped_column(Integer, default=0)
    cs: Mapped[int] = mapped_column(Integer, default=0)
    hbp: Mapped[int] = mapped_column(Integer, default=0)
    sf: Mapped[int] = mapped_column(Integer, default=0)
    gdp: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    putouts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assists: Mapped[int | None] = mapped_column(Integer, nullable=True)
    double_plays: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg: Mapped[float] = mapped_column(Float, default=0.0)
    ip: Mapped[float] = mapped_column(Float, default=0.0)
    er: Mapped[int] = mapped_column(Integer, default=0)
    hr_allowed: Mapped[int] = mapped_column(Integer, default=0)
    gs: Mapped[int] = mapped_column(Integer, default=0)
    w: Mapped[int] = mapped_column(Integer, default=0)
    l: Mapped[int] = mapped_column(Integer, default=0)
    sv: Mapped[int] = mapped_column(Integer, default=0)
    hld: Mapped[int] = mapped_column(Integer, default=0)
    bs: Mapped[int] = mapped_column(Integer, default=0)
    cg: Mapped[int] = mapped_column(Integer, default=0)
    sho: Mapped[int] = mapped_column(Integer, default=0)
    qs: Mapped[int] = mapped_column(Integer, default=0)
    gf: Mapped[int] = mapped_column(Integer, default=0)
    irs: Mapped[int] = mapped_column(Integer, default=0)
    ph: Mapped[int] = mapped_column(Integer, default=0)
    pr: Mapped[int] = mapped_column(Integer, default=0)
    era: Mapped[float] = mapped_column(Float, default=0.0)

    game: Mapped["Game"] = relationship(back_populates="box_score_lines")


class RelegationPlayoff(Base):
    """A promotion/relegation playoff series between two teams."""

    __tablename__ = "relegation_playoffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("relegation_rules.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    winner_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)


# --- Section: Tournaments ---

class Tournament(Base):
    """A multi-stage competition (World Cup, league playoffs, GAC, etc.)."""

    __tablename__ = "tournaments"
    __table_args__ = (
        Index("ix_tournaments_season_phase", "season", "phase"),
        Index("ix_tournaments_season_phase_status", "season", "phase", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    abbreviation: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    team_source: Mapped[str] = mapped_column(String(16), default="club", index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    # Legacy calendar bucket. Nullable after SIM-320: the year clock is season_schedule.
    phase: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    entry_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    logo_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="upcoming", index=True)
    stage_count: Mapped[int] = mapped_column(Integer, default=1)
    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False)
    recurrence_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    host_cities: Mapped[list[dict[str, str]] | None] = mapped_column(JSON, nullable=True)
    host_city_rotation: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Per-edition neutral host (World Cup etc.); template pools stay on host_cities.
    host_sites: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    # clear: next edition starts without hosts. advance: copy the next pool slice.
    host_recurrence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    host_nation_id: Mapped[int | None] = mapped_column(ForeignKey("nations.id"), nullable=True, index=True)
    host_ballpark_id: Mapped[int | None] = mapped_column(ForeignKey("ballparks.id"), nullable=True, index=True)
    prestige: Mapped[int] = mapped_column(Integer, default=5)
    legacy_awarded: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-293: partial or full rule pack. Null inherits league, then world.
    rule_pack: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # SIM-228: u18 or u21. Null is an open (pro / senior) event. There is no u15.
    age_band: Mapped[str | None] = mapped_column(String(8), nullable=True, index=True)
    # Inclusive cutoff: 18 means players who are 18 on the offseason cutoff can play.
    age_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Set after the post-event draft-stock nudge so a second finalize does not stack it.
    youth_stock_applied: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-306: ladder family (wbl) and tier (1 = Tables I … 13 = Tables XIII).
    family_key: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    family_tier: Mapped[int | None] = mapped_column(Integer, nullable=True)

    league: Mapped["League | None"] = relationship(foreign_keys=[league_id])
    host_nation: Mapped["Nation | None"] = relationship(foreign_keys=[host_nation_id])
    host_ballpark: Mapped["Ballpark | None"] = relationship(foreign_keys=[host_ballpark_id])
    ballpark_slots: Mapped[list["TournamentBallparkSlot"]] = relationship(
        back_populates="tournament",
        cascade="all, delete-orphan",
        order_by="TournamentBallparkSlot.slot_order",
    )
    stages: Mapped[list["TournamentStage"]] = relationship(back_populates="tournament", cascade="all, delete-orphan")
    entries: Mapped[list["TournamentEntry"]] = relationship(back_populates="tournament", cascade="all, delete-orphan")
    qualifier_spots: Mapped[list["QualifierSpot"]] = relationship(
        back_populates="source_tournament",
        foreign_keys="QualifierSpot.source_tournament_id",
    )
    berth_recipes: Mapped[list["BerthRecipe"]] = relationship(
        back_populates="source_tournament",
        cascade="all, delete-orphan",
    )


class TournamentStage(Base):
    """One round or phase inside a tournament (group stage, bracket, etc.)."""

    __tablename__ = "tournament_stages"
    __table_args__ = (
        UniqueConstraint("tournament_id", "stage_number", name="uq_stage_number_per_tournament"),
        Index("ix_tournament_stages_status_round", "status", "current_bracket_round"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"), index=True)
    stage_number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(160))
    format: Mapped[str] = mapped_column(String(32), index=True)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    current_bracket_round: Mapped[int | None] = mapped_column(Integer, nullable=True)

    tournament: Mapped["Tournament"] = relationship(back_populates="stages")
    groups: Mapped[list["TournamentGroup"]] = relationship(back_populates="stage", cascade="all, delete-orphan")
    entries: Mapped[list["TournamentEntry"]] = relationship(back_populates="stage", cascade="all, delete-orphan")
    advancement_rules: Mapped[list["TournamentAdvancementRule"]] = relationship(
        back_populates="from_stage",
        cascade="all, delete-orphan",
        foreign_keys="TournamentAdvancementRule.from_stage_id",
    )
    games: Mapped[list["TournamentGame"]] = relationship(back_populates="stage", cascade="all, delete-orphan")


class TournamentGroup(Base):
    """A pool within a stage (Group A, Group B, ...)."""

    __tablename__ = "tournament_groups"
    __table_args__ = (UniqueConstraint("stage_id", "name", name="uq_group_name_per_stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("tournament_stages.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))

    stage: Mapped["TournamentStage"] = relationship(back_populates="groups")
    entries: Mapped[list["TournamentEntry"]] = relationship(back_populates="group")


class TournamentEntry(Base):
    """One team's participation in a tournament stage (seed, group, status)."""

    __tablename__ = "tournament_entries"
    __table_args__ = (
        Index("ix_tournament_entries_stage_status", "stage_id", "status"),
        UniqueConstraint("tournament_id", "stage_id", "team_id", name="uq_entry_per_stage_team"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"), index=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("tournament_stages.id"), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("tournament_groups.id"), nullable=True, index=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Phase-start snapshot: elo_rank is locked for tournament display; elo_rating is
    # historical (UI shows live Nation Elo mid-event via serializers).
    elo_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    elo_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)

    tournament: Mapped["Tournament"] = relationship(back_populates="entries")
    stage: Mapped["TournamentStage"] = relationship(back_populates="entries")
    group: Mapped["TournamentGroup | None"] = relationship(back_populates="entries")


class YouthRosterSlot(Base):
    """One amateur assigned to a national team for one U18 or U21 tournament.

    Auto-pick fills these before the event. A commissioner edit sets
    ``commissioner_pick`` so a later auto-build leaves that nation alone.
    A player appears on at most one nation in the same tournament.
    """

    __tablename__ = "youth_roster_slots"
    __table_args__ = (
        UniqueConstraint("tournament_id", "player_id", name="uq_youth_roster_player"),
        Index("ix_youth_roster_tournament_team", "tournament_id", "team_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"), nullable=False, index=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), nullable=False, index=True)
    commissioner_pick: Mapped[bool] = mapped_column(Boolean, default=False)


class TournamentAdvancementRule(Base):
    """Defines how many teams advance from one stage/group to another."""

    __tablename__ = "tournament_advancement_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_stage_id: Mapped[int] = mapped_column(ForeignKey("tournament_stages.id"), index=True)
    to_stage_id: Mapped[int] = mapped_column(ForeignKey("tournament_stages.id"), index=True)
    from_group_id: Mapped[int | None] = mapped_column(ForeignKey("tournament_groups.id"), nullable=True, index=True)
    to_group_id: Mapped[int | None] = mapped_column(ForeignKey("tournament_groups.id"), nullable=True, index=True)
    qualifier_type: Mapped[str] = mapped_column(String(32), index=True)
    spots: Mapped[int] = mapped_column(Integer, default=1)

    from_stage: Mapped["TournamentStage"] = relationship(back_populates="advancement_rules", foreign_keys=[from_stage_id])


class TournamentGame(Base):
    """Links a real Game row to its place in a tournament bracket or group."""

    __tablename__ = "tournament_games"
    __table_args__ = (
        Index("ix_tournament_games_stage_round", "stage_id", "round_number"),
        Index("ix_tournament_games_stage_group_round", "stage_id", "group_id", "round_number"),
        Index("ix_tournament_games_stage_slot", "stage_id", "bracket_slot"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("tournament_stages.id"), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("tournament_groups.id"), nullable=True, index=True)
    bracket_slot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"), index=True)
    series_game_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    round_number: Mapped[int] = mapped_column(Integer, default=1)
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)

    stage: Mapped["TournamentStage"] = relationship(back_populates="games")


# --- Section: Qualifiers and calendar ---

class QualifierSpot(Base):
    """A reserved berth in a future tournament (source league/tournament, status)."""

    __tablename__ = "qualifier_spots"
    __table_args__ = (Index("ix_qualifier_spots_season_status", "target_season", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    target_season: Mapped[int] = mapped_column(Integer, index=True)
    target_tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)
    target_series_key: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    source_tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)
    source_league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    qualifier_type: Mapped[str] = mapped_column(String(32))
    spots: Mapped[int] = mapped_column(Integer, default=1)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # SIM-299: which authored recipe produced this row, and which slot inside it.
    recipe_id: Mapped[int | None] = mapped_column(ForeignKey("berth_recipes.id"), nullable=True, index=True)
    recipe_slot: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_stage_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # pending until the source finishes; in = natural finisher; backfilled = next team after a skip.
    fill_state: Mapped[str] = mapped_column(String(16), default="pending")
    # SIM-306: inclusive finish band (places 1–4, 5–8, 9–12). Null for other berth kinds.
    place_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    place_to: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source_tournament: Mapped["Tournament | None"] = relationship(
        back_populates="qualifier_spots",
        foreign_keys=[source_tournament_id],
    )
    target_tournament: Mapped["Tournament | None"] = relationship(foreign_keys=[target_tournament_id])
    recipe: Mapped["BerthRecipe | None"] = relationship(back_populates="qualifier_spots")


class BerthRecipe(Base):
    """Named berth rule (champion, finalists, top N, league playoff) cloned with the series.

    Recurrence copies this row, not last year's clubs. Spots are generated from it
    and stay empty until the source stage or league table is ready.
    """

    __tablename__ = "berth_recipes"
    __table_args__ = (Index("ix_berth_recipes_source", "source_tournament_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    edition: Mapped[str] = mapped_column(String(16), default="this")
    target_series_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_stage_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    spots: Mapped[int] = mapped_column(Integer, default=1)
    playoff_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    top_n: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wildcard_spots: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # SIM-306: inclusive table places for a finish_band recipe. Null for other kinds.
    place_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    place_to: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source_tournament: Mapped["Tournament"] = relationship(back_populates="berth_recipes")
    qualifier_spots: Mapped[list["QualifierSpot"]] = relationship(back_populates="recipe")


# Backward-compatible alias for legacy imports and migration code.
GACQualifierSpot = QualifierSpot


class SeasonSchedule(Base):
    """One row on the year list. Order is schedule_index, not a calendar phase.

    Kinds: offseason, tournament, family, league, playoffs, gac.
    Offseason and league are system rows. Big XII is one family row.
    Playoffs and GAC stay separate rows.
    """

    __tablename__ = "season_schedule"
    __table_args__ = (
        UniqueConstraint("season", "schedule_index", name="uq_season_schedule_index"),
        Index("ix_season_schedule_season_kind", "season", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    schedule_index: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    tournament_id: Mapped[int | None] = mapped_column(ForeignKey("tournaments.id"), nullable=True, index=True)
    family_key: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)

    tournament: Mapped["Tournament | None"] = relationship(foreign_keys=[tournament_id])


class SeasonCalendar(Base):
    """Date range and status for one phase of one season (league end day, legacy rows)."""

    __tablename__ = "season_calendar"
    __table_args__ = (UniqueConstraint("season", "phase", name="uq_calendar_phase_per_season"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    phase: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    start_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class CurrentSeasonState(Base):
    """Singleton row tracking the live season year, phase, and simulation day."""

    __tablename__ = "current_season_state"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    season: Mapped[int] = mapped_column(Integer, index=True)
    current_phase: Mapped[str] = mapped_column(String(32), index=True)
    # SIM-320: the live row on season_schedule. current_phase does not pick the next event.
    current_schedule_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    phase_day: Mapped[int] = mapped_column(Integer, default=1)
    # SIM-339: monotonic user-facing Day counter for the season (not calendar year-day).
    # Advances on each sim calendar step; resets to 0 in offseason. Engine math still
    # uses phase_day / current_date.
    season_progress_day: Mapped[int] = mapped_column(Integer, default=0)
    current_bracket_round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paused_for_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # quote=True: SQLite treats unquoted current_date as today's date, so writes
    # would stamp the real-world day instead of the season clock.
    current_date: Mapped[date | None] = mapped_column(
        "current_date", Date, nullable=True, quote=True
    )
    # SIM-45: season year whose offseason promo/rel + BQ already applied (confirm gate).
    offseason_applied_season: Mapped[int | None] = mapped_column(Integer, nullable=True)


class WorldMeta(Base):
    """Singleton row describing the save/template identity stored inside a .sim file."""

    __tablename__ = "world_meta"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    name: Mapped[str] = mapped_column(String(120), default="Worldwide Federation")
    kind: Mapped[str] = mapped_column(String(16), default="save")  # save | template
    source_template: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    saved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # SIM-40: optional injuries (IL). Default off so existing worlds stay unchanged.
    injuries_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-298: when on, bulk sim also writes full GameLog rows (slower). Default off.
    verbose_pbp: Mapped[bool] = mapped_column(Boolean, default=False)
    # SIM-305: preset id (historic_slow, historic_rapid, modern, custom). Knobs live in bq_growth.
    bq_spread_mode: Mapped[str] = mapped_column(String(16), default="historic_slow")
    # SIM-305: commissioner growth knobs. Null uses Historic (slow).
    bq_growth: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # SIM-305: which achievement grants which eligible rung. Null uses the default ladder.
    bq_ladder: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # SIM-297: derived year-lock flag. True only when nt_switch_mode is season.
    # Old saves leave nt_switch_mode null and this boolean is the source of truth.
    one_nt_per_year: Mapped[bool] = mapped_column(Boolean, default=True)
    # SIM-303: off | season | cooldown | lifetime | until_age | max_switches.
    # Null on old rows — derive season from one_nt_per_year true, off from false.
    nt_switch_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # x years, age y, or z switches. Unused modes leave the last value stored.
    nt_switch_param: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # SIM-293: world default rule pack for new leagues and events with no override.
    # Null uses classic defaults (9 innings, DH, no ghost, no mercy).
    rule_pack: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Commissioner-saved rule pack presets ({id, label, pack}).
    saved_rule_presets: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    # SIM-291: "season-month" of the last in-season development bump. League days
    # skip the roster scan when this already matches the current month.
    dev_bump_stamp: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # SIM-318: Big XII opt-in. Null on old rows until the first read: on when a
    # ladder already exists, otherwise off. New worlds stay off until checked.
    wbl_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # SIM-496: per-save active play-region names for selectors. Null = legacy
    # unconstrained (all catalog regions). Empty list = scrubbed / none active.
    # Deactivate never deletes templates or rewrites league/nation rows.
    active_regions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)


class TransactionLog(Base):
    """Chronological ledger of roster moves, retirements, signings, and trades."""

    __tablename__ = "transaction_log"
    __table_args__ = (
        Index("ix_transaction_log_season_created", "season", "created_at"),
        Index("ix_transaction_log_team_season", "team_id", "season"),
        Index("ix_transaction_log_player_season", "player_id", "season"),
        Index("ix_transaction_log_nation_season", "nation_id", "season"),
        Index("ix_transaction_log_event_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    event_type: Mapped[str] = mapped_column(String(32))
    headline: Mapped[str] = mapped_column(String(255))
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True, index=True)
    nation_id: Mapped[int | None] = mapped_column(ForeignKey("nations.id"), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class SimulationResult(Base):
    """A saved headline and JSON payload from a simulation step (for news/history)."""

    __tablename__ = "simulation_results"
    __table_args__ = (Index("ix_simulation_results_season_created", "season", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    result_type: Mapped[str] = mapped_column(String(32), index=True)
    headline: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class SimulationJob(Base):
    """Durable background simulation job with progress and cancellation support."""

    __tablename__ = "simulation_jobs"
    __table_args__ = (Index("ix_simulation_jobs_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_type: Mapped[str] = mapped_column(String(32), index=True)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    progress_current: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LeagueSeasonAlmanac(Base):
    """Frozen end-of-season archive for one league in one year (standings, leaders, champion)."""

    __tablename__ = "league_season_almanacs"
    __table_args__ = (UniqueConstraint("league_id", "season", name="uq_league_season_almanac"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class TournamentAlmanac(Base):
    """Frozen archive for one completed tournament edition (bracket, top four, leaders)."""

    __tablename__ = "tournament_almanacs"
    __table_args__ = (UniqueConstraint("tournament_id", name="uq_tournament_almanac"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id", ondelete="CASCADE"), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class NationSeasonSummary(Base):
    """Lighter year-end nation snapshot (Elo, intl W-L, notable tournament finishes)."""

    __tablename__ = "nation_season_summaries"
    __table_args__ = (UniqueConstraint("nation_id", "season", name="uq_nation_season_summary"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    nation_id: Mapped[int] = mapped_column(ForeignKey("nations.id"), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class SeasonAward(Base):
    """Published season honor (MVP, Cy Young, etc.) for a league or tournament edition."""

    __tablename__ = "season_awards"
    __table_args__ = (
        Index("ix_season_awards_league_season", "league_id", "season"),
        Index("ix_season_awards_tournament", "tournament_id"),
        Index("ix_season_awards_player_season", "player_id", "season"),
        UniqueConstraint("slot_key", name="uq_season_award_slot_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Deterministic unique slot, e.g. "league:3:2000:mvp:" or "tournament:9:2000:gold_glove:SS".
    slot_key: Mapped[str] = mapped_column(String(96), index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    tournament_id: Mapped[int | None] = mapped_column(
        ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    season: Mapped[int] = mapped_column(Integer, index=True)
    award_type: Mapped[str] = mapped_column(String(32), index=True)
    # Gold Glove / Silver Slugger position slot; empty string for league-wide awards.
    position: Mapped[str] = mapped_column(String(8), default="")
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    formula_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class PlayerMilestone(Base):
    """Persistent rare achievement (no-hitter, cycle, 300th HR, triple crown, etc.)."""

    __tablename__ = "player_milestones"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_player_milestone_dedupe_key"),
        Index("ix_player_milestones_player_season", "player_id", "season"),
        Index("ix_player_milestones_type_season", "milestone_type", "season"),
        Index("ix_player_milestones_game", "game_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Deterministic unique key, e.g. "game:42:no_hitter:7" or "season:2000:3:batting_triple_crown:7".
    dedupe_key: Mapped[str] = mapped_column(String(128), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    milestone_type: Mapped[str] = mapped_column(String(40), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id"), nullable=True, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class HallOfFameInductee(Base):
    """Hall of Fame plaque row — one player inducted in one class season (SIM-240)."""

    __tablename__ = "hall_of_fame_inductees"
    __table_args__ = (
        UniqueConstraint("player_id", name="uq_hof_inductee_player"),
        Index("ix_hof_inductees_class_season", "class_season"),
        Index("ix_hof_inductees_points", "points"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    class_season: Mapped[int] = mapped_column(Integer, index=True)
    points: Mapped[float] = mapped_column(Float, default=0.0)
    formula_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class RetiredNumber(Base):
    """A uniform number retired by one franchise for one player (SIM-308).

    ``franchise_id`` is the team id. Relocation keeps the same team row, so the
    honor stays with the franchise. One number and one player per franchise.
    """

    __tablename__ = "retired_numbers"
    __table_args__ = (
        UniqueConstraint("franchise_id", "number", name="uq_retired_number_per_franchise"),
        UniqueConstraint("franchise_id", "player_id", name="uq_retired_player_per_franchise"),
        Index("ix_retired_numbers_player", "player_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    franchise_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    season_retired: Mapped[int] = mapped_column(Integer, index=True)


class RivalPair(Base):
    """Commissioner-authored rivalry between two clubs (SIM-307).

    Stored as an unordered pair: ``team_low_id`` is the smaller team id.
    The sim does not derive these from playoffs, standings, or photo finishes.
    Relocation keeps the same team row, so the pair stays until the commissioner removes it.
    """

    __tablename__ = "rival_pairs"
    __table_args__ = (
        UniqueConstraint("team_low_id", "team_high_id", name="uq_rival_pair"),
        Index("ix_rival_pairs_high", "team_high_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    team_low_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    team_high_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))


class YearInReview(Base):
    """World-level year-in-review article snapshot for one completed season (SIM-237)."""

    __tablename__ = "year_in_reviews"
    __table_args__ = (UniqueConstraint("season", name="uq_year_in_review_season"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class YearbookSnapshot(Base):
    """Frozen world yearbook for one completed season (SIM-295).

    Payload holds champs, awards, World Cup result, BQ deltas, top OPS/WAR
    when those stats exist, and the narrative blurbs for that year. Readers
    serve this JSON and do not rebuild it from live tables.
    """

    __tablename__ = "yearbook_snapshots"
    __table_args__ = (UniqueConstraint("season", name="uq_yearbook_snapshot_season"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class YearlyReport(Base):
    """Frozen season-end yearly report (SIM-342) — cover, chapters, madlibs, CSV grids."""

    __tablename__ = "yearly_reports"
    __table_args__ = (UniqueConstraint("season", name="uq_yearly_report_season"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class RecordBookEntry(Base):
    """Current holder for one league/tournament-class record (SIM-236)."""

    __tablename__ = "record_book_entries"
    __table_args__ = (
        UniqueConstraint(
            "book_key",
            "record_key",
            "scope",
            name="uq_record_book_entry_slot",
        ),
        Index("ix_record_book_entries_league_scope", "league_id", "scope"),
        Index("ix_record_book_entries_tournament_scope", "tournament_class", "scope"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Deterministic book id, e.g. "league:3" or "tournament:World Cup".
    book_key: Mapped[str] = mapped_column(String(160), index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    # Recurring tournament identity (name); empty string for league books.
    tournament_class: Mapped[str] = mapped_column(String(160), default="", index=True)
    record_key: Mapped[str] = mapped_column(String(40), index=True)
    scope: Mapped[str] = mapped_column(String(16), index=True)  # season | career
    holder_player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    value: Mapped[float] = mapped_column(Float, default=0.0)
    season_set: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    previous_holder: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_broken_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class RecordBreakEvent(Base):
    """Audit + news payload when a record book entry changes hands (SIM-236)."""

    __tablename__ = "record_break_events"
    __table_args__ = (
        Index("ix_record_break_events_book_season", "book_key", "season"),
        Index("ix_record_break_events_league_season", "league_id", "season"),
        Index("ix_record_break_events_player", "player_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    book_key: Mapped[str] = mapped_column(String(160), index=True)
    league_id: Mapped[int | None] = mapped_column(ForeignKey("leagues.id"), nullable=True, index=True)
    tournament_class: Mapped[str] = mapped_column(String(160), default="", index=True)
    record_key: Mapped[str] = mapped_column(String(40), index=True)
    scope: Mapped[str] = mapped_column(String(16), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)
    new_value: Mapped[float] = mapped_column(Float, default=0.0)
    previous_holder: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    headline: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class Storyline(Base):
    """Multi-day narrative arc (pennant race, streak, award chase, cup run) — SIM-238."""

    __tablename__ = "storylines"
    __table_args__ = (
        UniqueConstraint("slot_key", name="uq_storyline_slot_key"),
        Index("ix_storylines_season_status", "season", "status"),
        Index("ix_storylines_type_season", "storyline_type", "season"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Deterministic unique slot, e.g. "pennant_race:2000:3" or "win_streak:2000:42".
    slot_key: Mapped[str] = mapped_column(String(128), index=True)
    storyline_type: Mapped[str] = mapped_column(String(32), index=True)
    season: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    title: Mapped[str] = mapped_column(String(255))
    # Entity anchors: league_id, team_ids, player_ids, tournament_id, metric, etc.
    entity_refs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Chronological updates: day, date, headline, body, game_ids, player_ids, snapshot.
    updates: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

