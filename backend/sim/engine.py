"""
================================================================================
FILE GUIDE — What this file does (plain English)
================================================================================

This file is the heart of the baseball game simulator. It does not draw graphics
or show a scoreboard on screen; instead it plays out one complete baseball game
in software, batter by batter and inning by inning, using player skills, random
chance, and simple rules that mirror real baseball.

For each scheduled game it:
  • Picks who bats and who pitches for both teams.
  • Simulates every plate appearance (walk, strikeout, out, hit, home run, etc.).
  • Moves runners around the bases and scores runs.
  • Handles pitching changes, stolen bases, extra innings, and walk-off wins.
  • Saves the final score, inning-by-inning lines, box score stats, and play-by-play
    text into the database so the rest of the app can display results.

Think of it as a fast-forward umpire + scorekeeper rolled into one Python module.
================================================================================
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from datetime import timedelta
from statistics import mean
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import BoxScoreLinePlayer, Game, GameLog, League, Player, PlayerSeasonStats, PlayerSkills, PlayerTournamentStats, Team
from backend.sql_chunks import iter_id_chunks
from backend.roster_fill import ensure_roster_for_lineup
from backend.roster_utils import (
    active_players_for_team,
    nt_appearance_is_new,
    record_nt_lineup_appearance,
    resolve_nation_for_team,
)
from backend.rule_pack import (
    count_outcome_scales,
    ghost_bases_for_inning,
    mercy_run_diff_for_inning,
    resolve_game_rule_pack,
)
from backend.serializers import team_payload
from backend.sim.log_writer import (
    describe_ghost_runner,
    describe_pitching_change,
    describe_plate_appearance,
    describe_steal,
    ending_count_for_result,
)
from backend.sim import manager_ai
from backend.sim import realism as sim_realism
from backend.ballpark import (
    ParkFactors,
    NEUTRAL_PARK,
    altitude_outcome_scales,
    get_park_factors,
    park_factors_for_batter,
    pull_side_fence_modifier,
    resolve_game_park_factors,
    resolve_game_venue,
)
from backend.stats_metrics import recompute_batting_rates, recompute_pitching_rates
from backend.tournament_player_stats import ensure_tournament_stat_rows


# ==============================================================================
# CONSTANTS / TYPES
# ==============================================================================

# Possible outcomes when a batter faces a pitcher in one plate appearance.
PlateAppearanceType = Literal[
    "walk",
    "hbp",
    "strikeout",
    "out",
    "sf",
    "gdp",
    "single",
    "double",
    "triple",
    "hr",
]

# SIM-333 band for one generated 162-game DH league (normal talent, that league's parks):
# Team R/G 4.1–5.0, BA .240–.260, OBP .305–.330, SLG .390–.430,
# HR/9 0.95–1.40, K% 20–25%, BB% 7.5–10.0%, ERA 3.90–4.70.
# Skill ratios stay eye/50, stuff/50, power/50, 50/control, 50/velocity.
# SIM-469: cool-down (walks/XBH/singles down, K up) after league_lines ran hot.
BASE_WALK_RATE = 0.078
BASE_STRIKEOUT_RATE = 0.275
BASE_XBH_RATE = 0.200

# Safety cap before a synthetic walk-off tiebreaker; extras continue until a winner.
MAX_INNINGS = 99


# ==============================================================================
# DATACLASSES
# ==============================================================================

@dataclass
class LineupEntry:
    """One player in a batting order or on the mound, with their skills and season stats attached."""

    player: Player
    skills: PlayerSkills
    # Season or tournament cumulative line — duck-typed for counting/rate helpers.
    stats: object
    # SIM-250: batting slot (1-9) and defensive position for the box score.
    batting_order: int = 0
    defensive_position: str = ""


@dataclass
class PitchingStaffState:
    """Tracks the pitching staff for one team during a single game: starter, bullpen, and per-pitcher totals."""

    team: Team
    current: LineupEntry
    bullpen: list[LineupEntry]
    used_pitchers: list[LineupEntry] = field(default_factory=list)
    outs_recorded: dict[int, int] = field(default_factory=dict)
    runs_allowed: dict[int, int] = field(default_factory=dict)
    earned_runs_allowed: dict[int, int] = field(default_factory=dict)
    hits_allowed: dict[int, int] = field(default_factory=dict)
    walks_allowed: dict[int, int] = field(default_factory=dict)
    strikeouts: dict[int, int] = field(default_factory=dict)
    home_runs_allowed: dict[int, int] = field(default_factory=dict)
    # Reliever inherits runners on base at entry; IRS counts those who later score.
    inherited_runner_ids: dict[int, set[int]] = field(default_factory=dict)
    irs: dict[int, int] = field(default_factory=dict)
    # Non-DH: index of the pitcher batting slot in the team's lineup (else None).
    pitcher_lineup_index: int | None = None
    bench: list[LineupEntry] = field(default_factory=list)
    # SIM-250: workload + entry inning for box score / hooks.
    batters_faced: dict[int, int] = field(default_factory=dict)
    entered_inning: dict[int, int] = field(default_factory=dict)
    # SIM-301: pitching-change / DH rules for this game.
    rule_pack: object | None = None
    starter_player_id: int | None = None
    dh_live: bool = False

    def __post_init__(self) -> None:
        """Seed tracking dictionaries for the opening pitcher as soon as the staff is created."""
        self.used_pitchers.append(self.current)
        self.outs_recorded.setdefault(self.current.player.id, 0)
        self.runs_allowed.setdefault(self.current.player.id, 0)
        self.earned_runs_allowed.setdefault(self.current.player.id, 0)
        self.hits_allowed.setdefault(self.current.player.id, 0)
        self.walks_allowed.setdefault(self.current.player.id, 0)
        self.strikeouts.setdefault(self.current.player.id, 0)
        self.home_runs_allowed.setdefault(self.current.player.id, 0)
        self.irs.setdefault(self.current.player.id, 0)
        self.batters_faced.setdefault(self.current.player.id, 0)
        self.entered_inning.setdefault(self.current.player.id, 1)
        if self.starter_player_id is None:
            self.starter_player_id = self.current.player.id

    def reset_for_replay(self, starter: LineupEntry, bullpen: list[LineupEntry]) -> None:
        """Put the staff back on the opening pitcher so a tied game can be replayed."""
        self.current = starter
        self.bullpen = list(bullpen)
        self.used_pitchers = []
        self.outs_recorded.clear()
        self.runs_allowed.clear()
        self.earned_runs_allowed.clear()
        self.hits_allowed.clear()
        self.walks_allowed.clear()
        self.strikeouts.clear()
        self.home_runs_allowed.clear()
        self.inherited_runner_ids.clear()
        self.irs.clear()
        self.batters_faced.clear()
        self.entered_inning.clear()
        self.__post_init__()

    def current_innings(self) -> float:
        """Return how many innings the current pitcher has thrown (outs divided by three)."""
        return self.outs_recorded[self.current.player.id] / 3

    def maybe_change_pitcher(
        self,
        inning: int,
        score_diff: int,
        bases: dict[int, LineupEntry] | None = None,
        defense_lineup: list[LineupEntry] | None = None,
    ) -> LineupEntry | None:
        """
        Decide whether to pull the current pitcher and bring in a reliever.

        Returns the new pitcher if a change happens, or None if the current pitcher stays.
        When bases are provided, records inherited runners for the incoming pitcher.

        SIM-301: pitch cap forces a change; min batters faced blocks voluntary hooks;
        pitcher reentry can return the outgoing arm to the bullpen; lose-DH converts
        the DH slot when the starter leaves.
        """
        if not self.bullpen:
            return None
        rules = self.rule_pack
        pitcher_id = self.current.player.id
        bf = int(self.batters_faced.get(pitcher_id, 0) or 0)
        min_bf = int(getattr(rules, "min_batters_faced", 0) or 0) if rules is not None else 0
        max_pitches = int(getattr(rules, "max_pitches_per_game", 0) or 0) if rules is not None else 0
        pitches = manager_ai.estimated_pitch_count(self, pitcher_id)
        force_pitch_cap = max_pitches > 0 and pitches >= max_pitches
        if min_bf > 0 and bf < min_bf and not force_pitch_cap:
            # Voluntary changes blocked until the pitcher has faced enough batters.
            return None
        should_change, early_hook = manager_ai.should_hook_pitcher(self, inning, score_diff)
        if force_pitch_cap:
            should_change = True
            early_hook = True
        if not should_change:
            return None

        next_pitcher = manager_ai.pick_reliever(
            self.bullpen,
            inning=inning,
            score_diff=score_diff,
            early_hook=early_hook,
        )
        if next_pitcher is None:
            return None

        outgoing = self.current
        self.bullpen = [pitcher for pitcher in self.bullpen if pitcher.player.id != next_pitcher.player.id]
        reentry = str(getattr(rules, "pitcher_reentry", "banned") or "banned") if rules is not None else "banned"
        if reentry == "allowed" and outgoing.player.id != next_pitcher.player.id:
            if all(entry.player.id != outgoing.player.id for entry in self.bullpen):
                self.bullpen.append(outgoing)
        self.current = next_pitcher
        self.used_pitchers.append(next_pitcher)
        self.outs_recorded.setdefault(next_pitcher.player.id, 0)
        self.runs_allowed.setdefault(next_pitcher.player.id, 0)
        self.earned_runs_allowed.setdefault(next_pitcher.player.id, 0)
        self.hits_allowed.setdefault(next_pitcher.player.id, 0)
        self.walks_allowed.setdefault(next_pitcher.player.id, 0)
        self.strikeouts.setdefault(next_pitcher.player.id, 0)
        self.home_runs_allowed.setdefault(next_pitcher.player.id, 0)
        self.irs.setdefault(next_pitcher.player.id, 0)
        self.batters_faced.setdefault(next_pitcher.player.id, 0)
        self.entered_inning.setdefault(next_pitcher.player.id, inning)
        if bases:
            inherited = {entry.player.id for entry in bases.values()}
            self.inherited_runner_ids[next_pitcher.player.id] = set(inherited)

        lose_dh = bool(getattr(rules, "lose_dh_when_starter_leaves", False)) if rules is not None else False
        starter_leaving = (
            lose_dh
            and self.dh_live
            and self.starter_player_id is not None
            and outgoing.player.id == self.starter_player_id
            and defense_lineup is not None
        )
        if starter_leaving:
            dh_index = next(
                (
                    index
                    for index, entry in enumerate(defense_lineup)
                    if (getattr(entry, "defensive_position", "") or "").upper() == "DH"
                    or (entry.player.position or "").upper() == "DH"
                ),
                None,
            )
            if dh_index is not None:
                next_pitcher.defensive_position = "P"
                next_pitcher.batting_order = getattr(defense_lineup[dh_index], "batting_order", dh_index + 1)
                defense_lineup[dh_index] = next_pitcher
                self.pitcher_lineup_index = dh_index
                self.dh_live = False
        elif (
            self.pitcher_lineup_index is not None
            and defense_lineup is not None
            and 0 <= self.pitcher_lineup_index < len(defense_lineup)
        ):
            # Non-DH (or already lost DH): new pitcher takes the vacated batting spot.
            next_pitcher.defensive_position = "P"
            defense_lineup[self.pitcher_lineup_index] = next_pitcher
        return next_pitcher


@dataclass
class SimDayCache:
    """
    Shared preload for one calendar day of simulation.

    Avoids reloading rosters/skills/stats/recent starters for every game when
    the same teams appear multiple times across a slate.
    """

    season: int
    game_date: object | None
    teams: dict[int, Team] = field(default_factory=dict)
    leagues: dict[int, League] = field(default_factory=dict)
    players_by_team: dict[int, list[Player]] = field(default_factory=dict)
    skills_by_player: dict[int, PlayerSkills] = field(default_factory=dict)
    stats_by_player: dict[int, PlayerSeasonStats] = field(default_factory=dict)
    recent_starters_by_team: dict[int, set[int]] = field(default_factory=dict)
    # SIM-40: pitchers who appeared yesterday (reliever rest).
    recent_relievers_by_team: dict[int, set[int]] = field(default_factory=dict)
    parks_by_key: dict[tuple[str | None, str | None], ParkFactors] = field(default_factory=dict)
    games: dict[int, Game] = field(default_factory=dict)

    def ensure_team(self, db: Session, team: Team) -> list[Player]:
        """Load and cache roster/skills/stats for one team if not already cached."""
        # National pools can shrink mid-day when dual nationals lock to another NT.
        national_team = team.league_id is None
        if team.id in self.players_by_team and not national_team:
            return self.players_by_team[team.id]

        # SIM-298: club rosters/skills stay on the session across league days so
        # each new SimDayCache does not re-SELECT the same players.
        memo = None if national_team else db.info.get("sim298_roster_memo")
        cached = None if not memo else memo.get(team.id)
        if cached is not None and cached[0] == self.season:
            players = cached[1]
            self.players_by_team[team.id] = players
            self.teams[team.id] = team
            self.skills_by_player.update(cached[2])
            self.stats_by_player.update(cached[3])
        else:
            # ensure_roster may add players; re-read once after validation (cached thereafter).
            ensure_roster_for_lineup(db, team, self.season)
            players = active_players_for_team(db, team)
            self.players_by_team[team.id] = players
            self.teams[team.id] = team

            player_ids = [player.id for player in players]
            skills_map, stats_map = ensure_season_skills_and_stats(
                db, player_ids, self.season, team_id=team.id
            )
            self.skills_by_player.update(skills_map)
            self.stats_by_player.update(stats_map)
            if not national_team:
                bucket = db.info.setdefault("sim298_roster_memo", {})
                bucket[team.id] = (self.season, players, skills_map, stats_map)

        if team.id not in self.recent_starters_by_team:
            self.recent_starters_by_team[team.id] = _recent_starting_pitcher_ids(db, team.id, self.game_date)
        if team.id not in self.recent_relievers_by_team:
            self.recent_relievers_by_team[team.id] = _recent_reliever_ids(db, team.id, self.game_date)

        return players

    def warm_recent_starters(self, db: Session, team_ids: list[int] | set[int] | None = None) -> None:
        """Prefetch recent-SP and recent-RP rest sets for many teams in one query (day start)."""
        ids = list(team_ids) if team_ids is not None else list(self.teams.keys())
        missing_sp = [tid for tid in ids if tid not in self.recent_starters_by_team]
        if missing_sp:
            by_team = _recent_starting_pitcher_ids_for_teams(db, missing_sp, self.game_date)
            for tid in missing_sp:
                self.recent_starters_by_team[tid] = by_team.get(tid, set())
        missing_rp = [tid for tid in ids if tid not in self.recent_relievers_by_team]
        if missing_rp:
            by_team = _recent_reliever_ids_for_teams(db, missing_rp, self.game_date)
            for tid in missing_rp:
                self.recent_relievers_by_team[tid] = by_team.get(tid, set())

    def park_for_game(self, db: Session, game: Game, home_team: Team | None) -> ParkFactors:
        """Resolve and cache park factors for a game venue (incl. SIM-301 constant park)."""
        factors = resolve_game_park_factors(db, game, home_team)
        key = (getattr(factors, "name", None), id(factors))
        self.parks_by_key[key] = factors
        return factors


def build_sim_cache_for_games(db: Session, games: list[Game], *, season: int | None = None) -> SimDayCache:
    """Preload teams/leagues for a batch of games into a shared SimDayCache."""
    if not games:
        return SimDayCache(season=season or 2000, game_date=None)
    resolved_season = season if season is not None else games[0].season
    game_date = games[0].date
    cache = SimDayCache(season=resolved_season, game_date=game_date)
    for game in games:
        cache.games[game.id] = game
    team_ids = {game.home_team_id for game in games} | {game.away_team_id for game in games}
    if team_ids:
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all():
            cache.teams[team.id] = team
        league_ids = {team.league_id for team in cache.teams.values() if team.league_id}
        if league_ids:
            for league in db.scalars(select(League).where(League.id.in_(league_ids))).all():
                cache.leagues[league.id] = league
    return cache


# ==============================================================================
# PLATE APPEARANCE
# ==============================================================================

def effective_pitcher_skills(pitcher: PlayerSkills, innings_pitched: float) -> dict[str, float]:
    """
    Return the pitcher's skill ratings after fatigue from innings worked.

    Long outings reduce velocity, control, and stuff; stamina only affects how
    quickly fatigue builds, not the degraded values themselves.
    """
    # Plain: Same fatigue curve used for pitching changes — more innings means worse stuff.
    fatigue = min(1.0, innings_pitched / (3 + (pitcher.stamina or 40) * 0.06))
    degradation = fatigue * 0.4
    return {
        "velocity": max(1.0, float(pitcher.velocity or 45) * (1 - degradation)),
        "control": max(1.0, float(pitcher.control or 45) * (1 - degradation * 0.5)),
        "stuff": max(1.0, float(pitcher.stuff or 45) * (1 - degradation)),
        "stamina": float(pitcher.stamina or 45),
        "defense": float(pitcher.defense),
    }


def resolve_pa(
    batter: PlayerSkills,
    pitcher_effective: dict[str, float],
    team_avg_defense: float,
    rng: random.Random,
    park: ParkFactors | None = None,
    *,
    bats: str | None = None,
    throws: str | None = None,
    frame_walk_mult: float = 1.0,
    frame_k_mult: float = 1.0,
) -> PlateAppearanceType:
    """
    Resolve one plate appearance: roll probabilities for walk, strikeout, out, or a hit.

    Park factors and handedness adjust contact and extra-base hit chances. Returns
    a single outcome string (e.g. "single", "hr", "walk").
    """
    base_park = park or NEUTRAL_PARK
    # Hot path (SIM-41 B): pick L/R/S scalars without allocating a new ParkFactors per PA.
    side = (bats or "R").strip().upper()
    if side not in {"L", "R", "S"}:
        side = "R"
    if side == "L":
        park_hr = base_park.hr_lhb
        park_double = base_park.double_lhb
        park_triple = base_park.triple_lhb
        park_single = base_park.single_lhb
        park_contact = base_park.contact_lhb
    elif side == "S":
        park_hr = (base_park.hr_lhb + base_park.hr_rhb) * 0.5
        park_double = (base_park.double_lhb + base_park.double_rhb) * 0.5
        park_triple = (base_park.triple_lhb + base_park.triple_rhb) * 0.5
        park_single = (base_park.single_lhb + base_park.single_rhb) * 0.5
        park_contact = (base_park.contact_lhb + base_park.contact_rhb) * 0.5
    else:
        park_hr = base_park.hr_rhb
        park_double = base_park.double_rhb
        park_triple = base_park.triple_rhb
        park_single = base_park.single_rhb
        park_contact = base_park.contact_rhb
    # Altitude is an extra factor on top of the stored outcome factors (sea level = 100).
    hr_scale, xbh_scale, contact_alt_scale = altitude_outcome_scales(base_park.altitude)
    if hr_scale != 1.0:
        park_hr *= hr_scale
        park_double *= xbh_scale
        park_triple *= xbh_scale
        park_single *= contact_alt_scale
        park_contact *= contact_alt_scale
    contact_scale = park_contact / 100.0
    geometry = pull_side_fence_modifier(base_park, bats)

    # SIM-40: platoon (bats vs pitcher throws) nudges walk / K / contact.
    walk_mult, k_mult, contact_mult = sim_realism.platoon_pa_modifiers(bats, throws)

    # Plain: Better eye vs. worse control means more walks; result is clamped to a realistic band.
    walk_prob = (
        BASE_WALK_RATE
        * ((batter.eye or 50) / 50)
        * (50 / max(pitcher_effective["control"], 1))
        * walk_mult
        * frame_walk_mult
    )
    if rng.random() < min(0.22, max(0.012, walk_prob)):
        return "walk"

    # Plain: Hit-by-pitch is rare but distinct from a walk for the scorebook.
    if rng.random() < 0.008:
        return "hbp"

    # Plain: Nasty stuff and weak contact mean more strikeouts; also clamped so rates stay sane.
    k_prob = (
        BASE_STRIKEOUT_RATE
        * (pitcher_effective["stuff"] / 50)
        * (50 / max(float(batter.contact or 50), 1))
        * k_mult
        * frame_k_mult
        / max(contact_mult, 0.85)
    )
    if rng.random() < min(0.48, max(0.06, k_prob)):
        return "strikeout"

    # Plain: The fielder's range and glove turn more balls in play into outs before we ask about hits.
    defense_rate = min(0.96, max(0.52, team_avg_defense / max(contact_scale, 0.75)))
    if rng.random() < defense_rate:
        # Sacrifice fly / GDP are tagged later when game state supports them.
        return "out"

    # Plain: Power, pitcher velocity, park HR fence, and pull geometry all feed extra-base hit chance.
    xbh_prob = (
        BASE_XBH_RATE
        * ((batter.power or 50) / 50)
        * (50 / max(pitcher_effective["velocity"], 1))
        * (park_hr / 100.0) ** 0.55
        * contact_scale
        * geometry
    )
    if rng.random() < min(0.30, max(0.025, xbh_prob)):
        # Park factor 100 is league-average for that outcome, not an equal share of XBHs.
        # At a 100 park the mix is about 8 HR : 1 triple : 11 doubles. Parks scale each
        # leg, then the three shares are a partition (they sum to 1). No second * xbh_prob.
        hr_weight = max(0.05, park_hr / 100.0) * 0.40
        triple_weight = max(0.02, park_triple / 100.0) * 0.05
        double_weight = max(0.05, park_double / 100.0) * 0.55
        weight_total = hr_weight + triple_weight + double_weight
        hr_share = hr_weight / weight_total
        triple_share = triple_weight / weight_total
        roll = rng.random()
        if roll < hr_share:
            return "hr"
        if roll < hr_share + triple_share:
            return "triple"
        return "double"

    # Plain: If it is not an extra-base hit, park singles and contact decide single vs out.
    # Contact uses the same /50 ratio as the strikeout term, so stars and replacements
    # do not share one single rate. The floor is soft because 0.52 piled them together.
    # 1.00 (was 1.05; earlier 0.73) — SIM-469 cools BA after XBH already fills HR/9.
    contact_ratio = float(batter.contact or 50) / 50.0
    single_prob = min(
        0.96,
        max(0.35, 1.00 * (park_single / 100.0) * contact_scale * contact_ratio),
    )
    if rng.random() < single_prob:
        return "single"
    return "out"


def attempt_steal(
    runner: PlayerSkills,
    pitcher: PlayerSkills,
    outs: int,
    rng: random.Random,
    catcher_arm: float | None = None,
) -> bool | None:
    """
    Decide whether a runner on first tries to steal second, and if so whether they succeed.

    Returns True (safe), False (caught), or None (no attempt). No steals are tried with two outs.
    Tuned for the 20–55 skill scale used in generated worlds (not classic 20–80 OOTP).
    """
    if outs == 2:
        return None
    speed = float(runner.speed or 25)
    # Plain: Faster runners try more often; floor keeps occasional attempts at average speed.
    attempt_prob = min(0.28, max(0.02, (speed - 18) / 90))
    if rng.random() > attempt_prob:
        return None
    # Plain: Speed helps, pitcher control hurts; the catcher's arm throws runners out.
    success_prob = 0.55 + ((speed - 30) / 120) - ((float(pitcher.control or 30) - 30) / 200)
    if catcher_arm is not None:
        success_prob += sim_realism.catcher_steal_success_delta(catcher_arm)
    return rng.random() < max(0.3, min(0.88, success_prob))


def _advance_runners_on_walk(bases: dict[int, LineupEntry], batter: LineupEntry) -> list[LineupEntry]:
    """
    Move all runners one base on a walk; force in a run only on a bases-loaded walk.

    Returns the list of runners who scored.
    """
    scored: list[LineupEntry] = []
    # Plain: Only a walk with the bases full sends a runner home from third.
    if 1 in bases and 2 in bases and 3 in bases:
        scored.append(bases[3])
    new_bases = {}
    if 3 in bases and not (1 in bases and 2 in bases):
        new_bases[3] = bases[3]
    if 2 in bases:
        new_bases[3] = bases[2]
    if 1 in bases:
        new_bases[2] = bases[1]
    new_bases[1] = batter
    bases.clear()
    bases.update(new_bases)
    return scored


def _arm_mods(fielder: LineupEntry | None) -> tuple[float, float]:
    """Extra-base penalty and throw-out chance from the fielder who has the ball."""
    if fielder is None:
        return 0.0, 0.0
    position = sim_realism.lineup_position(fielder)
    return (
        sim_realism.arm_extra_base_delta(fielder.skills, position),
        sim_realism.arm_kill_probability(fielder.skills, position),
    )


def _take_extra_base(
    rng: random.Random,
    advance_prob: float,
    arm_delta: float,
    kill_prob: float,
    *,
    outs_left: int,
    throw_outs: int,
) -> str:
    """Return 'safe', 'hold', or 'out' for a runner trying to take an extra base."""
    chance = min(0.92, max(0.04, advance_prob - arm_delta))
    if rng.random() >= chance:
        return "hold"
    if kill_prob > 0 and throw_outs < outs_left and rng.random() < kill_prob:
        return "out"
    return "safe"


def _advance_runners_on_single(
    bases: dict[int, LineupEntry],
    batter: LineupEntry,
    rng: random.Random,
    fielder: LineupEntry | None = None,
    outs_left: int = 3,
) -> tuple[list[LineupEntry], int]:
    """
    Advance runners on a single; faster runners score from second or stretch to third from first.

    A strong arm cuts those extra bases and can throw the runner out.
    Returns (runners who scored, throw-outs on the play).
    """
    arm_delta, kill_prob = _arm_mods(fielder)
    scored: list[LineupEntry] = []
    throw_outs = 0
    new_bases: dict[int, LineupEntry] = {}
    if 3 in bases:
        scored.append(bases[3])
    if 2 in bases:
        runner = bases[2]
        # Plain: Speed boosts chance to score from second on a single (~48% base rate).
        advance_prob = 0.48 + ((runner.skills.speed or 50) - 50) / 200
        outcome = _take_extra_base(
            rng, advance_prob, arm_delta, kill_prob, outs_left=outs_left, throw_outs=throw_outs
        )
        if outcome == "safe":
            scored.append(runner)
        elif outcome == "out":
            throw_outs += 1
        else:
            new_bases[3] = runner
    if 1 in bases:
        runner = bases[1]
        # Plain: Occasionally a fast runner goes first-to-third; usually they stop at second.
        advance_prob = 0.14 + ((runner.skills.speed or 50) - 50) / 250
        outcome = _take_extra_base(
            rng, advance_prob, arm_delta, kill_prob, outs_left=outs_left, throw_outs=throw_outs
        )
        if outcome == "safe":
            new_bases[3] = runner
        elif outcome == "out":
            throw_outs += 1
        else:
            new_bases[2] = runner
    new_bases[1] = batter
    bases.clear()
    bases.update(new_bases)
    return scored, throw_outs


def _advance_runners_on_double(
    bases: dict[int, LineupEntry],
    batter: LineupEntry,
    rng: random.Random,
    fielder: LineupEntry | None = None,
    outs_left: int = 3,
) -> tuple[list[LineupEntry], int]:
    """
    Advance runners on a double; runners on second and third usually score, first may score or hold at third.

    A strong arm can hold or throw out the runner from first.
    Returns (runners who scored, throw-outs on the play).
    """
    arm_delta, kill_prob = _arm_mods(fielder)
    scored: list[LineupEntry] = []
    throw_outs = 0
    new_bases: dict[int, LineupEntry] = {}
    if 3 in bases:
        scored.append(bases[3])
    if 2 in bases:
        scored.append(bases[2])
    if 1 in bases:
        runner = bases[1]
        # Plain: Most runners score from first on a double; slow ones may stop at third.
        advance_prob = 0.55 + ((runner.skills.speed or 50) - 50) / 150
        outcome = _take_extra_base(
            rng, advance_prob, arm_delta, kill_prob, outs_left=outs_left, throw_outs=throw_outs
        )
        if outcome == "safe":
            scored.append(runner)
        elif outcome == "out":
            throw_outs += 1
        else:
            new_bases[3] = runner
    new_bases[2] = batter
    bases.clear()
    bases.update(new_bases)
    return scored, throw_outs


def _advance_runners_on_triple(bases: dict[int, LineupEntry], batter: LineupEntry) -> list[LineupEntry]:
    """
    Clear the bases on a triple except the batter, who stops on third.

    Returns every runner who was on base when the triple was hit.
    """
    scored = list(bases.values())
    bases.clear()
    bases[3] = batter
    return scored


def _advance_runners_on_homer(bases: dict[int, LineupEntry], batter: LineupEntry) -> list[LineupEntry]:
    """
    Score everyone on base plus the batter on a home run.

    Returns all runners who touched home plate on the play.
    """
    scored = list(bases.values()) + [batter]
    bases.clear()
    return scored


def _empty_batter_box(team_id: int, player_id: int) -> dict:
    return {
        "team_id": team_id,
        "player_id": player_id,
        "is_pitcher": False,
        "batting_order": 0,
        "defensive_position": "",
        "ab": 0,
        "r": 0,
        "h": 0,
        "doubles": 0,
        "triples": 0,
        "hr": 0,
        "rbi": 0,
        "bb": 0,
        "so": 0,
        "sb": 0,
        "cs": 0,
        "hbp": 0,
        "sf": 0,
        "gdp": 0,
        "errors": 0,
        "ph": 0,
        "pr": 0,
    }


def _empty_pitcher_box(team_id: int, player_id: int) -> dict:
    return {
        "team_id": team_id,
        "player_id": player_id,
        "is_pitcher": True,
        "entered_inning": 0,
        "ip_outs": 0,
        "h": 0,
        "r": 0,
        "er": 0,
        "bb": 0,
        "so": 0,
        "hr_allowed": 0,
        "gs": 0,
        "w": 0,
        "l": 0,
        "sv": 0,
        "hld": 0,
        "bs": 0,
        "cg": 0,
        "sho": 0,
        "qs": 0,
        "gf": 0,
        "irs": 0,
    }


def _split_batter_hand(batter: LineupEntry, pitcher: LineupEntry) -> str:
    """Batter hand for a pitcher split. Switch hitters bat opposite the pitcher."""
    bats = (getattr(batter.player, "bats", None) or "R").strip().upper()[:1] or "R"
    throws = (getattr(pitcher.player, "throws", None) or "R").strip().upper()[:1] or "R"
    if bats == "S":
        return "L" if throws == "R" else "R"
    return "L" if bats == "L" else "R"


def _credit_fielding(
    batter_box: dict[int, dict],
    entry: LineupEntry | None,
    team_id: int,
    *,
    po: int = 0,
    assists: int = 0,
    dp: int = 0,
    touch: bool = False,
) -> None:
    """Record PO/A/DP on the fielder's box and season line. ``touch`` marks a chance with zeros."""
    if entry is None or (not touch and po == 0 and assists == 0 and dp == 0):
        return
    line = batter_box.setdefault(entry.player.id, _empty_batter_box(team_id, entry.player.id))
    line["putouts"] = int(line.get("putouts") or 0) + po
    line["assists"] = int(line.get("assists") or 0) + assists
    line["double_plays"] = int(line.get("double_plays") or 0) + dp
    stats = getattr(entry, "stats", None)
    if stats is None:
        return
    if hasattr(stats, "putouts"):
        stats.putouts = int(getattr(stats, "putouts", 0) or 0) + po
    if hasattr(stats, "assists"):
        stats.assists = int(getattr(stats, "assists", 0) or 0) + assists
    if hasattr(stats, "double_plays"):
        stats.double_plays = int(getattr(stats, "double_plays", 0) or 0) + dp


