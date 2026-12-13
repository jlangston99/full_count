/*
 * FILE GUIDE — Calendar.jsx
 * What this is: The year list editor. Order is the sim clock.
 * What the user sees: Offseason, each cup, League, Playoffs, and GAC. The current row is highlighted.
 * API endpoints: GET /api/calendar/:season, PATCH /api/calendar/:season/order
 */
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useOutletContext } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import AbbreviationTips from '../components/AbbreviationTips.jsx'
import { HelpTip } from '../components/AuthoringKit.jsx'
import DataTable from '../components/DataTable.jsx'
import OffseasonDesk, { OffseasonSigningsPanel } from '../components/OffseasonDesk.jsx'
import PillBadge from '../components/PillBadge.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import { patchJson, useJson } from '../lib/api.js'
import {
  CALENDAR_EVENT_KINDS,
  CALENDAR_EVENT_STATUSES,
  calendarEventsEmptyText,
  emptyCalendarEventFilters,
  filterCalendarEvents,
  hasActiveCalendarEventFilters,
} from '../lib/calendarEventFilter.js'
import {
  calendarPositionOptions,
  calendarSlotValue,
  orderAfterCalendarSlot,
} from '../lib/calendarPosition.js'
import { formatSimWhen } from '../lib/format.js'
import { CALENDAR_TIPS } from '../lib/gameplayFieldTips.js'
import { useSeasonSelection } from '../lib/season.js'

const filterControlClassName =
  'border border-rule bg-paper-raised px-2 py-1.5 text-sm text-ink outline-none focus:border-ink'

/**
 * Season calendar of named events. Position dropdown changes what the sim runs next.
 */
