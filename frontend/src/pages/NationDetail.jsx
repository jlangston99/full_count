/*
 * FILE GUIDE — NationDetail.jsx
 * What this is: Nation almanac / country résumé page (SIM-260).
 * What the user sees: Elo + legacy, career intl W-L, year-by-year line with
 *   tournament almanac links, trophy case, notable players, Elo chart.
 * API endpoints: GET /api/nations/:id/profile, /history, /elo-history, /by-team/:teamId
 */
import { useEffect } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import CityText from '../components/CityText.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import EloHistoryChart from '../components/EloHistoryChart.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import { StatusBanner } from '../components/AuthoringKit.jsx'
import { useJson } from '../lib/api.js'
import {
  formatRecord,
  formatWinPct,
  getBrandPanelStyle,
  resolveAssetUrl,
} from '../lib/format.js'
import { listLogoVariantSlots } from '../lib/logoUsage.js'

function StatBox({ label, box, help }) {
  const display = box?.display ?? box?.count ?? '—'
  const sub = box?.count === 0 && box?.best_finish ? box.best_finish.display : help
  return (
    <div className="min-w-0 border border-rule bg-paper-deep p-4">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">{label}</p>
      <p className="mt-2 text-2xl font-semibold text-ink">{display}</p>
      {sub ? <p className="mt-1 text-xs text-ink-muted">{sub}</p> : null}
    </div>
  )
}

