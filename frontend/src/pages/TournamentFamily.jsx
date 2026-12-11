/*
 * FILE GUIDE — TournamentFamily.jsx
 * What this is: Collection hub for a tournament family.
 * What the user sees: The Big XII Tables ladder, host, and who moves where.
 * API endpoints: GET /api/tournaments/families/:familyKey
 */
import { Link, Navigate, useLocation, useParams, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import CollapsibleSection from '../components/CollapsibleSection.jsx'
import DataTable from '../components/DataTable.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import PillBadge from '../components/PillBadge.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'
import { nextSeasonSearchParams } from '../lib/season.js'
import { BIG_XII_FAMILY_PATH_KEY, WBL_FAMILY_KEY } from '../lib/tournamentAuthoring.js'

function hostLine(host) {
  if (!host) return 'Host not set'
  const park = host.host_ballpark_name || 'Host ballpark'
  const city = host.host_ballpark_city
  const country = host.host_ballpark_country
  const place = [city, country].filter(Boolean).join(', ')
  return place ? `${park}, ${place}` : park
}

function MovementNationList({ title, rows, empty }) {
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">
        {title}
        {rows.length ? ` · ${rows.length}` : ''}
      </p>
      {rows.length ? (
        <ul className="space-y-1.5">
          {rows.map((row, index) => (
            <li
              key={`${title}-${row.nation_id || row.team_id || row.name || index}`}
              className="flex flex-wrap items-center gap-2 text-sm text-ink"
            >
              {row.is_summary ? (
                <span className="text-ink-muted">{row.display_name || row.name}</span>
              ) : (
                <>
                  <TeamMark team={row} size="xs" showName link={Boolean(row.id || row.team_id)} />
                  {row.from_conference && row.to_conference ? (
                    <span className="text-ink-muted">
                      {row.from_conference}
                      {row.from_conference === row.to_conference ? '' : ` → ${row.to_conference}`}
                    </span>
                  ) : null}
                </>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-ink-muted">{empty}</p>
      )}
    </div>
  )
}

function tierBandStatusLabel(status) {
  if (status === 'ready') return 'Ready'
  if (status === 'projected') return 'Projected'
  if (status === 'empty') return 'Empty'
  return 'Pending'
}

function TierMovementAccordion({ tiers }) {
  if (!tiers.length) {
    return <p className="text-sm text-ink-muted">No table bands for this season yet.</p>
  }
  return (
    <div className="space-y-3">
      {tiers.map((tier) => {
        const title = tier.abbreviation
          ? `${tier.abbreviation} · ${tier.name || `Tables ${tier.tier}`}`
          : tier.name || `Tables ${tier.tier}`
        const counts = [
          tier.promote_count ? `Up ${tier.promote_count}` : null,
          tier.stay_count ? `Stay ${tier.stay_count}` : null,
          tier.relegate_count ? `Down ${tier.relegate_count}` : null,
        ].filter(Boolean)
        return (
          <CollapsibleSection
            key={tier.tier || tier.tournament_id || title}
            title={title}
            subtitle={counts.length ? counts.join(' · ') : tierBandStatusLabel(tier.status)}
            defaultExpanded={false}
            followExpandAll
            headingLevel="h4"
            className="border border-rule bg-paper-deep px-3 py-3"
            bodyClassName="mt-3 space-y-4 border-t border-rule pt-3"
            action={
              <PillBadge
                value={tierBandStatusLabel(tier.status)}
                tone={
                  tier.status === 'ready'
                    ? 'success'
                    : tier.status === 'projected'
                      ? 'warning'
                      : 'default'
                }
              />
            }
          >
            <div className="grid gap-4 md:grid-cols-3">
              <MovementNationList title="Going up" rows={tier.promote || []} empty="—" />
              <MovementNationList title="Staying" rows={tier.stay || []} empty="—" />
              <MovementNationList title="Going down" rows={tier.relegate || []} empty="—" />
            </div>
          </CollapsibleSection>
        )
      })}
    </div>
  )
}

/**
 * Prefer API by_tier; otherwise rebuild from per-table movement_bands
 * so the summary stays visible all year after tables finish (SIM-448).
 */
function tiersFromReportOrEvents(report, events) {
  const fromReport = report?.by_tier || []
  if (fromReport.length) return fromReport
  return [...(events || [])]
    .filter((row) => Number(row.tier) >= 1)
    .sort((left, right) => Number(left.tier) - Number(right.tier))
    .map((row) => {
      const bands = row.movement_bands || {}
      return {
        tier: row.tier,
        name: row.name,
        abbreviation: row.abbreviation,
        status: bands.status || 'pending',
        tournament_id: row.id,
        promote: bands.promote || [],
        stay: bands.stay || [],
        relegate: bands.relegate || [],
        promote_count: bands.promote_count || (bands.promote || []).length,
        stay_count: bands.stay_count || (bands.stay || []).length,
        relegate_count: bands.relegate_count || (bands.relegate || []).length,
      }
    })
}

function MovementReportPanel({ report, rulesBlurb, events = [] }) {
  const status = report?.state || report?.status || 'pending'
  const byTier = tiersFromReportOrEvents(report, events)
  const hasTierLists = byTier.some(
    (tier) =>
      (tier.promote || []).length + (tier.stay || []).length + (tier.relegate || []).length > 0,
  )
  const statusLabel =
    status === 'applied' || status === 'ready'
      ? 'Applied'
      : status === 'projected'
        ? 'Projected'
        : status === 'empty'
          ? 'No movements'
          : 'Pending'

  return (
    <Panel
      title="Promo / releg summary"
      subtitle="Per table — stays up all year. Expand a tier for who is going up, staying, and going down."
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <PillBadge
            value={statusLabel}
            tone={
              status === 'applied' || status === 'ready'
                ? 'success'
                : status === 'projected'
                  ? 'warning'
                  : 'default'
            }
          />
        </div>
        <p className="text-sm text-ink-muted">{rulesBlurb}</p>
        {report?.message ? (
          <p className="border border-rule bg-paper-deep px-3 py-2 text-sm font-medium text-ink">
            {report.message}
          </p>
        ) : null}
        {status === 'pending' && !hasTierLists ? (
          <p className="text-sm text-ink-muted">Finish bands fill after tables are played.</p>
        ) : (
          <TierMovementAccordion tiers={byTier} />
        )}
      </div>
    </Panel>
  )
}

/**
 * Ladder page for one family. Big XII Tables public path is ``bigxii``.
 */
function TournamentFamily() {
  const { familyKey } = useParams()
  const location = useLocation()
  const [searchParams, setSearchParams] = useSearchParams()
  const legacyWbl = (familyKey || '').toLowerCase() === WBL_FAMILY_KEY
  const apiKey = legacyWbl ? BIG_XII_FAMILY_PATH_KEY : familyKey
  // SIM-465: honor ?season= so calendar/sidebar links do not fall through to empty next-year shells.
  const rawSeason = searchParams.get('season')
  const parsedSeason = rawSeason != null && rawSeason !== '' ? Number(rawSeason) : null
  const season =
    parsedSeason != null && !Number.isNaN(parsedSeason) ? parsedSeason : null
  const path = apiKey
    ? `/api/tournaments/families/${encodeURIComponent(apiKey)}${season ? `?season=${season}` : ''}`
    : null
  const hub = useJson(path, { deps: [apiKey, season], enabled: !legacyWbl })

  if (legacyWbl) {
    return (
      <Navigate
        to={`/tournaments/family/${BIG_XII_FAMILY_PATH_KEY}${location.search}${location.hash}`}
        replace
      />
    )
  }

  if (hub.loading && !hub.data) {
    return <LoadingState label="Loading the ladder..." />
  }
  if (hub.error) {
    return <ErrorState error={hub.error} onRetry={hub.reload} />
  }

  const data = hub.data || {}
  const events = data.events || []
  const years = data.seasons || []
  const selectedSeason = season || data.season
  const isBigXii =
    (familyKey || '').toLowerCase() === BIG_XII_FAMILY_PATH_KEY ||
    data.storage_family_key === WBL_FAMILY_KEY ||
    data.family_key === BIG_XII_FAMILY_PATH_KEY

  function setSeason(year) {
    // Keep ?season= even for the hub default year — clearing it would re-resolve
    // the API default and can jump away from an empty upcoming shell the user picked.
    setSearchParams(nextSeasonSearchParams(searchParams, year, null), { replace: true })
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="National Teams"
        title={data.name || 'Tournament family'}
        subtitle={data.display_name || 'Tables in this ladder.'}
        meta={[
          { label: 'Events', value: String(events.length), tone: 'accent' },
          { label: 'Status', value: data.status || 'upcoming' },
          ...(data.champion
            ? [
                {
                  label: 'Champion',
                  value: data.champion.team_name,
                  ...(data.champion.team_id
                    ? {
                        to: `/teams/${data.champion.team_id}`,
                        title: `Open ${data.champion.team_name}`,
                      }
                    : {}),
                },
              ]
            : []),
          { label: 'Host', value: hostLine(data.host) },
          { label: 'GAC berth', value: data.gac_berth ? 'Yes' : 'None' },
        ]}
        actions={
          years.length > 1 ? (
            <SeasonFilter
              season={selectedSeason}
              years={years}
              onChange={(year) => setSeason(year)}
            />
          ) : null
        }
      />

      {isBigXii ? (
        <MovementReportPanel
          report={data.movement_report}
          events={events}
          rulesBlurb="In each 12-team table, places 1–4 promote (on Tables I the top four stay; nothing is above it), places 5–8 stay, and places 9–12 relegate. Tables XIII sends its four group winners to Tables XII. The four Tables XII dropouts join the other 108 nations in next year's XIII. These events do not award a GAC berth."
        />
      ) : (
        <Panel title="Movement" subtitle="Ladder movement rules for this family.">
          <p className="text-sm text-ink-muted">No promo/releg summary for this family.</p>
        </Panel>
      )}

      <Panel title="Tables" subtitle="Open a table for its standings and games." collapsible={false}>
        <DataTable
          rows={events}
          emptyText="This ladder is not in the world yet. It is created when the season is repaired, before the year leaves the offseason."
          columns={[
            {
              key: 'tier',
              header: 'Tier',
              sortAccessor: (row) => row.tier || 0,
              render: (row) => String(row.tier || ''),
            },
            {
              key: 'name',
              header: 'Table',
              render: (row) => (
                <Link
                  to={`/tournaments/${row.id}`}
                  className="flex min-w-0 items-center gap-2.5 font-semibold text-link hover:text-link-hover"
                >
                  <LogoBadge entity={row} size="xs" shape="rounded-lg" />
                  <span>{row.name}</span>
                </Link>
              ),
            },
            {
              key: 'nations',
              header: 'Nations',
              sortAccessor: (row) => row.nations?.length || 0,
              render: (row) => (
                <div className="flex max-w-3xl flex-wrap gap-1">
                  {(row.nations || []).map((nation) => (
                    <TeamMark
                      key={nation.team_id || nation.nation_id || nation.name}
                      team={nation}
                      size="xs"
                      logoOnly
                      link={Boolean(nation.id)}
                    />
                  ))}
                </div>
              ),
            },
            {
              key: 'field_size',
              header: 'Field',
              render: (row) => String(row.field_size || ''),
            },
            {
              key: 'status',
              header: 'Status',
              render: (row) => <PillBadge value={row.status} />,
            },
            {
              key: 'promote',
              header: 'Up',
              sortAccessor: (row) =>
                row.movement_bands?.promote_count || row.movement?.promote || '',
              render: (row) => {
                const marks = row.movement_bands?.promote || []
                if (!marks.length) return row.movement?.promote || ''
                return (
                  <div className="flex max-w-xs flex-wrap gap-1">
                    {marks.map((nation) => (
                      <TeamMark
                        key={nation.team_id || nation.nation_id || nation.name}
                        team={nation}
                        size="xs"
                        logoOnly
                        link={Boolean(nation.id || nation.team_id)}
                      />
                    ))}
                  </div>
                )
              },
            },
            {
              key: 'stay',
              header: 'Stay',
              sortAccessor: (row) => row.movement_bands?.stay_count || row.movement?.stay || '',
              render: (row) => {
                const marks = row.movement_bands?.stay || []
                const count = Number(row.movement_bands?.stay_count || 0)
                if (count > 12 && marks.length > 12) {
                  return <span className="text-sm text-ink-muted">{count} nations</span>
                }
                if (!marks.length) return row.movement?.stay || ''
                return (
                  <div className="flex max-w-xs flex-wrap gap-1">
                    {marks.slice(0, 12).map((nation) => (
                      <TeamMark
                        key={nation.team_id || nation.nation_id || nation.name}
                        team={nation}
                        size="xs"
                        logoOnly
                        link={Boolean(nation.id || nation.team_id)}
                      />
                    ))}
                  </div>
                )
              },
            },
            {
              key: 'relegate',
              header: 'Down',
              sortAccessor: (row) =>
                row.movement_bands?.relegate_count || row.movement?.relegate || '',
              render: (row) => {
                const marks = row.movement_bands?.relegate || []
                if (!marks.length) return row.movement?.relegate || ''
                return (
                  <div className="flex max-w-xs flex-wrap gap-1">
                    {marks.map((nation) => (
                      <TeamMark
                        key={nation.team_id || nation.nation_id || nation.name}
                        team={nation}
                        size="xs"
                        logoOnly
                        link={Boolean(nation.id || nation.team_id)}
                      />
                    ))}
                  </div>
                )
              },
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default TournamentFamily
