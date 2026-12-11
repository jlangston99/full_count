"""
FILE GUIDE — advanced baseball statistics
=========================================
What this file does:
    Calculates sabermetric-style stats (wOBA, FIP, ERA+, etc.) from raw counting
    stats and builds leaderboard JSON for the API.

Who calls it:
    Stats routers and serializers when displaying leaderboards or refreshing rates.

Key concepts:
    - wOBA: weighted on-base average — values walks and extra-base hits differently.
    - FIP: fielding-independent pitching — estimates ERA from K/BB/HR only.
    - 100 = league average for ERA+ and OPS+ style indexes.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.models import PlayerSeasonStats

# --- Section: League baselines ---

LEAGUE_ERA = 4.20
LEAGUE_FIP = 4.20
LEAGUE_OPS = 0.720
LEAGUE_WOBA = 0.320
FIP_CONSTANT = 3.10


# --- Section: Batting metrics ---

def batting_singles(stats: PlayerSeasonStats) -> int:
    """Count singles as total hits minus extra-base hits."""
    return max(0, stats.hits - stats.doubles - stats.triples - stats.hr)


def batting_babip(stats) -> float:
    """Batting average on balls in play."""
    ab = int(getattr(stats, "ab", 0) or 0)
    hits = int(getattr(stats, "hits", 0) or 0)
    hr = int(getattr(stats, "hr", 0) or 0)
    so = int(getattr(stats, "so", 0) or 0)
    sf = int(getattr(stats, "sf", 0) or 0)
    bip = ab - so - hr + sf
    if bip <= 0:
        return 0.0
    return round((hits - hr) / bip, 3)


def batting_iso(stats) -> float:
    """Isolated power (SLG - AVG)."""
    return round(float(getattr(stats, "slg", 0) or 0) - float(getattr(stats, "avg", 0) or 0), 3)


def batting_k_pct(stats) -> float:
    pa = int(getattr(stats, "pa", 0) or 0)
    if pa <= 0:
        return 0.0
    return round(100.0 * int(getattr(stats, "so", 0) or 0) / pa, 1)


def batting_bb_pct(stats) -> float:
    pa = int(getattr(stats, "pa", 0) or 0)
    if pa <= 0:
        return 0.0
    return round(100.0 * int(getattr(stats, "bb", 0) or 0) / pa, 1)


def batting_woba(stats: PlayerSeasonStats) -> float:
    """Compute weighted on-base average for one player's season line."""
    hbp = int(getattr(stats, "hbp", 0) or 0)
    sf = int(getattr(stats, "sf", 0) or 0)
    pa = stats.pa or (stats.ab + stats.bb + hbp + sf)
    if pa <= 0:
        return 0.0
    singles = batting_singles(stats)
    numerator = (
        0.690 * stats.bb
        + 0.720 * hbp
        + 0.880 * singles
        + 1.242 * stats.doubles
        + 1.569 * stats.triples
        + 2.015 * stats.hr
    )
    return round(numerator / pa, 3)


def batting_wrc_plus(stats, *, league_woba: float = LEAGUE_WOBA) -> int:
    """wRC+ style index from wOBA vs a league baseline (100 = average)."""
    woba = batting_woba(stats)
    if league_woba <= 0:
        return 100
    return max(40, min(220, int(round(100 * woba / league_woba))))


def batting_ops_plus(ops: float, league_ops: float = LEAGUE_OPS) -> int:
    if league_ops <= 0:
        return 100
    return max(40, min(220, int(round(100 * ops / league_ops))))


# --- Section: Pitching rate stats ---

def pitching_k9(so: int, ip: float) -> float:
    """Strikeouts per nine innings."""
    if ip <= 0:
        return 0.0
    return round(so * 9 / ip, 2)


def pitching_bb9(bb: int, ip: float) -> float:
    """Walks per nine innings."""
    if ip <= 0:
        return 0.0
    return round(bb * 9 / ip, 2)


def pitching_ra(runs_allowed: int, ip: float) -> float:
    """Runs allowed per nine innings."""
    if ip <= 0:
        return 0.0
    return round(runs_allowed * 9 / ip, 2)


def pitching_fip(hr_allowed: int, bb: int, so: int, ip: float) -> float:
    """Fielding-independent pitching ERA estimator."""
    if ip <= 0:
        return 0.0
    return round((13 * hr_allowed + 3 * bb - 2 * so) / ip + FIP_CONSTANT, 2)


