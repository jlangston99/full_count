import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { DEV_RESTART_HINT, isBackendUnreachableError } from './devRecovery.js'

describe('isBackendUnreachableError', () => {
  it('flags non-JSON proxy failures at 502+', () => {
    const error = Object.assign(new Error('down'), {
      isNonJsonResponse: true,
      status: 502,
    })
    assert.equal(isBackendUnreachableError(error), true)
  })

  it('flags status 0 / failed fetch', () => {
    assert.equal(isBackendUnreachableError({ status: 0, message: 'Failed to fetch' }), true)
    assert.equal(isBackendUnreachableError({ message: 'NetworkError when attempting to fetch' }), true)
  })

  it('does not flag ordinary 400/404 API errors', () => {
    assert.equal(isBackendUnreachableError({ status: 404, message: 'Not found' }), false)
    assert.equal(isBackendUnreachableError({ status: 400, message: 'Bad request' }), false)
  })
})

describe('DEV_RESTART_HINT', () => {
  it('points at restart-dev and the start-dev supervisor Restart key', () => {
    assert.match(DEV_RESTART_HINT, /restart-dev\.ps1/)
    assert.match(DEV_RESTART_HINT, /start-dev\.ps1/)
    assert.match(DEV_RESTART_HINT, /\bR\b/)
  })
})
