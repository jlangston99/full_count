"""
FILE GUIDE — shared vocabulary (enumerations)
=============================================
What this file does:
    Defines fixed lists of allowed values used across the game: league regions,
    player positions, game statuses, tournament formats, season phases, and more.
    Using enums prevents typos like "schedled" instead of "scheduled".

Who calls it:
    `models.py`, `seed_data.py`, API routers, and the simulation engine import
    these constants when saving or comparing status strings.

Key concepts:
    - StrEnum: a string enum — values are plain text stored in the database.
    - Season phases: the calendar order from offseason through league play to GAC.
    - Advancement markers (z/y/x/v/wc): shorthand for playoff/clinch status in standings.
"""

from enum import StrEnum


# --- Section: League geography and structure ---

class LeagueRegion(StrEnum):
    """Geographic bucket a league belongs to (Pacific, Europe, etc.)."""

    PACIFIC = "Pacific"
    EASTERN_ASIA = "Eastern Asia"
    EUROPE = "Europe"
    AFRICA = "Africa"
    WESTERN_ASIA = "Western Asia"
    ANGLO_AMERICA = "Anglo America"
    CENTRAL_AMERICA_AND_CARIBBEAN = "Central America & Caribbean"
    SOUTH_AMERICA = "South America"
    WORLD = "World"


class LeagueType(StrEnum):
    """Whether a league fields club teams or national teams."""

    CLUB = "Club"
    NATIONAL = "National"


class LeagueLevel(StrEnum):
    """Competitive tier within a region (Top = highest)."""

    TOP = "Top"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"
    NONE = "None"


class ScheduleConfigType(StrEnum):
    """How a league's schedule length is specified."""

    TOTAL_GAMES = "total_games"
    BY_OPPONENT_CLASS = "by_opponent_class"


class RelegationRuleType(StrEnum):
    """How teams qualify for promotion, relegation, or playoffs."""

    BOTTOM_N = "bottom_n"
    TOP_N = "top_n"
    PLAYOFF = "playoff"
    WILDCARD = "wildcard"
    MANUAL = "manual"


class TeamSeasonMovement(StrEnum):
    """End-of-season movement between league tiers."""

    PROMOTED = "promoted"
    RELEGATED = "relegated"
    STAYED = "stayed"


# --- Section: Players ---

class PlayerPosition(StrEnum):
    """Fielding or pitching role on a roster."""

    C = "C"
    _1B = "1B"
    _2B = "2B"
    _3B = "3B"
    SS = "SS"
    LF = "LF"
    CF = "CF"
    RF = "RF"
    DH = "DH"
    SP = "SP"
    RP = "RP"
    CL = "CL"


class BatThrowSide(StrEnum):
    """Batter handedness (S = switch hitter)."""

    L = "L"
    R = "R"
    S = "S"


# --- Section: Games ---

class GameStatus(StrEnum):
    """Whether a game is upcoming, finished, or cancelled."""

    SCHEDULED = "scheduled"
    FINAL = "final"
    CANCELLED = "cancelled"


class GameType(StrEnum):
    """What kind of competition a game belongs to."""

    REGULAR = "regular"
    PLAYOFF = "playoff"
    TOURNAMENT = "tournament"
    RELEGATION_PLAYOFF = "relegation_playoff"


# --- Section: Season calendar ---

class SeasonPhase(StrEnum):
    """Ordered phases of a baseball year, from offseason through international events."""

    OFFSEASON = "offseason"
    INTL_PHASE_I = "intl_phase_i"
    INTL_PHASE_II = "intl_phase_ii"
    INTL_PHASE_III = "intl_phase_iii"
    PRESEASON_PHASE_I = "preseason_phase_i"
    PRESEASON_PHASE_II = "preseason_phase_ii"
    PRESEASON_PHASE_III = "preseason_phase_iii"
    LEAGUE = "league"
    POSTSEASON_I = "postseason_i"
    POSTSEASON_II = "postseason_ii"
    GAC = "gac"


# Plain: old saves may still say "playoffs" instead of postseason_i
_LEGACY_PHASE_ALIASES = {"playoffs": SeasonPhase.POSTSEASON_I.value}
_SEASON_PHASE_ORDER = {phase.value: index for index, phase in enumerate(SeasonPhase)}


def season_phase_sort_index(phase: str | None) -> int:
    """Return a numeric order for sorting season phases (unknown phases sort last)."""
    if not phase:
        return len(_SEASON_PHASE_ORDER)
    normalized = _LEGACY_PHASE_ALIASES.get(phase, phase)
    return _SEASON_PHASE_ORDER.get(normalized, len(_SEASON_PHASE_ORDER))