def pitching_fip_minus(fip: float, league_fip: float = LEAGUE_FIP) -> int:
    """FIP+ style index where 100 is league average (higher is better for pitchers)."""
    if fip <= 0:
        return 100
    return max(40, min(220, int(round(100 * league_fip / fip))))


def pitching_era_plus(era: float, league_era: float = LEAGUE_ERA) -> int:
    """ERA+ index where 100 is league average (higher is better)."""
    if era <= 0:
        return 163 if league_era > 0 else 100
    return max(40, min(220, int(round(100 * league_era / era))))


# --- Section: Recompute stored rates ---

def recompute_batting_rates(stats) -> None:
    """Refresh AVG/OBP/SLG/OPS/OPS+ on a season or tournament stats row from counting stats."""
    # Shared bb/so columns also store pitching totals. Without AB, treat as no batting line
    # so pitcher walk totals do not invent a 1.000 OBP.
    hbp = int(getattr(stats, "hbp", 0) or 0)
    sf = int(getattr(stats, "sf", 0) or 0)
    if stats.ab <= 0 and hbp <= 0 and sf <= 0 and stats.bb <= 0:
        stats.pa = 0
        stats.avg = 0.0
        stats.obp = 0.0
        stats.slg = 0.0
        stats.ops = 0.0
        stats.ops_plus = 100
        return

    stats.pa = stats.ab + stats.bb + hbp + sf
    stats.avg = round(stats.hits / stats.ab, 3) if stats.ab > 0 else 0.0
    obp_den = stats.ab + stats.bb + hbp + sf
    stats.obp = round((stats.hits + stats.bb + hbp) / obp_den, 3) if obp_den > 0 else 0.0
    singles = batting_singles(stats)
    total_bases = singles + stats.doubles * 2 + stats.triples * 3 + stats.hr * 4
    stats.slg = round(total_bases / stats.ab, 3) if stats.ab > 0 else 0.0
    stats.ops = round(stats.obp + stats.slg, 3)
    stats.ops_plus = max(40, min(220, int(round(100 + (stats.ops - 0.720) * 180))))


def recompute_pitching_rates(stats) -> None:
    """Refresh ERA/WHIP/ERA+ on a season or tournament stats row from counting stats."""
    if stats.ip <= 0:
        stats.era = 0.0
        stats.whip = 0.0
        stats.era_plus = 100
        return

    stats.era = round((stats.er * 9) / stats.ip, 2)
    stats.whip = round((stats.bb + stats.h) / stats.ip, 2)
    stats.era_plus = pitching_era_plus(stats.era)


# --- Section: API payloads ---

def batting_leaderboard_payload(stats: PlayerSeasonStats, player, team_fields: dict, *, league_ops: float = LEAGUE_OPS, league_woba: float = LEAGUE_WOBA) -> dict:
    """Build one row for a batting leaderboard API response."""
    ops_plus = batting_ops_plus(stats.ops, league_ops) if stats.ops else stats.ops_plus
    return {
        "player_id": player.id,
        "player_name": player.name,
        "team_id": stats.team_id,
        "position": player.position,
        "pa": stats.pa,
        "ab": stats.ab,
        "avg": stats.avg,
        "obp": stats.obp,
        "slg": stats.slg,
        "woba": batting_woba(stats),
        "babip": batting_babip(stats),
        "iso": batting_iso(stats),
        "k_pct": batting_k_pct(stats),
        "bb_pct": batting_bb_pct(stats),
        "wrc_plus": batting_wrc_plus(stats, league_woba=league_woba),
        "hits": stats.hits,
        "doubles": stats.doubles,
        "triples": stats.triples,
        "hr": stats.hr,
        "runs": stats.runs,
        "rbi": stats.rbi,
        "bb": stats.bb,
        "so": stats.so,
        "sb": stats.sb,
        "hbp": getattr(stats, "hbp", 0) or 0,
        "sf": getattr(stats, "sf", 0) or 0,
        "gdp": getattr(stats, "gdp", 0) or 0,
        "ph": getattr(stats, "ph", 0) or 0,
        "pr": getattr(stats, "pr", 0) or 0,
        "ops": stats.ops,
        "ops_plus": ops_plus,
        "games": stats.games,
        **team_fields,
    }


