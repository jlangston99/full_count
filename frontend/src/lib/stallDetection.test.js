import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  CONNECTION_FAIL_THRESHOLD,
  JOB_HEARTBEAT_STALL_MS,
  isJobHeartbeatStalled,
  jobHeartbeatMs,
  nextConnectionFailureState,
  parseJobTimestampMs,
} from './stallDetection.js'

describe('stallDetection', () => {
  it('parses ISO timestamps and prefers heartbeat_at', () => {
    assert.equal(parseJobTimestampMs(null), null)
    assert.equal(parseJobTimestampMs('not-a-date'), null)
    const created = '2026-11-07T12:00:00.000Z'
    const heartbeat = '2026-11-07T12:01:00.000Z'
    assert.equal(jobHeartbeatMs({ created_at: created, heartbeat_at: heartbeat }), Date.parse(heartbeat))
    assert.equal(jobHeartbeatMs({ created_at: created }), Date.parse(created))
  })

  it('flags stalled jobs past the heartbeat threshold', () => {
    const now = Date.parse('2026-11-07T12:05:00.000Z')
    const fresh = {
      status: 'running',
      heartbeat_at: new Date(now - 30_000).toISOString(),
    }
    const stale = {
      status: 'running',
      heartbeat_at: new Date(now - JOB_HEARTBEAT_STALL_MS - 1).toISOString(),
    }
    assert.equal(isJobHeartbeatStalled(fresh, now), false)
    assert.equal(isJobHeartbeatStalled(stale, now), true)
    assert.equal(isJobHeartbeatStalled({ ...stale, status: 'completed' }, now), false)
  })

  it('requires consecutive health failures before connection-lost', () => {
    let state = nextConnectionFailureState(0, false)
    assert.equal(state.failures, 1)
    assert.equal(state.connectionLost, CONNECTION_FAIL_THRESHOLD <= 1)

    state = nextConnectionFailureState(state.failures, false)
    assert.equal(state.failures, 2)
    assert.equal(state.connectionLost, true)

    state = nextConnectionFailureState(state.failures, true)
    assert.equal(state.failures, 0)
    assert.equal(state.connectionLost, false)
  })
})
