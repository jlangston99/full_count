/*
 * FILE GUIDE — Ballpark.jsx
 * What this is: Stadium dossier — park factors, fence distances, tenant history.
 * What the user sees: How the park affects scoring and which clubs called it home.
 * API endpoints: GET /api/parks/:id
 */
import { Link, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import EntityLink from '../components/EntityLink.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'

const FACTOR_ROWS = [
  { key: 'hr', label: 'HR' },
  { key: 'double', label: '2B' },
  { key: 'triple', label: '3B' },
  { key: 'single', label: '1B' },
  { key: 'contact', label: 'Contact' },
]

const FENCE_ROWS = [
  { key: 'lf_pole', label: 'LF pole' },
  { key: 'lf', label: 'LF' },
  { key: 'lcf_gap', label: 'LCF gap' },
  { key: 'cf', label: 'CF' },
  { key: 'rcf_gap', label: 'RCF gap' },
  { key: 'rf', label: 'RF' },
  { key: 'rf_pole', label: 'RF pole' },
]

function factorTone(value) {
  if (value == null) return 'text-slate-300'
  if (value > 100) return 'text-emerald-300'
  if (value < 100) return 'text-rose-300'
  return 'text-slate-200'
}

function FactorCell({ value }) {
  return <span className={`tabular-nums font-semibold ${factorTone(value)}`}>{value ?? '—'}</span>
}

function Ballpark() {
  const { parkId } = useParams()
  const park = useJson(`/api/parks/${parkId}`, { deps: [parkId] })

  if (park.loading && !park.data) {
    return <LoadingState label="Loading ballpark..." />
  }

  if (park.error) {
    return <ErrorState error={park.error} onRetry={() => park.reload()} />
  }

  if (!park.data) {
    return <EmptyState title="Park missing" description="The requested ballpark could not be found." />
  }

  const factors = park.data.park_factors || {}
  const fences = park.data.fence_distances_ft || {}
  const tenants = park.data.tenants || []
  const currentTenants = tenants.filter((row) => row.is_current)
  const pastTenants = tenants.filter((row) => !row.is_current)

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Ballpark"
        title={park.data.name}
        subtitle={`${park.data.city}, ${park.data.country} — park factors and dimensions that shape home scoring.`}
        actions={
          <>
            <Link
              to="/parks"
              className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted transition hover:border-rule-strong hover:text-ink"
            >
              All parks
            </Link>
            <EditButton to={`/parks/${parkId}/edit`} />
          </>
        }
        meta={[
          { label: 'City', value: park.data.city, tone: 'accent' },
          { label: 'Country', value: park.data.country },
          {
            label: 'Altitude',
            value: `${Number(park.data.altitude_ft || 0).toLocaleString()} ft · ${park.data.altitude_factor ?? 100}`,
            tone: 'accent',
          },
          {
            label: 'Capacity',
            value: park.data.capacity ? Number(park.data.capacity).toLocaleString() : '—',
          },
          {
            label: 'Tenants',
            value: String(currentTenants.length || tenants.length || 0),
          },
        ]}
      />

      <div className="flex items-center gap-4">
        {park.data.logo_path ? (
          <LogoBadge
            entity={{ name: park.data.name, logo_path: park.data.logo_path }}
            logoPath={park.data.logo_path}
            size="lg"
          />
        ) : null}
        <p className="text-sm text-slate-400">
          Altitude factor {park.data.altitude_factor ?? 100} is what the engine applies on top of the table
          (100 = sea level). Capacity is atmosphere only.
        </p>
      </div>

      <Panel title="How factors work" subtitle="Documented scoring modifiers used by the sim.">
        <p className="max-w-3xl text-sm leading-relaxed text-slate-300">{park.data.factor_docs}</p>
      </Panel>

      <Panel title="Park factors" subtitle="100 = league average. Above 100 favors hitters.">
        <div className="overflow-x-auto">
          <table className="min-w-full text-left text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-xs uppercase tracking-[0.18em] text-slate-500">
                <th className="py-2 pr-4 font-semibold">Stat</th>
                <th className="py-2 pr-4 font-semibold">Overall</th>
                <th className="py-2 pr-4 font-semibold">LHB</th>
                <th className="py-2 font-semibold">RHB</th>
              </tr>
            </thead>
            <tbody>
              {FACTOR_ROWS.map((row) => (
                <tr key={row.key} className="border-b border-slate-900/80">
                  <td className="py-2.5 pr-4 font-medium text-slate-200">{row.label}</td>
                  <td className="py-2.5 pr-4">
                    <FactorCell value={factors[row.key]} />
                  </td>
                  <td className="py-2.5 pr-4">
                    <FactorCell value={factors[`${row.key}_lhb`]} />
                  </td>
                  <td className="py-2.5">
                    <FactorCell value={factors[`${row.key}_rhb`]} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel
        title="Fence distances"
        subtitle="Left to right like the field (LF Pole → RF Pole). Distances in feet."
      >
        <div className="flex w-full gap-1 overflow-x-auto">
          {FENCE_ROWS.map((row) => (
            <div
              key={row.key}
              className="min-w-0 flex-1 basis-0 rounded-lg border border-slate-800/80 bg-slate-950/50 px-1.5 py-2 text-center"
            >
              <p className="truncate text-[9px] font-semibold uppercase tracking-[0.1em] text-slate-500">
                {row.label}
              </p>
              <p className="mt-1 text-sm font-semibold tabular-nums text-white sm:text-base">
                {fences[row.key] ?? '—'}′
              </p>
            </div>
          ))}
        </div>
      </Panel>

      <Panel
        title="Current tenants"
        subtitle="Clubs bound to this park for home games."
      >
        {currentTenants.length ? (
          <ul className="space-y-3">
            {currentTenants.map((tenant) => (
              <li key={`${tenant.team_id}-${tenant.start_season}`} className="flex items-center justify-between gap-3">
                <TeamMark team={tenant} size="sm" showName link brandLabel={false} />
                <span className="text-xs uppercase tracking-[0.16em] text-slate-400">{tenant.tenure}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-400">No current club tenant.</p>
        )}
      </Panel>

      <Panel title="Historical tenants" subtitle="Prior franchises — preserved after relocation.">
        <DataTable
          rows={pastTenants}
          emptyText="No prior tenants recorded yet."
          columns={[
            {
              key: 'team',
              header: 'Team',
              render: (row) => (
                <EntityLink type="team" id={row.team_id} isNational={row.is_national}>
                  {row.display_name || row.team_name}
                </EntityLink>
              ),
            },
            { key: 'abbreviation', header: 'Abbr' },
            { key: 'tenure', header: 'Tenure' },
          ]}
        />
      </Panel>

      <p className="text-xs text-slate-500">
        Looking for a club? Open any{' '}
        <Link to="/teams" className="text-cyan-200 hover:text-cyan-100">
          team page
        </Link>{' '}
        and follow its home park link.
      </p>
    </div>
  )
}

export default Ballpark
