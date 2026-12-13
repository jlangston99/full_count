import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  bulkOptionsForPhase,
  buildFutureCalendarSimOptions,
  canUndoLastSim,
  createNextEventKeydownHandler,
  isNextEventShortcutKey,
  isTextInputFocused,
  shouldTriggerNextEventShortcut,
} from './simControls.js'

describe('simControls', () => {
  it('keeps Sim to next round on tournament bulk options', () => {
    const options = bulkOptionsForPhase('event', 'tournament')
    const nextRound = options.find((option) => option.label === 'Sim to next round')
    assert.ok(nextRound)
    assert.equal(nextRound.path, '/api/sim/to-season-milestone')
    assert.equal(nextRound.body.milestone, 'next_round')
  })

  it('offers only future calendar events plus end of the year', () => {
    const options = buildFutureCalendarSimOptions({
      calendarRows: [
        { id: 1, name: 'Offseason', kind: 'offseason', schedule_index: 0, status: 'complete' },
        { id: 2, name: 'Past Cup', kind: 'tournament', schedule_index: 1, status: 'complete' },
        { id: 3, name: 'Current League', kind: 'league', schedule_index: 2, status: 'in_progress', current: true },
        { id: 4, name: 'Playoffs', kind: 'playoffs', schedule_index: 3, status: 'pending' },
        { id: 5, name: 'GAC', kind: 'gac', schedule_index: 4, status: 'pending' },
      ],
    })
    assert.deepEqual(options.map((option) => option.body.milestone), [
      'schedule:4',
      'schedule:5',
      'end_year',
    ])
    assert.equal(options[0].label, 'Sim through Playoffs')
  })

  it('accepts plain N and rejects modified keys', () => {
    assert.equal(isNextEventShortcutKey({ key: 'n', defaultPrevented: false }), true)
    assert.equal(isNextEventShortcutKey({ key: 'N', defaultPrevented: false }), true)
    assert.equal(isNextEventShortcutKey({ key: 'n', ctrlKey: true, defaultPrevented: false }), false)
    assert.equal(isNextEventShortcutKey({ key: ' ', defaultPrevented: false }), false)
    assert.equal(isNextEventShortcutKey({ key: 'n', defaultPrevented: true }), false)
  })

  it('blocks shortcut while sim is busy, modal is open, or typing', () => {
    assert.equal(shouldTriggerNextEventShortcut({ simBusy: true }), false)
    assert.equal(shouldTriggerNextEventShortcut({ modalOpen: true }), false)
    assert.equal(shouldTriggerNextEventShortcut({ textInputFocused: true }), false)
    assert.equal(shouldTriggerNextEventShortcut({}), true)
  })

  it('detects text inputs and contenteditable elements', () => {
    assert.equal(isTextInputFocused({ tagName: 'INPUT' }), true)
    assert.equal(isTextInputFocused({ tagName: 'TEXTAREA' }), true)
    assert.equal(isTextInputFocused({ tagName: 'SELECT' }), true)
    assert.equal(isTextInputFocused({ tagName: 'DIV', isContentEditable: true }), true)
    assert.equal(isTextInputFocused({ tagName: 'BUTTON' }), false)
    assert.equal(isTextInputFocused(null), false)
  })

  it('fires onTrigger when guards pass and prevents default', () => {
    let triggered = false
    const handler = createNextEventKeydownHandler({
      onTrigger: () => {
        triggered = true
      },
    })
    const event = {
      key: 'n',
      defaultPrevented: false,
      metaKey: false,
      ctrlKey: false,
      altKey: false,
      preventDefault() {
        this.defaultPrevented = true
      },
    }

    handler(event)

    assert.equal(triggered, true)
    assert.equal(event.defaultPrevented, true)
  })

  it('does not fire while sim is busy', () => {
    let triggered = false
    const handler = createNextEventKeydownHandler({
      getSimBusy: () => true,
      onTrigger: () => {
        triggered = true
      },
    })

    handler({
      key: 'n',
      defaultPrevented: false,
      metaKey: false,
      ctrlKey: false,
      altKey: false,
      preventDefault() {},
    })

    assert.equal(triggered, false)
  })

  it('enables undo only when a checkpoint exists and sim is idle', () => {
    assert.equal(canUndoLastSim({ available: true }), true)
    assert.equal(canUndoLastSim({ available: false }), false)
    assert.equal(canUndoLastSim({ available: true, simBusy: true }), false)
    assert.equal(canUndoLastSim({ available: true, undoBusy: true }), false)
    assert.equal(canUndoLastSim({}), false)
  })
})
