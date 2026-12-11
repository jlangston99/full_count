/*
 * FILE GUIDE — YearlyReport.jsx
 * What this is: Season-end yearly report (SIM-342 / SIM-394 v2) — PDF-style yearbook.
 * What the user sees: Cover with logos, league/tournament chapters with standings & podium,
 *   richer madlib storylines, national summary, hierarchical club history codes, CSV appendix.
 * API endpoints: GET /api/yearly-report/:year, /:year/csv/nations, /:year/csv/clubs
 */
import { Link, useParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import { useJson } from '../lib/api.js'
import { brandTextColor } from '../lib/format.js'
import { formatClubNameWithSpot, formatFullDivisionName } from '../lib/standings.js'

function downloadCsv(path, filename) {
  const anchor = document.createElement('a')
  anchor.href = path
  anchor.download = filename
  anchor.rel = 'noopener'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
}

function entityFromLogos(source, fallbackName) {
  if (!source) {
    return null
  }
  return {
    id: source.team_id || source.league_id || source.tournament_id || source.nation_id || source.id,
    name: source.team_name || source.league_name || source.name || source.country || fallbackName,
    abbreviation: source.abbreviation,
    display_name: source.team_name || source.league_name || source.name || source.country || fallbackName,
    logo_path: source.logo_path,
    logo_paths: source.logo_paths || {},
    color_primary: source.color_primary,
    color_secondary: source.color_secondary,
  }
}

function Mark({ source, label, size = 'xs' }) {
  const entity = entityFromLogos(source, label)
  if (!entity?.logo_path && !Object.keys(entity?.logo_paths || {}).length) {
    return null
  }
  return <LogoBadge entity={entity} label={label || entity.name} size={size} shape="rounded-lg" />
}

/** Brand/standings tint that stays readable on dark paper (mix toward theme ink). */
function standingsTintStyle(color) {
  if (!color) return undefined
  return { color: `color-mix(in srgb, ${color} 68%, var(--ink) 32%)` }
}

function ChapterHeading({ title, entity, linkTo, linkLabel }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        <Mark source={entity} label={title} size="sm" />
        <h2 className="font-display text-xl font-bold text-ink">{title}</h2>
      </div>
      {linkTo ? (
        <Link to={linkTo} className="text-sm text-link hover:text-link-hover print:hidden">
          {linkLabel || 'Open'}
        </Link>
      ) : null}
    </div>
  )
}

function StandingsRows({ rows }) {
  if (!rows?.length) {
    return <p className="mt-3 text-sm text-ink-muted">No standings snapshot archived for this chapter.</p>
  }
  return (
    <ul className="mt-3 divide-y divide-rule/70 border-y border-rule/70">
      {rows.map((row) => (
        <li
          key={`${row.team_id || row.team_name}-${row.final_standing}`}
          className="flex flex-wrap items-center gap-3 py-1.5 text-sm"
        >
          <span className="w-6 font-mono text-ink-faint">{row.final_standing ?? '—'}</span>
          <Mark source={row} label={row.team_name} />
          <span
            className="min-w-0 flex-1 font-medium"
            style={{ color: brandTextColor(entityFromLogos(row, row.team_name)) }}
          >
            {formatClubNameWithSpot({
              name: row.team_name,
              movement: row.movement,
              qualifications: row.qualifications,
              spot_marker: row.spot_marker,
            })}
          </span>
          <span className="font-mono text-ink-muted">
            {row.wins}-{row.losses}
            {row.win_pct != null ? ` · ${Number(row.win_pct).toFixed(3)}` : ''}
          </span>
          {row.division_name ? <span className="text-xs text-ink-faint">{row.division_name}</span> : null}
        </li>
      ))}
    </ul>
  )
}

