/*
 * FILE GUIDE — signingWhy.test.js
 * What this is: Node tests for SIM-518 offseason "why signed" formatting helpers.
 * What the user sees: Concise destination + highlight copy without raw JSON.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  EMPTY_SIGNINGS_NOTE,
  NO_HIGHLIGHT_NOTE,
  PRE_CONFIRM_SIGNINGS_NOTE,
  formatSigningSummaryLine,
  formatWhySignedLine,
  signingDestination,
  signingPlayerName,
  signingsLedgerHref,
} from './signingWhy.js'

describe('signingWhy helpers (SIM-518)', () => {
  it('formats utility highlight with runner-up', () => {
    const row = {
      player: 'Aoki',
      position: 'SS',
      team: 'Tokyo Giants',
      kind: 'utility',
      top_factor: { key: 'money', label: 'Money', weight: 0.34, margin: 0.29 },
      runner_up: 'Osaka Tigers',
    }
    assert.equal(formatWhySignedLine(row), 'Why signed: Money (over Osaka Tigers)')
    assert.equal(
      formatSigningSummaryLine(row),
      'Aoki (SS) → Tokyo Giants — Money (over Osaka Tigers)',
    )
  })

  it('omits highlight for generated and commissioner / missing why', () => {
    const generated = {
      player: 'Rookie',
      position: 'CL',
      team: 'Quiet Club',
      kind: 'generated',
      top_factor: null,
    }
    assert.equal(formatWhySignedLine(generated), null)
    assert.equal(formatSigningSummaryLine(generated), 'Rookie (CL) → Quiet Club')
    assert.equal(
      formatSigningSummaryLine(generated, { showMutedNoHighlight: true }),
      `Rookie (CL) → Quiet Club — ${NO_HIGHLIGHT_NOTE}`,
    )

    const commissioner = {
      headline: 'Star signed by Needy Club',
      type: 'sign',
      team: { name: 'Needy', nick_name: 'Club' },
      player: { id: 7, name: 'Star', position: 'SS' },
      payload: { action: 'sign', source: 'commissioner' },
    }
    assert.equal(formatWhySignedLine(commissioner), null)
    assert.equal(signingPlayerName(commissioner), 'Star')
    assert.equal(signingDestination(commissioner), 'Needy Club')
    assert.equal(formatSigningSummaryLine(commissioner), 'Star (SS) → Needy Club')

    const legacy = {
      headline: 'Legacy signed by Old Club',
      payload: { action: 'sign' },
      team_id: 3,
      player_id: 9,
    }
    assert.equal(formatWhySignedLine(legacy), null)
    assert.equal(signingDestination(legacy), 'Team 3')
    assert.equal(signingPlayerName(legacy), 'Legacy')
  })

  it('keeps empty / pre-confirm copy concise and builds ledger href', () => {
    assert.equal(PRE_CONFIRM_SIGNINGS_NOTE, 'Signings are decided when you confirm the offseason.')
    assert.equal(EMPTY_SIGNINGS_NOTE, 'No signings recorded this offseason.')
    assert.equal(signingsLedgerHref(2094), '/transactions?season=2094&type=sign')
    assert.equal(signingsLedgerHref(null), '/transactions?type=sign')
  })

  it('reads why from transaction payload without fabricating factors', () => {
    const row = {
      type: 'sign',
      headline: 'Moneyball signed by Rich Club',
      player: { name: 'Moneyball', position: '2B' },
      team: { name: 'Rich', nick_name: 'Club' },
      payload: {
        why: {
          kind: 'utility',
          top_factor: { key: 'years', label: 'Years', weight: 0.2, margin: 0.1 },
        },
      },
    }
    assert.equal(formatWhySignedLine(row), 'Why signed: Years')
    assert.equal(formatWhySignedLine({ payload: { why: { kind: 'utility', top_factor: null } } }), null)
    assert.equal(formatWhySignedLine({ payload: { why: { kind: 'utility' } } }), null)
  })
})
