/*
 * FILE GUIDE — PoolStandings.jsx
 * What this is: Round-robin pool standings within a tournament stage.
 * What the user sees: W-L table for each pool group in a tournament.
 * API endpoints: None; uses tournament payload data
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import DataTable from './DataTable.jsx'
import CollapsibleSection from './CollapsibleSection.jsx'
import { AdvancementMarkerLegend, SpotMarkerLegend } from './AdvancementMarkers.jsx'
import AdvancementMarkers from './AdvancementMarkers.jsx'
import { PanelColumns } from './AppSection.jsx'
import TeamMark, { TEAM_NAME_MAX_CHARS } from './TeamMark.jsx'
import PillBadge from './PillBadge.jsx'
import TiebreakerNotes from './TiebreakerNotes.jsx'
import { brandIdentityTextStyle, compactClubPoolIdentity, formatWinPct, getBrandRowStyle, teamName } from '../lib/format.js'
import { formatClubNameWithSpot, STANDINGS_TABLE_TEXT_CLASS } from '../lib/standings.js'
import { entityPath } from '../lib/entityPath.js'
import {
  buildGroupRankPrizes,
  explainStandingsTiebreakers,
  h2hFromPoolGames,
  poolTiebreakerLadder,
} from '../lib/standingsTiebreakers.js'
import { POOL_STANDINGS_ABBR_TIPS, STANDINGS_TIPS } from '../lib/gameplayFieldTips.js'
import AbbreviationTips from './AbbreviationTips.jsx'

/**
 * Pick Canonical Entry.
 */
function pickCanonicalEntry(existing, candidate) {
  if (!existing) {
    return candidate
  }

  const existingEliminated = existing.status === 'eliminated'
  const candidateEliminated = candidate.status === 'eliminated'
  if (existingEliminated !== candidateEliminated) {
    return candidateEliminated ? existing : candidate
  }

  const existingStanding = existing.pool_standing ?? Number.MAX_SAFE_INTEGER
  const candidateStanding = candidate.pool_standing ?? Number.MAX_SAFE_INTEGER
  if (candidateStanding !== existingStanding) {
    return candidateStanding < existingStanding ? candidate : existing
  }

  return (existing.id ?? Number.MAX_SAFE_INTEGER) <= (candidate.id ?? Number.MAX_SAFE_INTEGER) ? existing : candidate
}

/**
 * Dedupe Entries.
 */
function dedupeEntries(entries = []) {
  const byTeam = new Map()

  entries.forEach((entry) => {
    const teamId = entry.team?.id
    if (teamId == null) {
      return
    }
    byTeam.set(teamId, pickCanonicalEntry(byTeam.get(teamId), entry))
  })

  return [...byTeam.values()]
}

/**
 * Build Standings.
 */
function buildStandings(group) {
  const entries = dedupeEntries(group.entries || [])
  const teams = entries.map((entry) => ({
    entry,
    team: entry.team,
    wins: 0,
    losses: 0,
    runDiff: 0,
    advancement_markers: entry.advancement_markers || [],
    pool_standing: entry.pool_standing,
    // SIM-476: when API standings are absent, keep entry-projected — P / — R quals.
    qualifications: entry.qualifications || [],
    movement: entry.movement,
  }))

  const lookup = Object.fromEntries(teams.map((row) => [row.team?.id, row]))
  const games = group.games || []
  const hasRegulation = games.some((gameWrapper) => {
    const game = gameWrapper.game || gameWrapper
    return game.status === 'final' && game.game_type !== 'tiebreaker' && !gameWrapper.is_tiebreaker
  })

  games.forEach((gameWrapper) => {
    const game = gameWrapper.game || gameWrapper
    const isTiebreaker = game.game_type === 'tiebreaker' || gameWrapper.is_tiebreaker
    if (game.status !== 'final' || (hasRegulation && isTiebreaker)) {
      return
    }

    const home = lookup[game.home_team?.id]
    const away = lookup[game.away_team?.id]
    if (!home || !away) {
      return
    }

    home.runDiff += (game.home_score || 0) - (game.away_score || 0)
    away.runDiff += (game.away_score || 0) - (game.home_score || 0)

    if ((game.home_score || 0) > (game.away_score || 0)) {
      home.wins += 1
      away.losses += 1
    } else {
      away.wins += 1
      home.losses += 1
    }
  })

  return teams
    .map((row) => ({
      ...row,
      win_pct: (row.wins || 0) / Math.max((row.wins || 0) + (row.losses || 0), 1),
    }))
    .sort((left, right) => {
      const leftStanding = left.pool_standing ?? Number.MAX_SAFE_INTEGER
      const rightStanding = right.pool_standing ?? Number.MAX_SAFE_INTEGER
      if (leftStanding !== rightStanding) {
        return leftStanding - rightStanding
      }
      if (right.wins !== left.wins) {
        return right.wins - left.wins
      }
      if (right.runDiff !== left.runDiff) {
        return right.runDiff - left.runDiff
      }
      return (left.entry.elo_rank ?? left.entry.seed ?? 999) - (right.entry.elo_rank ?? right.entry.seed ?? 999)
    })
}

