import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  formatConfirmJobProgress,
  formatSimElapsed,
  formatSimInProgressMessage,
  hydrateSimBusyFromActivePayload,
  interactiveAdvanceLabel,
  isOffseasonConfirmJob,
  isServerSimBusy,
  jobElapsedMs,
} from './simBusyStatus.js'

describe('isServerSimBusy', () => {
  it('reads sim_busy and interactive/job fallbacks', () => {
    assert.equal(isServerSimBusy(null), false)
    assert.equal(isServerSimBusy({ sim_busy: true }), true)
    assert.equal(isServerSimBusy({ interactive: { busy: true } }), true)
    assert.equal(isServerSimBusy({ job: { status: 'running' } }), true)
    assert.equal(isServerSimBusy({ job: { status: 'queued' } }), true)
    assert.equal(isServerSimBusy({ job: { status: 'completed' }, interactive: { busy: false } }), false)
  })
})

describe('hydrateSimBusyFromActivePayload', () => {
  it('keeps busy banner state after a client remount (same server payload)', () => {
    const payload = {
      sim_busy: true,
      interactive: { busy: true, label: 'next-event', elapsed_ms: 8_000 },
      job: null,
    }
    const firstMount = hydrateSimBusyFromActivePayload(payload)
    const afterRefresh = hydrateSimBusyFromActivePayload(payload)
    assert.equal(firstMount.serverBusy, true)
    assert.equal(afterRefresh.serverBusy, true)
    assert.equal(afterRefresh.message, 'Next event in progress · 8s')
    assert.equal(afterRefresh.interactiveAdvance?.busy, true)
    assert.equal(afterRefresh.activeJob, null)
  })

  it('re-hydrates busy after save/reload remount without React flags', () => {
    // Simulates: client lost in-memory flags (refresh or save→reload), server lock still held.
    const afterSaveReload = hydrateSimBusyFromActivePayload({
      sim_busy: true,
      interactive: { busy: true, label: 'next-event', started_at: '2026-11-15T12:00:00+00:00', elapsed_ms: 45_000 },
      job: null,
    })
    assert.equal(afterSaveReload.serverBusy, true)
    assert.equal(afterSaveReload.interactiveAdvance?.busy, true)
    assert.equal(afterSaveReload.message, 'Next event in progress · 45s')
    assert.equal(isServerSimBusy({ sim_busy: true, interactive: { busy: true } }), true)
  })

  it('hydrates running bulk jobs and clears idle payloads', () => {
    const busy = hydrateSimBusyFromActivePayload({
      sim_busy: true,
      interactive: { busy: false },
      job: { id: 9, status: 'running', progress_message: 'Day 3', progress_current: 3, progress_total: 10 },
    })
    assert.equal(busy.serverBusy, true)
    assert.equal(busy.message, 'Bulk sim in progress: Day 3 (3/10)')
    assert.equal(busy.activeJob?.id, 9)

    const idle = hydrateSimBusyFromActivePayload({
      sim_busy: false,
      interactive: { busy: false },
      job: { id: 9, status: 'completed' },
    })
    assert.equal(idle.serverBusy, false)
    assert.equal(idle.message, null)
    assert.equal(idle.activeJob, null)
    assert.equal(idle.interactiveAdvance, null)
  })
})

describe('formatSimElapsed', () => {
  it('formats seconds, minutes, and hours', () => {
    assert.equal(formatSimElapsed(null), null)
    assert.equal(formatSimElapsed(-1), null)
    assert.equal(formatSimElapsed(4500), '4s')
    assert.equal(formatSimElapsed(65_000), '1m 05s')
    assert.equal(formatSimElapsed(3_661_000), '1h 01m')
  })
})

describe('formatSimInProgressMessage', () => {
  it('prefers bulk job text, then interactive lock, then client loading', () => {
    assert.equal(
      formatSimInProgressMessage({
        job: { status: 'running', progress_message: 'Day 12', progress_current: 3, progress_total: 10 },
      }),
      'Bulk sim in progress: Day 12 (3/10)',
    )
    assert.equal(
      formatSimInProgressMessage({
        interactive: { busy: true, label: 'next-event', elapsed_ms: 12_500 },
      }),
      'Next event in progress · 12s',
    )
    assert.equal(formatSimInProgressMessage({ clientLoading: true }), 'Simulation in progress…')
    assert.equal(formatSimInProgressMessage({}), null)
  })

  it('labels interactive advances', () => {
    assert.equal(interactiveAdvanceLabel('next-event'), 'Next event')
    assert.equal(interactiveAdvanceLabel('offseason-confirm'), 'Confirm offseason')
    assert.equal(interactiveAdvanceLabel('full_season'), 'Full Season')
  })

  it('shows Confirm job step and elapsed time', () => {
    const started = '2026-12-12T21:00:00.000Z'
    const nowMs = Date.parse(started) + 12_500
    const job = {
      job_type: 'offseason_confirm',
      status: 'running',
      progress_message: 'Confirm: free agency',
      progress_current: 6,
      progress_total: 7,
      started_at: started,
    }
    assert.equal(isOffseasonConfirmJob(job), true)
    assert.equal(jobElapsedMs(job, nowMs), 12_500)
    assert.equal(formatConfirmJobProgress(job, nowMs), 'Confirm: free agency (6/7) · 12s')
    assert.equal(
      formatSimInProgressMessage({ job }),
      formatConfirmJobProgress(job),
    )
  })
})