function PodiumRows({ podium }) {
  const entries = podium?.entries || []
  if (!entries.length) {
    const fallback = [
      podium?.first && { place: 1, team_name: podium.first },
      podium?.second && { place: 2, team_name: podium.second },
      podium?.third && { place: 3, team_name: podium.third },
      podium?.fourth && { place: 4, team_name: podium.fourth },
    ].filter(Boolean)
    if (!fallback.length) {
      return null
    }
    return (
      <ul className="mt-3 space-y-1 text-sm text-ink">
        {fallback.map((item) => (
          <li key={item.place}>
            #{item.place} {item.team_name}
          </li>
        ))}
      </ul>
    )
  }
  return (
    <ul className="mt-3 divide-y divide-rule/70 border-y border-rule/70">
      {entries.map((item) => (
        <li key={`${item.place}-${item.team_id || item.team_name}`} className="flex items-center gap-3 py-1.5 text-sm">
          <span className="w-8 font-mono text-ink-faint">
            {item.tied && item.place ? `T-${item.place}` : `#${item.place}`}
          </span>
          <Mark source={item} label={item.team_name} />
          <span className="font-medium text-ink">{item.team_name}</span>
        </li>
      ))}
    </ul>
  )
}

function ClubHistoryGrid({ sections, years, flatRows, legend }) {
  if (sections?.length) {
    return (
      <div className="space-y-8">
        {legend ? (
          <p className="text-xs text-ink-muted">
            Legend:{' '}
            {Object.entries(legend)
              .map(([code, label]) => `${code}=${label}`)
              .join(' · ')}
          </p>
        ) : null}
        {sections.map((league) => {
          const subleagues = league.subleagues || []
          const subleagueCount = Math.max(
            1,
            subleagues.filter((sub) => sub.subleague_name && sub.subleague_name !== '—').length ||
              subleagues.length,
          )
          const divisionCount = Math.max(
            1,
            subleagues.reduce((total, sub) => total + (sub.divisions || []).length, 0),
          )
          return (
          <section key={league.league_id || league.league_name} className="break-inside-avoid space-y-4">
            <h3 className="border-b border-ink/40 pb-1 font-display text-lg font-bold text-ink">
              {league.league_name}
              {league.league_abbreviation ? (
                <span className="ml-2 text-sm font-sans font-normal text-ink-faint">
                  ({league.league_abbreviation})
                </span>
              ) : null}
            </h3>
            {subleagues.map((sub) => (
              <div key={`${league.league_name}-${sub.subleague_name}`} className="space-y-3 pl-1">
                {/* Subleague H4 only when not already embedded in the division full name. */}
                {subleagueCount <= 1 && sub.subleague_name && sub.subleague_name !== '—' ? (
                  <h4 className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">
                    {sub.subleague_name}
                  </h4>
                ) : null}
                {(sub.divisions || []).map((division) => {
                  const divisionLabel = formatFullDivisionName({
                    leagueName: league.league_name,
                    subleagueName: sub.subleague_name !== '—' ? sub.subleague_name : null,
                    divisionName: division.division_name,
                    subleagueCount,
                    divisionCount,
                    // League already shown in H3 — scoped variant avoids double-speaking.
                    scopedToLeague: true,
                  })
                  return (
                  <div
                    key={`${league.league_name}-${sub.subleague_name}-${division.division_name}`}
                    className="max-h-[min(70vh,28rem)] overflow-auto overscroll-contain rounded-sm border border-rule/80"
                    style={
                      division.division_color
                        ? { borderLeftWidth: 4, borderLeftColor: division.division_color }
                        : undefined
                    }
                  >
                    <div
                      className="sticky top-0 z-10 flex items-center gap-2 border-b border-rule/70 bg-paper px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.14em]"
                      style={standingsTintStyle(division.division_color)}
                    >
                      <span
                        className="inline-block h-2.5 w-2.5 rounded-sm"
                        style={{ backgroundColor: division.division_color || 'var(--rule)' }}
                        aria-hidden
                      />
                      {divisionLabel}
                    </div>
                    <table className="w-max min-w-full border-collapse text-left text-xs">
                      <thead className="sticky top-8 z-[1] bg-paper">
                        <tr className="border-b border-rule text-[11px] uppercase tracking-[0.14em] text-ink-faint">
                          <th className="sticky left-0 bg-paper px-2 py-2">Club</th>
                          {years.map((y) => (
                            <th key={y} className="whitespace-nowrap px-2 py-2">
                              {y}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {(division.clubs || []).map((row) => (
                          <tr key={row.team_id} className="border-b border-rule/60">
                            <td className="sticky left-0 bg-paper-raised px-2 py-1.5">
                              <span
                                className="inline-flex items-center gap-2 font-medium"
                                style={{ color: brandTextColor(entityFromLogos(row, row.club || row.team_name)) }}
                              >
                                <Mark source={row} label={row.club || row.team_name} />
                                {formatClubNameWithSpot({
                                  name: row.club || row.team_name,
                                  movement: row.movement,
                                  qualifications: row.qualifications,
                                  spot_marker: row.spot_marker,
                                })}
                              </span>
                            </td>
                            {years.map((y) => {
                              const cell = (row.years || {})[y] || (row.years || {})[String(y)] || {}
                              const code = typeof cell === 'string' ? cell : cell.code || ''
                              const color =
                                (typeof cell === 'object' && (cell.division_color || cell.color)) ||
                                row.division_color ||
                                division.division_color
                              return (
                                <td
                                  key={y}
                                  className="whitespace-nowrap px-2 py-1.5 font-mono tracking-wide"
                                  style={standingsTintStyle(color)}
                                  title={code || undefined}
                                >
                                  {code || '·'}
                                </td>
                              )
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  )
                })}
              </div>
            ))}
          </section>
          )
        })}
      </div>
    )
  }

  if (!flatRows?.length) {
    return <p className="text-sm text-ink-muted">No club history rows for this season.</p>
  }

  const flatStructure = (() => {
    const byLeague = new Map()
    for (const row of flatRows) {
      const leagueKey = row.league_id ?? row.league ?? row.league_name ?? 'independent'
      if (!byLeague.has(leagueKey)) {
        byLeague.set(leagueKey, { subs: new Set(), divs: new Set() })
      }
      const bucket = byLeague.get(leagueKey)
      const subKey = row.subleague_id ?? row.subleague
      if (subKey) bucket.subs.add(subKey)
      const divKey = row.division_id ?? row.division ?? row.division_name
      if (divKey) bucket.divs.add(divKey)
    }
    return byLeague
  })()

  return (
    <div className="max-h-[min(70vh,28rem)] overflow-auto overscroll-contain">
      <table className="w-max min-w-full border-collapse text-left text-xs">
        <thead className="sticky top-0 z-[1] bg-paper">
          <tr className="border-b border-rule text-[11px] uppercase tracking-[0.14em] text-ink-faint">
            <th className="sticky left-0 bg-paper px-2 py-2">Club</th>
            <th className="whitespace-nowrap px-2 py-2">Division</th>
            {years.map((y) => (
              <th key={y} className="whitespace-nowrap px-2 py-2">
                {y}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {flatRows.map((row) => {
            const leagueKey = row.league_id ?? row.league ?? row.league_name ?? 'independent'
            const structure = flatStructure.get(leagueKey) || { subs: new Set(), divs: new Set() }
            const flatLabel = formatFullDivisionName({
              leagueName: row.league || row.league_name,
              subleagueName: row.subleague,
              divisionName: row.division || row.division_name,
              subleagueCount: Math.max(1, structure.subs.size),
              divisionCount: Math.max(1, structure.divs.size),
            })
            return (
            <tr key={row.team_id} className="border-b border-rule/70">
              <td
                className="px-2 py-1.5 font-medium"
                style={{ color: brandTextColor(entityFromLogos(row, row.club || row.team_name)) }}
              >
                {formatClubNameWithSpot({
                  name: row.club || row.team_name,
                  movement: row.movement,
                  qualifications: row.qualifications,
                  spot_marker: row.spot_marker,
                })}
              </td>
              <td className="px-2 py-1.5">
                <span
                  className="inline-flex items-center gap-2"
                  style={standingsTintStyle(row.division_color)}
                >
                  <span
                    className="inline-block h-2.5 w-2.5 rounded-sm"
                    style={{ backgroundColor: row.division_color || 'var(--rule)' }}
                    aria-hidden
                  />
                  {flatLabel}
                </span>
              </td>
              {years.map((y) => {
                const cell = (row.years || {})[String(y)] || {}
                const code = typeof cell === 'string' ? cell : cell.code || row[`y_${y}`] || ''
                const color = typeof cell === 'object' ? cell.division_color || cell.color : row.division_color
                return (
                  <td key={y} className="px-2 py-1.5 font-mono" style={standingsTintStyle(color)}>
                    {code}
                  </td>
                )
              })}
            </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function YearlyReport() {
  const { year } = useParams()
  const season = Number(year)
  const report = useJson(season ? `/api/yearly-report/${season}` : null, {
    enabled: Boolean(season),
    deps: [season],
  })

  if (report.loading && !report.data) {
    return <LoadingState label="Loading yearly report..." />
  }

  if (report.error) {
    return <ErrorState error={report.error} onRetry={report.reload} />
  }

  const data = report.data || {}
  const cover = data.cover || {}
  const leagues = data.leagues || data.league_chapters || []
  const tournaments = data.tournaments || data.tournament_chapters || []
  const storylines = data.storylines || []
  const rankings = data.rankings || {}
  const movers = rankings.growers_shrinkers || data.ranking_movers || []
  const nationsBlock = data.nations || {}
  const nationYears = nationsBlock.years || data.csv?.nation_years || []
  // SIM-423 UAT: show every nation (no winners-only / Bahamas cutoff); no per-nation briefs.
  const nationRows = nationsBlock.csv_rows || nationsBlock.rows || data.csv?.nations || []
  const clubsBlock = data.clubs || {}
  const clubYears = clubsBlock.years || data.csv?.club_years || []
  const clubSections = clubsBlock.sections || []
  const clubFlat = (clubsBlock.clubs || clubsBlock.csv_rows || data.csv?.clubs || []).slice(0, 60)
  const featuredLogos = cover.featured_logos || []

  return (
    <div className="yearly-report space-y-6">
      <div className="print:hidden">
        <PageHeader
          showBack
          backFallback="/history"
          eyebrow="Yearly report"
          title={cover.title || `Season ${season} Yearbook`}
          subtitle={cover.thesis || 'Template-filled season yearbook with CSV appendix.'}
          meta={[
            { label: 'Season', value: String(season), tone: 'accent' },
            { label: 'Leagues', value: String(leagues.length) },
            { label: 'Tournaments', value: String(tournaments.length) },
            { label: 'Storylines', value: String(storylines.length) },
          ]}
          actions={
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => window.print()}
                className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
              >
                Save as PDF
              </button>
              <button
                type="button"
                onClick={() =>
                  downloadCsv(`/api/yearly-report/${season}/csv/nations`, `yearly-report-${season}-nations.csv`)
                }
                className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
              >
                Nations CSV
              </button>
              <button
                type="button"
                onClick={() =>
                  downloadCsv(`/api/yearly-report/${season}/csv/clubs`, `yearly-report-${season}-clubs.csv`)
                }
                className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
              >
                Clubs CSV
              </button>
              <Link
                to="/calendar"
                className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
              >
                Offseason desk
              </Link>
              <Link
                to={`/history?season=${season}`}
                className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
              >
                History
              </Link>
            </div>
          }
        />
      </div>

      <article className="yearly-report-pages space-y-8 border-y-2 border-ink bg-paper-raised px-4 py-8 md:px-8">
        <header className="break-inside-avoid space-y-4 border-b-2 border-ink pb-6 text-center">
          <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">
            {cover.world_name || 'World'} — Season {season} Yearbook
          </p>
          {featuredLogos.length ? (
            <div className="flex flex-wrap items-center justify-center gap-4">
              {featuredLogos.map((item, index) => (
                <Mark
                  key={`${item.role}-${item.team_id || item.name || index}`}
                  source={item}
                  label={item.team_name || item.name}
                  size="md"
                />
              ))}
            </div>
          ) : null}
          <h1 className="font-display text-3xl font-bold text-ink md:text-4xl">{cover.title}</h1>
          {cover.thesis ? (
            <p className="mx-auto max-w-2xl font-display text-lg italic text-ink-muted">{cover.thesis}</p>
          ) : null}
          {cover.contents?.length ? (
            <p className="text-sm text-ink-faint">Contents: {cover.contents.join(' · ')}</p>
          ) : null}
        </header>

        <Panel title="Leagues" subtitle="Champion, denser chapter details, standings snapshot, playoff path.">
          {leagues.length ? (
            leagues.map((chapter) => (
              <section
                key={chapter.league_id}
                className="yearly-report-chapter break-inside-avoid space-y-2 border-b border-rule py-5"
              >
                <ChapterHeading
                  title={chapter.league_name || 'League'}
                  entity={chapter}
                  linkTo={chapter.almanac_path}
                  linkLabel="League almanac"
                />
                {chapter.champion ? (
                  <div className="flex flex-wrap items-center gap-2 text-sm text-ink">
                    <Mark source={chapter.champion} label={chapter.champion.team_name} />
                    <span className="font-semibold">Champion:</span>
                    <span>{chapter.champion.team_name}</span>
                    {chapter.champion.wins != null ? (
                      <span className="font-mono text-ink-muted">
                        ({chapter.champion.wins}-{chapter.champion.losses})
                      </span>
                    ) : null}
                  </div>
                ) : null}
                <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-ink">
                  {chapter.madlib || chapter.text}
                </pre>
                {(chapter.details || []).length ? (
                  <ul className="space-y-1 text-sm text-ink-muted">
                    {chapter.details.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                ) : null}
                <StandingsRows rows={chapter.standings_snapshot} />
              </section>
            ))
          ) : (
            <p className="text-sm text-ink-muted">No league chapters for this season.</p>
          )}
        </Panel>

        <Panel title="Tournaments & GAC" subtitle="Finals, podium with logos, and bracket note.">
          {tournaments.length ? (
            tournaments.map((chapter) => {
              const isGac = chapter.type === 'gac' || chapter.category === 'gac' || chapter.is_gac
              return (
                <section
                  key={chapter.tournament_id}
                  className="yearly-report-chapter break-inside-avoid space-y-2 border-b border-rule py-5"
                >
                  <ChapterHeading
                    title={isGac ? `${chapter.name || chapter.tournament_name} (GAC)` : chapter.name || chapter.tournament_name}
                    entity={chapter}
                    linkTo={chapter.almanac_path}
                    linkLabel="Edition almanac"
                  />
                  <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-ink">
                    {chapter.madlib || chapter.text}
                  </pre>
                  {chapter.bracket_note ? (
                    <p className="text-sm text-ink-muted">Bracket note: {chapter.bracket_note}</p>
                  ) : null}
                  <PodiumRows podium={chapter.podium} />
                </section>
              )
            })
          ) : (
            <p className="text-sm text-ink-muted">No tournament chapters for this season.</p>
          )}
        </Panel>

        <Panel
          title="Storylines"
          subtitle="Madlibs that fired this year (streak, title, dynasty, form, repeat, habit, collapse, breakout, BQ, movers)."
        >
          {storylines.length ? (
            <ul className="divide-y divide-rule border-y border-rule">
              {storylines.map((item, index) => (
                <li key={`${item.kind}-${index}`} className="flex items-start gap-3 py-3 text-sm leading-relaxed text-ink">
                  <Mark source={item} label={item.text} />
                  <div>
                    <span className="mr-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                      {item.kind || item.template}
                    </span>
                    {item.text}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-ink-muted">No storyline madlibs fired for this season.</p>
          )}
        </Panel>

        {movers.length ? (
          <Panel title="Ranking growers & shrinkers" subtitle="Largest BQ, standings, and win% moves — growers and shrinkers balanced.">
            <ul className="divide-y divide-rule border-y border-rule">
              {movers.map((item, index) => (
                <li
                  key={`${item.team_id || item.nation_id || item.name}-${index}`}
                  className="flex flex-wrap items-center justify-between gap-3 py-2 text-sm"
                >
                  <span className="inline-flex items-center gap-2 font-semibold text-ink">
                    <Mark source={item} label={item.name || item.team_name} />
                    {item.name || item.team_name}
                    <span className="text-[10px] font-semibold uppercase tracking-[0.16em] text-ink-faint">
                      {item.kind}
                    </span>
                  </span>
                  <span className="font-mono text-ink-muted">
                    {item.old ?? item.old_rank}→{item.new ?? item.new_rank}
                    {item.delta != null ? ` (Δ${Number(item.delta) > 0 ? '+' : ''}${item.delta})` : ''}
                    {item.win_pct_delta != null ? ` · win% Δ${Number(item.win_pct_delta) > 0 ? '+' : ''}${item.win_pct_delta}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          </Panel>
        ) : null}

        <Panel
          title="National summary"
          subtitle="All nations — logos and standings-colored year codes (scroll inside the panel)."
        >
          {nationRows.length ? (
            <div className="max-h-[min(70vh,36rem)] overflow-auto overscroll-contain rounded-sm border border-rule/70">
              <table className="w-max min-w-full border-collapse text-left text-sm">
                <thead className="sticky top-0 z-[1] bg-paper">
                  <tr className="border-b border-rule text-xs uppercase tracking-[0.14em] text-ink-faint">
                    <th className="sticky left-0 bg-paper px-2 py-2">Country</th>
                    <th className="whitespace-nowrap px-2 py-2">OLY Apps</th>
                    <th className="whitespace-nowrap px-2 py-2">OLY</th>
                    <th className="whitespace-nowrap px-2 py-2">WC Apps</th>
                    <th className="whitespace-nowrap px-2 py-2">WC</th>
                    <th className="whitespace-nowrap px-2 py-2">BQ</th>
                    {nationYears.map((y) => (
                      <th key={y} className="whitespace-nowrap px-2 py-2">
                        {y}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {nationRows.map((row) => (
                    <tr key={row.nation_id || row.country} className="border-b border-rule/70">
                      <td className="sticky left-0 bg-paper-raised px-2 py-2">
                        <span className="inline-flex items-center gap-2 font-medium text-ink">
                          <Mark source={row} label={row.country || row.name} size="sm" />
                          {row.country || row.name}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2">{row.olympics_apps}</td>
                      <td className="whitespace-nowrap px-2 py-2">{row.olympics_wins ?? row.olympics}</td>
                      <td className="whitespace-nowrap px-2 py-2">{row.world_cups_apps}</td>
                      <td className="whitespace-nowrap px-2 py-2">{row.world_cups_wins ?? row.world_cups}</td>
                      <td className="whitespace-nowrap px-2 py-2 font-mono">{row.bq}</td>
                      {nationYears.map((y) => {
                        const cell = (row.years || {})[y] || (row.years || {})[String(y)] || {}
                        const code =
                          (typeof cell === 'string' ? cell : cell.code) ||
                          (row.year_codes || {})[String(y)] ||
                          row[`y_${y}`] ||
                          ''
                        const color =
                          (typeof cell === 'object' && (cell.color || cell.division_color)) ||
                          row.color_primary
                        return (
                          <td
                            key={y}
                            className="whitespace-nowrap px-2 py-2 font-mono tracking-wide"
                            style={standingsTintStyle(color)}
                          >
                            {code || '·'}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-ink-muted">No national rows for this season.</p>
          )}
        </Panel>

        <Panel
          title="Club history codes"
          subtitle="Organized by league → subleague → division. Stacked year codes keep division colors."
        >
          <ClubHistoryGrid
            sections={clubSections}
            years={clubYears}
            flatRows={clubFlat}
            legend={clubsBlock.legend}
          />
          {!clubSections.length && (clubsBlock.csv_rows || []).length > clubFlat.length ? (
            <p className="mt-2 text-xs text-ink-muted print:hidden">
              Showing {clubFlat.length} of {(clubsBlock.csv_rows || []).length} clubs — download Clubs CSV for the
              full grid.
            </p>
          ) : null}
        </Panel>
      </article>
    </div>
  )
}

export default YearlyReport