def _add_pitcher_split(
    boxes: dict[tuple[int, str, str], dict] | None,
    *,
    pitcher_id: int,
    team_id: int,
    split_type: str,
    split_value: str,
    ip_outs: int,
    h: int,
    bb: int,
    so: int,
    er: int,
    hr: int,
) -> None:
    """Add one plate appearance onto a pitcher home/away or vs-batter-hand split."""
    if boxes is None:
        return
    key = (pitcher_id, split_type, split_value)
    box = boxes.setdefault(
        key,
        {
            "team_id": team_id,
            "player_id": pitcher_id,
            "ip_outs": 0,
            "h": 0,
            "bb": 0,
            "so": 0,
            "er": 0,
            "hr_allowed": 0,
        },
    )
    box["ip_outs"] += ip_outs
    box["h"] += h
    box["bb"] += bb
    box["so"] += so
    box["er"] += er
    box["hr_allowed"] += hr


def _other_fielder(defense_lineup: list[LineupEntry], primary: LineupEntry | None) -> LineupEntry | None:
    """A second fielder for a double play (first baseman, else catcher)."""
    primary_id = primary.player.id if primary is not None else None
    for position in ("1B", "C", "2B"):
        fielder = sim_realism.find_defender(defense_lineup, position)
        if fielder is not None and fielder.player.id != primary_id:
            return fielder
    return None


