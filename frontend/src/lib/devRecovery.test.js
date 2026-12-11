import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  DEV_CRASH_LOG_PATH,
  DEV_RESTART_HINT,
  isBackendUnreachableError,
} from './devRecovery.js'

describe('devRecovery', () => {
  it('exposes supervisor restart hint and crash log path', () => {
    assert.match(DEV_RESTART_HINT, /restart-dev\.ps1/)
    assert.match(DEV_RESTART_HINT, /\bR\b/)
    assert.equal(DEV_CRASH_LOG_PATH, 'logs/dev-last-crash.txt')
  })

  it('treats status 0 / 502+ / non-JSON as unreachable', () => {
    assert.equal(isBackendUnreachableError({ status: 0 }), true)
    assert.equal(isBackendUnreachableError({ status: 502 }), true)
    assert.equal(isBackendUnreachableError({ status: 503, isNonJsonResponse: true }), true)
    assert.equal(isBackendUnreachableError({ status: 404 }), false)
    assert.equal(isBackendUnreachableError({ message: 'Failed to fetch' }), true)
  })

  it('flags world/status non-JSON 502 shaped like apiFetch errors', () => {
    const error = Object.assign(
      new Error('API returned a non-JSON response (HTTP 502 /api/world/status). The backend may be down'),
      { status: 502, isNonJsonResponse: true, path: '/api/world/status' },
    )
    assert.equal(isBackendUnreachableError(error), true)
  })
})
