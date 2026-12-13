/*
 * FILE GUIDE — inAppDialog.test.js
 * What this is: Guard that native confirm/prompt/alert are gone, and
 *   ConfirmDialog cancel vs confirm outcomes (SIM-561).
 * What the user sees: N/A
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createConfirmSession, createPromptSession } from './inAppDialog.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const srcRoot = path.join(here, '..')
const kitSource = fs.readFileSync(path.join(srcRoot, 'components', 'AuthoringKit.jsx'), 'utf8')
const nativeDialogPattern = /window\.(confirm|prompt|alert)\s*\(/

function collectSourceFiles(dir) {
  const files = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      files.push(...collectSourceFiles(full))
      continue
    }
    if (/\.(js|jsx)$/.test(entry.name)) {
      files.push(full)
    }
  }
  return files
}

describe('in-app dialogs (SIM-561)', () => {
  it('fails if frontend/src still uses window.confirm, window.prompt, or window.alert', () => {
    const hits = []
    for (const file of collectSourceFiles(srcRoot)) {
      const source = fs.readFileSync(file, 'utf8')
      if (nativeDialogPattern.test(source)) {
        hits.push(path.relative(srcRoot, file))
      }
    }
    assert.deepEqual(hits, [], `native dialogs remain in: ${hits.join(', ')}`)
  })

  it('resolves ConfirmDialog cancel as abort and confirm as proceed', async () => {
    const cancelled = createConfirmSession()
    cancelled.cancel()
    assert.equal(await cancelled.result, false)

    const confirmed = createConfirmSession()
    confirmed.confirm()
    assert.equal(await confirmed.result, true)
  })

  it('keeps the first ConfirmDialog settlement if cancel and confirm both fire', async () => {
    const session = createConfirmSession()
    session.cancel()
    session.confirm()
    assert.equal(await session.result, false)
  })

  it('wires ConfirmDialog Cancel/Escape/backdrop to cancel and Confirm to proceed', () => {
    assert.match(kitSource, /export function ConfirmDialog/)
    assert.match(kitSource, /onClose=\{onCancel\}/)
    assert.match(kitSource, /onClick=\{onCancel\}/)
    assert.match(kitSource, /onClick=\{onConfirm\}/)
    assert.match(kitSource, /current\?\.resolve\(Boolean\(ok\)\)/)
    assert.match(kitSource, /onCancel=\{\(\) => settle\(false\)\}/)
    assert.match(kitSource, /onConfirm=\{\(\) => settle\(true\)\}/)
  })

  it('resolves PromptDialog cancel as null and confirm as the typed value', async () => {
    const cancelled = createPromptSession()
    cancelled.cancel()
    assert.equal(await cancelled.result, null)

    const confirmed = createPromptSession()
    confirmed.confirm('World B')
    assert.equal(await confirmed.result, 'World B')
  })
})