_LOG_ID_UNSET = object()


def _bases_mask(bases: dict[int, object]) -> int:
    """Bitmask: 1=first, 2=second, 4=third."""
    return (1 if 1 in bases else 0) | (2 if 2 in bases else 0) | (4 if 3 in bases else 0)


def _play_state(
    *,
    outs: int,
    bases: dict[int, object],
    away_score: int,
    home_score: int,
    balls: int | None = None,
    strikes: int | None = None,
) -> dict:
    """Compact SIM-445 scorebug snapshot stored on GameLog / archive events."""
    state: dict = {
        "o": int(outs),
        "b": _bases_mask(bases),
        "as": int(away_score),
        "hs": int(home_score),
    }
    if balls is not None:
        state["bb"] = int(balls)
    if strikes is not None:
        state["k"] = int(strikes)
    return state


def _record_play(
    log_rows: list[GameLog] | None,
    compact_events: list | None,
    *,
    kind: str,
    inning: int,
    half: str,
    batter_id: int | None,
    pitcher_id: int | None,
    a: str | int = "",
    b: int = 0,
    c: int = 0,
    event_text: str | None = None,
    log_batter_id: int | None | object = _LOG_ID_UNSET,
    log_pitcher_id: int | None | object = _LOG_ID_UNSET,
    d: int | None = None,
    state: dict | None = None,
) -> None:
    """Append a full GameLog row and/or a compact code. Compact path skips text formatting."""
    if compact_events is not None:
        event = (kind, inning, half, batter_id, pitcher_id, a, int(b), int(c))
        if d is not None:
            event = (*event, int(d))
        if state is not None:
            event = (*event, state)
        compact_events.append(event)
    if log_rows is not None and event_text:
        row_batter = batter_id if log_batter_id is _LOG_ID_UNSET else log_batter_id
        row_pitcher = pitcher_id if log_pitcher_id is _LOG_ID_UNSET else log_pitcher_id
        log_rows.append(
            GameLog(
                game_id=0,
                inning=inning,
                half=half,
                event_text=event_text,
                batter_id=row_batter if isinstance(row_batter, int) else None,
                pitcher_id=row_pitcher if isinstance(row_pitcher, int) else None,
                state=state,
            )
        )


def _maybe_attempt_steal(
    bases: dict[int, LineupEntry],
    pitcher: LineupEntry,
    outs: int,
    batter_box: dict[int, dict],
    log_rows: list[GameLog] | None,
    inning: int,
    half: str,
    rng: random.Random,
    compact_events: list | None = None,
    catcher_arm: float | None = None,
    away_score: int = 0,
    home_score: int = 0,
) -> bool:
    """
    After a plate appearance, possibly try a steal with the runner on first (if second is open).

    Updates bases, box score stolen-base or caught-stealing counts, and season stats.
    Play-by-play rows are optional so bulk sim (write_logs=False) still records SB/CS.
    Returns True when the runner was caught (an out should be charged).
    """
    runner = bases.get(1)
    if runner is None or 2 in bases:
        return False
    attempt = attempt_steal(runner.skills, pitcher.skills, outs, rng, catcher_arm=catcher_arm)
    if attempt is None:
        return False
    pre_state = _play_state(outs=outs, bases=bases, away_score=away_score, home_score=home_score)
    if attempt:
        del bases[1]
        bases[2] = runner
        line = batter_box.setdefault(runner.player.id, _empty_batter_box(runner.player.team_id, runner.player.id))
        line["sb"] = line.get("sb", 0) + 1
        runner.stats.sb += 1
        caught = False
    else:
        del bases[1]
        line = batter_box.setdefault(runner.player.id, _empty_batter_box(runner.player.team_id, runner.player.id))
        line["cs"] = line.get("cs", 0) + 1
        runner.stats.cs += 1
        caught = True
    if log_rows is not None or compact_events is not None:
        _record_play(
            log_rows,
            compact_events,
            kind="sb",
            inning=inning,
            half=half,
            batter_id=runner.player.id,
            pitcher_id=pitcher.player.id,
            a=1 if attempt else 0,
            event_text=describe_steal(runner.player.name, attempt) if log_rows is not None else None,
            state=pre_state,
        )
    return caught


# ==============================================================================
# LINEUP BUILDING
# ==============================================================================

def _players_for_team(db: Session, team: Team) -> list[Player]:
    """Return all active roster players for a team (wrapper around roster utilities)."""
    return active_players_for_team(db, team)


def _sim_worker_readonly() -> bool:
    """True in SIM-41 spawn workers bound to a read-only VACUUM snapshot."""
    return os.environ.get("OOTP_SIM_WORKER_READONLY") == "1"


def ensure_season_skills_and_stats(
    db: Session,
    player_ids: list[int],
    season: int,
    *,
    team_id: int | None = None,
    allow_writes: bool | None = None,
) -> tuple[dict[int, PlayerSkills], dict[int, PlayerSeasonStats]]:
    """
    Guarantee PlayerSkills + PlayerSeasonStats rows exist for each player/season.

    When a season row is missing (common after a partial season rollover), copy the
    most recent prior skills and create an empty stats row so sim/lineup never
    KeyErrors on a rostered player.

    When ``allow_writes`` is False (or omitted while ``OOTP_SIM_WORKER_READONLY=1``),
    missing rows become in-memory stubs only — no ``db.add`` / flush (SIM-274).

    Returns the skills/stats maps for ``player_ids`` so callers can warm caches
    without a second SELECT round-trip.
    """
    if not player_ids:
        return {}, {}
    if allow_writes is None:
        allow_writes = not _sim_worker_readonly()

    skills_by_player: dict[int, PlayerSkills] = {}
    for chunk in iter_id_chunks(player_ids):
        for row in db.scalars(
            select(PlayerSkills).where(
                and_(PlayerSkills.player_id.in_(chunk), PlayerSkills.season == season)
            )
        ).all():
            skills_by_player[row.player_id] = row
    missing_skill_ids = [pid for pid in player_ids if pid not in skills_by_player]
    created_skills = False
    if missing_skill_ids:
        prior_by_player: dict[int, PlayerSkills] = {}
        for chunk in iter_id_chunks(missing_skill_ids):
            prior_rows = db.scalars(
                select(PlayerSkills)
                .where(
                    and_(
                        PlayerSkills.player_id.in_(chunk),
                        PlayerSkills.season < season,
                    )
                )
                .order_by(PlayerSkills.player_id, PlayerSkills.season.desc())
            ).all()
            for row in prior_rows:
                if row.player_id not in prior_by_player:
                    prior_by_player[row.player_id] = row
        for player_id in missing_skill_ids:
            prior = prior_by_player.get(player_id)
            skill_values = prior.as_dict() if prior is not None else {
                "contact": 40,
                "power": 40,
                "eye": 40,
                "speed": 40,
                "velocity": None,
                "control": None,
                "stuff": None,
                "stamina": None,
                "defense": 40,
                "overall": 40,
            }
            row = PlayerSkills(player_id=player_id, season=season, **skill_values)
            if allow_writes:
                db.add(row)
                created_skills = True
            skills_by_player[player_id] = row

    stats_by_player: dict[int, PlayerSeasonStats] = {}
    for chunk in iter_id_chunks(player_ids):
        for row in db.scalars(
            select(PlayerSeasonStats).where(
                and_(PlayerSeasonStats.player_id.in_(chunk), PlayerSeasonStats.season == season)
            )
        ).all():
            stats_by_player[row.player_id] = row
    created_stats = False
    for player_id in player_ids:
        if player_id in stats_by_player:
            continue
        row = PlayerSeasonStats(player_id=player_id, season=season, team_id=team_id)
        if allow_writes:
            db.add(row)
            created_stats = True
        stats_by_player[player_id] = row
    if allow_writes and (created_skills or created_stats):
        db.flush()
    return skills_by_player, stats_by_player



def build_lineup(
    db: Session,
    team: Team,
    league: League,
    season: int,
    game_date,
    *,
    cache: SimDayCache | None = None,
    opponent_throws: str | None = None,
    fixed_starter_id: int | None = None,
    flush_nt_locks: bool = True,
    nt_locks: list[list[int]] | None = None,
    roster_players: list[Player] | None = None,
) -> tuple[list[LineupEntry], PitchingStaffState]:
    """
    Build a nine-man batting order and pitching staff for one team before a game.

    SIM-250: lineups vary by date and platoon vs the opposing starter; each batter
    gets a defensive position for the box score.

    When ``nt_locks`` is provided, append ``[player_id, nation_id]`` pairs for new
    NT appearances this season. ``flush_nt_locks=False`` (parallel workers) does not
    write the log; the parent applies it from the outcome (SIM-273).
    """
    if roster_players is not None:
        # SIM-228: U18/U21 games use the saved amateur roster, not the senior pool.
        players = list(roster_players)
        player_ids = [player.id for player in players]
        allow_writes = flush_nt_locks and not _sim_worker_readonly()
        skills_map, stats_map = ensure_season_skills_and_stats(
            db, player_ids, season, team_id=team.id, allow_writes=allow_writes
        )
        if cache is not None:
            cache.players_by_team[team.id] = players
            cache.skills_by_player.update(skills_map)
            cache.stats_by_player.update(stats_map)
        recent_starters = set()
        recent_relievers = set()
    elif cache is not None:
        players = cache.ensure_team(db, team)
        skills_map = cache.skills_by_player
        stats_map = cache.stats_by_player
        recent_starters = cache.recent_starters_by_team.get(team.id, set())
        recent_relievers = cache.recent_relievers_by_team.get(team.id, set())
    else:
        ensure_roster_for_lineup(db, team, season)
        players = _players_for_team(db, team)
        player_ids = [player.id for player in players]
        # SIM-273/274: persist=False / worker readonly → in-memory stubs only.
        allow_writes = flush_nt_locks and not _sim_worker_readonly()
        skills_map, stats_map = ensure_season_skills_and_stats(
            db, player_ids, season, team_id=team.id, allow_writes=allow_writes
        )
        recent_starters = _recent_starting_pitcher_ids(db, team.id, game_date)
        recent_relievers = _recent_reliever_ids(db, team.id, game_date)

    players = [player for player in players if player.id in skills_map and player.id in stats_map]
    # SIM-40: optional IL — injured players cannot appear.
    from backend.sim.injuries import filter_healthy
    players = filter_healthy(players)
    # SIM-310: club games skip players on an active national-team roster.
    # National-team lineups keep them (that roster is why they are away).
    if team.league_id is not None:
        from backend.sim.nt_duty import exclude_on_nt_duty, sync_national_tournament_duty

        if not _sim_worker_readonly():
            sync_national_tournament_duty(db, season)
        players = exclude_on_nt_duty(players)
    from backend.two_way import has_batting_skills, has_pitching_skills, is_two_way

    traditional_hitters = [
        player for player in players if player.position not in manager_ai.PITCHER_POSITIONS
    ]
    traditional_starters = [player for player in players if player.position == "SP"]
    relievers = [player for player in players if player.position in {"RP", "CL"}]
    # Two-way position players can take an SP turn when they have pitching grades.
    two_way_hitter_arms = [
        player
        for player in traditional_hitters
        if is_two_way(player) and has_pitching_skills(skills_map[player.id])
    ]
    starters = traditional_starters + [
        player for player in two_way_hitter_arms if player not in traditional_starters
    ]
    starter_pool = [player for player in starters if player.id not in recent_starters] or starters or relievers
    starter_pool = [player for player in starter_pool if player.id in skills_map and player.id in stats_map]
    if not starter_pool:
        raise ValueError(f"No players available for team {team.id}")

    if fixed_starter_id is not None:
        starter = next((p for p in starter_pool if p.id == fixed_starter_id), None)
        if starter is None:
            starter = next((p for p in players if p.id == fixed_starter_id), starter_pool[0])
    else:
        starter = max(starter_pool, key=lambda player: manager_ai.starter_stuff_score(skills_map[player.id]))

    # SIM-231 C1: two-way pitchers not starting today may bat; starter cannot also start as a hitter
    # (except no-DH pitcher batting slot handled below).
    two_way_pitcher_bats = [
        player
        for player in players
        if is_two_way(player)
        and player.position in manager_ai.PITCHER_POSITIONS
        and player.id != starter.id
        and has_batting_skills(skills_map[player.id])
    ]
    hitters = [player for player in traditional_hitters if player.id != starter.id] + two_way_pitcher_bats

    rng = manager_ai.day_rng(team.id, game_date)
    uses_dh = bool(getattr(league, "uses_dh", True))
    pitchers_hit = bool(getattr(league, "pitchers_hit", False))
    # No DH: the pitcher hits (9). DH and pitchers hit: both bat (10).
    pitcher_bats = (not uses_dh) or pitchers_hit
    chosen_hitters = manager_ai.select_position_players(
        hitters,
        skills_map,
        stats_map,
        uses_dh=uses_dh,
        opponent_throws=opponent_throws,
        rng=rng,
        pitchers_hit=pitchers_hit,
    )
    ordered = manager_ai.order_batting_lineup(
        chosen_hitters,
        skills_map,
        stats_map,
        opponent_throws=opponent_throws,
        rng=rng,
        pitcher=starter if pitcher_bats else None,
        uses_dh=uses_dh,
        pitchers_hit=pitchers_hit and uses_dh,
    )
    pos_map = manager_ai.assign_defensive_positions(
        ordered,
        uses_dh=uses_dh,
        pitcher=starter if pitcher_bats else None,
        defense_shape=str(getattr(league, "defense_shape", "standard") or "standard"),
    )
    if pitcher_bats:
        pos_map[starter.id] = "P"

    pitcher_lineup_index: int | None = None
    bench_entries: list[LineupEntry] = []
    chosen_ids = {p.id for p in ordered}
    for bench_player in hitters:
        if bench_player.id in chosen_ids:
            continue
        if bench_player.id in skills_map and bench_player.id in stats_map:
            bench_entries.append(
                LineupEntry(
                    player=bench_player,
                    skills=skills_map[bench_player.id],
                    stats=stats_map[bench_player.id],
                )
            )

    lineup_size = 10 if uses_dh and pitchers_hit else 9
    lineup: list[LineupEntry] = []
    for order_idx, player in enumerate(ordered[:lineup_size], start=1):
        entry = LineupEntry(
            player=player,
            skills=skills_map[player.id],
            stats=stats_map[player.id],
            batting_order=order_idx,
            defensive_position=pos_map.get(player.id, player.position or ""),
        )
        lineup.append(entry)
        if pitcher_bats and player.id == starter.id:
            pitcher_lineup_index = order_idx - 1

    lineup_ids = {entry.player.id for entry in lineup}
    # C1: anyone already batting cannot relieve the same day.
    bullpen = sorted(
        [
            LineupEntry(player=player, skills=skills_map[player.id], stats=stats_map[player.id])
            for player in relievers
            if player.id != starter.id
            and player.id not in lineup_ids
            and player.id in skills_map
            and player.id in stats_map
        ],
        key=lambda entry: (entry.player.position != "CL", -(entry.skills.overall or 0)),
    )
    # SIM-40: skip arms that pitched yesterday unless the pen would be empty.
    rested_bullpen = [entry for entry in bullpen if entry.player.id not in recent_relievers]
    if rested_bullpen:
        bullpen = rested_bullpen
    staff = PitchingStaffState(
        team=team,
        current=LineupEntry(player=starter, skills=skills_map[starter.id], stats=stats_map[starter.id]),
        bullpen=bullpen,
        pitcher_lineup_index=pitcher_lineup_index,
        bench=bench_entries,
    )
    if team.league_id is None:
        nation = resolve_nation_for_team(db, team)
        # SIM-303: log the cup. By-year also sets the season lock; other modes read the log.
        if nation is not None:
            selected: list[Player] = []
            seen_ids: set[int] = set()
            for player in [entry.player for entry in lineup]:
                if player.id not in seen_ids:
                    seen_ids.add(player.id)
                    selected.append(player)
            if starter.id not in seen_ids:
                seen_ids.add(starter.id)
                selected.append(starter)
            for entry in bullpen:
                if entry.player.id not in seen_ids:
                    seen_ids.add(entry.player.id)
                    selected.append(entry.player)
            # SIM-273: workers must not dirty ORM (autoflush would write the readonly snapshot).
            can_flush = flush_nt_locks and not _sim_worker_readonly()
            newly_locked: list[list[int]] = []
            if can_flush:
                for player in selected:
                    if record_nt_lineup_appearance(db, player, nation.id, season):
                        newly_locked.append([player.id, nation.id])
            else:
                for player in selected:
                    if nt_appearance_is_new(db, player.id, nation.id, season):
                        newly_locked.append([player.id, nation.id])
            if nt_locks is not None and newly_locked:
                nt_locks.extend(newly_locked)
    return lineup, staff