function NationDetail() {
  const { nationId } = useParams()
  const navigate = useNavigate()
  const profile = useJson(`/api/nations/${nationId}/profile`, { deps: [nationId] })
  const eloHistory = useJson(`/api/nations/${nationId}/elo-history`, { deps: [nationId] })
  const byTeam = useJson(`/api/nations/by-team/${nationId}`, {
    enabled: Boolean(profile.error) && !profile.loading,
    deps: [nationId, profile.error, profile.loading],
  })

  useEffect(() => {
    // Compat: old bookmarks used /nations/:teamId for the national team shell.
    if (byTeam.data?.id && String(byTeam.data.id) !== String(nationId)) {
      navigate(`/nations/${byTeam.data.id}`, { replace: true })
    }
  }, [byTeam.data, nationId, navigate])

  if (profile.loading && !profile.data) {
    return <LoadingState label="Loading nation almanac..." />
  }

  if (profile.error && !byTeam.loading && !byTeam.data) {
    return (
      <ErrorState
        error={profile.error}
        onRetry={() => profile.reload()}
      />
    )
  }

  if (!profile.data?.header || !profile.data?.stat_boxes) {
    if (byTeam.loading) {
      return <LoadingState label="Resolving nation..." />
    }
    return <EmptyState title="Nation missing" description="The requested nation could not be found." />
  }

  const header = profile.data.header
  const boxes = profile.data.stat_boxes
  const ratings = profile.data.ratings || {}
  const eloSummary = eloHistory.data?.summary || {}
  const teamHref = header.team_id ? `/teams/${header.team_id}` : null

  return (
    <div className="space-y-6">
      {header.logo_missing ? (
        <StatusBanner
          tone="warning"
          title="Logo missing"
          message={`No logo files found for ${header.name} under static/logos/nations/.`}
        />
      ) : null}

      <PageHeader
        showBack
        backFallback="/nations"
        eyebrow="Nation Almanac"
        title={header.name}
        subtitle={`${header.league_region || header.region || 'International'} — Elo, résumé, and year-by-year national-team history.`}
        meta={[
          { label: 'Abbr', value: header.abbreviation || '—', tone: 'accent' },
          {
            label: 'Elo',
            value: ratings.elo_rating != null ? String(Math.round(ratings.elo_rating)) : '—',
          },
          {
            label: 'Elo Rank',
            value: ratings.elo_rank ? `#${ratings.elo_rank}` : '—',
          },
          {
            label: 'Legacy',
            value: ratings.legacy_points != null ? String(ratings.legacy_points) : '—',
          },
          {
            label: 'Record',
            value: formatRecord(boxes.career_record?.wins, boxes.career_record?.losses),
          },
        ]}
        actions={
          <div className="flex flex-wrap gap-2">
            <EditButton to={`/nations/${nationId}/edit`} />
            {teamHref ? (
              <Link
                to={teamHref}
                className="inline-flex w-fit border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
              >
                National team roster
              </Link>
            ) : null}
            <Link
              to={`/players/amateurs?nation_id=${nationId}`}
              className="inline-flex w-fit border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
            >
              Amateur pool
            </Link>
            <Link
              to="/nations"
              className="inline-flex w-fit border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
            >
              National Rankings
            </Link>
          </div>
        }
      />

      <div className="border border-rule bg-paper-raised p-5" style={getBrandPanelStyle(header)}>
        <div className="flex flex-col gap-5 lg:flex-row lg:items-start">
          <div className="flex flex-wrap items-center gap-3">
            {listLogoVariantSlots(header).map((slot) => (
              <LogoBadge
                key={slot.key}
                entity={header}
                size={slot.size}
                shape={slot.shape}
                logoPath={slot.path}
              />
            ))}
          </div>
          <div className="min-w-0 flex-1 space-y-4">
            <CityText as="p" className="text-sm">
              {[header.continent, header.region, header.league_region].filter(Boolean).join(' · ') || '—'}
            </CityText>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <StatBox
                label="Current Elo"
                box={boxes.elo || { display: ratings.elo_rating != null ? String(Math.round(ratings.elo_rating)) : '—' }}
                help={ratings.elo_rank ? `Global rank #${ratings.elo_rank}` : undefined}
              />
              <StatBox
                label="Legacy points"
                box={boxes.legacy_points || { display: String(ratings.legacy_points ?? 0) }}
                help={ratings.legacy_rank ? `Legacy rank #${ratings.legacy_rank}` : undefined}
              />
              <StatBox
                label="Current W-L"
                box={{
                  display: formatRecord(boxes.current_record?.wins, boxes.current_record?.losses),
                }}
                help={`${formatWinPct(boxes.current_record?.win_pct)} this season`}
              />
              <StatBox
                label="Career W-L"
                box={{
                  display: formatRecord(boxes.career_record?.wins, boxes.career_record?.losses),
                }}
                help={`${formatWinPct(boxes.career_record?.win_pct)} · ${boxes.career_record?.seasons ?? 0} seasons`}
              />
              <StatBox label="Last championship" box={boxes.last_championship || { display: '—' }} />
              <StatBox label="World Cup" box={boxes.world_cup_titles} />
              <StatBox label="WBC" box={boxes.wbc_titles} />
              <StatBox label="Regional cups" box={boxes.regional_cups} />
              <StatBox label="Intl titles" box={boxes.international_titles} />
              <StatBox
                label="Tournaments entered"
                box={{ display: String(boxes.tournaments_entered ?? 0) }}
              />
            </div>
          </div>
        </div>
      </div>

      <Panel
        title="Year-by-year"
        subtitle="National-team international W-L and notable tournament finishes — open edition almanacs from here."
      >
        <DataTable
          rows={profile.data.season_history || []}
          emptyText="No international seasons logged yet."
          sortable
          defaultSort={{ key: 'season', direction: 'desc' }}
          columns={[
            { key: 'season', header: 'Season' },
            { key: 'wins', header: 'W' },
            { key: 'losses', header: 'L' },
            {
              key: 'win_pct',
              header: 'Pct',
              render: (row) => formatWinPct(row.win_pct),
            },
            {
              key: 'notable_result',
              header: 'Notable result',
              sortable: false,
              render: (row) => {
                const notable = row.notable_result
                if (!notable) return '—'
                const label = `${notable.name || 'Tournament'}: ${notable.placement || '—'}`
                if (notable.tournament_id) {
                  return (
                    <Link
                      to={`/tournaments/${notable.tournament_id}`}
                      className="font-semibold text-link hover:text-link-hover"
                    >
                      {label}
                    </Link>
                  )
                }
                return label
              },
            },
            {
              key: 'almanac_path',
              header: 'Almanac',
              sortable: false,
              render: (row) =>
                row.almanac_path ? (
                  <Link to={row.almanac_path} className="font-semibold text-link hover:text-link-hover">
                    Edition almanac
                  </Link>
                ) : (
                  '—'
                ),
            },
          ]}
        />
      </Panel>

      {profile.data.tournament_history?.length ? (
        <Panel title="Tournament history" subtitle="All international placements for this nation.">
          <DataTable
            rows={profile.data.tournament_history}
            emptyText="No tournament history."
            sortable
            defaultSort={{ key: 'season', direction: 'desc' }}
            columns={[
              { key: 'season', header: 'Season' },
              {
                key: 'tournament_name',
                header: 'Event',
                render: (row) =>
                  row.tournament_id ? (
                    <Link
                      to={`/tournaments/${row.tournament_id}`}
                      className="font-semibold text-link hover:text-link-hover"
                    >
                      {row.tournament_name}
                    </Link>
                  ) : (
                    row.tournament_name
                  ),
              },
              { key: 'placement', header: 'Result' },
              {
                key: 'category',
                header: 'Type',
                render: (row) => row.category?.replace(/_/g, ' ') || '—',
              },
              {
                key: 'almanac_path',
                header: 'Almanac',
                sortable: false,
                render: (row) =>
                  row.almanac_path ? (
                    <Link to={row.almanac_path} className="font-semibold text-link hover:text-link-hover">
                      Open
                    </Link>
                  ) : (
                    '—'
                  ),
              },
            ]}
          />
        </Panel>
      ) : null}

      {profile.data.trophy_case?.length ? (
        <Panel title="Trophy case" subtitle="World Cup, WBC, and regional championships.">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {profile.data.trophy_case.map((trophy) => (
              <div
                key={`${trophy.season}-${trophy.tournament_id ?? trophy.category}`}
                className="flex min-h-64 flex-col items-center border border-warning/30 bg-warning-soft p-4 text-center"
              >
                <img
                  src={resolveAssetUrl(trophy.image_path)}
                  alt=""
                  className="h-36 w-full object-contain drop-shadow-[0_10px_18px_rgba(251,191,36,0.18)]"
                />
                <p className="mt-3 text-xs font-semibold uppercase tracking-[0.2em] text-warning">
                  {trophy.season}
                </p>
                <p className="mt-2 font-semibold text-ink">
                  {trophy.tournament_id ? (
                    <Link
                      to={`/tournaments/${trophy.tournament_id}`}
                      className="text-ink hover:text-link-hover"
                    >
                      {trophy.name}
                    </Link>
                  ) : (
                    trophy.name
                  )}
                </p>
                <p className="mt-1 text-xs text-warning">{trophy.category?.replace(/_/g, ' ')}</p>
              </div>
            ))}
          </div>
        </Panel>
      ) : null}

      <Panel
        title="Notable players"
        subtitle="Top national-team contributors by career international appearances."
      >
        <DataTable
          rows={profile.data.notable_players || []}
          emptyText="No national-team appearance logs yet."
          columns={[
            {
              key: 'name',
              header: 'Player',
              render: (row) =>
                row.player_id ? (
                  <Link
                    to={`/players/${row.player_id}`}
                    className="font-semibold text-link hover:text-link-hover"
                  >
                    {row.name}
                  </Link>
                ) : (
                  row.name
                ),
            },
            { key: 'appearances', header: 'Appearances' },
            { key: 'tournaments', header: 'Tournaments' },
            {
              key: 'birthplace',
              header: 'Birthplace',
              render: (row) => row.birthplace || '—',
            },
          ]}
        />
      </Panel>

      <Panel
        title="International Elo"
        subtitle="Rating after international games; rank snapshots after each calendar phase."
      >
        <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <StatBox
            label="Current Elo"
            box={{
              display:
                eloSummary.current_rating != null
                  ? String(Math.round(eloSummary.current_rating))
                  : ratings.elo_rating != null
                    ? String(Math.round(ratings.elo_rating))
                    : '—',
            }}
          />
          <StatBox
            label="Current Rank"
            box={{
              display:
                eloSummary.current_rank
                  ? `#${eloSummary.current_rank}`
                  : ratings.elo_rank
                    ? `#${ratings.elo_rank}`
                    : '—',
            }}
          />
          <StatBox
            label="Peak Elo"
            box={{
              display: eloSummary.max_rating != null ? String(Math.round(eloSummary.max_rating)) : '—',
            }}
          />
          <StatBox
            label="Best Rank"
            box={{
              display: eloSummary.best_rank ? `#${eloSummary.best_rank}` : '—',
            }}
          />
        </div>
        <EloHistoryChart history={eloHistory.data} />
      </Panel>
    </div>
  )
}

export default NationDetail
