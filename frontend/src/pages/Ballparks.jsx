/*
 * FILE GUIDE — Ballparks.jsx
 * What this is: Directory of all ballparks in the federation.
 * What the user sees: Searchable park list with name, city, country, and detail links.
 * API endpoints: GET /api/parks
 */
import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { LIST_CITY_COLUMN, LIST_COUNTRY_COLUMN } from '../lib/listColumns.jsx'
import { useJson } from '../lib/api.js'

/**
 * Ballpark directory page — index for commissioner browsing and authoring entry.
 */
function Ballparks() {
  const parks = useJson('/api/parks?limit=200')

  if (parks.loading && !parks.data) {
    return <LoadingState label="Loading ballparks..." />
  }

  if (parks.error) {
    return <ErrorState error={parks.error} onRetry={parks.reload} />
  }

  const rows = parks.data || []

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Ballpark Directory"
        title="Ballparks"
        subtitle="Browse every stadium — park factors, fence dimensions, and tenant history on each detail page."
        meta={[{ label: 'Parks', value: String(rows.length), tone: 'accent' }]}
      />

      <Panel title="All ballparks" subtitle="Sorted by country, city, and name.">
        <DataTable
          rows={rows}
          emptyText="No ballparks found."
          columns={[
            {
              key: 'name',
              header: 'Ballpark',
              render: (row) => (
                <EntityLink type="park" id={row.id}>
                  {row.name}
                </EntityLink>
              ),
            },
            LIST_CITY_COLUMN,
            LIST_COUNTRY_COLUMN,
            {
              key: 'altitude_ft',
              header: 'Altitude',
              render: (row) => `${Number(row.altitude_ft || 0).toLocaleString()} ft`,
            },
            {
              key: 'capacity',
              header: 'Capacity',
              render: (row) => (row.capacity ? Number(row.capacity).toLocaleString() : '—'),
            },
            {
              key: 'actions',
              header: '',
              render: (row) => <EditButton to={`/parks/${row.id}/edit`} compact />,
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Ballparks
