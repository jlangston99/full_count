/*
 * FILE GUIDE — Yearbook.jsx
 * What this is: Frozen world yearbook for one completed season (SIM-295).
 * What the user sees: Narrative blurbs, champs, awards, World Cup, baseball-quality
 *   moves, and OPS/WAR leaders — all from the stored snapshot. Rendered inside
 *   the combined History page; the year picker lives there.
 * API endpoints: GET /api/almanac/year/:year
 */
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, Panel } from '../components/AppSection.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { useJson } from '../lib/api.js'
import { formatDecimal, formatRecord } from '../lib/format.js'

function SnapshotLink({ to, children }) {
  if (!to) {
    return <span className="font-semibold text-ink">{children}</span>
  }
  return (
    <Link to={to} className="font-semibold text-link hover:text-link-hover">
      {children}
    </Link>
  )
}

function Blurb({ text }) {
  if (!text) {
    return null
  }
  return <p className="text-sm leading-relaxed text-ink-muted">{text}</p>
}

function ChampionList({ champions }) {
  if (!champions?.length) {
    return <p className="text-sm text-ink-muted">No league champions in this snapshot.</p>
  }
  return (
    <ul className="divide-y divide-rule border-y border-rule">
      {champions.map((item) => (
        <li key={`${item.league_id}-${item.team_id}`} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
              {item.league_name || 'League'}
            </p>
            <SnapshotLink to={item.team_path}>{item.team_name || item.team_abbreviation || 'Champion'}</SnapshotLink>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-sm text-ink-muted">
            {item.wins != null ? <span>{formatRecord(item.wins, item.losses)}</span> : null}
            {item.almanac_path ? (
              <Link to={item.almanac_path} className="text-link hover:text-link-hover">
                League almanac
              </Link>
            ) : null}
          </div>
        </li>
      ))}
    </ul>
  )
}

/**
 * Frozen yearbook for the season selected on the combined History page.
 * Reads the snapshot only. A missing snapshot does not hide the rest of the page.
 */
export function YearbookSection({ season }) {
  const book = useJson(season ? `/api/almanac/year/${season}` : null, {
    enabled: Boolean(season),
    deps: [season],
  })

  if (!season) {
    return null
  }

  if (book.loading && !book.data) {
    return <LoadingState label="Loading yearbook..." />
  }

  if (book.error?.status === 404) {
    return (
      <Panel title="Yearbook" subtitle={`No frozen snapshot for ${season}.`}>
        <p className="text-sm leading-relaxed text-ink-muted">
          This year has not been frozen yet. A snapshot is written at the season boundary and keeps that year&apos;s champs, awards, and blurbs.
        </p>
      </Panel>
    )
  }

  if (book.error) {
    return <ErrorState error={book.error} onRetry={book.reload} />
  }

  const data = book.data || {}
  const blurbs = data.blurbs || {}
  const champions = data.league_champions || []
  const awards = data.awards || []
  const worldCup = data.world_cup
  const bqDeltas = data.bq_deltas || []
  const topOps = data.top_ops || []
  const topWar = data.top_war || []

  return (
    <article className="space-y-8 border-y-2 border-ink py-6" aria-label={`Yearbook ${data.season || season}`}>
      <Panel title="Yearbook" subtitle={blurbs.overview || 'Frozen season snapshot.'}>
        <p className="text-sm text-ink-muted">
          Stored at the season boundary. Later roster edits do not rewrite this year.
        </p>
      </Panel>

      <Panel title="League champions" subtitle="Pennants from this year's snapshot.">
        <Blurb text={blurbs.champions} />
        <div className="mt-4">
          <ChampionList champions={champions} />
        </div>
      </Panel>

      <Panel title="World Cup" subtitle="Result stored with this year.">
        <Blurb text={blurbs.world_cup} />
        {worldCup?.champion ? (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <SnapshotLink to={worldCup.champion.team_path}>
              {worldCup.champion.team_name || worldCup.champion.team_abbreviation}
            </SnapshotLink>
            <div className="flex gap-3 text-sm">
              {worldCup.almanac_path ? (
                <Link to={worldCup.almanac_path} className="text-link hover:text-link-hover">
                  Edition almanac
                </Link>
              ) : null}
              {worldCup.tournament_path ? (
                <Link to={worldCup.tournament_path} className="text-link hover:text-link-hover">
                  Tournament
                </Link>
              ) : null}
            </div>
          </div>
        ) : (
          <p className="mt-4 text-sm text-ink-muted">No World Cup result in this snapshot.</p>
        )}
      </Panel>

      <Panel title="Awards" subtitle="Honor roll copied onto the snapshot.">
        <Blurb text={blurbs.awards} />
        {awards.length ? (
          <ul className="mt-4 divide-y divide-rule border-y border-rule">
            {awards.map((item) => (
              <li key={item.id || `${item.award_type}-${item.player_id}`} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                    {item.award_label || item.award_type}
                  </p>
                  <EntityLink type="player" id={item.player_id}>
                    {item.player_name || `Player ${item.player_id}`}
                  </EntityLink>
                </div>
                {item.team_path ? (
                  <SnapshotLink to={item.team_path}>{item.team_abbreviation || item.team_name || 'Club'}</SnapshotLink>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-4 text-sm text-ink-muted">No awards in this snapshot.</p>
        )}
      </Panel>

      <Panel title="Baseball quality" subtitle="Notable BQ changes captured at the season boundary.">
        <Blurb text={blurbs.bq} />
        {bqDeltas.length ? (
          <ul className="mt-4 divide-y divide-rule border-y border-rule">
            {bqDeltas.map((item) => (
              <li key={item.nation_id || item.name} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <EntityLink type="nation" id={item.nation_id}>
                  {item.name || `Nation ${item.nation_id}`}
                </EntityLink>
                <span className="text-sm text-ink-muted">
                  {item.from_label} → {item.to_label}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-4 text-sm text-ink-muted">No notable baseball-quality changes in this snapshot.</p>
        )}
      </Panel>

      <Panel title="Season leaders" subtitle="Top OPS, and WAR when that stat was published.">
        <Blurb text={blurbs.leaders} />
        {topOps.length ? (
          <div className="mt-4">
            <h3 className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">OPS</h3>
            <ol className="mt-2 space-y-2">
              {topOps.map((row, index) => (
                <li key={row.player_id} className="flex items-center justify-between gap-3 text-sm">
                  <span className="text-ink-faint">{index + 1}.</span>
                  <EntityLink type="player" id={row.player_id} className="min-w-0 flex-1 truncate">
                    {row.player_name}
                  </EntityLink>
                  <span className="font-mono text-ink">{formatDecimal(row.ops, 3)}</span>
                </li>
              ))}
            </ol>
          </div>
        ) : null}
        {topWar.length ? (
          <div className="mt-4">
            <h3 className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">WAR</h3>
            <ol className="mt-2 space-y-2">
              {topWar.map((row, index) => (
                <li key={`war-${row.player_id}`} className="flex items-center justify-between gap-3 text-sm">
                  <span className="text-ink-faint">{index + 1}.</span>
                  <EntityLink type="player" id={row.player_id} className="min-w-0 flex-1 truncate">
                    {row.player_name}
                  </EntityLink>
                  <span className="font-mono text-ink">{formatDecimal(row.war, 1)}</span>
                </li>
              ))}
            </ol>
          </div>
        ) : null}
        {!topOps.length && !topWar.length ? (
          <p className="mt-4 text-sm text-ink-muted">No season leaders in this snapshot.</p>
        ) : null}
      </Panel>
    </article>
  )
}