function Calendar() {
  const navigate = useNavigate()
  const { season, setSeason, availableYears, seasonState } = useSeasonSelection()
  const outlet = useOutletContext() || {}
  const calendar = useJson(season ? `/api/calendar/${season}` : null, { enabled: Boolean(season), deps: [season] })
  const [movingId, setMovingId] = useState(null)
  const [moveError, setMoveError] = useState(null)
  const [confirmSummary, setConfirmSummary] = useState(null)
  const [filters, setFilters] = useState(emptyCalendarEventFilters)

  const rows = calendar.data || []
  const filteredRows = useMemo(() => filterCalendarEvents(rows, filters), [rows, filters])
  const emptyText = calendarEventsEmptyText(rows, filters)
  const filtersActive = hasActiveCalendarEventFilters(filters)
  const currentKey = useMemo(() => {
    if (Number(seasonState.data?.season) !== Number(season)) {
      return null
    }
    return seasonState.data?.current_schedule_id ?? rows.find((row) => row.current)?.id ?? null
  }, [season, seasonState.data, rows])

  useEffect(() => {
    setFilters(emptyCalendarEventFilters())
    setMoveError(null)
  }, [season])

  async function placeRow(event, row) {
    event.stopPropagation()
    event.preventDefault()
    const insertValue = event.target.value
    if (insertValue === calendarSlotValue(rows, row.id)) {
      return
    }
    setMoveError(null)
    setMovingId(row.id)
    try {
      await patchJson(`/api/calendar/${season}/order`, {
        order: orderAfterCalendarSlot(rows, row.id, insertValue),
      })
      await Promise.all([calendar.reload(), seasonState.reload()])
    } catch (error) {
      setMoveError(error?.message || 'Could not reorder the year.')
    } finally {
      setMovingId(null)
    }
  }

  if ((seasonState.loading || calendar.loading) && !calendar.data) {
    return <LoadingState label="Loading season calendar..." />
  }

  if (seasonState.error || calendar.error) {
    return (
      <ErrorState
        error={seasonState.error || calendar.error}
        onRetry={() => [calendar, seasonState].forEach((query) => query.reload())}
      />
    )
  }

  const activeName = seasonState.data?.active_event_name
  const currentSimWhen =
    Number(seasonState.data?.season) === Number(season) ? formatSimWhen(seasonState.data, season) : null
  const offseasonPending = Boolean(
    Number(seasonState.data?.season) === Number(season) && seasonState.data?.offseason_pending,
  )

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="League Calendar"
        title={`Season ${season}`}
        subtitle={
          <span className="inline-flex flex-wrap items-center gap-1.5">
            <span>
              {activeName && Number(seasonState.data?.season) === Number(season)
                ? `Now: ${activeName}`
                : 'Events in play order.'}
            </span>
            <HelpTip content={CALENDAR_TIPS.current} label="About the current event" />
          </span>
        }
        meta={[{ label: 'Season', value: String(season), tone: 'accent' }]}
        actions={<SeasonFilter season={season} years={availableYears} onChange={setSeason} />}
      />

      {offseasonPending ? (
        <OffseasonDesk
          season={season}
          simBusy={Boolean(outlet.simBusy)}
          interactiveAdvance={outlet.interactiveAdvance}
          activeJob={outlet.activeJob}
          onConfirmed={(payload) => {
            setConfirmSummary(payload || null)
            calendar.reload()
            seasonState.reload()
          }}
        />
      ) : null}

      {!offseasonPending && confirmSummary ? (
        <Panel
          title="Offseason signings"
          subtitle="Who signed where after confirm, with the top deciding factor when available."
        >
          <OffseasonSigningsPanel
            season={season}
            mode="confirmed"
            signingDetails={confirmSummary?.free_agency?.signing_details}
          />
          {confirmSummary?.timing_ms?.total != null ? (
            <p className="mt-3 text-xs text-ink-muted">
              Confirm finished in {Math.round(Number(confirmSummary.timing_ms.total) / 1000)}s.
            </p>
          ) : null}
        </Panel>
      ) : null}

      <Panel title="Season events" subtitle="Pick a slot to change what the sim runs next. The highlighted row is current.">
        <AbbreviationTips
          className="mb-3"
          items={[
            { label: 'Position', tip: CALENDAR_TIPS.position },
            { label: 'Current', tip: CALENDAR_TIPS.current },
          ]}
        />
        {moveError ? <p className="mb-3 text-sm text-danger">{moveError}</p> : null}
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <label className="min-w-[14rem] flex-1">
            <span className="mb-1 block text-xs uppercase tracking-[0.14em] text-ink-muted">Search</span>
            <input
              type="search"
              value={filters.query}
              onChange={(event) => setFilters((current) => ({ ...current, query: event.target.value }))}
              placeholder="Filter by name, detail, or type"
              aria-label="Search season events"
              className={`w-full ${filterControlClassName}`}
            />
          </label>
          <label>
            <span className="mb-1 block text-xs uppercase tracking-[0.14em] text-ink-muted">Status</span>
            <select
              value={filters.status}
              onChange={(event) => setFilters((current) => ({ ...current, status: event.target.value }))}
              aria-label="Filter by status"
              className={filterControlClassName}
            >
              <option value="">All statuses</option>
              {CALENDAR_EVENT_STATUSES.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="mb-1 block text-xs uppercase tracking-[0.14em] text-ink-muted">Type</span>
            <select
              value={filters.kind}
              onChange={(event) => setFilters((current) => ({ ...current, kind: event.target.value }))}
              aria-label="Filter by event type"
              className={filterControlClassName}
            >
              <option value="">All types</option>
              {CALENDAR_EVENT_KINDS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          {filtersActive ? (
            <button
              type="button"
              onClick={() => setFilters(emptyCalendarEventFilters())}
              className="border border-rule bg-paper px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-ink transition hover:border-rule-strong"
            >
              Clear filters
            </button>
          ) : null}
        </div>
        <DataTable
          rows={filteredRows}
          emptyText={emptyText}
          getRowKey={(row, index) => row.id ?? index}
          onRowClick={(row) => navigate(row.href)}
          rowClassName={(row) => (row.id === currentKey ? 'bg-emerald-900/20' : '')}
          columns={[
            {
              key: 'order',
              header: 'Position',
              title: CALENDAR_TIPS.position,
              tip: CALENDAR_TIPS.position,
              render: (row) => (
                <select
                  aria-label={`Calendar position for ${row.name}`}
                  disabled={movingId != null}
                  value={calendarSlotValue(rows, row.id)}
                  onClick={(event) => event.stopPropagation()}
                  onMouseDown={(event) => event.stopPropagation()}
                  onChange={(event) => placeRow(event, row)}
                  className="max-w-[22rem] border border-rule bg-paper-raised px-2 py-1 text-xs text-ink outline-none disabled:opacity-30"
                >
                  {calendarPositionOptions(rows, { excludeId: row.id }).map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              ),
            },
            {
              key: 'name',
              header: 'Event',
              render: (row) => (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-ink">{row.name}</span>
                  {row.detail ? <span className="text-xs text-ink-muted">{row.detail}</span> : null}
                  {row.id === currentKey ? (
                    <span className="inline-flex items-center gap-1 text-xs text-emerald-300">
                      Current
                      <HelpTip content={CALENDAR_TIPS.current} label="About the current event" />
                    </span>
                  ) : null}
                </div>
              ),
            },
            { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
            {
              key: 'current',
              header: 'Current',
              title: CALENDAR_TIPS.current,
              tip: CALENDAR_TIPS.current,
              render: (row) => (
                <div className="text-xs text-ink-faint">
                  {row.id === currentKey ? (
                    <span className="font-semibold text-emerald-300">
                      {row.name}
                      {currentSimWhen && currentSimWhen !== '-' ? ` · ${currentSimWhen}` : ''}
                    </span>
                  ) : (
                    '—'
                  )}
                </div>
              ),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Calendar