def _recent_starting_pitcher_ids(db: Session, team_id: int, game_date) -> set[int]:
    """
    Return player IDs who pitched for this team in the four days before game_date.

    Used to rest starters so the same arm is not used on short rest.
    """
    by_team = _recent_starting_pitcher_ids_for_teams(db, [team_id], game_date)
    return by_team.get(team_id, set())


def _recent_starting_pitcher_ids_for_teams(
    db: Session, team_ids: list[int] | set[int], game_date
) -> dict[int, set[int]]:
    """Batch version of ``_recent_starting_pitcher_ids`` for a day's teams."""
    ids = [int(tid) for tid in team_ids]
    result: dict[int, set[int]] = {tid: set() for tid in ids}
    if game_date is None or not ids:
        return result
    rows = db.execute(
        select(BoxScoreLinePlayer.team_id, BoxScoreLinePlayer.player_id)
        .join(Game, Game.id == BoxScoreLinePlayer.game_id)
        .where(
            and_(
                BoxScoreLinePlayer.team_id.in_(ids),
                BoxScoreLinePlayer.is_pitcher.is_(True),
                Game.date < game_date,
                Game.date >= game_date - timedelta(days=4),
            )
        )
    ).all()
    for team_id, player_id in rows:
        result.setdefault(int(team_id), set()).add(int(player_id))
    return result


def _recent_reliever_ids(db: Session, team_id: int, game_date) -> set[int]:
    """Pitchers who appeared yesterday — rested out of the bullpen (SIM-40)."""
    return _recent_reliever_ids_for_teams(db, [team_id], game_date).get(team_id, set())


def _recent_reliever_ids_for_teams(
    db: Session, team_ids: list[int] | set[int], game_date
) -> dict[int, set[int]]:
    """Batch 1-day pitcher appearance lookup for reliever rest."""
    return sim_realism.recent_pitcher_ids_for_teams(
        db,
        team_ids,
        game_date,
        within_days=sim_realism.RELIEVER_REST_DAYS,
    )


# ==============================================================================
# GAME SIMULATION
# ==============================================================================

class _UsesDhLeague:
    """League view whose DH / pitcher-hit / defense shape come from the resolved pack.

    The cached League row is left alone so later games in the same day keep
    their stored columns.
    """

    def __init__(
        self,
        league: League,
        uses_dh: bool,
        pitchers_hit: bool = False,
        defense_shape: str = "standard",
    ) -> None:
        self._league = league
        self.uses_dh = uses_dh
        self.pitchers_hit = pitchers_hit
        self.defense_shape = defense_shape

    def __getattr__(self, name: str):
        return getattr(self._league, name)


def _finish_parent_win(
    db: Session,
    game: Game,
    home_team: Team,
    away_team: Team,
    parent_win: dict,
    *,
    write_logs: bool,
    flush: bool,
    persist: bool,
) -> dict:
    """Record a parent win without playing the game. The result states the rule."""
    home_score = int(parent_win["home_score"])
    away_score = int(parent_win["away_score"])
    inning_scores = parent_win["inning_scores"]
    note = str(parent_win["result_note"])
    outcome = {
        "game_id": game.id,
        "status": "final",
        "home_score": home_score,
        "away_score": away_score,
        "inning_scores": inning_scores,
        "result_note": note,
        "parent_team_id": parent_win["parent_team_id"],
        "child_team_id": parent_win["child_team_id"],
        "home_team_id": home_team.id,
        "away_team_id": away_team.id,
        "game_type": game.game_type,
        "tournament_id": game.tournament_id,
        "season": game.season,
        "batter_box": {},
        "pitcher_box": {},
        "vs_hand_boxes": [],
        "pitcher_split_boxes": [],
        "stat_deltas": {},
        "nt_locks": [],
        "compact_events": [],
    }
    if not persist:
        return outcome

    if write_logs:
        db.add(
            GameLog(
                game_id=game.id,
                inning=1,
                half="result",
                event_text=str(parent_win["detail"]),
                batter_id=None,
                pitcher_id=None,
            )
        )
    game.home_score = home_score
    game.away_score = away_score
    game.status = "final"
    game.inning_scores = inning_scores

    if game.game_type == "regular":
        if home_score > away_score:
            home_team.wins += 1
            away_team.losses += 1
        elif away_score > home_score:
            away_team.wins += 1
            home_team.losses += 1

    if flush:
        db.flush()
    if game.game_type == "tournament":
        from backend.legacy_ranking import apply_legacy_game_flair
        from backend.nation_ratings import apply_tournament_game_result

        apply_tournament_game_result(db, game)
        apply_legacy_game_flair(db, game)
        if flush:
            db.flush()
    from backend.club_power_ratings import apply_club_game_result

    if apply_club_game_result(db, game) and flush:
        db.flush()
    if not write_logs:
        return {
            "game_id": game.id,
            "status": game.status,
            "home_score": home_score,
            "away_score": away_score,
            "result_note": note,
        }
    return {
        "game_id": game.id,
        "status": game.status,
        "home_score": home_score,
        "away_score": away_score,
        "result_note": note,
        "home_team": team_payload(home_team),
        "away_team": team_payload(away_team),
    }


def simulate_game(
    db: Session,
    game_id: int,
    rng: random.Random | None = None,
    *,
    write_logs: bool = True,
    flush: bool = True,
    cache: SimDayCache | None = None,
    persist: bool = True,
    fixed_home_starter_id: int | None = None,
    fixed_away_starter_id: int | None = None,
) -> dict:
    """
    Simulate a full baseball game from first pitch to final score.

    Loads both teams, plays inning by inning (including extras and tiebreakers),
    persists box scores and logs, updates team records, and returns a summary dict.
    If the game is already final, returns the stored result without re-simulating.
    """
    rng = rng or random.Random()
    if cache is not None and game_id in cache.games:
        game = cache.games[game_id]
    else:
        game = db.get(Game, game_id)
    if game is None:
        raise ValueError(f"Game {game_id} was not found.")
    if cache is not None:
        cache.games[game.id] = game
    if cache is not None and game.home_team_id in cache.teams:
        home_team = cache.teams[game.home_team_id]
    else:
        home_team = db.get(Team, game.home_team_id)
    if cache is not None and game.away_team_id in cache.teams:
        away_team = cache.teams[game.away_team_id]
    else:
        away_team = db.get(Team, game.away_team_id)
    if game.status == "final":
        if not write_logs:
            return {
                "game_id": game.id,
                "status": "final",
                "home_score": game.home_score,
                "away_score": game.away_score,
            }
        return {
            "game_id": game.id,
            "status": "final",
            "home_score": game.home_score,
            "away_score": game.away_score,
            "home_team": team_payload(home_team) if home_team else None,
            "away_team": team_payload(away_team) if away_team else None,
        }
    if game.league_id and cache is not None and game.league_id in cache.leagues:
        league = cache.leagues[game.league_id]
    elif game.league_id:
        league = db.get(League, game.league_id)
        if cache is not None and league is not None:
            cache.leagues[game.league_id] = league
    else:
        league = League(id=0, name="Tournament", abbreviation="T", region="WORLD", type="Club", level="None", uses_dh=True, max_teams_per_division=8)
    if home_team is None or away_team is None:
        raise ValueError("Game teams are missing.")
    if cache is not None:
        cache.teams[home_team.id] = home_team
        cache.teams[away_team.id] = away_team

    # SIM-227: a parent and a club it owns do not play the game out. The parent wins.
    from backend.sim.ownership import parent_win_scores

    parent_win = parent_win_scores(home_team, away_team)
    if parent_win is not None:
        return _finish_parent_win(
            db,
            game,
            home_team,
            away_team,
            parent_win,
            write_logs=write_logs,
            flush=flush,
            persist=persist,
        )

    if cache is not None:
        park = cache.park_for_game(db, game, home_team)
    else:
        park = resolve_game_park_factors(db, game, home_team)

    # SIM-273: collect NT call-up locks for parent apply when persist=False (parallel day).
    nt_locks: list[list[int]] = []
    flush_nt_locks = persist and not _sim_worker_readonly()
    from backend.sim.youth_tournaments import roster_players_for_game_team

    home_roster = roster_players_for_game_team(db, game, home_team)
    away_roster = roster_players_for_game_team(db, game, away_team)

    # SIM-293 / SIM-301: tournament pack, then league columns, then world defaults.
    rules = resolve_game_rule_pack(db, game, league)
    lineup_league = _UsesDhLeague(
        league,
        rules.uses_dh,
        rules.pitchers_hit,
        defense_shape=rules.defense_shape,
    )

    # SIM-250: platoon vs opposing starter handedness; keep the same home starter on rebuild.
    home_lineup, home_staff = build_lineup(
        db,
        home_team,
        lineup_league,
        game.season,
        game.date,
        cache=cache,
        fixed_starter_id=fixed_home_starter_id,
        flush_nt_locks=flush_nt_locks,
        nt_locks=nt_locks,
        roster_players=home_roster,
    )
    away_lineup, away_staff = build_lineup(
        db,
        away_team,
        lineup_league,
        game.season,
        game.date,
        cache=cache,
        opponent_throws=getattr(home_staff.current.player, "throws", None),
        fixed_starter_id=fixed_away_starter_id,
        flush_nt_locks=flush_nt_locks,
        nt_locks=nt_locks,
        roster_players=away_roster,
    )
    home_lineup, home_staff = build_lineup(
        db,
        home_team,
        lineup_league,
        game.season,
        game.date,
        cache=cache,
        opponent_throws=getattr(away_staff.current.player, "throws", None),
        fixed_starter_id=fixed_home_starter_id or home_staff.current.player.id,
        flush_nt_locks=flush_nt_locks,
        nt_locks=nt_locks,
        roster_players=home_roster,
    )
    for staff in (home_staff, away_staff):
        staff.rule_pack = rules
        staff.starter_player_id = staff.current.player.id
        staff.dh_live = bool(rules.uses_dh)
    lineup_player_ids = {
        entry.player.id
        for entry in [
            *home_lineup,
            *away_lineup,
            home_staff.current,
            *home_staff.bullpen,
            *home_staff.bench,
            away_staff.current,
            *away_staff.bullpen,
            *away_staff.bench,
        ]
    }

    if persist and game.tournament_id is not None:
        # Route counting stats to PlayerTournamentStats (club + national tournaments).
        # Do not inflate club PlayerSeasonStats with playoff / international games.
        # SIM-274: workers skip this INSERT — parent ensure_tournament_stat_rows on apply.
        player_team: dict[int, int] = {}
        for entry in [*home_lineup, home_staff.current, *home_staff.bullpen, *home_staff.bench]:
            player_team[entry.player.id] = home_team.id
        for entry in [*away_lineup, away_staff.current, *away_staff.bullpen, *away_staff.bench]:
            player_team[entry.player.id] = away_team.id
        stat_rows = ensure_tournament_stat_rows(
            db,
            tournament_id=game.tournament_id,
            season=game.season,
            player_team=player_team,
        )
        for entry in [*home_lineup, *away_lineup, home_staff.current, *home_staff.bullpen, away_staff.current, *away_staff.bullpen]:
            bound = stat_rows.get(entry.player.id)
            if bound is not None:
                entry.stats = bound
    elif not persist:
        stat_rows = {}
    elif cache is not None:
        stat_rows = {pid: cache.stats_by_player[pid] for pid in lineup_player_ids if pid in cache.stats_by_player}
        missing = lineup_player_ids - set(stat_rows)
        if missing:
            for row in db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.player_id.in_(missing),
                        PlayerSeasonStats.season == game.season,
                    )
                )
            ).all():
                cache.stats_by_player[row.player_id] = row
                stat_rows[row.player_id] = row
    elif home_team.league_id is None or away_team.league_id is None:
        stat_rows = {
            row.player_id: row
            for row in db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.player_id.in_(lineup_player_ids),
                        PlayerSeasonStats.season == game.season,
                    )
                )
            ).all()
        }
    else:
        stat_rows = {
            row.player_id: row
            for row in db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.team_id.in_([home_team.id, away_team.id]),
                        PlayerSeasonStats.season == game.season,
                    )
                )
            ).all()
        }

    # SIM-41: worker / in-memory path — ephemeral counting lines, no ORM mutation.
    if not persist:
        from backend.sim.parallel_day import SnapStats

        snap_rows: dict[int, SnapStats] = {}
        all_entries = [
            *home_lineup,
            *away_lineup,
            home_staff.current,
            *home_staff.bullpen,
            *home_staff.bench,
            away_staff.current,
            *away_staff.bullpen,
            *away_staff.bench,
        ]
        for entry in all_entries:
            snap = snap_rows.get(entry.player.id)
            if snap is None:
                snap = SnapStats()
                snap_rows[entry.player.id] = snap
            entry.stats = snap
        stat_rows = snap_rows  # type: ignore[assignment]

    home_index = 0
    away_index = 0
    home_score = 0
    away_score = 0
    inning_scores_home: list[int] = []
    inning_scores_away: list[int] = []
    batter_box: dict[int, dict] = {}
    pitcher_box: dict[int, dict] = {}
    vs_hand_boxes: dict[tuple[int, str], dict] = {}
    pitcher_split_boxes: dict[tuple[int, str, str], dict] = {}
    # SIM-298: interactive / verbose days keep GameLog rows. Bulk days record
    # compact codes (one blob per game) so every game still has a play log.
    log_rows: list[GameLog] | None = [] if write_logs else None
    compact_events: list | None = None if write_logs else []

    # SIM-293: same pack resolved above (tournament > league > world).
    regulation_innings = int(rules.regulation_innings)
    mercy_walkoff = bool(rules.mercy_walkoff)
    tie_after = int(rules.tie_after_inning or 0)
    tie_policy = str(rules.tied_game_result or "play_on")
    if tie_after <= 0 or tie_policy not in {"tie", "replay"}:
        tie_policy = "play_on"
    ended_reason: str | None = None
    replayed = False

    counting_fields = (
        "pa", "ab", "hits", "doubles", "triples", "hr", "runs", "rbi", "bb", "so",
        "sb", "cs", "hbp", "sf", "gdp", "errors", "ph", "games", "pr",
    )
    stat_objects: dict[int, object] = {}
    for entry in (
        *home_lineup,
        *away_lineup,
        home_staff.current,
        *home_staff.bullpen,
        *home_staff.bench,
        away_staff.current,
        *away_staff.bullpen,
        *away_staff.bench,
    ):
        stat_objects[id(entry.stats)] = entry.stats
    for row in stat_rows.values():
        stat_objects[id(row)] = row
    stat_snapshot = {
        key: {name: getattr(row, name) for name in counting_fields if hasattr(row, name)}
        for key, row in stat_objects.items()
    }
    home_lineup_snap = list(home_lineup)
    away_lineup_snap = list(away_lineup)
    home_starter = home_staff.used_pitchers[0]
    away_starter = away_staff.used_pitchers[0]
    home_bullpen_snap = list(home_staff.bullpen)
    away_bullpen_snap = list(away_staff.bullpen)

    def _play_innings(*, allow_replay: bool) -> None:
        nonlocal home_index, away_index, home_score, away_score, ended_reason, inning
        home_index = 0
        away_index = 0
        home_score = 0
        away_score = 0
        inning_scores_home.clear()
        inning_scores_away.clear()
        inning = 1
        while True:
            ghost_bases = ghost_bases_for_inning(rules, inning)
            top_runs, away_index = _simulate_half_inning(
                batting_team=away_team,
                fielding_team=home_team,
                lineup=away_lineup,
                defense_lineup=home_lineup,
                batting_index=away_index,
                staff=home_staff,
                batting_staff=away_staff,
                inning=inning,
                half="top",
                score_diff=away_score - home_score,
                batter_box=batter_box,
                pitcher_box=pitcher_box,
                log_rows=log_rows,
                stat_rows=stat_rows,
                rng=rng,
                park=park,
                vs_hand_boxes=vs_hand_boxes,
                pitcher_split_boxes=pitcher_split_boxes,
                place_ghost_runner=bool(ghost_bases),
                ghost_bases=ghost_bases,
                compact_events=compact_events,
                rules=rules,
                away_score=away_score,
                home_score=home_score,
            )
            away_score += top_runs
            inning_scores_away.append(top_runs)

            mercy_diff = mercy_run_diff_for_inning(rules, inning)
            # Plain: Mercy — home already up by enough after the visitors bat; skip bottom.
            if mercy_walkoff and mercy_diff is not None and (home_score - away_score) >= mercy_diff:
                inning_scores_home.append(0)
                ended_reason = "mercy_rule"
                break

            # Plain: Home team already leads after regulation — skip bottom half (they do not need to bat).
            if inning >= regulation_innings and home_score > away_score:
                inning_scores_home.append(0)
                break

            bottom_runs, home_index = _simulate_half_inning(
                batting_team=home_team,
                fielding_team=away_team,
                lineup=home_lineup,
                defense_lineup=away_lineup,
                batting_index=home_index,
                staff=away_staff,
                batting_staff=home_staff,
                inning=inning,
                half="bottom",
                score_diff=home_score - away_score,
                batter_box=batter_box,
                pitcher_box=pitcher_box,
                log_rows=log_rows,
                stat_rows=stat_rows,
                rng=rng,
                allow_walkoff=inning >= regulation_innings,
                walkoff_margin=away_score - home_score,
                park=park,
                vs_hand_boxes=vs_hand_boxes,
                pitcher_split_boxes=pitcher_split_boxes,
                place_ghost_runner=bool(ghost_bases),
                ghost_bases=ghost_bases,
                compact_events=compact_events,
                rules=rules,
                away_score=away_score,
                home_score=home_score,
            )
            home_score += bottom_runs
            inning_scores_home.append(bottom_runs)

            mercy_diff = mercy_run_diff_for_inning(rules, inning)
            # Plain: Mercy after a completed inning once the threshold inning is reached.
            if mercy_diff is not None and abs(home_score - away_score) >= mercy_diff:
                ended_reason = "mercy_rule"
                break

            # Plain: After regulation, game ends as soon as someone is ahead (including walk-off).
            if inning >= regulation_innings and home_score != away_score:
                break

            if tie_policy != "play_on" and inning >= tie_after and home_score == away_score:
                if tie_policy == "replay" and allow_replay:
                    ended_reason = "replay_pending"
                else:
                    ended_reason = "tie"
                break

            # Plain: Hard cap on innings before the synthetic tiebreaker below kicks in.
            if inning >= MAX_INNINGS:
                break

            inning += 1

    inning = 1
    _play_innings(allow_replay=True)
    if ended_reason == "replay_pending":
        for row_id, values in stat_snapshot.items():
            row = stat_objects[row_id]
            for name, value in values.items():
                setattr(row, name, value)
        home_lineup[:] = home_lineup_snap
        away_lineup[:] = away_lineup_snap
        home_staff.reset_for_replay(home_starter, home_bullpen_snap)
        away_staff.reset_for_replay(away_starter, away_bullpen_snap)
        batter_box.clear()
        pitcher_box.clear()
        vs_hand_boxes.clear()
        pitcher_split_boxes.clear()
        if log_rows is not None:
            log_rows.clear()
        if compact_events is not None:
            compact_events.clear()
        replayed = True
        ended_reason = "replay"
        _play_innings(allow_replay=False)

    # Plain: If still tied after the cap, award home a walk-off run so every game has a winner.
    # A tie rule that already ended the game leaves the score level.
    if home_score == away_score and ended_reason != "tie":
        home_score += 1
        inning += 1
        inning_scores_home.append(1)
        inning_scores_away.append(0)

    inning_scores_payload: dict = {"home": inning_scores_home, "away": inning_scores_away}
    if ended_reason and ended_reason != "replay_pending":
        inning_scores_payload["ended_reason"] = ended_reason
    if replayed:
        inning_scores_payload["replayed"] = True
    # SIM-310: club box notes the national-team call-up. Written after replay
    # so a wiped play log does not drop the note.
    from backend.sim.nt_duty import duty_notes_for_clubs

    duty_notes = duty_notes_for_clubs(db, home_team, away_team)
    if duty_notes:
        inning_scores_payload["availability_notes"] = duty_notes
        if log_rows is not None:
            log_rows[:0] = [
                GameLog(
                    game_id=0,
                    inning=0,
                    half="NT",
                    event_text=note,
                    batter_id=None,
                    pitcher_id=None,
                )
                for note in duty_notes
            ]

    if not persist:
        from backend.sim.parallel_day import snap_stats_to_dict

        _persist_pitcher_stats(away_staff, pitcher_box, stat_rows)
        _persist_pitcher_stats(home_staff, pitcher_box, stat_rows)
        _assign_pitcher_decisions(
            home_staff=home_staff,
            away_staff=away_staff,
            pitcher_box=pitcher_box,
            home_score=home_score,
            away_score=away_score,
            stat_rows=stat_rows,
        )
        _assign_pitcher_game_flags(away_staff, pitcher_box, stat_rows)
        _assign_pitcher_game_flags(home_staff, pitcher_box, stat_rows)
        vs_hand_serial = [
            {"player_id": int(pid), "hand": hand, "box": box}
            for (pid, hand), box in (vs_hand_boxes or {}).items()
        ]
        pitcher_split_serial = [
            {
                "player_id": int(pid),
                "split_type": split_type,
                "split_value": split_value,
                "box": box,
            }
            for (pid, split_type, split_value), box in pitcher_split_boxes.items()
        ]
        # Home lineup is built twice for platoon; dedupe call-up locks.
        seen_locks: set[tuple[int, int]] = set()
        nt_locks_payload: list[list[int]] = []
        for pair in nt_locks:
            key = (int(pair[0]), int(pair[1]))
            if key in seen_locks:
                continue
            seen_locks.add(key)
            nt_locks_payload.append([key[0], key[1]])
        return {
            "game_id": game.id,
            "status": "final",
            "home_score": home_score,
            "away_score": away_score,
            "inning_scores": inning_scores_payload,
            "home_team_id": home_team.id,
            "away_team_id": away_team.id,
            "game_type": game.game_type,
            "tournament_id": game.tournament_id,
            "season": game.season,
            "batter_box": batter_box,
            "pitcher_box": pitcher_box,
            "vs_hand_boxes": vs_hand_serial,
            "pitcher_split_boxes": pitcher_split_serial,
            "stat_deltas": {
                int(pid): snap_stats_to_dict(stats) for pid, stats in stat_rows.items()
            },
            "nt_locks": nt_locks_payload,
            "compact_events": compact_events or [],
        }

    _persist_pitcher_stats(away_staff, pitcher_box, stat_rows)
    _persist_pitcher_stats(home_staff, pitcher_box, stat_rows)
    _assign_pitcher_decisions(
        home_staff=home_staff,
        away_staff=away_staff,
        pitcher_box=pitcher_box,
        home_score=home_score,
        away_score=away_score,
        stat_rows=stat_rows,
    )
    _assign_pitcher_game_flags(away_staff, pitcher_box, stat_rows)
    _assign_pitcher_game_flags(home_staff, pitcher_box, stat_rows)
    _persist_box_scores(
        db,
        game,
        home_team.id,
        away_team.id,
        batter_box,
        pitcher_box,
        stat_rows,
        skip_cleanup=not flush,
    )
    if game.tournament_id is None:
        _persist_split_stats_from_box(
            db,
            game=game,
            batter_box=batter_box,
            vs_hand_boxes=vs_hand_boxes,
            pitcher_split_boxes=pitcher_split_boxes,
        )

    if write_logs and log_rows:
        from backend.sim.play_archive import clear_play_archive

        clear_play_archive(db, game.id)
        for log_row in log_rows:
            log_row.game_id = game.id
            db.add(log_row)
    elif compact_events:
        from backend.sim.play_archive import store_play_archive

        store_play_archive(db, game, compact_events)

    game.home_score = home_score
    game.away_score = away_score
    game.status = "final"
    game.inning_scores = inning_scores_payload

    # SIM-235: rare achievements from this box score (deduped; safe on replay).
    from backend.milestones import detect_game_milestones

    detect_game_milestones(db, game)

    # SIM-40: optional postgame IL rolls (no-op when world injuries_enabled is off).
    if persist:
        from backend.sim import injuries as sim_injuries

        appeared: list[Player] = []
        team_by_player: dict[int, int] = {}
        for entry in [
            *home_lineup,
            *away_lineup,
            home_staff.current,
            *home_staff.bullpen,
            *home_staff.used_pitchers,
            away_staff.current,
            *away_staff.bullpen,
            *away_staff.used_pitchers,
        ]:
            pid = entry.player.id
            if pid in team_by_player:
                continue
            appeared.append(entry.player)
            # Rough team map from which side the entry came from is set below.
        for entry in [*home_lineup, home_staff.current, *home_staff.bullpen, *home_staff.used_pitchers]:
            team_by_player[entry.player.id] = home_team.id
        for entry in [*away_lineup, away_staff.current, *away_staff.bullpen, *away_staff.used_pitchers]:
            team_by_player[entry.player.id] = away_team.id
        unique_appeared = list({p.id: p for p in appeared}.values())
        sim_injuries.roll_postgame_injuries(
            db,
            season=game.season,
            players=unique_appeared,
            rng=rng,
            team_id_by_player=team_by_player,
        )

    # Plain: only regular-season games update Team.wins/losses. Tournament
    # and tiebreaker games must not pollute league tables used for playoff entry.
    if game.game_type == "regular":
        if home_score > away_score:
            home_team.wins += 1
            away_team.losses += 1
        elif away_score > home_score:
            away_team.wins += 1
            home_team.losses += 1
        elif home_score == away_score:
            home_team.ties = int(getattr(home_team, "ties", 0) or 0) + 1
            away_team.ties = int(getattr(away_team, "ties", 0) or 0) + 1

    if flush:
        db.flush()
    if game.game_type == "tournament":
        from backend.legacy_ranking import apply_legacy_game_flair
        from backend.nation_ratings import apply_tournament_game_result

        apply_tournament_game_result(db, game)
        apply_legacy_game_flair(db, game)
        if flush:
            db.flush()
    from backend.club_power_ratings import apply_club_game_result

    if apply_club_game_result(db, game) and flush:
        db.flush()
    if not write_logs:
        # Bulk path: skip logo-heavy team payloads (not displayed until review).
        return {
            "game_id": game.id,
            "status": game.status,
            "home_score": home_score,
            "away_score": away_score,
        }
    return {
        "game_id": game.id,
        "status": game.status,
        "home_score": home_score,
        "away_score": away_score,
        "home_team": team_payload(home_team),
        "away_team": team_payload(away_team),
    }


