import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { isDocumentFullscreen, toggleDocumentFullscreen } from './fullscreen.js'

describe('fullscreen', () => {
  it('reports fullscreen from document.fullscreenElement', () => {
    assert.equal(isDocumentFullscreen({ fullscreenElement: null }), false)
    assert.equal(isDocumentFullscreen({ fullscreenElement: {} }), true)
    assert.equal(isDocumentFullscreen(null), false)
  })

  it('requests fullscreen when not active and exits when active', async () => {
    let requested = false
    let exited = false
    const root = {
      requestFullscreen: async () => {
        requested = true
      },
    }
    const doc = {
      fullscreenElement: null,
      documentElement: root,
      exitFullscreen: async () => {
        exited = true
      },
    }

    assert.equal(await toggleDocumentFullscreen(doc), true)
    assert.equal(requested, true)

    doc.fullscreenElement = root
    assert.equal(await toggleDocumentFullscreen(doc), false)
    assert.equal(exited, true)
  })
})