/**
 * Map Server Standings.
 */
function mapServerStandings(group) {
  return (group.standings || []).map((row) => ({
    entry: {
      id: row.entry_id,
      seed: row.seed,
      status: row.status,
      pool_standing: row.pool_standing ?? row.standing,
      advancement_markers: row.advancement_markers || [],
      elo_rank: row.elo_rank,
      elo_rating: row.elo_rating,
    },
    team: row.team,
    wins: row.wins ?? 0,
    losses: row.losses ?? 0,
    runDiff: row.run_diff ?? 0,
    win_pct: row.win_pct ?? 0,
    advancement_markers: row.advancement_markers || [],
    pool_standing: row.pool_standing ?? row.standing,
    // SIM-476: Big XII (and any pool) promo/rel zones ride qualifications / movement.
    qualifications: row.qualifications || [],
    movement: row.movement,
  }))
}

/**
 * Club/nation label with — P / — R (and X/WC when present) in brand color.
 * Pool advancement superscripts stay separate so they are not doubled as — X.
 */
function PoolClubName({ row }) {
  const team = row.team
  const identity = compactClubPoolIdentity(team, { maxChars: TEAM_NAME_MAX_CHARS })
  const spotRow = {
    name: identity || team?.name,
    qualifications: row.qualifications,
    movement: row.movement,
  }
  const displayName = formatClubNameWithSpot(spotRow)
  const path = entityPath('team', team?.id)
  const tooltip = team?.is_national ? displayName : teamName(team)
  const label = (
    <span className="font-bold" title={tooltip} style={brandIdentityTextStyle(team)}>
      {displayName}
    </span>
  )
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <TeamMark team={team} size="xs" logoOnly link={Boolean(path)} />
      {path ? (
        <Link to={path} className="min-w-0 no-underline" style={{ color: 'inherit' }}>
          {label}
        </Link>
      ) : (
        label
      )}
      <AdvancementMarkers markers={row.advancement_markers} />
    </span>
  )
}

/**
 * Resolve Standings.
 */
export function resolveStandings(group) {
  if (group.standings?.length) {
    const mapped = mapServerStandings(group)
    const hasRecord = mapped.some((row) => (row.wins || 0) + (row.losses || 0) > 0)
    if (hasRecord || !(group.games || []).length) {
      return mapped
    }
    // Rebuild W-L from games, but keep server promo/rel qualifications (SIM-476).
    const qualsByTeam = new Map(
      mapped.map((row) => [
        row.team?.id,
        { qualifications: row.qualifications || [], movement: row.movement },
      ]),
    )
    return buildStandings(group).map((row) => {
      const extras = qualsByTeam.get(row.team?.id)
      return extras ? { ...row, ...extras } : row
    })
  }
  return buildStandings(group)
}

/**
 * React component: Pool Standings.
 */
