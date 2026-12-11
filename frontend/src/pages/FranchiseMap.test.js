/*
 * SIM-271 — Franchise Map must call useApiAction via .execute (not .run).
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = fs.readFileSync(path.join(here, 'FranchiseMap.jsx'), 'utf8')

describe('FranchiseMap useApiAction (SIM-271)', () => {
  it('submits franchise events with action.execute', () => {
    const executeCalls = source.match(/action\.execute\(/g) || []
    assert.equal(executeCalls.length, 3, 'expected expand, relocate, and realign to use action.execute')
    assert.equal(source.includes('action.run('), false, 'action.run is not a useApiAction method')
  })
})
