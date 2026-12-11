/*
 * FILE GUIDE — format.test.js
 * What this is: In-world clock display — Day X, Year 2XXX, no calendar dates.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
    encodeAssetPath,
    formatBestOfSelectLabel,
    formatFirstToWins,
    formatSeasonHeader,
    formatSeriesLengthChip,
formatShortDate,
  formatSimClock,
  formatSimWhen,
  formatTeamNameParts,
  formatWinPct,
    isoFromSimDay,
    joinTeamNameParts,
    normalizeSimDayParam,
    simClockFromIso,
    winsNeededForSeriesLength,
} from './format.js'

describe('formatSimClock', () => {
  it('prints Day X, Year', () => {
    assert.equal(formatSimClock(1, 2000), 'Day 1, 2000')
    assert.equal(formatSimClock(47, 2006), 'Day 47, 2006')
    assert.equal(formatSimClock(null, 2001), '2001')
  })
})

describe('simClockFromIso', () => {
  it('converts stored YYYY-MM-DD to day of year', () => {
    assert.deepEqual(simClockFromIso('2000-01-01'), { day: 1, year: 2000 })
    assert.deepEqual(simClockFromIso('2000-04-01'), { day: 92, year: 2000 })
    assert.equal(formatShortDate('2006-02-01'), 'Day 32, 2006')
  })

  it('ignores wall-clock timestamps', () => {
    assert.equal(simClockFromIso('2026-10-11T03:41:00Z'), null)
    assert.equal(formatShortDate('2026-10-11T03:41:00Z'), '-')
  })

  it('keeps a long season on its authoritative year past Dec 31 (SIM-511)', () => {
    assert.deepEqual(simClockFromIso('2001-01-01', 2000), { day: 367, year: 2000 })
    assert.deepEqual(simClockFromIso('2001-12-31', 2000), { day: 731, year: 2000 })
    assert.deepEqual(simClockFromIso('2000-04-01', 2000), { day: 92, year: 2000 })
  })
})

describe('isoFromSimDay / normalizeSimDayParam', () => {
  it('round-trips day numbers and leftover ISO filters', () => {
    assert.equal(isoFromSimDay(2000, 1), '2000-01-01')
    assert.equal(isoFromSimDay(2000, 92), '2000-04-01')
    assert.equal(normalizeSimDayParam('2000-04-01'), '92')
    assert.equal(normalizeSimDayParam('47'), '47')
  })
})

describe('formatSimWhen', () => {
  it('prefers display_day and appends year when missing', () => {
    assert.equal(formatSimWhen({ display_day: 'Day 4', season: 2003 }), 'Day 4, 2003')
    assert.equal(formatSimWhen({ display_day: 'Day 4, 2003' }), 'Day 4, 2003')
    assert.equal(formatSimWhen({ date: '2001-03-01', season: 2001 }), 'Day 60, 2001')
    // The season wins over a stale calendar `year` or stored date year.
    assert.equal(formatSimWhen({ date: '2001-01-01', season: 2000, year: 2001 }), 'Day 367, 2000')
  })
})

describe('formatSeasonHeader', () => {
  it('is Day X, Year plus the event name', () => {
    const line = formatSeasonHeader(
      { season: 2009, current_phase: 'preseason_phase_iii', global_day: 9 },
      'WorldWide Fight',
    )
    assert.equal(line, 'Day 9, 2009 · WorldWide Fight')
  })
})

describe('formatTeamNameParts', () => {
  it('splits location and nick from name / nick_name', () => {
    assert.deepEqual(formatTeamNameParts({ name: 'Mexico City', nick_name: 'Aztecs' }), {
      location: 'Mexico City',
      nick: 'Aztecs',
    })
  })

  it('bolds name when nick is empty', () => {
    assert.deepEqual(formatTeamNameParts({ name: 'Yankees', nick_name: '' }), {
      location: '',
      nick: 'Yankees',
    })
  })

  it('falls back to abbreviation when name parts are missing', () => {
    assert.deepEqual(formatTeamNameParts({ abbreviation: 'MEX' }), {
      location: '',
      nick: 'MEX',
    })
  })

  it('keeps full name + nick when joined length fits maxChars', () => {
    // "Mexico City Aztecs" = 18 chars
    assert.deepEqual(
      formatTeamNameParts(
        { name: 'Mexico City', nick_name: 'Aztecs', abbreviation: 'MEX' },
        { maxChars: 20 },
      ),
      { location: 'Mexico City', nick: 'Aztecs' },
    )
  })

  it('falls back to abbreviation + nick when full name exceeds maxChars', () => {
    // "San Francisco Seals" = 19, with longer city over budget → "SF Seals"
    assert.deepEqual(
      formatTeamNameParts(
        { name: 'Philadelphia', nick_name: 'Athletics', abbreviation: 'PHI' },
        { maxChars: 20 },
      ),
      { location: 'PHI', nick: 'Athletics' },
    )
  })

  it('falls back to abbreviation only when abbr + nick still exceeds maxChars', () => {
    // "WWW Supercalifragilistic" still over 20 → abbreviation only
    assert.deepEqual(
      formatTeamNameParts(
        {
          name: 'Westchester County',
          nick_name: 'Supercalifragilistic',
          abbreviation: 'WWW',
        },
        { maxChars: 20 },
      ),
      { location: '', nick: 'WWW' },
    )
  })

  it('hard-clamps when abbreviation is missing and over budget', () => {
    // "Philadelphia Athletics" = 23 → no ABR → drop location, keep nick (≤20)
    assert.deepEqual(
      formatTeamNameParts(
        { name: 'Philadelphia', nick_name: 'Athletics' },
        { maxChars: 20 },
      ),
      { location: '', nick: 'Athletics' },
    )
    // Nick alone still over budget → hard slice to 20
    const longNick = formatTeamNameParts(
      { name: 'Somewhere', nick_name: 'Supercalifragilisticexpialidocious' },
      { maxChars: 20 },
    )
    assert.equal(longNick.location, '')
    assert.equal(longNick.nick.length, 20)
    assert.equal(longNick.nick, 'Supercalifragilistic')
  })

  it('does not include a loss suffix in the maxChars budget', () => {
    // Caller appends " (2)" outside parts; compact choice ignores that length.
    const parts = formatTeamNameParts(
      { name: 'Mexico City', nick_name: 'Aztecs', abbreviation: 'MEX' },
      { maxChars: 20 },
    )
    assert.deepEqual(parts, { location: 'Mexico City', nick: 'Aztecs' })
    const visible = joinTeamNameParts(parts.location, parts.nick)
    assert.equal(visible.length, 18)
    assert.ok(`${visible} (2)`.length > 20)
  })

  it('uses empty-nick fallback then abbreviation when name exceeds maxChars', () => {
    // "Supercalifragilistics" = 21 chars → ABR only
    assert.deepEqual(
      formatTeamNameParts(
        { name: 'Supercalifragilistics', nick_name: '', abbreviation: 'SUP' },
        { maxChars: 20 },
      ),
      { location: '', nick: 'SUP' },
    )
  })

  it('hard-truncates a single part that alone exceeds maxChars', () => {
    const parts = formatTeamNameParts(
      { name: 'Supercalifragilisticexpialidocious', nick_name: '', abbreviation: '' },
      { maxChars: 20 },
    )
    assert.equal(parts.location, '')
    assert.equal(parts.nick.length, 20)
    assert.equal(parts.nick, 'Supercalifragilistic')
  })

  it('never returns a joined label longer than maxChars', () => {
    const samples = [
      { name: 'South Africa', nick_name: 'Proteas', abbreviation: 'RSA' },
      { name: 'Barcelona', nick_name: 'Dragons', abbreviation: 'BAR' },
      { name: 'Ireland', nick_name: 'Greens', abbreviation: 'IRL' },
      { name: 'Tanzania', nick_name: 'Twiga', abbreviation: 'TAN' },
      { name: 'Philadelphia', nick_name: 'Athletics', abbreviation: 'PHI' },
      { name: 'Westchester County', nick_name: 'Supercalifragilistic', abbreviation: 'WWW' },
      { name: 'Philadelphia', nick_name: 'Athletics' },
      { name: 'Supercalifragilisticexpialidocious', nick_name: '' },
    ]
    for (const team of samples) {
      const parts = formatTeamNameParts(team, { maxChars: 20 })
      assert.ok(
        joinTeamNameParts(parts.location, parts.nick).length <= 20,
        `${JSON.stringify(team)} → ${joinTeamNameParts(parts.location, parts.nick)}`,
      )
    }
  })
})

describe('encodeAssetPath', () => {
  it('URL-encodes trademark trophy filenames', () => {
    assert.equal(
      encodeAssetPath('/static/logos/trophies/the_euro™.png'),
      '/static/logos/trophies/the_euro%E2%84%A2.png',
    )
  })

  it('normalizes relative asset paths', () => {
    assert.equal(encodeAssetPath('static/logos/trophies/world_cup.png'), '/static/logos/trophies/world_cup.png')
    assert.equal(encodeAssetPath(null), null)
  })
})

describe('SIM-482 win percentage display', () => {
  it('formats two-decimal percent next to a record', () => {
    assert.equal(formatWinPct(0.556, { digits: 2, percent: true }), '55.60%')
    assert.equal(formatWinPct(0.5, { digits: 2, percent: true }), '50.00%')
    assert.equal(formatWinPct(2 / 3, { digits: 2, percent: true }), '66.67%')
  })
})

describe('SIM-466 first-to-wins series labels', () => {
  it('derives wins needed from best-of / series_length', () => {
    assert.equal(winsNeededForSeriesLength(1), 1)
    assert.equal(winsNeededForSeriesLength(3), 2)
    assert.equal(winsNeededForSeriesLength(5), 3)
    assert.equal(winsNeededForSeriesLength(7), 4)
    assert.equal(winsNeededForSeriesLength(0), null)
    assert.equal(winsNeededForSeriesLength('nope'), null)
  })

  it('formats first-to copy and parentheticals', () => {
    assert.equal(formatFirstToWins(7), 'first to 4 wins')
    assert.equal(formatFirstToWins(7, { paren: true }), '(first to 4 wins)')
    assert.equal(formatFirstToWins(1), 'first to 1 win')
    assert.equal(formatFirstToWins(null), null)
  })

  it('formats authoring select and bracket chips', () => {
    assert.equal(formatBestOfSelectLabel(1), '1 — single game')
    assert.equal(formatBestOfSelectLabel(7), 'Best of 7 (first to 4 wins)')
    assert.equal(formatSeriesLengthChip(7), 'FIRST TO 4 WINS')
    assert.equal(formatSeriesLengthChip(5, { compact: true }), 'FT3')
    assert.equal(formatSeriesLengthChip(1, { compact: true }), '1G')
  })
})
