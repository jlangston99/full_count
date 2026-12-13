/*
 * FILE GUIDE — OffseasonDesk.jsx
 * What this is: Offseason work list + movement report. Confirm only after the user ticks every item.
 * What the user sees: Checkboxes with links, then promo/rel and BQ, then Confirm.
 * API endpoints: GET /api/sim/offseason-report, POST /api/sim/offseason-confirm
 * Confirm starts a simulation job; Calendar polls that job for the current step.
 */
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, Panel } from './AppSection.jsx'
import { ActionButton, HelpTip } from './AuthoringKit.jsx'
import { CALENDAR_TIPS } from '../lib/gameplayFieldTips.js'
import { getJson, postJson, refreshAfterSim, useApiAction, useJson } from '../lib/api.js'
import {
  formatConfirmJobProgress,
  formatSimElapsed,
  isOffseasonConfirmJob,
  jobElapsedMs,
} from '../lib/simBusyStatus.js'
import {
  OFFSEASON_CHECKLIST_ITEMS,
  offseasonChecklistComplete,
  readOffseasonChecklist,
  writeOffseasonChecklist,
} from '../lib/offseasonChecklist.js'
import {
  EMPTY_SIGNINGS_NOTE,
  PRE_CONFIRM_SIGNINGS_NOTE,
  formatSigningSummaryLine,
  signingsLedgerHref,
} from '../lib/signingWhy.js'
import OffseasonDivisionAssign from './OffseasonDivisionAssign.jsx'

/**
 * Reusable offseason signing list (pre-confirm note or post-confirm details).
 */
export function OffseasonSigningsPanel({
  season,
  signingDetails,
  mode = 'preconfirm',
  title = 'Free-agent signings',
}) {
  const details = Array.isArray(signingDetails) ? signingDetails : null
  const isConfirmed = mode === 'confirmed'
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">{title}</p>
      {!isConfirmed ? (
        <p className="text-sm text-ink-muted">{PRE_CONFIRM_SIGNINGS_NOTE}</p>
      ) : details == null || details.length === 0 ? (
        <p className="text-sm text-ink-muted">{EMPTY_SIGNINGS_NOTE}</p>
      ) : (
        <ul className="space-y-1 text-sm text-ink">
          {details.map((row, index) => (
            <li key={row.transaction_id ?? `${row.player_id}-${index}`}>
              {formatSigningSummaryLine(row, { showMutedNoHighlight: true })}
            </li>
          ))}
        </ul>
      )}
      {isConfirmed ? (
        <Link
          to={signingsLedgerHref(season)}
          className="inline-block text-sm font-semibold text-link hover:text-link-hover"
        >
          Open signing ledger →
        </Link>
      ) : null}
    </div>
  )
}