def pitching_leaderboard_payload(
    stats: PlayerSeasonStats,
    player,
    team_fields: dict,
    *,
    league_era: float = LEAGUE_ERA,
    league_fip: float = LEAGUE_FIP,
) -> dict:
    """Build one row for a pitching leaderboard API response."""
    fip = pitching_fip(stats.hr_allowed, stats.bb, stats.so, stats.ip)
    return {
        "player_id": player.id,
        "player_name": player.name,
        "team_id": stats.team_id,
        "position": player.position,
        "games": stats.games,
        "gs": stats.gs,
        "ip": stats.ip,
        "ra": pitching_ra(stats.runs_allowed, stats.ip),
        "k9": pitching_k9(stats.so, stats.ip),
        "bb9": pitching_bb9(stats.bb, stats.ip),
        "era": stats.era,
        "whip": stats.whip,
        "fip": fip,
        "era_plus": pitching_era_plus(stats.era, league_era),
        "fip_minus": pitching_fip_minus(fip, league_fip),
        "so": stats.so,
        "bb": stats.bb,
        "h": stats.h,
        "er": stats.er,
        "runs_allowed": stats.runs_allowed,
        "hr_allowed": stats.hr_allowed,
        "w": stats.w,
        "l": stats.l,
        "sv": stats.sv,
        "hld": getattr(stats, "hld", 0) or 0,
        "bs": getattr(stats, "bs", 0) or 0,
        "cg": getattr(stats, "cg", 0) or 0,
        "sho": getattr(stats, "sho", 0) or 0,
        "qs": getattr(stats, "qs", 0) or 0,
        "gf": getattr(stats, "gf", 0) or 0,
        "irs": getattr(stats, "irs", 0) or 0,
        **team_fields,
    }


# --- Section: Multi-source aggregation ---

PITCHING_ASC_STATS = frozenset({"era", "fip", "whip", "ra", "bb9"})


