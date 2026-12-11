import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { isDevToolsEnabled, truthyDevFlag } from './devTools.js'

describe('truthyDevFlag', () => {
  it('accepts common enabled values', () => {
    assert.equal(truthyDevFlag('1'), true)
    assert.equal(truthyDevFlag('true'), true)
    assert.equal(truthyDevFlag(' YES '), true)
    assert.equal(truthyDevFlag('on'), true)
  })

  it('rejects empty and disabled values', () => {
    assert.equal(truthyDevFlag(null), false)
    assert.equal(truthyDevFlag(''), false)
    assert.equal(truthyDevFlag('0'), false)
    assert.equal(truthyDevFlag('false'), false)
  })
})

describe('isDevToolsEnabled', () => {
  it('enables in Vite dev mode', () => {
    assert.equal(isDevToolsEnabled({ dev: true, env: {} }), true)
  })

  it('enables when VITE_DEV_TOOLS is set at build time', () => {
    assert.equal(
      isDevToolsEnabled({ dev: false, env: { VITE_DEV_TOOLS: '1' }, query: null, storage: null }),
      true,
    )
  })

  it('enables from query or localStorage overrides', () => {
    assert.equal(isDevToolsEnabled({ dev: false, env: {}, query: '1', storage: null }), true)
    assert.equal(isDevToolsEnabled({ dev: false, env: {}, query: null, storage: 'true' }), true)
  })

  it('stays off in production without explicit flags', () => {
    assert.equal(isDevToolsEnabled({ dev: false, env: {}, query: null, storage: null }), false)
  })
})