# --- Section: Row / entry status ---

class RowStatus(StrEnum):
    """Generic lifecycle status for tournaments, stages, and entries."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"
    UPCOMING = "upcoming"
    ACTIVE = "active"
    ADVANCED = "advanced"
    ELIMINATED = "eliminated"
    CHAMPION = "champion"


# --- Section: Tournaments ---

class TournamentType(StrEnum):
    """Broad category of tournament (club, national, postseason, GAC, etc.)."""

    CLUB = "club"
    NATIONAL = "national"
    POSTSEASON_I = "postseason_i"
    POSTSEASON = "postseason"
    POSTSEASON_II = "postseason_ii"
    GAC = "gac"


class TournamentTeamSource(StrEnum):
    """Whether entrants are club teams or national teams."""

    CLUB = "club"
    NATIONAL = "national"


class TournamentStageFormat(StrEnum):
    """How a tournament stage is played (pools, brackets, series, etc.)."""

    POOL_PLAY = "pool_play"
    SWISS = "swiss"
    SWISS_POOL_RACE = "swiss_pool_race"
    SINGLE_ELIM = "single_elim"
    DOUBLE_ELIM = "double_elim"
    TRIPLE_ELIM = "triple_elim"
    BEST_OF_SERIES = "best_of_series"


class TournamentAdvancementType(StrEnum):
    """Rule for who moves from one stage to the next."""

    TOP_N = "top_n"
    WINNER = "winner"
    LOSER = "loser"
    WILDCARD_BEST_RECORD = "wildcard_best_record"
    SERIES_WINNER = "series_winner"
    RACE_QUALIFIED = "race_qualified"


class GACQualifierType(StrEnum):
    """How a team earns a Global Assembly of Champions qualifier spot."""

    TOURNAMENT_WINNER = "tournament_winner"
    TOURNAMENT_RUNNER_UP = "tournament_runner_up"
    TOURNAMENT_TOP_N = "tournament_top_n"
    LEAGUE_AT_LARGE = "league_at_large"
    LEAGUE_CHAMPION = "league_champion"
    LEAGUE_RUNNER_UP = "league_runner_up"
    LEAGUE_TOP_N = "league_top_n"
    DEFENDING_CHAMPION = "defending_champion"
    USER_ASSIGNED = "user_assigned"
    # SIM-306: table places and per-group rank, used by the World Baseball League ladder.
    FINISH_BAND = "finish_band"
    GROUP_WINNERS = "group_winners"
    GROUP_NON_WINNERS = "group_non_winners"


# --- Section: Season awards ---

class SeasonAwardType(StrEnum):
    """End-of-season honor roll categories (SIM-234)."""

    MVP = "mvp"
    CY_YOUNG = "cy_young"
    ROTY = "rookie_of_the_year"
    GOLD_GLOVE = "gold_glove"
    SILVER_SLUGGER = "silver_slugger"


# --- Section: Player milestones (SIM-235) ---

class MilestoneType(StrEnum):
    """Rare game/season achievements surfaced on the wire and player page."""

    NO_HITTER = "no_hitter"
    PERFECT_GAME = "perfect_game"
    CYCLE = "cycle"
    THREE_HR_GAME = "three_hr_game"
    TWENTY_K_GAME = "twenty_k_game"
    CAREER_300_HR = "career_300_hr"
    CAREER_300_WINS = "career_300_wins"
    CAREER_300_K = "career_300_k"
    BATTING_TRIPLE_CROWN = "batting_triple_crown"
    PITCHING_TRIPLE_CROWN = "pitching_triple_crown"


# --- Section: Storylines (SIM-238) ---

class StorylineType(StrEnum):
    """Multi-day narrative arcs surfaced on Home and entity pages."""

    PENNANT_RACE = "pennant_race"
    AWARD_CHASE = "award_chase"
    WIN_STREAK = "win_streak"
    TOURNAMENT_RUN = "tournament_run"


class StorylineStatus(StrEnum):
    """Lifecycle for a storyline arc."""

    ACTIVE = "active"
    CLOSED = "closed"


# --- Section: Simulation results ---

class SimResultType(StrEnum):
    """Category of headline stored after a simulation step."""

    OFFSEASON = "offseason"
    TOURNAMENT_POOL = "tournament_pool"
    TOURNAMENT_ROUND = "tournament_round"
    LEAGUE_DAY = "league_day"
    SEASON_END = "season_end"
    SEASON_AWARDS = "season_awards"
    MILESTONE = "milestone"
    HALL_OF_FAME = "hall_of_fame"