function MoveList({ title, rows, empty, renderRow }) {
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">{title}</p>
      {rows.length ? (
        <ul className="space-y-1 text-sm text-ink">
          {rows.map((row, index) => (
            <li key={`${title}-${index}`}>{renderRow(row)}</li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-ink-muted">{empty}</p>
      )}
    </div>
  )
}

function MovementReport({ report }) {
  const promotions = report?.promotions || []
  const relegations = report?.relegations || []
  const bqUp = report?.bq_promotions || []
  const bqDown = report?.bq_relegations || []
  const bqGroups = report?.bq_groups || []
  const teamsMoved = promotions.length + relegations.length
  const bqMoved = bqUp.length + bqDown.length
  const spreadLabel = report?.bq_spread_label

  function bqLine(row, reasonKey) {
    const from = row.from_label ?? row.from
    const to = row.to_label ?? row.to
    const match = (row.reasons || []).find((item) => item.key === reasonKey)
    const detail = match?.detail
    return detail ? `${row.name} — BQ ${from} → ${to}. ${detail}` : `${row.name} — BQ ${from} → ${to}`
  }

  return (
    <div className="space-y-4">
      {teamsMoved === 0 ? (
        <p className="border border-rule bg-paper-deep px-3 py-2 text-sm font-medium text-ink">
          No teams moved this offseason.
        </p>
      ) : null}
      {bqMoved === 0 ? (
        <p className="border border-rule bg-paper-deep px-3 py-2 text-sm font-medium text-ink">
          No baseball-quality promotions or relegations.
        </p>
      ) : null}
      <MoveList
        title="Team promotions"
        rows={promotions}
        empty="No teams promoted."
        renderRow={(row) =>
          `${row.team} — ${row.from_league || row.from_league_id} → ${row.to_league || row.to_league_id}`
        }
      />
      <MoveList
        title="Team relegations"
        rows={relegations}
        empty="No teams relegated."
        renderRow={(row) =>
          `${row.team} — ${row.from_league || row.from_league_id} → ${row.to_league || row.to_league_id}`
        }
      />
      {spreadLabel ? (
        <p className="text-sm text-ink-muted">
          BQ growth: <span className="font-medium text-ink">{spreadLabel}</span>
        </p>
      ) : null}
      {bqGroups.length ? (
        bqGroups.map((group) => (
          <MoveList
            key={group.reason}
            title={group.label}
            rows={group.rows || []}
            empty="None."
            renderRow={(row) => bqLine(row, group.reason)}
          />
        ))
      ) : (
        <MoveList
          title="Nation BQ promotions"
          rows={bqUp}
          empty="No baseball-quality promotions."
          renderRow={(row) => bqLine(row)}
        />
      )}
      <MoveList
        title="Nation BQ relegations"
        rows={bqDown}
        empty="No baseball-quality relegations."
        renderRow={(row) => `${row.name} — BQ ${row.from} → ${row.to}`}
      />
    </div>
  )
}

/**
 * Offseason sign-off on Calendar. Nothing is applied until every item is checked and Confirm is clicked.
 */
async function waitForConfirmJob(jobId) {
  for (;;) {
    const payload = await getJson(`/api/sim/jobs/${jobId}`)
    const job = payload?.job
    if (job && ['completed', 'failed', 'cancelled'].includes(job.status)) {
      return job
    }
    await new Promise((resolve) => {
      window.setTimeout(resolve, 400)
    })
  }
}

export default function OffseasonDesk({
  season,
  onConfirmed,
  simBusy = false,
  interactiveAdvance = null,
  activeJob = null,
}) {
  const reportQuery = useJson('/api/sim/offseason-report')
  const [checkedIds, setCheckedIds] = useState(() => readOffseasonChecklist(season))
  const [divisionDrafts, setDivisionDrafts] = useState({})
  const [followedJob, setFollowedJob] = useState(null)
  const [jobError, setJobError] = useState(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const unassignedRows = reportQuery.data?.unassigned_divisions || []
  const confirmAction = useApiAction((body) => postJson('/api/sim/offseason-confirm', body))
  const divisionPicksComplete = useMemo(() => {
    if (!unassignedRows.length) {
      return true
    }
    return unassignedRows.every((row) => {
      const value = Number(divisionDrafts[row.team_id])
      return Number.isFinite(value) && value > 0
    })
  }, [unassignedRows, divisionDrafts])
  const ready = offseasonChecklistComplete(checkedIds) && divisionPicksComplete
  const checkedSet = useMemo(() => new Set(checkedIds), [checkedIds])
  const confirmJob = isOffseasonConfirmJob(activeJob)
    ? activeJob
    : isOffseasonConfirmJob(followedJob)
      ? followedJob
      : null
  const confirmJobRunning = Boolean(
    confirmJob && (confirmJob.status === 'queued' || confirmJob.status === 'running'),
  )
  const serverConfirmBusy = Boolean(
    interactiveAdvance?.busy && String(interactiveAdvance.label || '').toLowerCase() === 'offseason-confirm',
  )
  const confirmBusy = Boolean(confirmAction.loading || serverConfirmBusy || confirmJobRunning)
  const confirmElapsed = confirmJobRunning
    ? formatSimElapsed(jobElapsedMs(confirmJob, nowMs))
    : formatSimElapsed(interactiveAdvance?.elapsed_ms)
  const confirmStep = confirmJobRunning
    ? confirmJob.progress_message || 'Confirm offseason'
    : serverConfirmBusy
      ? 'Confirm offseason'
      : null

  useEffect(() => {
    setCheckedIds(readOffseasonChecklist(season))
  }, [season])

  useEffect(() => {
    if (!confirmBusy) {
      return undefined
    }
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [confirmBusy])

  useEffect(() => {
    if (isOffseasonConfirmJob(activeJob)) {
      setFollowedJob(activeJob)
    }
  }, [activeJob])

  function toggleItem(id) {
    setCheckedIds((current) => {
      const next = current.includes(id) ? current.filter((value) => value !== id) : [...current, id]
      writeOffseasonChecklist(season, next)
      return next
    })
  }

  function handleDivisionDraft(teamId, value) {
    setDivisionDrafts((current) => ({ ...current, [teamId]: value }))
  }

  async function handleConfirm() {
    if (!ready || confirmBusy || simBusy) {
      return
    }
    const division_assignments = unassignedRows
      .map((row) => ({
        team_id: row.team_id,
        division_id: Number(divisionDrafts[row.team_id]),
      }))
      .filter((row) => Number.isFinite(row.division_id) && row.division_id > 0)
    setJobError(null)
    try {
      const payload = await confirmAction.execute({
        division_assignments,
      })
      if (payload?.async && payload?.job?.id) {
        setFollowedJob(payload.job)
        const finished = await waitForConfirmJob(payload.job.id)
        setFollowedJob(finished)
        if (finished.status !== 'completed') {
          setJobError(finished.error_message || 'Offseason confirm failed. The season was not advanced.')
          refreshAfterSim()
          return
        }
        writeOffseasonChecklist(season, [])
        setDivisionDrafts({})
        refreshAfterSim()
        onConfirmed?.(finished.result_payload || payload)
        return
      }
      writeOffseasonChecklist(season, [])
      setDivisionDrafts({})
      refreshAfterSim()
      onConfirmed?.(payload)
    } catch (error) {
      if (!confirmAction.error) {
        setJobError(error?.message || 'Offseason confirm failed. The season was not advanced.')
      }
    }
  }

  const priorSeason = season != null ? Number(season) - 1 : null

  return (
    <Panel
      title="Offseason checklist"
      subtitle="Tick each item when you are done. Confirm applies promotions, relegations, BQ, and player development, then leaves offseason."
    >
      {priorSeason ? (
        <div className="mb-4 border border-rule bg-paper-deep px-3 py-3 text-sm text-ink">
          <p className="font-medium">Season {priorSeason} yearly report</p>
          <p className="mt-1 text-ink-muted">
            Open the PDF-style yearbook (leagues, tournaments, storylines, CSV appendix), then continue the checklist.
          </p>
          <Link
            to={`/yearly-report/${priorSeason}?from=offseason`}
            className="mt-2 inline-block font-semibold text-link hover:text-link-hover"
          >
            Open yearly report →
          </Link>
        </div>
      ) : null}
      <ul className="space-y-2">
        {OFFSEASON_CHECKLIST_ITEMS.map((item) => (
          <li key={item.id} className="flex items-start gap-3 border border-rule bg-paper-deep px-3 py-2">
            <input
              id={`offseason-${item.id}`}
              type="checkbox"
              checked={checkedSet.has(item.id)}
              onChange={() => toggleItem(item.id)}
              className="mt-1 h-4 w-4"
            />
            <label htmlFor={`offseason-${item.id}`} className="min-w-0 flex-1 text-sm text-ink">
              <span className="font-medium">{item.label}</span>
              {item.to ? (
                <>
                  {' '}
                  <Link to={item.to} className="font-semibold text-link hover:text-link-hover">
                    Open
                  </Link>
                </>
              ) : item.anchor ? (
                <span className="block text-xs text-ink-muted">
                  Use the panel below on this page — picks apply with Confirm.
                </span>
              ) : (
                <span className="block text-xs text-ink-muted">
                  Year list is on this page. Berths and structure live on each tournament.
                </span>
              )}
            </label>
          </li>
        ))}
      </ul>

      <div id="offseason-assign-divisions" className="mt-6 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">
          Assign divisions
        </p>
        <OffseasonDivisionAssign
          rows={unassignedRows}
          drafts={divisionDrafts}
          onDraftChange={handleDivisionDraft}
        />
      </div>

      <div className="mt-6 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">Movement report</p>
        {reportQuery.error ? (
          <ErrorState error={reportQuery.error} onRetry={reportQuery.reload} />
        ) : reportQuery.loading && !reportQuery.data ? (
          <LoadingState label="Loading movement report..." />
        ) : (
          <MovementReport report={reportQuery.data} />
        )}
      </div>

      <div className="mt-6">
        <OffseasonSigningsPanel season={season} mode="preconfirm" />
      </div>

      <p className="mt-4 text-xs text-ink-muted">
        Confirm applies these changes and then runs player development (aging, retirements, and roster fill).
        Review the retirement class afterward under Transactions → Retirement.
      </p>
      {confirmAction.error ? (
        <p className="mt-2 text-sm text-danger">{confirmAction.error.message}</p>
      ) : null}
      {jobError ? <p className="mt-2 text-sm text-danger">{jobError}</p> : null}
      <div className="mt-4">
        <div className="inline-flex items-center gap-1.5">
          <ActionButton type="button" tone="accent" disabled={!ready || confirmBusy || simBusy} onClick={handleConfirm}>
            {confirmBusy
              ? formatConfirmJobProgress(confirmJob, nowMs) ||
                (confirmElapsed ? `Applying… ${confirmElapsed}` : 'Applying…')
              : 'Confirm offseason'}
          </ActionButton>
          <HelpTip
            content={CALENDAR_TIPS.confirm}
            label={confirmBusy ? 'About applying offseason changes' : 'About Confirm offseason'}
          />
        </div>
        {confirmBusy ? (
          <p className="mt-2 text-sm text-ink">
            {confirmStep || 'Confirm'} is running
            {confirmElapsed ? ` · ${confirmElapsed}` : ''}. Leave this page open; a second click does not start a new Confirm.
          </p>
        ) : null}
        {!offseasonChecklistComplete(checkedIds) ? (
          <p className="mt-2 text-xs text-ink-muted">Check every item above before confirming.</p>
        ) : null}
        {offseasonChecklistComplete(checkedIds) && !divisionPicksComplete ? (
          <p className="mt-2 text-xs text-ink-muted">
            Assign every listed club a division before confirming — pending movers need a home now.
          </p>
        ) : null}
      </div>
    </Panel>
  )
}
