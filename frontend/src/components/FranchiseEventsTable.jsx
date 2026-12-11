/*
 * FILE GUIDE — FranchiseEventsTable.jsx
 * What this is: Shared columns for commissioner Recent franchise events and team timeline.
 * What the user sees: Type label + blurb, franchise mark, and stacked detail lines.
 * API endpoints: uses serialized franchise event rows (summary, team, detail_lines).
 */
import LeagueMark from './LeagueMark.jsx'
import PillBadge from './PillBadge.jsx'
import TeamMark from './TeamMark.jsx'

const TYPE_TONES = {
  expansion: 'success',
  relocation: 'accent',
  realignment: 'default',
}

/**
 * Type, Franchise, and Detail columns for a franchise-event DataTable.
 */
export function franchiseEventTableColumns({ includeFranchise = true } = {}) {
  const columns = [
    { key: 'effective_season', header: 'Season', cellClassName: 'whitespace-nowrap tabular-nums' },
    {
      key: 'event_type',
      header: 'Type',
      sortAccessor: (row) => row.event_type_label || row.event_type,
      render: (row) => (
        <div className="min-w-[10rem]">
          <PillBadge
            value={row.event_type_label || row.event_type}
            tone={TYPE_TONES[row.event_type] || 'default'}
          />
          {row.event_type_blurb ? (
            <p className="mt-1.5 text-xs leading-snug text-ink-muted">{row.event_type_blurb}</p>
          ) : null}
        </div>
      ),
    },
  ]
  if (includeFranchise) {
    columns.push({
      key: 'team',
      header: 'Franchise',
      sortAccessor: (row) =>
        row.team?.display_name || [row.team?.name, row.team?.nick_name].filter(Boolean).join(' ') || row.team_id,
      render: (row) => {
        if (!row.team && !row.team_id) {
          return '—'
        }
        return (
          <div className="min-w-[12rem]">
            <TeamMark team={row.team || { id: row.team_id }} size="sm" showName link />
            <p className="mt-1 text-[11px] text-ink-faint">
              #{row.team_id}
              {row.team?.abbreviation ? ` · ${row.team.abbreviation}` : ''}
              {row.team?.city ? ` · ${row.team.city}` : ''}
            </p>
          </div>
        )
      },
    })
  }
  columns.push({
    key: 'summary',
    header: 'Detail',
    sortAccessor: (row) => row.summary || '',
    render: (row) => {
      const lines = Array.isArray(row.detail_lines) ? row.detail_lines.filter(Boolean) : []
      return (
        <div className="min-w-[16rem] max-w-xl">
          {row.league ? (
            <div className="mb-1.5">
              <LeagueMark league={row.league} size="xs" showName link />
            </div>
          ) : null}
          <p className="font-medium leading-snug text-ink">{row.summary || '—'}</p>
          {lines.map((line) => (
            <p key={line} className="mt-0.5 text-xs leading-snug text-ink-muted">
              {line}
            </p>
          ))}
        </div>
      )
    },
  })
  return columns
}
