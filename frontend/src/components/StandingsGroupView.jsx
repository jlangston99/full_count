/*
 * FILE GUIDE — StandingsGroupView.jsx
 * What this is: Renders grouped standings tables with headers per group.
 * What the user sees: Multiple standings tables split by division or league.
 * API endpoints: None
 */
// --- Section: Imports ---
import { useMemo } from 'react'

import DataTable from './DataTable.jsx'
import { Panel, PanelColumns } from './AppSection.jsx'
import CollapsibleSection from './CollapsibleSection.jsx'
import PillBadge from './PillBadge.jsx'
import { SpotMarkerLegend } from './AdvancementMarkers.jsx'
import TiebreakerNotes from './TiebreakerNotes.jsx'
import {
  buildQualifierColumnDefs,
  getQualifierZones,
  groupStandingsRows,
  qualifierTone,
  resolveSpotMarker,
  teamQualifiesForZone,
  STANDINGS_TABLE_TEXT_CLASS,
} from '../lib/standings.js'
import {
  buildLeagueRankPrizes,
  explainStandingsTiebreakers,
} from '../lib/standingsTiebreakers.js'
import { formatRecord, getBrandRowStyle } from '../lib/format.js'
import { STANDINGS_ABBR_TIPS, STANDINGS_TIPS } from '../lib/gameplayFieldTips.js'
import AbbreviationTips from './AbbreviationTips.jsx'

const STANDINGS_DIVISION_RECORD_COLUMN = {
  key: 'division_record',
  header: 'DIV',
  title: STANDINGS_TIPS.divisionRecord,
  tip: STANDINGS_TIPS.divisionRecord,
  sortAccessor: (row) => {
    const wins = row.division_record?.wins || 0
    const losses = row.division_record?.losses || 0
    return wins / Math.max(wins + losses, 1)
  },
  render: (row) =>
    row.division_record
      ? formatRecord(row.division_record.wins, row.division_record.losses)
      : '—',
}

/**
 * React component: Qualifier Zone Cell.
 */
function QualifierZoneCell({ active }) {
  return (
    <span
      className={`inline-flex min-w-[4.5rem] justify-center rounded-full border px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] ${
        active
          ? 'border-success/30 bg-success-soft text-success'
          : 'border-rule bg-paper-deep text-ink-faint'
      }`}
    >
      {active ? 'In' : '—'}
    </span>
  )
}

/**
 * React component: Qualifier Legend.
 */
function QualifierLegend({ zones = [] }) {
  if (!zones.length) {
    return null
  }

  return (
    <div className="flex flex-wrap gap-2">
      {zones.map((zone) => (
        <PillBadge
          key={zone.rule_id}
          label={`${zone.start}-${zone.end}`}
          value={zone.label}
          tone={qualifierTone(zone.category)}
        />
      ))}
    </div>
  )
}

/**
 * Resolve Columns.
 */
function resolveColumns(columns, { groupMode, rows }) {
  const resolvedColumns = rows.some((row) => row.division_record) &&
      !columns.some((column) => column.key === 'division_record')
    ? [...columns, STANDINGS_DIVISION_RECORD_COLUMN]
    : columns

  if (groupMode !== 'qualifiers') {
    return resolvedColumns
  }

  const rankColumn = {
    key: 'standing',
    header: '#',
    render: (row) => row.division_record_standing || row.division_standing || row.standing || '—',
  }
  const qualifierColumns = buildQualifierColumnDefs(getQualifierZones(rows)).map((column) => ({
    ...column,
    render: (row) => <QualifierZoneCell active={teamQualifiesForZone(row, column.zone)} />,
  }))
  return [rankColumn, ...resolvedColumns, ...qualifierColumns]
}

function tableRankField(groupMode, rows = []) {
  if (groupMode === 'league') {
    return 'standing'
  }
  return rows.some((row) => row.division_record_standing != null)
    ? 'division_record_standing'
    : 'division_standing'
}