function PoolStandings({
  groups = [],
  tiebreakers,
  advancementRules,
  isLastStage = false,
  berths,
  twoColumn,
} = {}) {
  if (!groups.length) {
    return null
  }

  const useTwoColumns = (twoColumn ?? true) && groups.length > 1
  const legendRows = groups.flatMap((group) =>
    resolveStandings(group).map((row) => ({
      advancement_markers: row.advancement_markers || [],
      qualifications: row.qualifications || [],
      movement: row.movement,
      name: row.team?.name,
    })),
  )
  const showSpotLegend = legendRows.some(
    (row) => (row.qualifications && row.qualifications.length) || row.movement,
  )

  const poolSections = groups.map((group) => {
    const rows = resolveStandings(group)
    const teamIds = rows.map((row) => row.team?.id).filter((id) => id != null)
    const h2hMaps = h2hFromPoolGames(group.games || [], teamIds)
    const noteRows = rows.map((row) => ({
      ...row,
      id: row.team?.id,
      abbreviation: row.team?.abbreviation,
      run_diff: row.runDiff ?? row.run_diff,
      standing: row.pool_standing ?? row.standing,
      h2h: h2hMaps[row.team?.id] || {},
    }))
    const rankPrizes = buildGroupRankPrizes({
      groupSize: rows.length,
      groupName: group.name,
      advancementRules,
      isLastStage,
      berths,
    })
    const gameCount = group.game_count ?? group.games?.length ?? 0
    const isNational = rows.some((row) => row.team?.is_national || row.entry.elo_rank)

    return (
      <CollapsibleSection
        key={group.id}
        title={group.name}
        subtitle={`${rows.length} teams · ${gameCount} scheduled games`}
        collapsedLabel={`${rows.length} teams ▾`}
        className="border border-rule bg-paper-raised p-4"
        bodyClassName="mt-4"
      >
        <AbbreviationTips items={POOL_STANDINGS_ABBR_TIPS} className="mb-2" />
        <DataTable
          rows={rows}
          getRowKey={(row) => row.team?.id ?? row.entry?.id}
          emptyText={isNational ? 'No nations assigned.' : 'No clubs assigned.'}
          maxVisibleRows={16}
          getRowStyle={(row) => getBrandRowStyle(row.team)}
          tableClassName={STANDINGS_TABLE_TEXT_CLASS}
          columns={[
            {
              key: 'team',
              header: isNational ? 'Nation' : 'Club',
              render: (row) => (
                <div>
                  <PoolClubName row={row} />
                  <p className="mt-1 text-xs uppercase tracking-[0.18em] text-ink-faint">
                    {row.entry.elo_rank != null
                      ? `#${row.entry.elo_rank}${
                          row.entry.elo_rating != null
                            ? ` · ${Math.round(row.entry.elo_rating)} Elo`
                            : ''
                        }`
                      : row.entry.seed_label || `Seed ${row.entry.seed || '-'}`}
                    {row.pool_standing ? ` · Pool #${row.pool_standing}` : ''}
                  </p>
                </div>
              ),
            },
            { key: 'wins', header: 'W' },
            { key: 'losses', header: 'L' },
            {
              key: 'win_pct',
              header: 'Win%',
              title: STANDINGS_TIPS.winPct,
              tip: STANDINGS_TIPS.winPct,
              sortAccessor: (row) => row.win_pct ?? 0,
              render: (row) => formatWinPct(row),
            },
            { key: 'runDiff', header: 'RD', title: STANDINGS_TIPS.poolRunDiff, tip: STANDINGS_TIPS.poolRunDiff },
            {
              key: 'status',
              header: 'Status',
              render: (row) => <PillBadge value={row.entry.status} />,
            },
          ]}
        />
        <div className="mt-3">
          <TiebreakerNotes
            notes={explainStandingsTiebreakers(noteRows, poolTiebreakerLadder(tiebreakers), {
              rankPrizes,
              games: group.games || [],
            })}
          />
        </div>
      </CollapsibleSection>
    )
  })

  return (
    <div className="space-y-4">
      {legendRows.some((row) => row.advancement_markers?.length) ? (
        <AdvancementMarkerLegend rows={legendRows} />
      ) : null}
      {showSpotLegend ? <SpotMarkerLegend rows={legendRows} /> : null}
      {useTwoColumns ? (
        <PanelColumns gridClassName="gap-4 xl:grid-cols-2" columnClassName="space-y-4">
          {poolSections}
        </PanelColumns>
      ) : (
        <div className="space-y-4">{poolSections}</div>
      )}
    </div>
  )
}

export default PoolStandings