@dataclass
class AggregatedPlayerStats:
    """Mutable counting bag used when combining seasons and/or tournament lines."""

    team_id: int | None = None
    _team_season: int = -1
    games: int = 0
    pa: int = 0
    ab: int = 0
    hits: int = 0
    doubles: int = 0
    triples: int = 0
    hr: int = 0
    runs: int = 0
    rbi: int = 0
    bb: int = 0
    so: int = 0
    sb: int = 0
    cs: int = 0
    hbp: int = 0
    sf: int = 0
    gdp: int = 0
    ph: int = 0
    pr: int = 0
    avg: float = 0.0
    obp: float = 0.0
    slg: float = 0.0
    ops: float = 0.0
    ops_plus: int = 100
    gs: int = 0
    ip: float = 0.0
    w: int = 0
    l: int = 0
    sv: int = 0
    hld: int = 0
    bs: int = 0
    cg: int = 0
    sho: int = 0
    qs: int = 0
    gf: int = 0
    irs: int = 0
    era: float = 0.0
    whip: float = 0.0
    h: int = 0
    er: int = 0
    runs_allowed: int = 0
    hr_allowed: int = 0
    era_plus: int = 100

    def absorb(self, row, *, season: int | None = None) -> None:
        """Add one season, tournament, or split stats row into this bag."""
        row_season = season if season is not None else int(getattr(row, "season", 0) or 0)
        self.games += int(getattr(row, "games", 0) or 0)
        self.ab += int(getattr(row, "ab", 0) or 0)
        self.hits += int(getattr(row, "hits", 0) or 0)
        self.doubles += int(getattr(row, "doubles", 0) or 0)
        self.triples += int(getattr(row, "triples", 0) or 0)
        self.hr += int(getattr(row, "hr", 0) or 0)
        self.runs += int(getattr(row, "runs", 0) or 0)
        self.rbi += int(getattr(row, "rbi", 0) or 0)
        self.bb += int(getattr(row, "bb", 0) or 0)
        self.so += int(getattr(row, "so", 0) or 0)
        self.sb += int(getattr(row, "sb", 0) or 0)
        self.cs += int(getattr(row, "cs", 0) or 0)
        self.hbp += int(getattr(row, "hbp", 0) or 0)
        self.sf += int(getattr(row, "sf", 0) or 0)
        self.gdp += int(getattr(row, "gdp", 0) or 0)
        self.ph += int(getattr(row, "ph", 0) or 0)
        self.pr += int(getattr(row, "pr", 0) or 0)
        self.gs += int(getattr(row, "gs", 0) or 0)
        self.ip = round(self.ip + float(getattr(row, "ip", 0) or 0), 1)
        self.w += int(getattr(row, "w", 0) or 0)
        self.l += int(getattr(row, "l", 0) or 0)
        self.sv += int(getattr(row, "sv", 0) or 0)
        self.hld += int(getattr(row, "hld", 0) or 0)
        self.bs += int(getattr(row, "bs", 0) or 0)
        self.cg += int(getattr(row, "cg", 0) or 0)
        self.sho += int(getattr(row, "sho", 0) or 0)
        self.qs += int(getattr(row, "qs", 0) or 0)
        self.gf += int(getattr(row, "gf", 0) or 0)
        self.irs += int(getattr(row, "irs", 0) or 0)
        self.h += int(getattr(row, "h", 0) or 0)
        self.er += int(getattr(row, "er", 0) or 0)
        self.runs_allowed += int(getattr(row, "runs_allowed", 0) or 0)
        self.hr_allowed += int(getattr(row, "hr_allowed", 0) or 0)
        team_id = getattr(row, "team_id", None)
        if team_id is not None and row_season >= self._team_season:
            self.team_id = team_id
            self._team_season = row_season

    def absorb_box_line(self, line, *, season: int | None = None, team_id: int | None = None) -> None:
        """Add one final-game box-score line into this bag (date-range leaderboards)."""
        row_season = int(season or 0)
        self.games += 1
        self.ab += int(getattr(line, "ab", 0) or 0)
        self.hits += int(getattr(line, "h", 0) or 0)
        self.doubles += int(getattr(line, "doubles", 0) or 0)
        self.triples += int(getattr(line, "triples", 0) or 0)
        self.hr += int(getattr(line, "hr", 0) or 0)
        self.runs += int(getattr(line, "r", 0) or 0)
        self.rbi += int(getattr(line, "rbi", 0) or 0)
        self.bb += int(getattr(line, "bb", 0) or 0)
        self.so += int(getattr(line, "so", 0) or 0)
        self.sb += int(getattr(line, "sb", 0) or 0)
        self.cs += int(getattr(line, "cs", 0) or 0)
        self.hbp += int(getattr(line, "hbp", 0) or 0)
        self.sf += int(getattr(line, "sf", 0) or 0)
        self.gdp += int(getattr(line, "gdp", 0) or 0)
        self.ph += int(getattr(line, "ph", 0) or 0)
        self.pr += int(getattr(line, "pr", 0) or 0)
        self.gs += int(getattr(line, "gs", 0) or 0)
        self.ip = round(self.ip + float(getattr(line, "ip", 0) or 0), 1)
        self.w += int(getattr(line, "w", 0) or 0)
        self.l += int(getattr(line, "l", 0) or 0)
        self.sv += int(getattr(line, "sv", 0) or 0)
        self.hld += int(getattr(line, "hld", 0) or 0)
        self.bs += int(getattr(line, "bs", 0) or 0)
        self.cg += int(getattr(line, "cg", 0) or 0)
        self.sho += int(getattr(line, "sho", 0) or 0)
        self.qs += int(getattr(line, "qs", 0) or 0)
        self.gf += int(getattr(line, "gf", 0) or 0)
        self.irs += int(getattr(line, "irs", 0) or 0)
        self.h += int(getattr(line, "h", 0) or 0)
        self.er += int(getattr(line, "er", 0) or 0)
        self.hr_allowed += int(getattr(line, "hr_allowed", 0) or 0)
        # Box lines do not store runs_allowed separately for pitchers; ER is the closest count.
        if getattr(line, "is_pitcher", False):
            self.runs_allowed += int(getattr(line, "er", 0) or 0)
        resolved_team = team_id if team_id is not None else getattr(line, "team_id", None)
        if resolved_team is not None and row_season >= self._team_season:
            self.team_id = int(resolved_team)
            self._team_season = row_season

    def finalize(self) -> None:
        """Refresh derived rate stats from accumulated counting totals."""
        recompute_batting_rates(self)
        recompute_pitching_rates(self)


def sort_leaderboard_rows(rows: list[dict], stat: str, *, ascending: bool | None = None) -> list[dict]:
    """Sort leaderboard payloads by one stat key."""
    if ascending is None:
        ascending = stat in PITCHING_ASC_STATS
    return sorted(rows, key=lambda row: row.get(stat, 0) or 0, reverse=not ascending)