def _simulate_half_inning(
    batting_team: Team,
    fielding_team: Team,
    lineup: list[LineupEntry],
    defense_lineup: list[LineupEntry],
    batting_index: int,
    staff: PitchingStaffState,
    inning: int,
    half: str,
    score_diff: int,
    batter_box: dict[int, dict],
    pitcher_box: dict[int, dict],
    log_rows: list[GameLog] | None,
    stat_rows: dict[int, object],
    rng: random.Random,
    allow_walkoff: bool = False,
    walkoff_margin: int = 0,
    park: ParkFactors | None = None,
    vs_hand_boxes: dict[tuple[int, str], dict] | None = None,
    pitcher_split_boxes: dict[tuple[int, str, str], dict] | None = None,
    batting_staff: PitchingStaffState | None = None,
    place_ghost_runner: bool = False,
    ghost_bases: tuple[int, ...] | None = None,
    compact_events: list | None = None,
    rules=None,
    away_score: int = 0,
    home_score: int = 0,
) -> tuple[int, int]:
    """
    Play one half-inning (top or bottom) until three outs or a walk-off ends it early.

    Returns (runs scored this half, next batting index for the lineup rotation).
    """
    outs = 0
    runs = 0
    bases: dict[int, LineupEntry] = {}
    # SIM-40: fielder defense is sampled per PA (see resolve_pa call below).
    walk_scale, k_scale = count_outcome_scales(rules) if rules is not None else (1.0, 1.0)
    drop_third = bool(getattr(rules, "drop_third_strike", False)) if rules is not None else False

    def _live_scores() -> tuple[int, int]:
        """Away/home including runs already scored this half."""
        if half == "top":
            return away_score + runs, home_score
        return away_score, home_score + runs

    # SIM-247 / SIM-293: automatic runners. Legacy callers that only pass the bool get second base.
    bases_to_place = tuple(ghost_bases or ())
    if place_ghost_runner and not bases_to_place:
        bases_to_place = (2,)
    if bases_to_place and lineup:
        for offset, base in enumerate(bases_to_place):
            ghost_entry = lineup[(batting_index - 1 - offset) % len(lineup)]
            bases[base] = ghost_entry
            if log_rows is not None or compact_events is not None:
                live_away, live_home = _live_scores()
                _record_play(
                    log_rows,
                    compact_events,
                    kind="gh",
                    inning=inning,
                    half=half,
                    batter_id=ghost_entry.player.id,
                    pitcher_id=None,
                    event_text=describe_ghost_runner(ghost_entry.player.name, base) if log_rows is not None else None,
                    state=_play_state(outs=outs, bases=bases, away_score=live_away, home_score=live_home),
                )

    while outs < 3:
        pitching_change = staff.maybe_change_pitcher(
            inning, score_diff, bases=bases, defense_lineup=defense_lineup
        )
        if pitching_change is not None and (log_rows is not None or compact_events is not None):
            outgoing = staff.used_pitchers[-2].player
            live_away, live_home = _live_scores()
            _record_play(
                log_rows,
                compact_events,
                kind="pc",
                inning=inning,
                half=half,
                batter_id=outgoing.id,
                pitcher_id=pitching_change.player.id,
                a=fielding_team.nick_name or "",
                log_batter_id=None,
                event_text=(
                    describe_pitching_change(fielding_team.nick_name, outgoing.name, pitching_change.player.name)
                    if log_rows is not None
                    else None
                ),
                state=_play_state(outs=outs, bases=bases, away_score=live_away, home_score=live_home),
            )

        # Non-DH late PH: bat for the pitcher when trailing/tied from the 7th on.
        # SIM-231 C1: pinch-hit only if the candidate has not pitched this game.
        # SIM-298: build the bench list only when the inning/score gate is open.
        # rng.random() stays last so the random stream matches the previous short-circuit.
        if (
            batting_staff is not None
            and batting_staff.pitcher_lineup_index is not None
            and batting_index == batting_staff.pitcher_lineup_index
            and inning >= 7
            and score_diff <= 0
        ):
            pitched_ids = {entry.player.id for entry in batting_staff.used_pitchers}
            ph_bench = [
                entry
                for entry in batting_staff.bench
                if entry.player.id not in pitched_ids
            ]
        else:
            ph_bench = []
        if ph_bench and rng.random() < 0.55:
            ph_entry = ph_bench[0]
            batting_staff.bench = [entry for entry in batting_staff.bench if entry.player.id != ph_entry.player.id]
            lineup[batting_index] = ph_entry
            batting_staff.pitcher_lineup_index = None
            ph_line = batter_box.setdefault(
                ph_entry.player.id,
                _empty_batter_box(batting_team.id, ph_entry.player.id),
            )
            ph_line["ph"] = int(ph_line.get("ph", 0) or 0) + 1
            if hasattr(ph_entry.stats, "ph"):
                ph_entry.stats.ph = int(getattr(ph_entry.stats, "ph", 0) or 0) + 1
            if log_rows is not None or compact_events is not None:
                live_away, live_home = _live_scores()
                _record_play(
                    log_rows,
                    compact_events,
                    kind="ph",
                    inning=inning,
                    half=half,
                    batter_id=ph_entry.player.id,
                    pitcher_id=None,
                    event_text=(
                        f"Pinch-hitter {ph_entry.player.name} bats for the pitcher."
                        if log_rows is not None
                        else None
                    ),
                    state=_play_state(outs=outs, bases=bases, away_score=live_away, home_score=live_home),
                )

        batter = lineup[batting_index]
        batting_index = (batting_index + 1) % len(lineup)
        current_pitcher = staff.current
        effective = effective_pitcher_skills(current_pitcher.skills, staff.current_innings())
        bip_fielder = sim_realism.pick_bip_fielder(defense_lineup, rng)
        if bip_fielder is not None:
            fielder_rating = sim_realism.bip_defense_rating(
                bip_fielder.skills, sim_realism.lineup_position(bip_fielder)
            )
        else:
            fielder_rating = 50.0
        fielder_defense = sim_realism.normalize_fielder_defense(fielder_rating)
        catcher = sim_realism.find_defender(defense_lineup, "C")
        frame_walk, frame_k = (1.0, 1.0)
        catcher_arm = None
        if catcher is not None:
            frame_walk, frame_k = sim_realism.catcher_framing_modifiers(
                sim_realism.skill_or_defense(catcher.skills, "glove")
            )
            catcher_arm = sim_realism.skill_or_defense(catcher.skills, "arm")
        # SIM-445: snapshot before PA mutates outs/bases/score.
        live_away, live_home = _live_scores()
        pre_pa_state = _play_state(outs=outs, bases=bases, away_score=live_away, home_score=live_home)
        result = resolve_pa(
            batter.skills,
            effective,
            fielder_defense,
            rng,
            park=park,
            bats=batter.player.bats,
            throws=getattr(current_pitcher.player, "throws", None),
            frame_walk_mult=frame_walk * walk_scale,
            frame_k_mult=frame_k * k_scale,
        )

        batter_line = batter_box.setdefault(
            batter.player.id,
            _empty_batter_box(batting_team.id, batter.player.id),
        )
        if not batter_line.get("batting_order"):
            batter_line["batting_order"] = getattr(batter, "batting_order", 0) or 0
            batter_line["defensive_position"] = getattr(batter, "defensive_position", "") or ""
        pitcher_line = pitcher_box.setdefault(
            current_pitcher.player.id,
            _empty_pitcher_box(fielding_team.id, current_pitcher.player.id),
        )
        staff.batters_faced[current_pitcher.player.id] = staff.batters_faced.get(current_pitcher.player.id, 0) + 1
        if not pitcher_line.get("entered_inning"):
            pitcher_line["entered_inning"] = staff.entered_inning.get(current_pitcher.player.id, inning)
        _count_keys = ("ab", "r", "h", "doubles", "triples", "hr", "rbi", "bb", "so", "sb", "cs", "hbp", "sf", "gdp", "errors", "ph", "pr", "pa")
        _before = {key: int(batter_line.get(key, 0) or 0) for key in _count_keys}
        # Pitchers get games from _persist_pitcher_stats; hitters mark appearance here.
        if batter.player.position not in {"SP", "RP", "CL"}:
            batter.stats.games = max(batter.stats.games, 1)
        batter.stats.pa += 1
        batter_line["pa"] = int(batter_line.get("pa", 0) or 0) + 1

        event_runs = 0
        outs_recorded = 0
        scoring_runners: list = []
        error_fielder_id: int | None = None

        if result == "walk":
            batter_line["bb"] += 1
            batter.stats.bb += 1
            scoring_runners = _advance_runners_on_walk(bases, batter)
            event_runs = len(scoring_runners)
            pitcher_line["bb"] += 1
            staff.walks_allowed[current_pitcher.player.id] += 1
        elif result == "hbp":
            batter_line["hbp"] = batter_line.get("hbp", 0) + 1
            if hasattr(batter.stats, "hbp"):
                batter.stats.hbp = int(getattr(batter.stats, "hbp", 0) or 0) + 1
            scoring_runners = _advance_runners_on_walk(bases, batter)
            event_runs = len(scoring_runners)
            pitcher_line["bb"] += 1  # HBP counts toward WHIP-like pressure via walks bucket historically; keep BB separate on batter
            staff.walks_allowed[current_pitcher.player.id] += 1
        elif result == "strikeout":
            # Still a strikeout for the book. Drop-third-strike can put the batter on.
            batter_line["ab"] += 1
            batter_line["so"] += 1
            batter.stats.ab += 1
            batter.stats.so += 1
            pitcher_line["so"] += 1
            staff.strikeouts[current_pitcher.player.id] += 1
            first_open = 1 not in bases
            can_reach = drop_third and (first_open or outs >= 2)
            if can_reach:
                scoring_runners = _advance_runners_on_walk(bases, batter)
                event_runs = len(scoring_runners)
                outs_recorded = 0
            else:
                outs += 1
                outs_recorded = 1
                staff.outs_recorded[current_pitcher.player.id] += 1
                _credit_fielding(
                    batter_box,
                    catcher if catcher is not None else current_pitcher,
                    fielding_team.id,
                    po=1,
                )
        elif result == "out":
            outs += 1
            outs_recorded = 1
            # Sacrifice fly: runner on third, fewer than 2 outs — score the run, no AB.
            if outs < 3 and 3 in bases and rng.random() < 0.18:
                result = "sf"
                batter_line["sf"] = batter_line.get("sf", 0) + 1
                if hasattr(batter.stats, "sf"):
                    batter.stats.sf = int(getattr(batter.stats, "sf", 0) or 0) + 1
                scoring_runners = [bases.pop(3)]
                event_runs = 1
                staff.outs_recorded[current_pitcher.player.id] += 1
                _credit_fielding(batter_box, bip_fielder or catcher, fielding_team.id, po=1)
            elif rng.random() < 0.07 and outs < 3 and 1 in bases:
                # GDP: force runner at second + batter out.
                result = "gdp"
                del bases[1]
                outs += 1
                outs_recorded = 2
                batter_line["ab"] += 1
                batter_line["gdp"] = batter_line.get("gdp", 0) + 1
                batter.stats.ab += 1
                if hasattr(batter.stats, "gdp"):
                    batter.stats.gdp = int(getattr(batter.stats, "gdp", 0) or 0) + 1
                staff.outs_recorded[current_pitcher.player.id] += 2
                _credit_fielding(batter_box, bip_fielder, fielding_team.id, assists=1, dp=1)
                _credit_fielding(
                    batter_box,
                    _other_fielder(defense_lineup, bip_fielder),
                    fielding_team.id,
                    po=1,
                    dp=1,
                )
            else:
                batter_line["ab"] += 1
                batter.stats.ab += 1
                staff.outs_recorded[current_pitcher.player.id] += 1
                # Official scorer: range miss + glove boot, low rate. Reached on error, not a hit.
                err_skills = bip_fielder.skills if bip_fielder is not None else None
                err_pos = sim_realism.lineup_position(bip_fielder) if bip_fielder is not None else ""
                if rng.random() < sim_realism.error_probability(err_skills, err_pos):
                    result = "error"
                    outs -= 1
                    outs_recorded = 0
                    batter_line["ab"] -= 1
                    batter.stats.ab -= 1
                    staff.outs_recorded[current_pitcher.player.id] -= 1
                    err_target = bip_fielder if bip_fielder is not None else batter
                    error_fielder_id = err_target.player.id
                    err_line = batter_box.setdefault(
                        err_target.player.id,
                        _empty_batter_box(fielding_team.id, err_target.player.id),
                    )
                    if not err_line.get("defensive_position"):
                        err_line["defensive_position"] = getattr(err_target, "defensive_position", "") or ""
                    err_line["errors"] = err_line.get("errors", 0) + 1
                    if hasattr(err_target.stats, "errors"):
                        err_target.stats.errors = int(getattr(err_target.stats, "errors", 0) or 0) + 1
                    _credit_fielding(batter_box, err_target, fielding_team.id, touch=True)
                    scoring_runners = _advance_runners_on_walk(bases, batter)
                    event_runs = len(scoring_runners)
                else:
                    _credit_fielding(batter_box, bip_fielder, fielding_team.id, po=1)
        else:
            batter_line["ab"] += 1
            batter_line["h"] += 1
            batter.stats.ab += 1
            batter.stats.hits += 1
            staff.hits_allowed[current_pitcher.player.id] += 1
            pitcher_line["h"] += 1

            outs_left = max(0, 3 - outs)
            throw_outs = 0
            if result == "single":
                scoring_runners, throw_outs = _advance_runners_on_single(
                    bases, batter, rng, fielder=bip_fielder, outs_left=outs_left
                )
            elif result == "double":
                batter_line["doubles"] += 1
                batter.stats.doubles += 1
                scoring_runners, throw_outs = _advance_runners_on_double(
                    bases, batter, rng, fielder=bip_fielder, outs_left=outs_left
                )
            elif result == "triple":
                batter_line["triples"] += 1
                batter.stats.triples += 1
                scoring_runners = _advance_runners_on_triple(bases, batter)
            elif result == "hr":
                batter_line["hr"] += 1
                batter.stats.hr += 1
                staff.home_runs_allowed[current_pitcher.player.id] += 1
                scoring_runners = _advance_runners_on_homer(bases, batter)
            if throw_outs:
                outs += throw_outs
                outs_recorded += throw_outs
                staff.outs_recorded[current_pitcher.player.id] += throw_outs
                _credit_fielding(batter_box, bip_fielder, fielding_team.id, assists=throw_outs)
                _credit_fielding(
                    batter_box,
                    catcher if catcher is not None else current_pitcher,
                    fielding_team.id,
                    po=throw_outs,
                )
            event_runs = len(scoring_runners)

        if vs_hand_boxes is not None:
            hand = (getattr(current_pitcher.player, "throws", None) or "R")[:1].upper() or "R"
            vb = vs_hand_boxes.setdefault(
                (batter.player.id, hand),
                _empty_batter_box(batting_team.id, batter.player.id),
            )
            for key in _count_keys:
                vb[key] = int(vb.get(key, 0) or 0) + (int(batter_line.get(key, 0) or 0) - _before[key])

        if event_runs:
            runs += event_runs
            batter_line["rbi"] += event_runs
            batter.stats.rbi += event_runs
            pitcher_line["r"] += event_runs
            pitcher_line["er"] += event_runs
            staff.runs_allowed[current_pitcher.player.id] += event_runs
            staff.earned_runs_allowed[current_pitcher.player.id] += event_runs

        split_side = "home" if half == "top" else "away"
        split_hand = _split_batter_hand(batter, current_pitcher)
        split_hit = 1 if result in {"single", "double", "triple", "hr"} else 0
        split_walk = 1 if result in {"walk", "hbp"} else 0
        split_k = 1 if result == "strikeout" else 0
        split_hr = 1 if result == "hr" else 0
        for split_type, split_value in (("home_away", split_side), ("vs_hand", split_hand)):
            _add_pitcher_split(
                pitcher_split_boxes,
                pitcher_id=current_pitcher.player.id,
                team_id=fielding_team.id,
                split_type=split_type,
                split_value=split_value,
                ip_outs=outs_recorded,
                h=split_hit,
                bb=split_walk,
                so=split_k,
                er=event_runs,
                hr=split_hr,
            )

        inherited = staff.inherited_runner_ids.get(current_pitcher.player.id)
        for runner in scoring_runners:
            runner_line = batter_box.setdefault(
                runner.player.id,
                _empty_batter_box(batting_team.id, runner.player.id),
            )
            runner_line["r"] += 1
            # Box score already tracks R; season/tournament stats must too (same as RBI/HR).
            runner.stats.runs += 1
            if inherited is not None and runner.player.id in inherited:
                staff.irs[current_pitcher.player.id] = int(staff.irs.get(current_pitcher.player.id, 0) or 0) + 1
                inherited.discard(runner.player.id)

        live_away, live_home = _live_scores()
        if _maybe_attempt_steal(
            bases,
            current_pitcher,
            outs,
            batter_box,
            log_rows,
            inning,
            half,
            rng,
            compact_events,
            catcher_arm=catcher_arm,
            away_score=live_away,
            home_score=live_home,
        ):
            outs += 1
            if outs >= 3:
                break
        if log_rows is not None or compact_events is not None:
            balls, strikes = ending_count_for_result(
                result,
                salt=int(batter.player.id) + inning * 17 + int(pre_pa_state.get("o") or 0),
            )
            pa_state = {**pre_pa_state, "bb": balls, "k": strikes}
            _record_play(
                log_rows,
                compact_events,
                kind="pa",
                inning=inning,
                half=half,
                batter_id=batter.player.id,
                pitcher_id=current_pitcher.player.id,
                a=result,
                b=event_runs,
                c=outs_recorded,
                d=error_fielder_id,
                event_text=(
                    describe_plate_appearance(
                        result,
                        batter.player.name,
                        current_pitcher.player.name,
                        event_runs,
                        outs_recorded,
                        fielder_name=(
                            bip_fielder.player.name
                            if result == "error" and bip_fielder is not None
                            else None
                        ),
                    )
                    if log_rows is not None
                    else None
                ),
                state=pa_state,
            )
        # Plain: Walk-off — in the 9th or later, home stops batting once they take the lead this half-inning.
        if allow_walkoff and score_diff + runs > 0:
            break

    return runs, batting_index