function explainGroupTiebreakers(groupRows, groupMode) {
  const rankField = tableRankField(groupMode, groupRows)
  const rankPrizes = buildLeagueRankPrizes(groupRows, rankField)
  const noteRows = groupRows.map((row) => ({
    ...row,
    standing: row[rankField] || row.standing,
  }))
  return explainStandingsTiebreakers(noteRows, undefined, { rankPrizes })
}

/**
 * React component: Standings Group View.
 */
function StandingsGroupView({
  rows = [],
  groupMode = 'division',
  scopedToLeague = false,
  columns,
  groupOptions = {},
  emptyText = 'No standings data available.',
  sortable = false,
  filterable = false,
  filterPlaceholder = 'Filter rows...',
  defaultSort,
  wrapInPanels = true,
}) {
  const { hasWildcard = false, hasQualifiers = false } = groupOptions
  const groups = useMemo(
    () => groupStandingsRows(rows, groupMode, { scopedToLeague, hasWildcard, hasQualifiers }),
    [rows, groupMode, scopedToLeague, hasWildcard, hasQualifiers],
  )
  const resolvedColumns = useMemo(
    () => resolveColumns(columns, { groupMode, rows }),
    [columns, groupMode, rows],
  )
  const qualifierZones = useMemo(
    () => (groupMode === 'qualifiers' ? getQualifierZones(rows) : []),
    [groupMode, rows],
  )
  const showSpotLegend = useMemo(
    () => rows.some((row) => Boolean(resolveSpotMarker(row))),
    [rows],
  )

  const abbreviationItems = STANDINGS_ABBR_TIPS.filter((item) =>
    resolvedColumns.some((column) => column.header === item.label),
  )

  if (!groups.length) {
    const empty = (
      <>
        <AbbreviationTips items={abbreviationItems} className="mb-2" />
        <DataTable rows={[]} columns={resolvedColumns} emptyText={emptyText} />
      </>
    )
    return wrapInPanels ? <Panel title="Standings">{empty}</Panel> : empty
  }

  const tableProps = {
    columns: resolvedColumns,
    emptyText,
    sortable,
    filterable,
    filterPlaceholder,
    defaultSort,
    getRowStyle: (row) => getBrandRowStyle(row),
    tableClassName: STANDINGS_TABLE_TEXT_CLASS,
    maxVisibleRows: 16,
  }

  if (groups.length === 1 && groups[0].key === null) {
    const content = (
      <div className="w-full space-y-3">
        {qualifierZones.length ? <QualifierLegend zones={qualifierZones} /> : null}
        {showSpotLegend ? <SpotMarkerLegend rows={rows} /> : null}
        <AbbreviationTips items={abbreviationItems} />
        <DataTable rows={groups[0].rows} {...tableProps} />
        <TiebreakerNotes notes={explainGroupTiebreakers(groups[0].rows, groupMode)} />
      </div>
    )
    return wrapInPanels ? <Panel title="Standings">{content}</Panel> : content
  }

  return (
    <PanelColumns className="w-full" gridClassName="gap-5 xl:grid-cols-2" columnClassName="space-y-5">
      {groups.map(({ key, rows: groupRows }) => {
        const content = (
          <div className="w-full space-y-3">
            {qualifierZones.length ? <QualifierLegend zones={qualifierZones} /> : null}
            {showSpotLegend ? <SpotMarkerLegend rows={rows} /> : null}
            <AbbreviationTips items={abbreviationItems} />
            <DataTable rows={groupRows} {...tableProps} />
            <TiebreakerNotes notes={explainGroupTiebreakers(groupRows, groupMode)} />
          </div>
        )
        if (!wrapInPanels) {
          return (
            <CollapsibleSection
              key={key}
              title={key}
              subtitle={`${groupRows.length} clubs`}
              collapsedLabel={`${groupRows.length} clubs ▾`}
              className="min-w-0 border border-rule bg-paper-raised p-4"
              bodyClassName="space-y-3"
            >
              {content}
            </CollapsibleSection>
          )
        }
        return (
          <Panel key={key} title={key} subtitle={`${groupRows.length} clubs`} className="min-w-0 w-full">
            {content}
          </Panel>
        )
      })}
    </PanelColumns>
  )
}

export default StandingsGroupView
