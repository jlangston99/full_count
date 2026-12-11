import test from 'node:test'
import assert from 'node:assert/strict'

import {
  digestBelongsToSave,
  extractLatestDigest,
  summarizeSimPayload,
} from './simResults.js'

test('extractLatestDigest normalizes job and entries', () => {
  const payload = {
    digest: {
      job: { id: 7, status: 'completed' },
      save_id: 'c:/saves/alpha.sim',
      entries: [
        { headline: 'Cup final', href: '/tournaments/3', kind: 'tournament', season: 2002 },
        { headline: 'Game 99', href: '/games/99', kind: 'game', season: 2002, game_id: 99 },
        { headline: '', href: '/games/0' },
      ],
    },
  }
  const digest = extractLatestDigest(payload)
  assert.equal(digest.job.id, 7)
  assert.equal(digest.entries.length, 2)
  assert.equal(digest.entries[0].href, '/tournaments/3')
  assert.equal(digest.entries[1].gameId, 99)
})

test('extractLatestDigest handles missing/empty payload variants', () => {
  assert.deepEqual(extractLatestDigest(null), { job: null, entries: [] })
  assert.deepEqual(extractLatestDigest({}), { job: null, entries: [] })
  assert.deepEqual(extractLatestDigest({ digest: { entries: 'nope' } }), { job: null, entries: [] })
})

test('digestBelongsToSave ignores another save digest', () => {
  const digest = { save_id: 'c:/saves/beta.sim' }
  assert.equal(digestBelongsToSave(digest, 'c:/saves/alpha.sim'), false)
  assert.equal(digestBelongsToSave(digest, 'c:/saves/beta.sim'), true)
  assert.equal(digestBelongsToSave(digest, 'none'), true)
  assert.equal(digestBelongsToSave({}, 'c:/saves/alpha.sim'), true)
})

test('summarizeSimPayload still counts nested games', () => {
  const summary = summarizeSimPayload(
    {
      highlights: [{ headline: 'Done' }],
      games: [{ game_id: 1 }, { game_id: 2 }],
      steps_advanced: 1,
    },
    'bulk_advance',
  )
  assert.equal(summary.isBulk, true)
  assert.equal(summary.gamesCount, 2)
  assert.equal(summary.message, 'Done')
})