def _assign_pitcher_decisions(
    *,
    home_staff: PitchingStaffState,
    away_staff: PitchingStaffState,
    pitcher_box: dict[int, dict],
    home_score: int,
    away_score: int,
    stat_rows: dict[int, object],
) -> None:
    """Credit W/L/SV/HLD/BS on box + season rows for the winning/losing staffs."""
    if home_score == away_score:
        return
    win_staff = home_staff if home_score > away_score else away_staff
    lose_staff = away_staff if home_score > away_score else home_staff

    def _best_pitcher(staff: PitchingStaffState) -> int | None:
        best_id = None
        best_outs = -1
        for pitcher in staff.used_pitchers:
            pid = pitcher.player.id
            outs = staff.outs_recorded.get(pid, 0)
            if outs > best_outs:
                best_outs = outs
                best_id = pid
        return best_id

    winner_id = _best_pitcher(win_staff)
    loser_id = _best_pitcher(lose_staff)
    if winner_id is not None:
        box = pitcher_box.setdefault(winner_id, _empty_pitcher_box(win_staff.team.id, winner_id))
        box["w"] = 1
        stats = stat_rows.get(winner_id)
        if stats is not None:
            stats.w = int(getattr(stats, "w", 0) or 0) + 1
    if loser_id is not None:
        box = pitcher_box.setdefault(loser_id, _empty_pitcher_box(lose_staff.team.id, loser_id))
        box["l"] = 1
        stats = stat_rows.get(loser_id)
        if stats is not None:
            stats.l = int(getattr(stats, "l", 0) or 0) + 1

    # Save: last pitcher on winning staff if they are not the win pitcher and recorded outs.
    if win_staff.used_pitchers:
        closer = win_staff.used_pitchers[-1]
        closer_id = closer.player.id
        if closer_id != winner_id and win_staff.outs_recorded.get(closer_id, 0) > 0:
            box = pitcher_box.setdefault(closer_id, _empty_pitcher_box(win_staff.team.id, closer_id))
            box["sv"] = 1
            stats = stat_rows.get(closer_id)
            if stats is not None:
                stats.sv = int(getattr(stats, "sv", 0) or 0) + 1
        # Holds: middle relievers between starter and closer
        for pitcher in win_staff.used_pitchers[1:-1]:
            pid = pitcher.player.id
            if win_staff.outs_recorded.get(pid, 0) <= 0:
                continue
            box = pitcher_box.setdefault(pid, _empty_pitcher_box(win_staff.team.id, pid))
            box["hld"] = box.get("hld", 0) + 1
            stats = stat_rows.get(pid)
            if stats is not None and hasattr(stats, "hld"):
                stats.hld = int(getattr(stats, "hld", 0) or 0) + 1

    # Blown save (simple): last pitcher on losing staff who is not the L pitcher —
    # mirror of SV on the winning side without tracking mid-game lead changes.
    if lose_staff.used_pitchers:
        blown = lose_staff.used_pitchers[-1]
        blown_id = blown.player.id
        if blown_id != loser_id and lose_staff.outs_recorded.get(blown_id, 0) > 0:
            box = pitcher_box.setdefault(blown_id, _empty_pitcher_box(lose_staff.team.id, blown_id))
            box["bs"] = 1
            stats = stat_rows.get(blown_id)
            if stats is not None and hasattr(stats, "bs"):
                stats.bs = int(getattr(stats, "bs", 0) or 0) + 1


def _assign_pitcher_game_flags(
    staff: PitchingStaffState,
    pitcher_box: dict[int, dict],
    stat_rows: dict[int, object],
) -> None:
    """Credit CG/SHO/QS/GF/IRS on box + season rows after the game ends."""
    if not staff.used_pitchers:
        return

    def _bump(pid: int, key: str, amount: int = 1) -> None:
        if amount <= 0:
            return
        box = pitcher_box.setdefault(pid, _empty_pitcher_box(staff.team.id, pid))
        box[key] = int(box.get(key, 0) or 0) + amount
        stats = stat_rows.get(pid)
        if stats is not None and hasattr(stats, key):
            setattr(stats, key, int(getattr(stats, key, 0) or 0) + amount)

    # IRS from live tracking during the game.
    for pid, amount in staff.irs.items():
        _bump(pid, "irs", int(amount or 0))

    # GF: last pitcher who recorded at least one out (else last used).
    finisher = None
    for pitcher in reversed(staff.used_pitchers):
        if staff.outs_recorded.get(pitcher.player.id, 0) > 0:
            finisher = pitcher
            break
    if finisher is None:
        finisher = staff.used_pitchers[-1]
    _bump(finisher.player.id, "gf", 1)

    # CG / SHO: only pitcher used for the team.
    if len(staff.used_pitchers) == 1:
        pid = staff.used_pitchers[0].player.id
        _bump(pid, "cg", 1)
        if staff.runs_allowed.get(pid, 0) == 0:
            _bump(pid, "sho", 1)

    # QS: starter with 6+ IP and ≤3 ER.
    starter = staff.used_pitchers[0]
    starter_box = pitcher_box.get(starter.player.id) or {}
    if (
        int(starter_box.get("gs", 0) or 0) > 0
        and int(starter_box.get("ip_outs", 0) or 0) >= 18
        and int(starter_box.get("er", 0) or 0) <= 3
    ):
        _bump(starter.player.id, "qs", 1)


# ==============================================================================
# PERSISTENCE
# ==============================================================================

def _persist_pitcher_stats(staff: PitchingStaffState, pitcher_box: dict[int, dict], stat_rows: dict[int, object]) -> None:
    """
    Copy per-game pitching totals from staff state into box score lines and season stats.

    Updates innings pitched, hits, runs, ERA inputs, and marks game starts for the opening SP.
    """
    for index, pitcher in enumerate(staff.used_pitchers):
        player_id = pitcher.player.id
        box = pitcher_box.setdefault(
            player_id,
            _empty_pitcher_box(staff.team.id, player_id),
        )
        box["ip_outs"] = staff.outs_recorded.get(player_id, 0)
        box["h"] = staff.hits_allowed.get(player_id, 0)
        box["r"] = staff.runs_allowed.get(player_id, 0)
        box["er"] = staff.earned_runs_allowed.get(player_id, 0)
        box["bb"] = staff.walks_allowed.get(player_id, 0)
        box["so"] = staff.strikeouts.get(player_id, 0)
        box["hr_allowed"] = staff.home_runs_allowed.get(player_id, 0)
        if index == 0:
            box["gs"] = 1

        stats = pitcher.stats
        innings = box["ip_outs"] / 3
        stats.games += 1
        if box["gs"]:
            stats.gs += 1
        stats.ip = round(stats.ip + innings, 1)
        stats.h += box["h"]
        stats.er += box["er"]
        stats.bb += box["bb"]
        stats.so += box["so"]
        stats.runs_allowed += box["r"]
        stats.hr_allowed += box["hr_allowed"]
        recompute_pitching_rates(stats)


def _persist_box_scores(
    db: Session,
    game: Game,
    home_team_id: int,
    away_team_id: int,
    batter_box: dict[int, dict],
    pitcher_box: dict[int, dict],
    stat_rows: dict[int, object],
    *,
    skip_cleanup: bool = False,
) -> None:
    """
    Write per-player box score rows for one game and refresh batting rate stats.

    Optionally deletes old log and box score rows for this game before inserting new ones.
    Uses bulk_insert_mappings so bulk days avoid one ORM INSERT per line.
    """
    if not skip_cleanup:
        db.query(GameLog).filter(GameLog.game_id == game.id).delete()
        db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).delete()

    rows: list[dict] = []
    for player_id, box in batter_box.items():
        stats = stat_rows.get(player_id)
        if stats is None:
            continue
        # Pitchers who also bat already got games += 1 in _persist_pitcher_stats.
        if player_id not in pitcher_box:
            stats.games += 1
        recompute_batting_rates(stats)
        rows.append(
            {
                "game_id": game.id,
                "team_id": box["team_id"],
                "player_id": player_id,
                "is_pitcher": False,
                "batting_order": int(box.get("batting_order", 0) or 0),
                "defensive_position": box.get("defensive_position", "") or "",
                "entered_inning": 0,
                "ab": box["ab"],
                "r": box["r"],
                "h": box["h"],
                "doubles": box["doubles"],
                "triples": box["triples"],
                "hr": box["hr"],
                "rbi": box["rbi"],
                "bb": box["bb"],
                "so": box["so"],
                "sb": box["sb"],
                "cs": box.get("cs", 0),
                "hbp": box.get("hbp", 0),
                "sf": box.get("sf", 0),
                "gdp": box.get("gdp", 0),
                "errors": box.get("errors", 0),
                "putouts": box.get("putouts") if "putouts" in box else None,
                "assists": box.get("assists") if "assists" in box else None,
                "double_plays": box.get("double_plays") if "double_plays" in box else None,
                "ph": box.get("ph", 0),
                "pr": box.get("pr", 0),
                "avg": stats.avg,
                "ip": 0.0,
                "er": 0,
                "hr_allowed": 0,
                "gs": 0,
                "w": 0,
                "l": 0,
                "sv": 0,
                "hld": 0,
                "bs": 0,
                "cg": 0,
                "sho": 0,
                "qs": 0,
                "gf": 0,
                "irs": 0,
                "era": 0.0,
            }
        )

    for player_id, box in pitcher_box.items():
        stats = stat_rows.get(player_id)
        if stats is None:
            continue
        rows.append(
            {
                "game_id": game.id,
                "team_id": box["team_id"],
                "player_id": player_id,
                "is_pitcher": True,
                "batting_order": 0,
                "defensive_position": "",
                "entered_inning": int(box.get("entered_inning", 0) or 0),
                "ab": 0,
                "r": box["r"],
                "h": box["h"],
                "doubles": 0,
                "triples": 0,
                "hr": 0,
                "rbi": 0,
                "bb": box["bb"],
                "so": box["so"],
                "sb": 0,
                "cs": 0,
                "hbp": 0,
                "sf": 0,
                "gdp": 0,
                "errors": 0,
                "ph": 0,
                "pr": 0,
                "avg": 0.0,
                "ip": round(box["ip_outs"] / 3, 1),
                "er": box["er"],
                "hr_allowed": box.get("hr_allowed", 0),
                "gs": box.get("gs", 0),
                "w": box.get("w", 0),
                "l": box.get("l", 0),
                "sv": box.get("sv", 0),
                "hld": box.get("hld", 0),
                "bs": box.get("bs", 0),
                "cg": box.get("cg", 0),
                "sho": box.get("sho", 0),
                "qs": box.get("qs", 0),
                "gf": box.get("gf", 0),
                "irs": box.get("irs", 0),
                "era": stats.era,
            }
        )

    if rows:
        db.bulk_insert_mappings(BoxScoreLinePlayer, rows)


def _split_rows_for_season(db: Session, season: int) -> dict[tuple, object]:
    """Session-cached split rows so bulk days do not SELECT splits once per game."""
    from backend.models import PlayerSplitStats

    cached = db.info.get("sim298_split_rows")
    if cached is not None and cached[0] == season:
        return cached[1]
    rows = db.scalars(select(PlayerSplitStats).where(PlayerSplitStats.season == season)).all()
    mapping = {(row.player_id, row.split_type, row.split_value): row for row in rows}
    db.info["sim298_split_rows"] = (season, mapping)
    return mapping


def _persist_split_stats_from_box(
    db: Session,
    *,
    game: Game,
    batter_box: dict[int, dict],
    pitcher_throws_by_batter: dict[int, str] | None = None,
    vs_hand_boxes: dict[tuple[int, str], dict] | None = None,
    pitcher_split_boxes: dict[tuple[int, str, str], dict] | None = None,
) -> None:
    """Accumulate home/away and vs-hand split rows from one game.

    Batting and pitching share a row per split key. Plate appearances are stored
    on the batting columns only; pitching outs live on ip/er/h_allowed. The two
    families are never added together into the season line.
    """
    from backend.models import PlayerSplitStats

    by_key = _split_rows_for_season(db, game.season)
    games_marked: set[tuple[int, str, str]] = set()

    def _row_for(player_id: int, team_id: int | None, split_type: str, split_value: str):
        key = (player_id, split_type, split_value)
        row = by_key.get(key)
        if row is None:
            row = PlayerSplitStats(
                player_id=player_id,
                season=game.season,
                team_id=team_id,
                split_type=split_type,
                split_value=split_value,
            )
            db.add(row)
            by_key[key] = row
        if key not in games_marked:
            row.games = int(row.games or 0) + 1
            games_marked.add(key)
        return row

    def _apply(box: dict, split_type: str, split_value: str) -> None:
        player_id = int(box["player_id"])
        row = _row_for(player_id, box.get("team_id"), split_type, split_value)
        row.ab = int(row.ab or 0) + int(box.get("ab", 0) or 0)
        row.hits = int(row.hits or 0) + int(box.get("h", 0) or 0)
        row.doubles = int(row.doubles or 0) + int(box.get("doubles", 0) or 0)
        row.triples = int(row.triples or 0) + int(box.get("triples", 0) or 0)
        row.hr = int(row.hr or 0) + int(box.get("hr", 0) or 0)
        row.runs = int(row.runs or 0) + int(box.get("r", 0) or 0)
        row.rbi = int(row.rbi or 0) + int(box.get("rbi", 0) or 0)
        row.bb = int(row.bb or 0) + int(box.get("bb", 0) or 0)
        row.so = int(row.so or 0) + int(box.get("so", 0) or 0)
        row.hbp = int(row.hbp or 0) + int(box.get("hbp", 0) or 0)
        row.sf = int(row.sf or 0) + int(box.get("sf", 0) or 0)
        recompute_batting_rates(row)

    def _apply_pitching(box: dict, split_type: str, split_value: str) -> None:
        player_id = int(box["player_id"])
        row = _row_for(player_id, box.get("team_id"), split_type, split_value)
        outs = int(box.get("ip_outs", 0) or 0)
        row.ip = round(float(row.ip or 0) + (outs / 3.0), 1)
        row.er = int(row.er or 0) + int(box.get("er", 0) or 0)
        row.h_allowed = int(row.h_allowed or 0) + int(box.get("h", 0) or 0)
        row.bb_allowed = int(row.bb_allowed or 0) + int(box.get("bb", 0) or 0)
        row.so_pitched = int(row.so_pitched or 0) + int(box.get("so", 0) or 0)
        if float(row.ip or 0) > 0:
            row.era = round((int(row.er or 0) * 9) / float(row.ip), 2)
        else:
            row.era = 0.0

    for _player_id, box in batter_box.items():
        if box.get("is_pitcher"):
            continue
        home_away = "home" if box.get("team_id") == game.home_team_id else "away"
        _apply(box, "home_away", home_away)

    for (player_id, hand), box in (vs_hand_boxes or {}).items():
        box = {**box, "player_id": player_id}
        _apply(box, "vs_hand", hand)

    for (player_id, split_type, split_value), box in (pitcher_split_boxes or {}).items():
        box = {**box, "player_id": player_id}
        _apply_pitching(box, split_type, split_value)


# ==============================================================================
# STATS ROLLUP
# ==============================================================================

def _backfill_hitting_extras_from_logs(db: Session, season: int, stat_rows: dict[int, PlayerSeasonStats]) -> None:
    """
    Recover HR/2B/3B for games simulated without per-game box score extras (legacy rows).

    Parses play-by-play text when older box scores lack doubles, triples, and home run columns.
    """
    logs = db.execute(
        select(GameLog.batter_id, GameLog.event_text)
        .join(Game, Game.id == GameLog.game_id)
        .where(Game.season == season, Game.status == "final", GameLog.batter_id.isnot(None))
    ).all()
    for batter_id, event_text in logs:
        stats = stat_rows.get(batter_id)
        if stats is None:
            continue
        lower = event_text.lower()
        if "home run" in lower or "grand slam" in lower:
            stats.hr += 1
        elif "double" in lower:
            stats.doubles += 1
        elif "triple" in lower:
            stats.triples += 1


def rollup_player_season_stats(db: Session, season: int) -> None:
    """
    Rebuild season-long player stats from all final games in a season.

    Zeros each player's counting stats, sums every box score line, backfills legacy
    extra-base hits from logs if needed, then recomputes batting and pitching rates.
    """
    stat_rows = {
        row.player_id: row
        for row in db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.season == season)).all()
    }
    box_lines = (
        db.query(BoxScoreLinePlayer, Game)
        .join(Game, Game.id == BoxScoreLinePlayer.game_id)
        .filter(
            Game.season == season,
            Game.status == "final",
            # Regular-season only — tournament lines live on PlayerTournamentStats.
            Game.tournament_id.is_(None),
        )
        .all()
    )

    games_by_player: dict[int, set[int]] = {}
    any_fielding = False
    for line, _ in box_lines:
        games_by_player.setdefault(line.player_id, set()).add(line.game_id)
        if line.is_pitcher:
            continue
        if (
            getattr(line, "putouts", None) is not None
            or getattr(line, "assists", None) is not None
            or getattr(line, "double_plays", None) is not None
        ):
            any_fielding = True

    for stats in stat_rows.values():
        stats.games = len(games_by_player.get(stats.player_id, set()))
        stats.pa = 0
        stats.ab = 0
        stats.hits = 0
        stats.doubles = 0
        stats.triples = 0
        stats.hr = 0
        stats.runs = 0
        stats.rbi = 0
        stats.bb = 0
        stats.so = 0
        stats.sb = 0
        stats.cs = 0
        if hasattr(stats, "hbp"):
            stats.hbp = 0
        if hasattr(stats, "sf"):
            stats.sf = 0
        if hasattr(stats, "gdp"):
            stats.gdp = 0
        if hasattr(stats, "errors"):
            stats.errors = 0
        if any_fielding:
            stats.putouts = 0
            stats.assists = 0
            stats.double_plays = 0
        stats.avg = 0.0
        stats.obp = 0.0
        stats.slg = 0.0
        stats.ops = 0.0
        stats.ops_plus = 100
        stats.gs = 0
        stats.ip = 0.0
        stats.w = 0
        stats.l = 0
        stats.sv = 0
        if hasattr(stats, "hld"):
            stats.hld = 0
        if hasattr(stats, "bs"):
            stats.bs = 0
        for key in ("cg", "sho", "qs", "gf", "irs", "ph", "pr"):
            if hasattr(stats, key):
                setattr(stats, key, 0)
        stats.era = 0.0
        stats.whip = 0.0
        stats.h = 0
        stats.er = 0
        stats.runs_allowed = 0
        stats.hr_allowed = 0
        stats.era_plus = 100

    box_has_extras = False
    for line, _ in box_lines:
        if line.hr or line.doubles or line.triples or line.hr_allowed:
            box_has_extras = True
            break

    # Per-game pitcher sets for historical CG/SHO/GF backfill when flags were never stored.
    pitchers_by_game_team: dict[tuple[int, int], list] = {}
    for line, game in box_lines:
        if not line.is_pitcher:
            continue
        pitchers_by_game_team.setdefault((game.id, line.team_id), []).append(line)

    for line, game in box_lines:
        stats = stat_rows.get(line.player_id)
        if stats is None:
            continue
        if line.is_pitcher:
            stats.ip = round(stats.ip + line.ip, 1)
            stats.h += line.h
            stats.er += line.er
            stats.bb += line.bb
            stats.so += line.so
            stats.runs_allowed += line.r
            stats.hr_allowed += line.hr_allowed
            stats.gs += line.gs
            stats.w += getattr(line, "w", 0) or 0
            stats.l += getattr(line, "l", 0) or 0
            stats.sv += getattr(line, "sv", 0) or 0
            if hasattr(stats, "hld"):
                stats.hld += getattr(line, "hld", 0) or 0
            if hasattr(stats, "bs"):
                stats.bs += getattr(line, "bs", 0) or 0
            cg = int(getattr(line, "cg", 0) or 0)
            sho = int(getattr(line, "sho", 0) or 0)
            qs = int(getattr(line, "qs", 0) or 0)
            gf = int(getattr(line, "gf", 0) or 0)
            irs = int(getattr(line, "irs", 0) or 0)
            # Backfill derivable flags when boxes predate SIM-245 columns.
            if cg == 0 and sho == 0 and qs == 0 and gf == 0:
                team_pitchers = pitchers_by_game_team.get((game.id, line.team_id), [])
                if len(team_pitchers) == 1:
                    cg = 1
                    gf = 1
                    if int(line.r or 0) == 0:
                        sho = 1
                elif int(line.gs or 0) == 0 and len(team_pitchers) > 1:
                    # Multi-pitcher historical GF unknown — leave 0 (N/A before SIM-245).
                    pass
                if int(line.gs or 0) > 0 and float(line.ip or 0) >= 6.0 and int(line.er or 0) <= 3:
                    qs = 1
            if hasattr(stats, "cg"):
                stats.cg += cg
            if hasattr(stats, "sho"):
                stats.sho += sho
            if hasattr(stats, "qs"):
                stats.qs += qs
            if hasattr(stats, "gf"):
                stats.gf += gf
            if hasattr(stats, "irs"):
                stats.irs += irs
        else:
            stats.ab += line.ab
            stats.hits += line.h
            stats.runs += line.r
            stats.rbi += line.rbi
            stats.bb += line.bb
            stats.so += line.so
            stats.sb += line.sb
            stats.cs += getattr(line, "cs", 0) or 0
            stats.doubles += line.doubles
            stats.triples += line.triples
            stats.hr += line.hr
            if hasattr(stats, "hbp"):
                stats.hbp += getattr(line, "hbp", 0) or 0
            if hasattr(stats, "sf"):
                stats.sf += getattr(line, "sf", 0) or 0
            if hasattr(stats, "gdp"):
                stats.gdp += getattr(line, "gdp", 0) or 0
            if hasattr(stats, "errors"):
                stats.errors += getattr(line, "errors", 0) or 0
            if any_fielding and hasattr(stats, "putouts"):
                stats.putouts = int(stats.putouts or 0) + int(getattr(line, "putouts", 0) or 0)
                stats.assists = int(stats.assists or 0) + int(getattr(line, "assists", 0) or 0)
                stats.double_plays = int(stats.double_plays or 0) + int(getattr(line, "double_plays", 0) or 0)
            if hasattr(stats, "ph"):
                stats.ph += getattr(line, "ph", 0) or 0
            if hasattr(stats, "pr"):
                stats.pr += getattr(line, "pr", 0) or 0

    if not box_has_extras:
        _backfill_hitting_extras_from_logs(db, season, stat_rows)

    for stats in stat_rows.values():
        recompute_batting_rates(stats)
        recompute_pitching_rates(stats)


def repair_player_runs_from_box_scores(db: Session) -> int:
    """
    Recompute player runs from batting box-score lines when season/tournament
    stats were never credited during live sim (R stayed 0 while RBI/HR grew).

    Returns the number of stats rows updated.
    """
    from collections import defaultdict

    from backend.models import PlayerTournamentStats

    # (season, player_id) -> runs from regular-season batting lines
    season_runs: dict[tuple[int, int], int] = defaultdict(int)
    # (tournament_id, player_id) -> runs from tournament batting lines
    tournament_runs: dict[tuple[int, int], int] = defaultdict(int)

    box_lines = (
        db.query(BoxScoreLinePlayer, Game)
        .join(Game, Game.id == BoxScoreLinePlayer.game_id)
        .filter(Game.status == "final", BoxScoreLinePlayer.is_pitcher.is_(False))
        .all()
    )
    for line, game in box_lines:
        runs = int(line.r or 0)
        if runs <= 0:
            continue
        if game.tournament_id is None:
            season_runs[(game.season, line.player_id)] += runs
        else:
            tournament_runs[(game.tournament_id, line.player_id)] += runs

    updated = 0
    for stats in db.scalars(select(PlayerSeasonStats)).all():
        expected = season_runs.get((stats.season, stats.player_id), 0)
        if stats.runs != expected:
            stats.runs = expected
            updated += 1

    for stats in db.scalars(select(PlayerTournamentStats)).all():
        expected = tournament_runs.get((stats.tournament_id, stats.player_id), 0)
        if stats.runs != expected:
            stats.runs = expected
            updated += 1

    return updated


def repair_player_runs_if_needed(db: Session) -> int:
    """
    One-shot repair when batting lines credit RBI but season runs are still zero.

    Safe to call on startup; no-ops when runs already look populated.
    """
    sample = db.execute(
        select(PlayerSeasonStats.id)
        .where(PlayerSeasonStats.rbi > 0, PlayerSeasonStats.runs == 0)
        .limit(1)
    ).first()
    if sample is None:
        return 0
    return repair_player_runs_from_box_scores(db)

# ==============================================================================
# PARALLEL DAY BATCH (SIM-41 A)
# ==============================================================================

def apply_simulated_game_outcome(
    db: Session,
    game: Game,
    outcome: dict,
    *,
    cache: SimDayCache | None = None,
    flush: bool = True,
) -> dict:
    """
    Parent-process writer: apply a worker in-memory outcome onto the bound .sim DB.

    Preserves PA-level box scores and season/tournament counting stats. Does not
    re-simulate the game.
    """
    from backend.sim.parallel_day import apply_stat_delta
    from backend.stats_metrics import recompute_batting_rates, recompute_pitching_rates

    if game.status == "final":
        return {
            "game_id": game.id,
            "status": "final",
            "home_score": game.home_score,
            "away_score": game.away_score,
        }

    home_team = cache.teams.get(game.home_team_id) if cache is not None else None
    away_team = cache.teams.get(game.away_team_id) if cache is not None else None
    home_team = home_team or db.get(Team, game.home_team_id)
    away_team = away_team or db.get(Team, game.away_team_id)
    if home_team is None or away_team is None:
        raise ValueError("Game teams are missing.")

    home_score = int(outcome["home_score"])
    away_score = int(outcome["away_score"])
    batter_box = {int(k): v for k, v in (outcome.get("batter_box") or {}).items()}
    pitcher_box = {int(k): v for k, v in (outcome.get("pitcher_box") or {}).items()}
    stat_deltas = {int(k): v for k, v in (outcome.get("stat_deltas") or {}).items()}
    player_ids = set(stat_deltas) | set(batter_box) | set(pitcher_box)

    # SIM-273: parent is the sole writer for NT appearances and the by-year lock.
    for pair in outcome.get("nt_locks") or []:
        if not pair or len(pair) < 2:
            continue
        player = db.get(Player, int(pair[0]))
        if player is not None:
            record_nt_lineup_appearance(db, player, int(pair[1]), season=game.season)

    if game.tournament_id is not None:
        player_team: dict[int, int] = {}
        for pid, box in batter_box.items():
            if box.get("team_id") is not None:
                player_team[pid] = int(box["team_id"])
        for pid, box in pitcher_box.items():
            if pid not in player_team and box.get("team_id") is not None:
                player_team[pid] = int(box["team_id"])
        stat_rows = ensure_tournament_stat_rows(
            db,
            tournament_id=game.tournament_id,
            season=game.season,
            player_team=player_team,
        )
    elif cache is not None:
        missing = [pid for pid in player_ids if pid not in cache.stats_by_player]
        if missing:
            for row in db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.player_id.in_(missing),
                        PlayerSeasonStats.season == game.season,
                    )
                )
            ).all():
                cache.stats_by_player[row.player_id] = row
            still_missing = [pid for pid in missing if pid not in cache.stats_by_player]
            if still_missing:
                _skills, stats_map = ensure_season_skills_and_stats(
                    db, still_missing, game.season, team_id=home_team.id
                )
                cache.stats_by_player.update(stats_map)
        stat_rows = {
            pid: cache.stats_by_player[pid]
            for pid in player_ids
            if pid in cache.stats_by_player
        }
    else:
        stat_rows = {
            row.player_id: row
            for row in db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.player_id.in_(player_ids),
                        PlayerSeasonStats.season == game.season,
                    )
                )
            ).all()
        }
        # SIM-275 soak: parent creates missing season rows after worker SnapStats.
        still_missing = [pid for pid in player_ids if pid not in stat_rows]
        if still_missing:
            team_hint = home_team.id if home_team.league_id is not None else None
            _skills, stats_map = ensure_season_skills_and_stats(
                db, still_missing, game.season, team_id=team_hint
            )
            stat_rows.update(stats_map)

    for pid, delta in stat_deltas.items():
        row = stat_rows.get(pid)
        if row is None:
            continue
        apply_stat_delta(row, delta)
        if int(delta.get("pa", 0) or 0) or int(delta.get("ab", 0) or 0):
            recompute_batting_rates(row)
        if float(delta.get("ip", 0) or 0) or int(delta.get("gs", 0) or 0) or int(delta.get("er", 0) or 0):
            recompute_pitching_rates(row)

    # Worker snaps do not carry fielding columns. Copy them from the box once.
    for player_id, box in batter_box.items():
        if not any(key in box for key in ("putouts", "assists", "double_plays")):
            continue
        row = stat_rows.get(player_id)
        if row is None:
            continue
        for attr in ("putouts", "assists", "double_plays"):
            if attr not in box:
                continue
            current = getattr(row, attr, None)
            setattr(row, attr, (0 if current is None else int(current)) + int(box.get(attr) or 0))

    _persist_box_scores(
        db,
        game,
        home_team.id,
        away_team.id,
        batter_box,
        pitcher_box,
        stat_rows,
        skip_cleanup=not flush,
    )

    if game.tournament_id is None:
        vs_hand_boxes: dict[tuple[int, str], dict] = {}
        for item in outcome.get("vs_hand_boxes") or []:
            vs_hand_boxes[(int(item["player_id"]), str(item["hand"]))] = item["box"]
        pitcher_split_boxes: dict[tuple[int, str, str], dict] = {}
        for item in outcome.get("pitcher_split_boxes") or []:
            pitcher_split_boxes[
                (int(item["player_id"]), str(item["split_type"]), str(item["split_value"]))
            ] = item["box"]
        _persist_split_stats_from_box(
            db,
            game=game,
            batter_box=batter_box,
            vs_hand_boxes=vs_hand_boxes,
            pitcher_split_boxes=pitcher_split_boxes,
        )

    game.home_score = home_score
    game.away_score = away_score
    game.status = "final"
    game.inning_scores = outcome.get("inning_scores") or {"home": [], "away": []}

    compact_events = outcome.get("compact_events")
    if compact_events:
        from backend.sim.play_archive import store_play_archive

        store_play_archive(db, game, compact_events)

    # SIM-235: detect after status is final so box-score scan is eligible.
    from backend.milestones import detect_game_milestones

    detect_game_milestones(db, game)

    if game.game_type == "regular":
        if home_score > away_score:
            home_team.wins += 1
            away_team.losses += 1
        elif away_score > home_score:
            away_team.wins += 1
            home_team.losses += 1
        elif home_score == away_score:
            home_team.ties = int(getattr(home_team, "ties", 0) or 0) + 1
            away_team.ties = int(getattr(away_team, "ties", 0) or 0) + 1

    if flush:
        db.flush()
    if game.game_type == "tournament":
        from backend.legacy_ranking import apply_legacy_game_flair
        from backend.nation_ratings import apply_tournament_game_result

        apply_tournament_game_result(db, game)
        apply_legacy_game_flair(db, game)
        if flush:
            db.flush()
    from backend.club_power_ratings import apply_club_game_result

    if apply_club_game_result(db, game) and flush:
        db.flush()

    return {
        "game_id": game.id,
        "status": game.status,
        "home_score": home_score,
        "away_score": away_score,
    }


def flush_bulk_day(db: Session) -> None:
    """
    Write a bulk league day's dirty rows with one executemany per table.

    ORM unit-of-work compiles a separate UPDATE per player, which dominated
    rest-of-season time after the PA loop itself got cheaper (SIM-298 A).
    Pending inserts (new split rows, play archives) still go through a normal flush.
    """
    from sqlalchemy import bindparam, inspect

    from backend.models import ClubPowerRating, PlayerSplitStats, PlayerTournamentStats

    for model in (
        PlayerSeasonStats,
        PlayerTournamentStats,
        PlayerSplitStats,
        Team,
        Game,
        ClubPowerRating,
    ):
        _executemany_dirty(db, model, bindparam, inspect)
    db.flush()


def _executemany_dirty(db: Session, model: type, bindparam, inspect) -> None:
    dirty = [obj for obj in list(db.dirty) if isinstance(obj, model)]
    if not dirty:
        return
    table = model.__table__
    pk_cols = list(table.primary_key.columns)
    if len(pk_cols) != 1:
        return
    pk = pk_cols[0]
    data_cols = [column for column in table.columns if column.name != pk.name]
    stmt = (
        table.update()
        .where(pk == bindparam("_pk"))
        .values({column.name: bindparam(column.name) for column in data_cols})
    )
    payload: list[dict] = []
    writable = []
    for obj in dirty:
        state = inspect(obj)
        if state.pending or state.transient or pk.name not in state.dict:
            continue
        pk_value = state.dict.get(pk.name)
        if pk_value is None:
            continue
        item = {"_pk": pk_value}
        for column in data_cols:
            item[column.name] = state.dict.get(column.key, getattr(obj, column.key))
        payload.append(item)
        writable.append(state)
    if not payload:
        return
    db.execute(stmt, payload)
    identity = db.identity_map
    for state in writable:
        state._commit_all(state.dict, identity)


def simulate_games_batch(
    db: Session,
    games: list[Game],
    rng: random.Random | None = None,
    *,
    write_logs: bool = True,
    flush: bool = True,
    cache: SimDayCache | None = None,
) -> list[dict]:
    """
    Simulate many games for one slate.

    Bulk path (write_logs=False, 2+ games): workers simulate PA-by-PA in memory;
    this process bulk-writes boxes/scores. Interactive / single-game stays serial.
    """
    rng = rng or random.Random()
    if not games:
        return []

    from backend.sim.nt_duty import sync_national_tournament_duty
    from backend.sim.youth_tournaments import ensure_rosters_for_games

    if not _sim_worker_readonly():
        # SIM-353: calendar paths often sync NT duty just before the batch; skip
        # a second full scan on tiny interactive slates.
        if not db.info.get("sim353_nt_duty_synced"):
            sync_national_tournament_duty(db, games[0].season)
            db.info["sim353_nt_duty_synced"] = True
        ensure_rosters_for_games(db, games)

    from backend.database import get_active_db_path
    from backend.sim.parallel_day import day_worker_count, run_games_in_worker_pool

    workers = day_worker_count(len(games))
    active_path = get_active_db_path()
    use_parallel = (not write_logs) and workers > 1 and active_path is not None

    # Interactive / verbose: one process, full GameLog rows, shared RNG.
    if write_logs:
        return [
            simulate_game(
                db,
                game.id,
                rng=rng,
                write_logs=True,
                flush=flush,
                cache=cache,
            )
            for game in games
        ]

    # SIM-298 A/B: bulk days play in memory (SnapStats, no per-PA ORM) then the
    # parent writes boxes once. Large slates use the process pool; smaller days
    # stay in-process so the shared RNG stream matches the pre-pool path and we
    # skip VACUUM snapshot overhead.
    from backend.database import _run_sqlite_with_retry

    if use_parallel:
        assert active_path is not None
        db_path = str(active_path.resolve())
        db.flush()
        seeds = [rng.randint(0, 2**31 - 1) for _ in games]
        outcomes = run_games_in_worker_pool(
            db_path=db_path,
            game_ids=[game.id for game in games],
            seeds=seeds,
            max_workers=workers,
            parent_db=db,
        )
        results: list[dict] = []
        for game, outcome in zip(games, outcomes):
            results.append(
                apply_simulated_game_outcome(
                    db,
                    game,
                    outcome,
                    cache=cache,
                    flush=False,
                )
            )
        if flush:
            _run_sqlite_with_retry(lambda: db.flush())
        return results

    results = []
    for game in games:
        outcome = simulate_game(
            db,
            game.id,
            rng=rng,
            write_logs=False,
            flush=False,
            cache=cache,
            persist=False,
        )
        results.append(
            apply_simulated_game_outcome(
                db,
                game,
                outcome,
                cache=cache,
                flush=False,
            )
        )
        _roll_injuries_after_outcome(db, game, outcome, rng)
    if flush:
        _run_sqlite_with_retry(lambda: db.flush())
    return results


def _roll_injuries_after_outcome(db: Session, game: Game, outcome: dict, rng: random.Random) -> None:
    """Match the in-process injury roll when injuries are on. No RNG use when off."""
    from backend.sim import injuries as sim_injuries

    if not sim_injuries.injuries_enabled(db):
        return
    batter_box = outcome.get("batter_box") or {}
    pitcher_box = outcome.get("pitcher_box") or {}
    team_by_player: dict[int, int] = {}
    for raw_id, box in batter_box.items():
        if box.get("team_id") is not None:
            team_by_player[int(raw_id)] = int(box["team_id"])
    for raw_id, box in pitcher_box.items():
        if int(raw_id) not in team_by_player and box.get("team_id") is not None:
            team_by_player[int(raw_id)] = int(box["team_id"])
    players = [player for pid in team_by_player if (player := db.get(Player, pid)) is not None]
    if not players:
        return
    sim_injuries.roll_postgame_injuries(
        db,
        season=game.season,
        players=players,
        rng=rng,
        team_id_by_player=team_by_player,
    )
